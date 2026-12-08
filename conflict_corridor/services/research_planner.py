"""
Phase A8.2 — Grounded Research Planning Agent.

Converts a user's investigation request (2..10 mandatory starting countries,
research question, optional date range, focus areas, depth) into a persistent,
auditable ResearchPlan composed of generic research task categories.

Strict epistemic rules:
- ZERO hardcoded expected actors, organizations, or conflict conclusions.
- Every task explicitly explains its relevance to the original question.
- Distinguishes REQUIRED, OPTIONAL, FOLLOW_UP, and BLOCKED_INSUFFICIENT_EVIDENCE.
- Detects duplicate task signatures to prevent redundant research loops.
"""
from __future__ import annotations

import hashlib
import os
from typing import Any

from conflict_corridor.models import (
    ActorOrigin,
    ConflictInvestigation,
    ResearchPlan,
    ResearchTask,
    ResearchTaskPriority,
    ResearchTaskStatus,
)
from conflict_corridor.services.ai_provider import AIProviderAdapter, sanitize_untrusted_text

MIN_STARTING_COUNTRIES = 2
MAX_STARTING_COUNTRIES = 10


def _task_signature(category: str, entities: list[str], temporal_scope: str, question: str) -> str:
    seed = f"{category.upper()}|{'/'.join(sorted(e.upper() for e in entities))}|{temporal_scope}|{question.strip().lower()[:120]}"
    return hashlib.sha256(seed.encode("utf-8")).hexdigest()[:24]


def external_search_provider_configured() -> bool:
    """Audit whether an external web/primary-source search API is configured."""
    return bool(
        os.environ.get("TAVILY_API_KEY")
        or os.environ.get("SERPER_API_KEY")
        or os.environ.get("BRAVE_SEARCH_API_KEY")
    )


