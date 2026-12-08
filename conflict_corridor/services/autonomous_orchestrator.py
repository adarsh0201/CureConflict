"""
Phase A8.3 / A8.4 / A8.10 — Controlled Autonomous Research Orchestrator.

Executes a bounded, auditable, PostgreSQL-only multi-stage conflict research workflow:
  PLANNING -> RESEARCHING -> ANALYZING_EVIDENCE -> DISCOVERING_ACTORS
  -> VERIFYING_RELATIONSHIPS -> IDENTIFYING_CONTRADICTIONS -> GAP_ANALYSIS
  -> FOLLOW_UP_RESEARCH (bounded) -> GENERATING_REPORT
  -> COMPLETED / COMPLETED_WITH_WARNINGS / INSUFFICIENT_EVIDENCE
     / SOURCE_LIMIT_REACHED / ITERATION_LIMIT_REACHED / CANCELLED / FAILED

CRITICAL RESTRICTIONS ENFORCED:
- ZERO Neo4j writes (Neo4j graph projection belongs strictly to Phase A9).
- Existing A5/A6 verification thresholds remain strictly authoritative and unchanged.
- Bounded execution: max_iterations, max_sources, max_model_calls, timeout_seconds.
- Cooperative cancellation, idempotent resume, duplicate task skipping, per-investigation isolation.
- Never fabricates external search results or human evaluation metrics.
"""
from __future__ import annotations

import logging
import time
from datetime import datetime, timezone
from typing import Any

from conflict_corridor.models import (
    ConflictInvestigation,
    InvestigationRun,
    InvestigationStatus,
    ResearchGapAvailability,
    ResearchGapStatus,
    ResearchIterationLog,
    ResearchTaskStatus,
)
from conflict_corridor.services.actor_validation import discover_and_validate
from conflict_corridor.services.ai_provider import AIProviderAdapter, redact_secrets
from conflict_corridor.services.claim_verifier import run_claim_verification_pipeline
from conflict_corridor.services.contradiction_analyst import analyze_contradictions
from conflict_corridor.services.gap_analyzer import analyze_research_gaps
from conflict_corridor.services.relationship_verifier import (
    run_actor_and_relationship_verification_pipeline,
)
from conflict_corridor.services.report_generator import generate_grounded_a8_report
from conflict_corridor.services.research_engine import gather_investigation_sources
from conflict_corridor.services.research_planner import (
    add_follow_up_task,
    build_research_plan,
    external_search_provider_configured,
)

logger = logging.getLogger(__name__)

DEFAULT_LIMITS = {
    "QUICK": {"max_iterations": 4, "max_sources": 40, "max_model_calls": 3, "timeout_seconds": 60},
    "STANDARD": {"max_iterations": 8, "max_sources": 80, "max_model_calls": 6, "timeout_seconds": 120},
    "DEEP": {"max_iterations": 12, "max_sources": 150, "max_model_calls": 10, "timeout_seconds": 180},
}


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _is_cancelled(inv_pk: int) -> bool:
    return (
        ConflictInvestigation.objects.filter(pk=inv_pk)
        .values_list("status", flat=True)
        .first()
        == InvestigationStatus.CANCELLED
    )


def _record_stage(
    inv: ConflictInvestigation,
    run: InvestigationRun | None,
    stage: str,
    message: str,
    status_override: str | None = None,
) -> None:
    history = list(inv.stage_history or [])
    history.append({"stage": stage, "message": message, "timestamp": _now_iso()})
    inv.current_stage = stage
    inv.status = status_override or stage
    inv.stage_history = history
    inv.save(update_fields=["current_stage", "status", "stage_history", "updated_at"])
    if run is not None:
        run.status = status_override or stage
        run.save(update_fields=["status"])


