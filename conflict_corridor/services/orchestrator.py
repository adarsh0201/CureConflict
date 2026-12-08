"""
Investigation Pipeline Orchestrator (Stages A -> E).

Executes the complete persistent lifecycle:
  QUEUED -> RESEARCHING -> DISCOVERING_ACTORS -> VALIDATING_EVIDENCE
         -> BUILDING_GRAPH -> GENERATING_REPORT -> COMPLETED / COMPLETED_WITH_WARNINGS / FAILED

Supports idempotent retries and cooperative cancellation between stages.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone

from conflict_corridor.models import (
    ConflictInvestigation,
    InvestigationRun,
    InvestigationStatus,
)
from conflict_corridor.services.actor_validation import discover_and_validate
from conflict_corridor.services.ai_provider import AIProviderAdapter
from conflict_corridor.services.claim_verifier import run_claim_verification_pipeline
from conflict_corridor.services.neo4j_conflict_graph import sync_investigation_to_neo4j
from conflict_corridor.services.relationship_verifier import (
    run_actor_and_relationship_verification_pipeline,
)
from conflict_corridor.services.report_generator import generate_investigation_report
from conflict_corridor.services.research_engine import gather_investigation_sources

logger = logging.getLogger(__name__)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _is_cancelled(inv_pk: int) -> bool:
    status = (
        ConflictInvestigation.objects.filter(pk=inv_pk)
        .values_list("status", flat=True)
        .first()
    )
    return status == InvestigationStatus.CANCELLED


def _record_stage(
    investigation: ConflictInvestigation,
    run: InvestigationRun | None,
    stage: str,
    detail: str,
    status_override: str | None = None,
) -> None:
    entry = {"stage": stage, "timestamp": _now_iso(), "detail": detail}
    history = list(investigation.stage_history or [])
    history.append(entry)
    investigation.status = status_override or stage
    investigation.current_stage = stage
    investigation.stage_history = history
    investigation.save(update_fields=["status", "current_stage", "stage_history", "updated_at"])

    if run is not None:
        rlog = list(run.stage_log or [])
        rlog.append(entry)
        run.status = status_override or stage
        run.stage_log = rlog
        run.save(update_fields=["status", "stage_log"])


def execute_investigation_pipeline(
    investigation_id: str,
    run_id: int | None = None,
) -> dict:
    """
    Execute the full AI Conflict Investigation pipeline synchronously
    (called by Celery worker task or directly in isolated tests).
    """
    investigation = ConflictInvestigation.objects.get(investigation_id=investigation_id)
    run = InvestigationRun.objects.filter(pk=run_id).first() if run_id else None

    if investigation.status == InvestigationStatus.CANCELLED:
        return {"investigation_id": investigation_id, "status": InvestigationStatus.CANCELLED}

    adapter = AIProviderAdapter()
    warnings: list[str] = []
    cap_warn = adapter.capability_warning()
    if cap_warn:
        warnings.append(cap_warn)

    investigation.provider_used = adapter.provider_name
    investigation.error_message = ""
    investigation.save(update_fields=["provider_used", "error_message", "updated_at"])

    try:
        # Stage 1: RESEARCHING
        if _is_cancelled(investigation.pk):
            return {"investigation_id": investigation_id, "status": InvestigationStatus.CANCELLED}
        _record_stage(
            investigation,
            run,
            InvestigationStatus.RESEARCHING,
            "Retrieving verified modern events, Track A historical records, read-only Neo4j lineage, and optional Wikipedia summaries.",
        )
        research_bundle = gather_investigation_sources(investigation)
        warnings.extend(research_bundle.get("warnings") or [])

        # Stage 2 & 3: DISCOVERING_ACTORS & VALIDATING_EVIDENCE
        if _is_cancelled(investigation.pk):
            return {"investigation_id": investigation_id, "status": InvestigationStatus.CANCELLED}
        _record_stage(
            investigation,
            run,
            InvestigationStatus.DISCOVERING_ACTORS,
            "Discovering co-occurring countries and non-state/institutional actors via grounded NLP.",
        )
        _record_stage(
            investigation,
            run,
            InvestigationStatus.VALIDATING_EVIDENCE,
            "Registering structured evidence, extracting atomic claims, checking stances/contradictions, and validating findings.",
        )
        claim_summary = run_claim_verification_pipeline(investigation)
        a6_summary = run_actor_and_relationship_verification_pipeline(investigation)
        val_summary = discover_and_validate(investigation, research_bundle, adapter.provider_name)

        # Stage 4: BUILDING_GRAPH
        if _is_cancelled(investigation.pk):
            return {"investigation_id": investigation_id, "status": InvestigationStatus.CANCELLED}
        _record_stage(
            investigation,
            run,
            InvestigationStatus.BUILDING_GRAPH,
            "Ingesting validated actors and evidence-backed relationships into isolated Neo4j conflict namespace.",
        )
        graph_res = sync_investigation_to_neo4j(investigation)
        if not graph_res.get("synced"):
            warnings.append(
                f"Neo4j conflict graph sync fell back to PostgreSQL ({graph_res.get('error', 'unavailable')})."
            )

        # Stage 5: GENERATING_REPORT
        if _is_cancelled(investigation.pk):
            return {"investigation_id": investigation_id, "status": InvestigationStatus.CANCELLED}
        _record_stage(
            investigation,
            run,
            InvestigationStatus.GENERATING_REPORT,
            "Compiling 16-section evidence-backed investigation report and bibliography.",
        )
        generate_investigation_report(investigation, adapter)

        # Deduplicate warnings preserving order
        uniq_warnings = list(dict.fromkeys(w for w in warnings if w))
        final_status = (
            InvestigationStatus.COMPLETED_WITH_WARNINGS
            if uniq_warnings
            else InvestigationStatus.COMPLETED
        )

        investigation.warnings = uniq_warnings
        investigation.completed_at = datetime.now(timezone.utc)
        investigation.save(update_fields=["warnings", "completed_at", "updated_at"])
        _record_stage(
            investigation,
            run,
            final_status,
            f"Completed: {val_summary['actors_count']} actors, {val_summary['relationships_count']} relationships, {val_summary['findings_count']} findings.",
            status_override=final_status,
        )
        if run is not None:
            run.finished_at = datetime.now(timezone.utc)
            run.save(update_fields=["finished_at"])

        return {
            "investigation_id": investigation_id,
            "status": final_status,
            "actors": val_summary["actors_count"],
            "relationships": val_summary["relationships_count"],
            "findings": val_summary["findings_count"],
            "evidence_records": claim_summary["evidence_records_count"],
            "claims": claim_summary["claims_count"],
            "contradictions": claim_summary["contradictions_count"],
            "actor_candidates": a6_summary["actor_candidates_count"],
            "relationship_candidates": a6_summary["relationship_candidates_count"],
            "neo4j_synced": bool(graph_res.get("synced")),
        }

    except Exception as exc:
        logger.exception("Investigation pipeline failed for %s: %s", investigation_id, exc)
        investigation.error_message = str(exc)[:1000]
        investigation.warnings = list(dict.fromkeys(w for w in warnings if w))
        investigation.save(update_fields=["error_message", "warnings", "updated_at"])
        _record_stage(
            investigation,
            run,
            InvestigationStatus.FAILED,
            f"Pipeline error: {str(exc)[:300]}",
            status_override=InvestigationStatus.FAILED,
        )
        if run is not None:
            run.error_message = str(exc)[:1000]
            run.finished_at = datetime.now(timezone.utc)
            run.save(update_fields=["error_message", "finished_at"])
        return {"investigation_id": investigation_id, "status": InvestigationStatus.FAILED, "error": str(exc)}