def build_research_plan(
    investigation: ConflictInvestigation,
    *,
    adapter: AIProviderAdapter | None = None,
    force_new_version: bool = False,
) -> ResearchPlan:
    """
    Create (or return existing active) persistent ResearchPlan with up to 10
    generic, non-presumptive research tasks for `investigation`.
    """
    user_countries = list(
        investigation.countries.filter(origin=ActorOrigin.USER_PROVIDED).order_by("iso3")
    )
    if not user_countries:
        user_countries = list(investigation.countries.all().order_by("iso3"))

    iso3s = [c.iso3.upper() for c in user_countries]
    names = [c.name for c in user_countries]
    if len(iso3s) < MIN_STARTING_COUNTRIES or len(iso3s) > MAX_STARTING_COUNTRIES:
        raise ValueError(
            f"Research planning requires between {MIN_STARTING_COUNTRIES} and {MAX_STARTING_COUNTRIES} "
            f"starting countries (received {len(iso3s)})."
        )

    existing = investigation.research_plans.first()
    if existing is not None and not force_new_version:
        return existing

    next_version = (
        investigation.research_plans.order_by("-plan_version")
        .values_list("plan_version", flat=True)
        .first()
        or 0
    ) + 1

    adapter = adapter or AIProviderAdapter()
    question_clean, _ = sanitize_untrusted_text(
        investigation.research_question or investigation.title, max_len=500
    )
    country_str = ", ".join(names)
    temporal_scope = (
        f"{investigation.start_date.isoformat() if investigation.start_date else 'UNBOUNDED'}"
        f"..{investigation.end_date.isoformat() if investigation.end_date else 'PRESENT'}"
    )
    ext_avail = external_search_provider_configured()

    plan = ResearchPlan.objects.create(
        investigation=investigation,
        plan_version=next_version,
        research_question=question_clean,
        starting_iso3s=iso3s,
        depth=investigation.depth,
        date_scope={
            "start_date": investigation.start_date.isoformat() if investigation.start_date else None,
            "end_date": investigation.end_date.isoformat() if investigation.end_date else None,
            "historical_emphasis": bool(investigation.historical_emphasis),
        },
        focus_areas=list(investigation.focus_areas or []),
        external_search_available=ext_avail,
        deterministic_mode=not adapter.has_external_llm,
        provider_metadata=adapter.metadata(),
        status="ACTIVE",
    )

    is_deep = investigation.depth == "DEEP"
    is_quick = investigation.depth == "QUICK"

    # 10 generic research task categories (zero hardcoded expected actors or conclusions)
    task_templates: list[dict[str, Any]] = [
        {
            "category": "INITIAL_SITUATION",
            "question": f"What documented baseline evidence exists regarding the situation involving {country_str}?",
            "objective": "Establish the initial documented situation from verified internal sources.",
            "evidence_type": "MODERN_AND_HISTORICAL_RECORDS",
            "temporal": temporal_scope,
            "strategy": "HYBRID_RRF",
            "priority": ResearchTaskPriority.REQUIRED,
            "rationale": f"Directly grounds the core investigation question ('{question_clean[:120]}') in available records.",
            "criteria": "Initial source set retrieved, deduplicated, and registered in the Evidence Registry.",
        },
        {
            "category": "RELEVANT_EVENTS",
            "question": f"Which specific dated or period-scoped events involve {country_str}?",
            "objective": "Identify relevant modern and historical events while separating publication dates from event dates.",
            "evidence_type": "EVENT_RECORDS",
            "temporal": temporal_scope,
            "strategy": "HYBRID_RRF",
            "priority": ResearchTaskPriority.REQUIRED,
            "rationale": "Concrete events are necessary to avoid inferring conflict dynamics from vague summaries.",
            "criteria": "Relevant event records retrieved and converted into atomic InvestigationClaims.",
        },
        {
            "category": "DIRECT_PARTICIPANTS",
            "question": f"What evidence documents direct participation or actions by {country_str} or other emerging actors?",
            "objective": "Identify direct participants strictly from extracted claims without predefined actor lists.",
            "evidence_type": "CLAIM_GROUNDED_ACTORS",
            "temporal": temporal_scope,
            "strategy": "CLAIM_DERIVED_DISCOVERY",
            "priority": ResearchTaskPriority.REQUIRED,
            "rationale": "Establishes who actually acted in the documented evidence rather than assuming roles.",
            "criteria": "ActorCandidate records classified via Phase A6 relevance and identity resolution rules.",
        },
        {
            "category": "EXTERNAL_INVOLVEMENT",
            "question": f"Does available evidence indicate any external state or non-state involvement affecting {country_str}?",
            "objective": "Check whether evidence documents external actors without assuming any specific third party.",
            "evidence_type": "CLAIM_GROUNDED_ACTORS",
            "temporal": temporal_scope,
            "strategy": "HYBRID_RRF",
            "priority": ResearchTaskPriority.REQUIRED if not is_quick else ResearchTaskPriority.OPTIONAL,
            "rationale": "Third-party involvement must be discovered strictly from evidence, never assumed.",
            "criteria": "External candidates separated from mention-only entities using A6 relevance rules.",
        },
        {
            "category": "DIPLOMATIC_ACTIVITY",
            "question": f"What diplomatic negotiations, mediation efforts, or official condemnations involve {country_str}?",
            "objective": "Identify documented diplomatic interactions and official statements with attribution.",
            "evidence_type": "OFFICIAL_STATEMENTS_AND_REPORTS",
            "temporal": temporal_scope,
            "strategy": "KEYWORD_AND_SEMANTIC",
            "priority": ResearchTaskPriority.REQUIRED if not is_quick else ResearchTaskPriority.OPTIONAL,
            "rationale": "Distinguishes diplomatic engagement and official rhetoric from kinetic or material actions.",
            "criteria": "Diplomatic claims extracted with explicit attribution and modality.",
        },
        {
            "category": "MILITARY_OR_MATERIAL_SUPPORT",
            "question": f"Are there documented claims of military action, material support, or sanctions involving {country_str}?",
            "objective": "Extract and verify military, sanctions, or material support claims while separating intentions from delivery.",
            "evidence_type": "CORROBORATED_CLAIMS",
            "temporal": temporal_scope,
            "strategy": "HYBRID_RRF",
            "priority": ResearchTaskPriority.REQUIRED,
            "rationale": "High-stakes military/material claims require strict independence and modality verification.",
            "criteria": "Relationship candidates verified via Phase A6 without promoting single-source allegations.",
        },
        {
            "category": "CONFLICTING_ACCOUNTS",
            "question": f"Where do available sources contradict each other, issue denials, or present competing accounts regarding {country_str}?",
            "objective": "Actively search for denials, retractions, and conflicting claims without forcing a single narrative.",
            "evidence_type": "CONTRADICTING_AND_QUALIFYING_EVIDENCE",
            "temporal": temporal_scope,
            "strategy": "CONTRADICTION_SEARCH",
            "priority": ResearchTaskPriority.REQUIRED,
            "rationale": "Testing competing explanations prevents confirmation bias and preserves disputed claims.",
            "criteria": "ContradictionAnalysisRecord entries generated preserving both sides and challenge questions.",
        },
        {
            "category": "HISTORICAL_CONTEXT",
            "question": f"What documented historical context connects {country_str} without conflating past eras with modern events?",
            "objective": "Retrieve Track A historical events and lineage context kept strictly separate from modern claims.",
            "evidence_type": "HISTORICAL_RECORDS",
            "temporal": "HISTORICAL_ONLY",
            "strategy": "TRACK_A_HISTORICAL_RETRIEVAL",
            "priority": ResearchTaskPriority.REQUIRED if investigation.historical_emphasis else ResearchTaskPriority.OPTIONAL,
            "rationale": "Historical background informs long-term context while remaining temporally isolated from modern verification.",
            "criteria": "Historical evidence tagged HISTORICAL and never used to verify modern claims.",
        },
        {
            "category": "UNRESOLVED_QUESTIONS",
            "question": f"What critical evidence gaps, missing dates, or uncorroborated allegations remain regarding {country_str}?",
            "objective": "Identify unanswered questions and distinguish missing facts from dataset coverage limits.",
            "evidence_type": "GAP_AUDIT",
            "temporal": temporal_scope,
            "strategy": "GAP_ANALYSIS",
            "priority": ResearchTaskPriority.REQUIRED,
            "rationale": "Explicitly surfacing missing evidence is essential for a defensible intelligence report.",
            "criteria": "ResearchGap records persisted with availability classification and suggested next queries.",
        },
        {
            "category": "SUFFICIENCY_AND_FOLLOW_UP",
            "question": f"Is additional bounded internal research warranted to resolve open gaps for {country_str}?",
            "objective": "Determine whether further research is necessary or whether stopping criteria have been met.",
            "evidence_type": "FOLLOW_UP_VERIFICATION",
            "temporal": temporal_scope,
            "strategy": "BOUNDED_FOLLOW_UP",
            "priority": ResearchTaskPriority.FOLLOW_UP if is_deep or not is_quick else ResearchTaskPriority.OPTIONAL,
            "rationale": "Ensures research stops cleanly when sources are exhausted or budgets are reached.",
            "criteria": "Explicit termination decision recorded with unresolved items documented.",
        },
    ]

    seen_sigs: set[str] = set()
    for idx, spec in enumerate(task_templates, start=1):
        sig = _task_signature(spec["category"], iso3s, spec["temporal"], spec["question"])
        is_dup = sig in seen_sigs
        seen_sigs.add(sig)
        ResearchTask.objects.create(
            plan=plan,
            investigation=investigation,
            task_key=f"task_{next_version}_{idx:02d}_{spec['category'].lower()}",
            category=spec["category"],
            research_question=spec["question"],
            objective=spec["objective"],
            required_evidence_type=spec["evidence_type"],
            starting_entities=iso3s,
            temporal_scope=spec["temporal"],
            retrieval_strategy=spec["strategy"],
            priority_tier=spec["priority"],
            priority_rationale=spec["rationale"],
            completion_criteria=spec["criteria"],
            status=ResearchTaskStatus.SKIPPED_DUPLICATE if is_dup else ResearchTaskStatus.PENDING,
            is_duplicate=is_dup,
            dedupe_signature=sig,
            order_index=idx,
        )

    return plan