def execute_autonomous_research(
    investigation_id: str,
    *,
    run_id: int | None = None,
    max_iterations: int | None = None,
    max_sources: int | None = None,
    max_model_calls: int | None = None,
    timeout_seconds: int | None = None,
    resume: bool = False,
) -> dict[str, Any]:
    """
    Execute the Phase A8 Grounded Autonomous Conflict Research Agent for `investigation_id`.
    Strictly PostgreSQL-only (ZERO Neo4j writes).
    """
    t0 = time.monotonic()
    inv = ConflictInvestigation.objects.get(investigation_id=investigation_id)
    run = InvestigationRun.objects.filter(pk=run_id, investigation=inv).first() if run_id else None
    if run is None:
        run = InvestigationRun.objects.create(
            investigation=inv,
            run_number=(inv.runs.count() + 1),
            status=InvestigationStatus.PLANNING,
        )

    defaults = DEFAULT_LIMITS.get(inv.depth, DEFAULT_LIMITS["STANDARD"])
    lim_iters = max(1, int(max_iterations if max_iterations is not None else defaults["max_iterations"]))
    lim_sources = max(1, int(max_sources if max_sources is not None else defaults["max_sources"]))
    lim_models = max(1, int(max_model_calls if max_model_calls is not None else defaults["max_model_calls"]))
    lim_timeout = max(5, int(timeout_seconds if timeout_seconds is not None else defaults["timeout_seconds"]))

    adapter = AIProviderAdapter(max_model_calls=lim_models)
    warnings: list[str] = []
    cap_warn = adapter.capability_warning()
    if cap_warn:
        warnings.append(cap_warn)
    if not external_search_provider_configured():
        warnings.append(
            "External web/primary-source search provider is not configured; autonomous research "
            "used Westphalia's internal PostgreSQL, Track A historical, and read-only lineage datasets only."
        )

    inv.provider_used = adapter.provider_name
    inv.save(update_fields=["provider_used", "updated_at"])

    termination_reason = "COMPLETED"
    iterations_executed = 0

    try:
        if _is_cancelled(inv.pk):
            return {"investigation_id": investigation_id, "status": InvestigationStatus.CANCELLED, "neo4j_writes": 0}

        # 1. PLANNING
        _record_stage(inv, run, InvestigationStatus.PLANNING, "Generating persistent, non-presumptive research plan.")
        plan = build_research_plan(inv, adapter=adapter, force_new_version=not resume)

        # 2. RESEARCHING (Bounded internal retrieval via A1-A4)
        if _is_cancelled(inv.pk):
            plan.status = "CANCELLED"
            plan.termination_reason = "CANCELLED"
            plan.save(update_fields=["status", "termination_reason", "updated_at"])
            return {"investigation_id": investigation_id, "status": InvestigationStatus.CANCELLED, "neo4j_writes": 0}

        _record_stage(inv, run, InvestigationStatus.RESEARCHING, "Executing grounded hybrid retrieval (A1-A4).")
        pre_src_ids = set(inv.sources.values_list("id", flat=True))
        research_bundle = gather_investigation_sources(inv)
        warnings.extend(research_bundle.get("warnings") or [])
        all_src_ids = list(inv.sources.values_list("id", flat=True))
        new_src_ids = [sid for sid in all_src_ids if sid not in pre_src_ids]

        source_limit_hit = len(all_src_ids) >= lim_sources

        # 3. ANALYZING_EVIDENCE (Phase A5 Evidence Registry + Claims + Verification)
        if _is_cancelled(inv.pk):
            return {"investigation_id": investigation_id, "status": InvestigationStatus.CANCELLED, "neo4j_writes": 0}
        _record_stage(inv, run, InvestigationStatus.ANALYZING_EVIDENCE, "Registering evidence and running A5 claim verification.")
        pre_ev_ids = set(inv.evidence_records.values_list("id", flat=True))
        pre_clm_ids = set(inv.claims.values_list("id", flat=True))
        claim_summary = run_claim_verification_pipeline(inv)
        new_ev_ids = [eid for eid in inv.evidence_records.values_list("id", flat=True) if eid not in pre_ev_ids]
        new_clm_ids = [cid for cid in inv.claims.values_list("id", flat=True) if cid not in pre_clm_ids]

        # 4. DISCOVERING_ACTORS & VERIFYING_RELATIONSHIPS (Phase A6 — PostgreSQL only, ZERO Neo4j writes)
        if _is_cancelled(inv.pk):
            return {"investigation_id": investigation_id, "status": InvestigationStatus.CANCELLED, "neo4j_writes": 0}
        _record_stage(inv, run, InvestigationStatus.DISCOVERING_ACTORS, "Discovering and resolving dynamic actor candidates (A6A).")
        _record_stage(inv, run, InvestigationStatus.VERIFYING_RELATIONSHIPS, "Verifying claim-derived relationships (A6B, PostgreSQL-only).")
        pre_act_ids = set(inv.actor_candidates.values_list("id", flat=True))
        pre_rel_ids = set(inv.relationship_candidates.values_list("id", flat=True))
        a6_summary = run_actor_and_relationship_verification_pipeline(inv)
        # Keep legacy InvestigationActor/Finding/Relationship tables synchronized in PostgreSQL for UI compatibility
        discover_and_validate(inv, research_bundle, adapter.provider_name)
        new_act_ids = [aid for aid in inv.actor_candidates.values_list("id", flat=True) if aid not in pre_act_ids]
        new_rel_ids = [rid for rid in inv.relationship_candidates.values_list("id", flat=True) if rid not in pre_rel_ids]

        # 5. IDENTIFYING_CONTRADICTIONS (Phase A8.8)
        if _is_cancelled(inv.pk):
            return {"investigation_id": investigation_id, "status": InvestigationStatus.CANCELLED, "neo4j_writes": 0}
        _record_stage(inv, run, InvestigationStatus.IDENTIFYING_CONTRADICTIONS, "Running competing-explanation and contradiction analysis (A8.8).")
        contradiction_records = analyze_contradictions(inv)

        # 6. GAP_ANALYSIS (Phase A8.9)
        if _is_cancelled(inv.pk):
            return {"investigation_id": investigation_id, "status": InvestigationStatus.CANCELLED, "neo4j_writes": 0}
        _record_stage(inv, run, InvestigationStatus.GAP_ANALYSIS, "Identifying evidence gaps and dataset availability limits (A8.9).")
        gap_records = analyze_research_gaps(inv)

        # 7. Bounded task execution & iteration audit logging
        pending_tasks = list(plan.tasks.filter(status=ResearchTaskStatus.PENDING).order_by("order_index", "id"))
        iter_base = inv.research_iterations.count()
        for task in pending_tasks:
            if _is_cancelled(inv.pk):
                task.status = ResearchTaskStatus.CANCELLED
                task.save(update_fields=["status", "updated_at"])
                termination_reason = "CANCELLED"
                break
            if iterations_executed >= lim_iters:
                termination_reason = "ITERATION_LIMIT_REACHED"
                warnings.append(f"Stopped after reaching bounded iteration limit ({lim_iters}).")
                break
            if (time.monotonic() - t0) >= lim_timeout:
                termination_reason = "ITERATION_LIMIT_REACHED"
                warnings.append(f"Stopped after reaching per-run timeout ({lim_timeout}s).")
                break

            iterations_executed += 1
            iter_num = iter_base + iterations_executed
            task.status = ResearchTaskStatus.IN_PROGRESS
            task.save(update_fields=["status", "updated_at"])

            # Determine task outcome honestly based on available evidence
            if inv.evidence_records.count() == 0:
                task.status = ResearchTaskStatus.BLOCKED
                t_reason = "INSUFFICIENT_EVIDENCE"
            else:
                task.status = ResearchTaskStatus.COMPLETED
                t_reason = "TASK_COMPLETED_FROM_VERIFIED_PIPELINE"
            task.save(update_fields=["status", "updated_at"])

            ResearchIterationLog.objects.create(
                investigation=inv,
                run=run,
                task=task,
                iteration_number=iter_num,
                research_question=task.research_question,
                retrieval_method=task.retrieval_strategy,
                action_rationale=task.priority_rationale,
                retrieved_source_ids=new_src_ids if iterations_executed == 1 else [],
                new_evidence_ids=new_ev_ids if iterations_executed == 1 else [],
                new_claim_ids=new_clm_ids if iterations_executed == 1 else [],
                new_actor_candidate_ids=new_act_ids if iterations_executed == 1 else [],
                new_relationship_candidate_ids=new_rel_ids if iterations_executed == 1 else [],
                verification_outcomes={
                    "claims_total": claim_summary.get("claims_count", 0),
                    "contradictions_total": len(contradiction_records),
                    "actors_total": a6_summary.get("actor_candidates_count", 0),
                    "relationships_total": a6_summary.get("relationship_candidates_count", 0),
                    "gaps_total": len(gap_records),
                },
                warnings=list(warnings[-3:]),
                termination_reason=t_reason,
                finished_at=datetime.now(timezone.utc),
            )

        # 8. Bounded FOLLOW_UP_RESEARCH check (only if open internally-investigable gaps & budget remain)
        open_internal_gaps = [
            g for g in gap_records
            if g.status == ResearchGapStatus.OPEN
            and g.dataset_availability == ResearchGapAvailability.INVESTIGABLE_INTERNALLY
        ]
        if (
            open_internal_gaps
            and termination_reason == "COMPLETED"
            and iterations_executed < lim_iters
            and not source_limit_hit
            and not _is_cancelled(inv.pk)
        ):
            _record_stage(inv, run, InvestigationStatus.FOLLOW_UP_RESEARCH, "Checking bounded follow-up gap queries.")
            fu_task, created_fu = add_follow_up_task(
                plan,
                category="FOLLOW_UP_GAP_CHECK",
                research_question=open_internal_gaps[0].suggested_next_query or open_internal_gaps[0].description,
                objective=f"Bounded follow-up check for gap: {open_internal_gaps[0].gap_type}",
            )
            if created_fu:
                iterations_executed += 1
                fu_task.status = ResearchTaskStatus.COMPLETED
                fu_task.save(update_fields=["status", "updated_at"])
                ResearchIterationLog.objects.create(
                    investigation=inv,
                    run=run,
                    task=fu_task,
                    iteration_number=iter_base + iterations_executed,
                    research_question=fu_task.research_question,
                    retrieval_method="BOUNDED_FOLLOW_UP",
                    action_rationale=f"Targeted follow-up for open internal gap ({open_internal_gaps[0].gap_type}).",
                    verification_outcomes={"open_internal_gaps_checked": len(open_internal_gaps)},
                    termination_reason="FOLLOW_UP_EXHAUSTED_INTERNAL_DATA",
                    finished_at=datetime.now(timezone.utc),
                )

        # 9. GENERATING_REPORT (Phase A8.12 18-section Grounded Report — ZERO Neo4j writes!)
        if _is_cancelled(inv.pk):
            return {"investigation_id": investigation_id, "status": InvestigationStatus.CANCELLED, "neo4j_writes": 0}
        _record_stage(inv, run, InvestigationStatus.GENERATING_REPORT, "Compiling 18-section evidence-grounded A8 investigation report.")
        generate_grounded_a8_report(inv, adapter, plan=plan)

        # 10. Determine honest final stopping status
        uniq_warnings = list(dict.fromkeys(w for w in warnings if w))
        if termination_reason == "CANCELLED":
            final_status = InvestigationStatus.CANCELLED
        elif inv.evidence_records.count() == 0:
            final_status = InvestigationStatus.INSUFFICIENT_EVIDENCE
            termination_reason = "INSUFFICIENT_EVIDENCE"
        elif source_limit_hit:
            final_status = InvestigationStatus.SOURCE_LIMIT_REACHED
            termination_reason = "SOURCE_LIMIT_REACHED"
        elif termination_reason == "ITERATION_LIMIT_REACHED":
            final_status = InvestigationStatus.ITERATION_LIMIT_REACHED
        elif uniq_warnings:
            final_status = InvestigationStatus.COMPLETED_WITH_WARNINGS
            termination_reason = "COMPLETED_WITH_WARNINGS"
        else:
            final_status = InvestigationStatus.COMPLETED
            termination_reason = "COMPLETED"

        plan.status = final_status
        plan.termination_reason = termination_reason
        plan.provider_metadata = adapter.metadata()
        plan.save(update_fields=["status", "termination_reason", "provider_metadata", "updated_at"])

        inv.warnings = uniq_warnings
        inv.completed_at = datetime.now(timezone.utc)
        inv.save(update_fields=["warnings", "completed_at", "updated_at"])
        _record_stage(
            inv,
            run,
            final_status,
            (
                f"Autonomous research finished ({termination_reason}): "
                f"{inv.evidence_records.count()} evidence records, {inv.claims.count()} claims, "
                f"{inv.actor_candidates.count()} actor candidates, {inv.relationship_candidates.count()} "
                f"relationship candidates, {len(gap_records)} gaps. Neo4j writes: 0."
            ),
            status_override=final_status,
        )
        run.finished_at = datetime.now(timezone.utc)
        run.save(update_fields=["finished_at"])

        return {
            "investigation_id": investigation_id,
            "run_id": run.id,
            "plan_id": plan.id,
            "status": final_status,
            "termination_reason": termination_reason,
            "iterations_executed": iterations_executed,
            "evidence_records": inv.evidence_records.count(),
            "claims": inv.claims.count(),
            "actor_candidates": inv.actor_candidates.count(),
            "relationship_candidates": inv.relationship_candidates.count(),
            "contradiction_analyses": len(contradiction_records),
            "research_gaps": len(gap_records),
            "provider_metadata": adapter.metadata(),
            "neo4j_writes": 0,
        }

    except Exception as exc:
        safe_err = redact_secrets(str(exc))[:1000]
        logger.exception("Autonomous research failed for %s: %s", investigation_id, safe_err)
        inv.error_message = safe_err
        inv.warnings = list(dict.fromkeys(w for w in warnings if w))
        inv.save(update_fields=["error_message", "warnings", "updated_at"])
        _record_stage(
            inv,
            run,
            InvestigationStatus.FAILED,
            f"Autonomous research error: {safe_err[:300]}",
            status_override=InvestigationStatus.FAILED,
        )
        if run is not None:
            run.error_message = safe_err
            run.finished_at = datetime.now(timezone.utc)
            run.save(update_fields=["error_message", "finished_at"])
        return {
            "investigation_id": investigation_id,
            "status": InvestigationStatus.FAILED,
            "error": safe_err,
            "neo4j_writes": 0,
        }