def add_follow_up_task(
    plan: ResearchPlan,
    *,
    category: str,
    research_question: str,
    objective: str,
    required_evidence_type: str = "FOLLOW_UP_EVIDENCE",
    priority_rationale: str = "Generated from open research gap analysis.",
) -> tuple[ResearchTask, bool]:
    """
    Add a bounded follow-up task to `plan` with duplicate-task detection.
    Returns (task, created_as_new).
    """
    sig = _task_signature(category, list(plan.starting_iso3s or []), "FOLLOW_UP", research_question)
    existing = plan.tasks.filter(dedupe_signature=sig).first()
    if existing is not None:
        return existing, False

    next_idx = (plan.tasks.order_by("-order_index").values_list("order_index", flat=True).first() or 0) + 1
    task = ResearchTask.objects.create(
        plan=plan,
        investigation=plan.investigation,
        task_key=f"task_{plan.plan_version}_{next_idx:02d}_fu_{sig[:8]}",
        category=category,
        research_question=research_question,
        objective=objective,
        required_evidence_type=required_evidence_type,
        starting_entities=list(plan.starting_iso3s or []),
        temporal_scope="FOLLOW_UP",
        retrieval_strategy="HYBRID_RRF",
        priority_tier=ResearchTaskPriority.FOLLOW_UP,
        priority_rationale=priority_rationale,
        completion_criteria="Verify whether additional internal evidence resolves the targeted gap.",
        status=ResearchTaskStatus.PENDING,
        is_duplicate=False,
        dedupe_signature=sig,
        order_index=next_idx,
    )
    return task, True
