"""
Phase A11 — Human Evaluation & Evidence Review Workspace Service.

Extends Phase A7 (`EvaluationBenchmarkItem`, `HumanEvaluationAnnotation`,
`CalibrationSnapshot`) with zero duplicate evaluation schemas and zero Neo4j writes.

Mandatory guarantees:
- Blind independent review: Reviewer 2 cannot see Reviewer 1's label or rationale
  before submitting their own assessment.
- Held-out test protection: HELD_OUT_TEST labels/outcomes are masked from reviewers
  and excluded from calibration tuning.
- Per-dimension sample sufficiency: 30 total annotations across 12 dimensions is
  NEVER treated as sufficient to calibrate all 12 dimensions.
- Zero automatic A5/A6 status changes, zero automatic Neo4j projection/reconciliation,
  and zero fabricated human annotations.
"""
from __future__ import annotations

import hashlib
from collections import Counter, defaultdict
from datetime import datetime, timezone
from typing import Any

from conflict_corridor.evaluation.a7_evaluator import (
    compute_dimension_metrics,
    compute_false_verified_safety_metrics,
)
from conflict_corridor.evaluation.agreement import compute_agreement_summary
from conflict_corridor.evaluation.split_manager import (
    assign_leakage_free_splits,
    validate_split_isolation,
)
from conflict_corridor.models import (
    ActorCandidate,
    AdjudicationStatus,
    BenchmarkSplit,
    ClaimContradiction,
    ClaimEvidenceLink,
    ConflictInvestigation,
    EvaluationBenchmarkItem,
    EvaluationDimension,
    EvaluationOutcome,
    EvidenceRecord,
    HumanEvaluationAnnotation,
    InvestigationClaim,
    VerifiedRelationshipCandidate,
)

PER_DIMENSION_MIN_SAMPLES = 30

DIMENSION_GUIDANCE: dict[str, dict[str, Any]] = {
    EvaluationDimension.RETRIEVAL_RELEVANCE: {
        "title": "Retrieval Relevance",
        "record_type": "evidence",
        "evaluates": "Whether retrieved source material actually helps answer the investigation question.",
        "caution": "Mere keyword or country mention in an unrelated topic (e.g. sports/weather) is NOT relevant.",
        "feedback_group": "evidence",
    },
    EvaluationDimension.CLAIM_EXTRACTION: {
        "title": "Claim Extraction",
        "record_type": "claim",
        "evaluates": "Whether the extracted atomic claim accurately represents the source excerpt without distortion.",
        "caution": "Check for missing qualifiers, reversed subject/object, or unsupported inference.",
        "feedback_group": "claim",
    },
    EvaluationDimension.EVIDENCE_STANCE: {
        "title": "Evidence Stance",
        "record_type": "claim",
        "evaluates": "Whether the linked evidence supports, contradicts, qualifies, or merely mentions the claim.",
        "caution": "An official denial is CONTRADICTS, not SUPPORTS; actor co-occurrence is MENTIONS_ONLY.",
        "feedback_group": "claim",
    },
    EvaluationDimension.CLAIM_VERIFICATION: {
        "title": "Claim Verification",
        "record_type": "claim",
        "evaluates": "Whether the claim's automated verification status (SUPPORTED/DISPUTED/UNVERIFIED) is justified.",
        "caution": "A single source or syndicated wire copy must NOT be marked SUPPORTED.",
        "feedback_group": "claim",
    },
    EvaluationDimension.CONTRADICTION_DETECTION: {
        "title": "Contradiction Detection",
        "record_type": "claim",
        "evaluates": "Whether conflicting accounts, denials, or corrections were accurately identified.",
        "caution": "Different dates or interpretations should not be conflated with direct contradiction.",
        "feedback_group": "claim",
    },
    EvaluationDimension.ACTOR_RELEVANCE: {
        "title": "Actor Relevance",
        "record_type": "actor",
        "evaluates": "Whether a discovered actor is genuinely relevant to the conflict investigation.",
        "caution": "Correct entity name does NOT imply conflict relevance; check actual documented actions.",
        "feedback_group": "actor",
    },
    EvaluationDimension.ENTITY_RESOLUTION: {
        "title": "Entity Resolution",
        "record_type": "actor",
        "evaluates": "Whether the entity was mapped to the right canonical identity without conflating ambiguous names.",
        "caution": "Watch for similar names (Niger/Nigeria) and ambiguous names (Georgia, Korea).",
        "feedback_group": "actor",
    },
    EvaluationDimension.RELATIONSHIP_EXTRACTION: {
        "title": "Relationship Extraction",
        "record_type": "relationship",
        "evaluates": "Whether the underlying source actually describes the extracted relationship and direction.",
        "caution": "Two actors appearing in the same article does NOT establish a relationship.",
        "feedback_group": "relationship",
    },
    EvaluationDimension.RELATIONSHIP_VERIFICATION: {
        "title": "Relationship Verification",
        "record_type": "relationship",
        "evaluates": "Whether the relationship's verification status (VERIFIED/ALLEGED/DISPUTED) is justified.",
        "caution": "An official statement or uncorroborated allegation is NOT independent proof of the event.",
        "feedback_group": "relationship",
    },
    EvaluationDimension.TEMPORAL_ACCURACY: {
        "title": "Temporal Accuracy",
        "record_type": "claim",
        "evaluates": "Whether event occurrence dates, periods, and modern/historical separation are accurate.",
        "caution": "Publication date must NEVER be substituted for an unknown event occurrence date.",
        "feedback_group": "claim",
    },
    EvaluationDimension.ATTRIBUTION: {
        "title": "Attribution",
        "record_type": "claim",
        "evaluates": "Whether statements, allegations, or actions are attributed to the correct actor or official.",
        "caution": "Verify whether the source reports an official statement vs an independently observed event.",
        "feedback_group": "claim",
    },
    EvaluationDimension.SOURCE_INDEPENDENCE: {
        "title": "Source Independence",
        "record_type": "evidence",
        "evaluates": "Whether apparently separate sources are genuinely independent or syndicated/copied.",
        "caution": "Different domains republishing the same wire story are NOT independent corroboration.",
        "feedback_group": "evidence",
    },
}

STRUCTURED_FEEDBACK_OPTIONS: dict[str, list[str]] = {
    "claim": [
        "CORRECTLY_REPRESENTED",
        "MISSING_IMPORTANT_CONTEXT",
        "INCORRECT_ATTRIBUTION",
        "UNSUPPORTED_INFERENCE",
        "INCORRECT_DATE",
        "INCORRECT_MODALITY",
        "OTHER",
    ],
    "actor": [
        "RELEVANT_ACTOR",
        "MENTION_ONLY",
        "INCORRECT_ENTITY_RESOLUTION",
        "INCORRECT_ACTOR_TYPE",
        "INSUFFICIENT_EVIDENCE",
        "OTHER",
    ],
    "relationship": [
        "CORRECT_RELATIONSHIP",
        "WRONG_DIRECTION",
        "WRONG_RELATIONSHIP_TYPE",
        "ONLY_AN_ALLEGATION",
        "MERELY_CO_OCCURRING",
        "MISSING_TEMPORAL_CONTEXT",
        "CONTRADICTED_BY_EVIDENCE",
        "INSUFFICIENT_EVIDENCE",
    ],
    "evidence": [
        "RELEVANT_INDEPENDENT",
        "RELEVANT_SYNDICATED",
        "MENTIONS_ONLY",
        "IRRELEVANT_TOPIC",
        "MISSING_PROVENANCE",
        "OTHER",
    ],
}


def _annotation_state_by_item(anns_qs) -> dict[tuple[str, int, str], dict[str, Any]]:
    """Group annotations by `(record_type, record_id, dimension)` preserving independent vs adjudicated separation."""
    grouped: dict[tuple[str, int, str], list[HumanEvaluationAnnotation]] = defaultdict(list)
    for a in anns_qs:
        grouped[(a.record_type, a.record_id, a.dimension)].append(a)

    states: dict[tuple[str, int, str], dict[str, Any]] = {}
    for key, rows in grouped.items():
        indep = [r for r in rows if r.is_independent_review]
        adj = [r for r in rows if not r.is_independent_review and r.adjudication_status == AdjudicationStatus.ADJUDICATED]
        latest_by_rev: dict[str, HumanEvaluationAnnotation] = {}
        for r in indep:
            latest_by_rev[r.reviewer_id] = r
        distinct_revs = sorted(latest_by_rev.keys())
        distinct_labels = {r.label for r in latest_by_rev.values()}

        if adj:
            status = "ADJUDICATED"
        elif len(distinct_revs) >= 2 and len(distinct_labels) > 1:
            status = "DISAGREED"
        elif len(distinct_revs) >= 2:
            status = "REVIEWED"
        elif len(distinct_revs) == 1:
            status = "AWAITING_SECOND_REVIEW"
        else:
            status = "AWAITING_REVIEW"

        states[key] = {
            "status": status,
            "independent_reviewers": distinct_revs,
            "independent_count": len(distinct_revs),
            "adjudicated": bool(adj),
            "disagreed": status == "DISAGREED",
            "rows": rows,
        }
    return states


def build_review_dashboard(*, investigation_id: str | None = None) -> dict[str, Any]:
    """
    Phase A11.3A — Review Dashboard with exact eligible counts, benchmark counts,
    per-dimension coverage, and honest metric availability (never fabricates scores).
    """
    ev_qs = EvidenceRecord.objects.all()
    clm_qs = InvestigationClaim.objects.all()
    link_qs = ClaimEvidenceLink.objects.all()
    contra_qs = ClaimContradiction.objects.all()
    act_qs = ActorCandidate.objects.all()
    rel_qs = VerifiedRelationshipCandidate.objects.all()
    bm_qs = EvaluationBenchmarkItem.objects.all()
    ann_qs = HumanEvaluationAnnotation.objects.order_by("annotation_version", "id")

    if investigation_id:
        ev_qs = ev_qs.filter(investigation__investigation_id=investigation_id)
        clm_qs = clm_qs.filter(investigation__investigation_id=investigation_id)
        link_qs = link_qs.filter(investigation__investigation_id=investigation_id)
        contra_qs = contra_qs.filter(investigation__investigation_id=investigation_id)
        act_qs = act_qs.filter(investigation__investigation_id=investigation_id)
        rel_qs = rel_qs.filter(investigation__investigation_id=investigation_id)
        bm_qs = bm_qs.filter(investigation__investigation_id=investigation_id)
        ann_qs = ann_qs.filter(investigation__investigation_id=investigation_id)

    ev_cnt = ev_qs.count()
    clm_cnt = clm_qs.count()
    link_cnt = link_qs.count()
    contra_cnt = contra_qs.count()
    act_cnt = act_qs.count()
    rel_cnt = rel_qs.count()
    unreviewable_ev = ev_qs.filter(excerpt="").count()

    anns = list(ann_qs)
    ann_dicts = [
        {
            "id": a.id,
            "record_type": a.record_type,
            "record_id": a.record_id,
            "dimension": a.dimension,
            "label": a.label,
            "specific_label": a.specific_label,
            "reviewer_id": a.reviewer_id,
            "is_independent_review": a.is_independent_review,
            "adjudication_status": a.adjudication_status,
        }
        for a in anns
    ]
    item_states = _annotation_state_by_item(anns)

    total_eligible = ev_cnt + clm_cnt + act_cnt + rel_cnt
    reviewed_items = sum(1 for st in item_states.values() if st["status"] in {"REVIEWED", "ADJUDICATED"})
    awaiting_second = sum(1 for st in item_states.values() if st["status"] == "AWAITING_SECOND_REVIEW")
    disagreements = sum(1 for st in item_states.values() if st["status"] == "DISAGREED")
    adjudicated = sum(1 for st in item_states.values() if st["status"] == "ADJUDICATED")
    touched_items = len(item_states)
    awaiting_review = max(0, total_eligible - touched_items)

    dim_populations = {
        EvaluationDimension.RETRIEVAL_RELEVANCE: ev_cnt,
        EvaluationDimension.CLAIM_EXTRACTION: clm_cnt,
        EvaluationDimension.EVIDENCE_STANCE: link_cnt,
        EvaluationDimension.CLAIM_VERIFICATION: clm_cnt,
        EvaluationDimension.CONTRADICTION_DETECTION: contra_cnt,
        EvaluationDimension.ACTOR_RELEVANCE: act_cnt,
        EvaluationDimension.ENTITY_RESOLUTION: act_cnt,
        EvaluationDimension.RELATIONSHIP_EXTRACTION: rel_cnt,
        EvaluationDimension.RELATIONSHIP_VERIFICATION: rel_cnt,
        EvaluationDimension.TEMPORAL_ACCURACY: clm_cnt,
        EvaluationDimension.ATTRIBUTION: clm_cnt,
        EvaluationDimension.SOURCE_INDEPENDENCE: ev_cnt,
    }

    per_dimension = []
    for dim, pop in dim_populations.items():
        dim_anns = [a for a in ann_dicts if a["dimension"] == dim and a["is_independent_review"]]
        m = compute_dimension_metrics(dim_anns, dimension=dim, population_count=pop)
        dim_count = len(dim_anns)
        per_dimension.append(
            {
                "dimension": dim,
                "title": DIMENSION_GUIDANCE[dim]["title"],
                "available_records": pop,
                "human_annotations": dim_count,
                "min_required_for_calibration": PER_DIMENSION_MIN_SAMPLES,
                "calibration_ready": dim_count >= PER_DIMENSION_MIN_SAMPLES,
                "metric_status": m["status"],
                "accuracy": m["accuracy"],
                "false_positive_rate": m["false_positive_rate"],
                "guidance": DIMENSION_GUIDANCE[dim],
            }
        )

    iaa = compute_agreement_summary(ann_dicts)
    safety = compute_false_verified_safety_metrics(
        list(clm_qs.values("id", "verification_status")),
        list(rel_qs.values("id", "verification_status")),
        ann_dicts,
    )

    bm_items = list(bm_qs.values("item_key", "split", "syndication_cluster_key", "event_group_key"))
    split_counts = dict(Counter(b["split"] for b in bm_items))
    split_iso = validate_split_isolation(bm_items)

    return {
        "scope_investigation_id": investigation_id,
        "summary": {
            "total_eligible_items": total_eligible,
            "eligible_breakdown": {
                "evidence_records": ev_cnt,
                "claims": clm_cnt,
                "evidence_stance_links": link_cnt,
                "contradictions": contra_cnt,
                "actor_candidates": act_cnt,
                "relationship_candidates": rel_cnt,
            },
            "benchmark_items_count": len(bm_items),
            "awaiting_review": awaiting_review,
            "reviewed": reviewed_items,
            "awaiting_second_review": awaiting_second,
            "disagreements": disagreements,
            "awaiting_adjudication": disagreements,
            "adjudicated": adjudicated,
            "total_human_annotations": len(anns),
            "independent_annotations": sum(1 for a in anns if a.is_independent_review),
            "unreviewable_items": unreviewable_ev,
            "unreviewable_reason": "EvidenceRecord rows with empty excerpt text" if unreviewable_ev else None,
        },
        "inter_annotator_agreement": iaa,
        "safety_metrics": safety,
        "benchmark_splits": {
            "counts": split_counts,
            "leakage_free": split_iso["isolated"],
            "leaked_syndication_clusters": split_iso["leaked_syndication_clusters"],
            "leaked_event_groups": split_iso["leaked_event_groups"],
        },
        "dimensions": per_dimension,
        "calibration_policy": (
            f"Each evaluation dimension independently requires >= {PER_DIMENSION_MIN_SAMPLES} human-reviewed "
            "DEV/VALIDATION annotations before calibration. 30 total annotations across 12 dimensions is insufficient."
        ),
    }


def build_review_queue(
    *,
    dimension: str = EvaluationDimension.CLAIM_VERIFICATION,
    investigation_id: str | None = None,
    era: str | None = None,
    review_status: str | None = None,
    split: str | None = None,
    current_reviewer_id: str | None = None,
    role: str = "reviewer",
    page: int = 1,
    page_size: int = 20,
) -> dict[str, Any]:
    """
    Phase A11.3B — Bounded, filterable review queue with blind reviewer isolation
    and HELD_OUT_TEST label protection.
    """
    dim = dimension if dimension in DIMENSION_GUIDANCE else EvaluationDimension.CLAIM_VERIFICATION
    rec_type = DIMENSION_GUIDANCE[dim]["record_type"]

    ann_qs = HumanEvaluationAnnotation.objects.filter(dimension=dim).order_by("annotation_version", "id")
    if investigation_id:
        ann_qs = ann_qs.filter(investigation__investigation_id=investigation_id)
    states = _annotation_state_by_item(list(ann_qs))

    bm_by_rec = {
        (b.record_type, b.record_id): b
        for b in EvaluationBenchmarkItem.objects.filter(record_type=rec_type)
    }

    raw_items: list[dict[str, Any]] = []
    if rec_type == "evidence":
        qs = EvidenceRecord.objects.select_related("investigation").all()
        if investigation_id:
            qs = qs.filter(investigation__investigation_id=investigation_id)
        if era in {"MODERN", "HISTORICAL"}:
            qs = qs.filter(era_classification=era)
        for obj in qs[:300]:
            raw_items.append({
                "record_type": "evidence",
                "record_id": obj.id,
                "investigation_id": obj.investigation.investigation_id,
                "title": obj.source_title[:180],
                "era": obj.era_classification,
                "pipeline_status": obj.syndication_status,
                "provider_or_source": obj.publisher or obj.original_source_type,
            })
    elif rec_type == "claim":
        qs = InvestigationClaim.objects.select_related("investigation").all()
        if investigation_id:
            qs = qs.filter(investigation__investigation_id=investigation_id)
        if era in {"MODERN", "HISTORICAL"}:
            qs = qs.filter(era_classification=era)
        for obj in qs[:300]:
            raw_items.append({
                "record_type": "claim",
                "record_id": obj.id,
                "investigation_id": obj.investigation.investigation_id,
                "title": obj.claim_text[:200],
                "era": obj.era_classification,
                "pipeline_status": f"{obj.verification_status} ({obj.modality})",
                "provider_or_source": obj.extraction_method,
            })
    elif rec_type == "actor":
        qs = ActorCandidate.objects.select_related("investigation").all()
        if investigation_id:
            qs = qs.filter(investigation__investigation_id=investigation_id)
        for obj in qs[:300]:
            raw_items.append({
                "record_type": "actor",
                "record_id": obj.id,
                "investigation_id": obj.investigation.investigation_id,
                "title": f"{obj.normalized_name} ({obj.entity_type})",
                "era": "HISTORICAL" if obj.relevance_category == "CONTEXTUAL_ACTOR" else "MODERN",
                "pipeline_status": f"{obj.relevance_category} | {obj.resolution_status}",
                "provider_or_source": obj.classification_method,
            })
    else:
        qs = VerifiedRelationshipCandidate.objects.select_related("investigation", "source_actor", "target_actor").all()
        if investigation_id:
            qs = qs.filter(investigation__investigation_id=investigation_id)
        if era in {"MODERN", "HISTORICAL"}:
            qs = qs.filter(era_classification=era)
        for obj in qs[:300]:
            raw_items.append({
                "record_type": "relationship",
                "record_id": obj.id,
                "investigation_id": obj.investigation.investigation_id,
                "title": f"{obj.source_actor.normalized_name} -> {obj.original_predicate} -> {obj.target_actor.normalized_name}",
                "era": obj.era_classification,
                "pipeline_status": obj.verification_status,
                "provider_or_source": obj.verification_method,
            })

    filtered = []
    for it in raw_items:
        st = states.get((it["record_type"], it["record_id"], dim))
        r_status = st["status"] if st else "AWAITING_REVIEW"
        bm = bm_by_rec.get((it["record_type"], it["record_id"]))
        item_split = bm.split if bm else None

        if review_status and r_status != review_status.upper():
            continue
        if split and item_split != split.upper():
            continue

        # Held-out & blind reviewer protection: never expose labels/outcomes in queue
        has_own_review = bool(
            st and current_reviewer_id and current_reviewer_id in st["independent_reviewers"]
        )
        filtered.append({
            **it,
            "dimension": dim,
            "review_status": r_status,
            "independent_review_count": st["independent_count"] if st else 0,
            "already_reviewed_by_me": has_own_review,
            "benchmark_split": "PROTECTED" if (item_split == BenchmarkSplit.HELD_OUT_TEST and role == "reviewer") else item_split,
        })

    total = len(filtered)
    page = max(1, int(page))
    page_size = min(50, max(1, int(page_size)))
    offset = (page - 1) * page_size
    return {
        "dimension": dim,
        "guidance": DIMENSION_GUIDANCE[dim],
        "feedback_options": STRUCTURED_FEEDBACK_OPTIONS[DIMENSION_GUIDANCE[dim]["feedback_group"]],
        "total": total,
        "page": page,
        "page_size": page_size,
        "items": filtered[offset : offset + page_size],
    }


def build_review_item_detail(
    investigation: ConflictInvestigation,
    *,
    record_type: str,
    record_id: int,
    dimension: str,
    current_reviewer_id: str | None = None,
    role: str = "reviewer",
) -> dict[str, Any]:
    """
    Phase A11.3C — Full evidence-first review detail separating:
      1) What the source explicitly says
      2) What the automated system inferred
      3) What remains unknown
    Enforces strict blind isolation: a reviewer cannot see another reviewer's
    label/rationale before submitting their own independent review.
    """
    rt = record_type.lower().strip()
    source_says: dict[str, Any] = {}
    system_inferred: dict[str, Any] = {}
    unknowns: list[str] = []
    contradictions: list[dict[str, Any]] = []

    if rt == "evidence":
        ev = EvidenceRecord.objects.get(pk=record_id, investigation=investigation)
        source_says = {
            "evidence_id": ev.id,
            "original_source_id": ev.original_source_id,
            "source_title": ev.source_title,
            "excerpt": ev.excerpt,
            "publisher": ev.publisher,
            "url": ev.canonical_url or None,
            "url_provenance_status": ev.url_provenance_status,
            "published_at": ev.published_at.isoformat() if ev.published_at else None,
            "event_occurred_text": ev.event_occurred_text or "UNKNOWN",
            "event_date_precision": ev.event_date_precision,
            "retrieved_at": ev.retrieved_at.isoformat(),
            "syndication_status": ev.syndication_status,
            "syndication_cluster_id": ev.syndication_cluster_id,
        }
        system_inferred = {
            "era_classification": ev.era_classification,
            "retrieval_methods": ev.retrieval_methods,
            "counts_as_independent_corroboration": ev.counts_as_independent_corroboration,
        }
        if ev.url_provenance_status != "PRESENT":
            unknowns.append("Original source URL is missing.")
        if not ev.event_occurred_text or ev.event_occurred_text == "UNKNOWN":
            unknowns.append("Event occurrence date is unknown (publication date is not substituted).")

    elif rt == "claim":
        clm = InvestigationClaim.objects.select_related("primary_evidence").get(pk=record_id, investigation=investigation)
        ev = clm.primary_evidence
        source_says = {
            "primary_evidence_id": ev.id if ev else None,
            "original_source_id": ev.original_source_id if ev else None,
            "source_title": ev.source_title if ev else None,
            "excerpt": ev.excerpt if ev else None,
            "publisher": ev.publisher if ev else None,
            "url": (ev.canonical_url or None) if ev else None,
            "published_at": ev.published_at.isoformat() if (ev and ev.published_at) else None,
            "event_occurred_text": (ev.event_occurred_text or "UNKNOWN") if ev else "UNKNOWN",
            "syndication_status": ev.syndication_status if ev else "INDEPENDENCE_UNDETERMINED",
        }
        system_inferred = {
            "claim_id": clm.id,
            "claim_text": clm.claim_text,
            "subject": clm.subject,
            "predicate": clm.predicate,
            "object_entity": clm.object_entity,
            "modality": clm.modality,
            "attribution": clm.attribution,
            "era_classification": clm.era_classification,
            "pipeline_verification_status": clm.verification_status,
            "verification_explanation": clm.verification_explanation,
            "corroborating_cluster_count": clm.corroborating_cluster_count,
            "contradicting_cluster_count": clm.contradicting_cluster_count,
        }
        for ct in ClaimContradiction.objects.filter(investigation=investigation).filter(claim_a=clm)[:5]:
            contradictions.append({"id": ct.id, "type": ct.contradiction_type, "explanation": ct.explanation})
        if clm.event_date_precision == "UNKNOWN":
            unknowns.append("Claim event occurrence date is unknown.")
        if not ev:
            unknowns.append("Primary evidence link is missing.")

    elif rt == "actor":
        act = ActorCandidate.objects.get(pk=record_id, investigation=investigation)
        evs = list(EvidenceRecord.objects.filter(investigation=investigation, id__in=(act.supporting_evidence_ids or []))[:5])
        source_says = {
            "supporting_evidence": [
                {
                    "evidence_id": e.id,
                    "title": e.source_title,
                    "excerpt": e.excerpt[:300],
                    "publisher": e.publisher,
                    "url": e.canonical_url or None,
                }
                for e in evs
            ]
        }
        system_inferred = {
            "actor_id": act.id,
            "original_name": act.original_name,
            "normalized_name": act.normalized_name,
            "entity_type": act.entity_type,
            "resolution_status": act.resolution_status,
            "resolved_iso3": act.resolved_iso3,
            "relevance_category": act.relevance_category,
            "relevance_explanation": act.relevance_explanation,
            "temporal_context": act.temporal_context,
        }
        if act.resolution_status in {"AMBIGUOUS", "UNRESOLVED"}:
            unknowns.append(f"Actor identity resolution is {act.resolution_status}.")

    elif rt == "relationship":
        rel = VerifiedRelationshipCandidate.objects.select_related("source_actor", "target_actor", "claim").get(
            pk=record_id, investigation=investigation
        )
        evs = list(EvidenceRecord.objects.filter(investigation=investigation, id__in=(rel.evidence_ids or []))[:5])
        source_says = {
            "underlying_claim_text": rel.original_claim_text,
            "supporting_evidence": [
                {
                    "evidence_id": e.id,
                    "title": e.source_title,
                    "excerpt": e.excerpt[:300],
                    "publisher": e.publisher,
                    "url": e.canonical_url or None,
                    "syndication_status": e.syndication_status,
                }
                for e in evs
            ],
        }
        system_inferred = {
            "relationship_id": rel.id,
            "source_actor": rel.source_actor.normalized_name,
            "target_actor": rel.target_actor.normalized_name,
            "original_predicate": rel.original_predicate,
            "normalized_relationship_type": rel.normalized_relationship_type,
            "direction": rel.direction,
            "era_classification": rel.era_classification,
            "pipeline_verification_status": rel.verification_status,
            "verification_explanation": rel.verification_explanation,
            "independent_cluster_count": rel.independent_cluster_count,
        }
        if rel.event_date_precision == "UNKNOWN":
            unknowns.append("Relationship temporal period is unknown.")
    else:
        raise ValueError("Unsupported record_type.")

    # Blind independent review & held-out protection
    all_anns = list(
        HumanEvaluationAnnotation.objects.filter(
            investigation=investigation,
            record_type=rt,
            record_id=record_id,
            dimension=dimension,
        ).order_by("annotation_version", "id")
    )
    bm = EvaluationBenchmarkItem.objects.filter(
        investigation=investigation, record_type=rt, record_id=record_id
    ).first()
    is_held_out = bool(bm and bm.split == BenchmarkSplit.HELD_OUT_TEST)

    has_submitted_own = bool(
        current_reviewer_id
        and any(a.reviewer_id == current_reviewer_id and a.is_independent_review for a in all_anns)
    )
    can_view_peer_reviews = (
        role in {"adjudicator", "senior_reviewer", "admin"}
        or (has_submitted_own and not is_held_out)
    )

    visible_history = []
    for a in all_anns:
        if not can_view_peer_reviews and a.reviewer_id != current_reviewer_id:
            continue
        visible_history.append({
            "id": a.id,
            "reviewer_id": a.reviewer_id,
            "label": a.label,
            "specific_label": a.specific_label,
            "rationale": a.rationale,
            "annotation_version": a.annotation_version,
            "is_independent_review": a.is_independent_review,
            "adjudication_status": a.adjudication_status,
            "adjudicated_by": a.adjudicated_by,
            "adjudication_rationale": a.adjudication_rationale,
            "supersedes_id": a.supersedes_id,
            "created_at": a.created_at.isoformat(),
        })

    return {
        "investigation_id": investigation.investigation_id,
        "investigation_title": investigation.title,
        "record_type": rt,
        "record_id": record_id,
        "dimension": dimension,
        "guidance": DIMENSION_GUIDANCE.get(dimension, {}),
        "feedback_options": STRUCTURED_FEEDBACK_OPTIONS.get(
            DIMENSION_GUIDANCE.get(dimension, {}).get("feedback_group", "claim"), []
        ),
        "what_source_explicitly_says": source_says,
        "what_system_inferred": system_inferred,
        "what_remains_unknown": unknowns,
        "competing_contradictions": contradictions,
        "prior_reviews_exist": bool(all_anns),
        "peer_reviews_hidden_for_blind_isolation": not can_view_peer_reviews and bool(all_anns),
        "held_out_protected": is_held_out,
        "visible_annotation_history": visible_history,
    }


def build_stratified_benchmark_sample(
    *,
    investigation_id: str | None = None,
    max_per_bucket: int = 10,
    dry_run: bool = False,
) -> dict[str, Any]:
    """
    Phase A11.7 & A11.1 — Stratified benchmark sampler from REAL PostgreSQL records only.
    Covers all 6 underlying record types mapped to the 12 A7 evaluation dimensions:
      - EvidenceRecord (RETRIEVAL_RELEVANCE, SOURCE_INDEPENDENCE)
      - InvestigationClaim (CLAIM_EXTRACTION, CLAIM_VERIFICATION, TEMPORAL_ACCURACY, ATTRIBUTION)
      - ClaimEvidenceLink (EVIDENCE_STANCE)
      - ClaimContradiction (CONTRADICTION_DETECTION)
      - ActorCandidate (ACTOR_RELEVANCE, ENTITY_RESOLUTION)
      - VerifiedRelationshipCandidate (RELATIONSHIP_EXTRACTION, RELATIONSHIP_VERIFICATION)

    Never fabricates examples or human annotations.
    When `dry_run=True`, performs ZERO database writes and returns proposed counts.
    When `dry_run=False`, idempotently persists EvaluationBenchmarkItem rows.
    """
    raw_items: list[dict[str, Any]] = []

    ev_qs = EvidenceRecord.objects.select_related("investigation").all()
    clm_qs = InvestigationClaim.objects.select_related("investigation", "primary_evidence").all()
    link_qs = ClaimEvidenceLink.objects.select_related("investigation", "claim", "evidence").all()
    contra_qs = ClaimContradiction.objects.select_related("investigation", "claim_a").all()
    act_qs = ActorCandidate.objects.select_related("investigation").all()
    rel_qs = VerifiedRelationshipCandidate.objects.select_related("investigation", "claim").all()

    if investigation_id:
        ev_qs = ev_qs.filter(investigation__investigation_id=investigation_id)
        clm_qs = clm_qs.filter(investigation__investigation_id=investigation_id)
        link_qs = link_qs.filter(investigation__investigation_id=investigation_id)
        contra_qs = contra_qs.filter(investigation__investigation_id=investigation_id)
        act_qs = act_qs.filter(investigation__investigation_id=investigation_id)
        rel_qs = rel_qs.filter(investigation__investigation_id=investigation_id)

    # 1. EvidenceRecord (RETRIEVAL_RELEVANCE / SOURCE_INDEPENDENCE)
    ev_buckets: dict[str, list[EvidenceRecord]] = defaultdict(list)
    for e in ev_qs[:400]:
        bkey = f"EVIDENCE|{e.era_classification}|{e.syndication_status}"
        if len(ev_buckets[bkey]) < max_per_bucket:
            ev_buckets[bkey].append(e)
    for bkey, evs in ev_buckets.items():
        for e in evs:
            syn_key = (e.syndication_cluster_id or f"ev_{e.evidence_key}")[:96]
            raw_items.append({
                "investigation": e.investigation,
                "item_key": f"bm_ev_{e.id}",
                "benchmark_category": bkey[:48],
                "era_classification": e.era_classification,
                "record_type": "evidence",
                "record_id": e.id,
                "syndication_cluster_key": syn_key,
                "event_group_key": (
                    f"evgrp_{e.investigation_id}_{e.event_occurred_text}"[:96]
                    if (e.event_occurred_text and e.event_occurred_text != "UNKNOWN")
                    else ""
                ),
                "is_negative_example": e.syndication_status in {"EXACT_URL_DUPLICATE", "LIKELY_SYNDICATION"} or e.url_provenance_status != "PRESENT",
            })

    # 2. InvestigationClaim (CLAIM_EXTRACTION / CLAIM_VERIFICATION / TEMPORAL_ACCURACY / ATTRIBUTION)
    clm_buckets: dict[str, list[InvestigationClaim]] = defaultdict(list)
    for c in clm_qs[:400]:
        bkey = f"CLAIM|{c.era_classification}|{c.verification_status}|{c.modality}"
        if len(clm_buckets[bkey]) < max_per_bucket:
            clm_buckets[bkey].append(c)
    for bkey, clms in clm_buckets.items():
        for c in clms:
            ev = c.primary_evidence
            syn_key = ((ev.syndication_cluster_id if ev else "") or f"clm_{c.claim_key}")[:96]
            raw_items.append({
                "investigation": c.investigation,
                "item_key": f"bm_clm_{c.id}",
                "benchmark_category": bkey[:48],
                "era_classification": c.era_classification,
                "record_type": "claim",
                "record_id": c.id,
                "syndication_cluster_key": syn_key,
                "event_group_key": (
                    f"evgrp_{c.investigation_id}_{c.event_date_text}"[:96]
                    if (c.event_date_text and c.event_date_text != "UNKNOWN")
                    else ""
                ),
                "is_negative_example": c.verification_status in {"UNVERIFIED", "INSUFFICIENT_EVIDENCE", "DISPUTED"},
            })

    # 3. ClaimEvidenceLink (EVIDENCE_STANCE)
    link_buckets: dict[str, list[ClaimEvidenceLink]] = defaultdict(list)
    for lk in link_qs[:400]:
        bkey = f"STANCE|{lk.stance}"
        if len(link_buckets[bkey]) < max_per_bucket:
            link_buckets[bkey].append(lk)
    for bkey, links in link_buckets.items():
        for lk in links:
            syn_key = (lk.evidence.syndication_cluster_id or f"ev_{lk.evidence.evidence_key}")[:96]
            raw_items.append({
                "investigation": lk.investigation,
                "item_key": f"bm_lnk_{lk.id}",
                "benchmark_category": bkey[:48],
                "era_classification": lk.claim.era_classification,
                "record_type": "evidence_link",
                "record_id": lk.id,
                "syndication_cluster_key": syn_key,
                "event_group_key": (
                    f"evgrp_{lk.investigation_id}_{lk.claim.event_date_text}"[:96]
                    if (lk.claim.event_date_text and lk.claim.event_date_text != "UNKNOWN")
                    else ""
                ),
                "is_negative_example": lk.stance in {"MENTIONS_ONLY", "INSUFFICIENT", "CONTRADICTS"},
            })

    # 4. ClaimContradiction (CONTRADICTION_DETECTION)
    for ct in contra_qs[:max_per_bucket]:
        raw_items.append({
            "investigation": ct.investigation,
            "item_key": f"bm_ct_{ct.id}",
            "benchmark_category": f"CONTRADICTION|{ct.contradiction_type}"[:48],
            "era_classification": ct.claim_a.era_classification if ct.claim_a else "MODERN",
            "record_type": "contradiction",
            "record_id": ct.id,
            "syndication_cluster_key": f"ct_{ct.investigation_id}_{ct.id}"[:96],
            "event_group_key": f"evgrp_{ct.investigation_id}_{ct.claim_a.event_date_text if ct.claim_a else 'UNKNOWN'}"[:96],
            "is_negative_example": True,
        })

    # 5. ActorCandidate (ACTOR_RELEVANCE / ENTITY_RESOLUTION)
    act_buckets: dict[str, list[ActorCandidate]] = defaultdict(list)
    for a in act_qs[:300]:
        bkey = f"ACTOR|{a.relevance_category}|{a.resolution_status}"
        if len(act_buckets[bkey]) < max_per_bucket:
            act_buckets[bkey].append(a)
    for bkey, acts in act_buckets.items():
        for a in acts:
            raw_items.append({
                "investigation": a.investigation,
                "item_key": f"bm_act_{a.id}",
                "benchmark_category": bkey[:48],
                "era_classification": "HISTORICAL" if a.relevance_category == "CONTEXTUAL_ACTOR" else "MODERN",
                "record_type": "actor",
                "record_id": a.id,
                "syndication_cluster_key": f"act_{a.investigation_id}_{a.candidate_key}"[:96],
                "event_group_key": f"actgrp_{a.investigation_id}_{a.normalized_name.lower()[:32]}"[:96],
                "is_negative_example": a.resolution_status in {"AMBIGUOUS", "UNRESOLVED"} or a.relevance_category in {"MENTION_ONLY", "UNVERIFIED_CANDIDATE"},
            })

    # 6. VerifiedRelationshipCandidate (RELATIONSHIP_EXTRACTION / RELATIONSHIP_VERIFICATION)
    rel_buckets: dict[str, list[VerifiedRelationshipCandidate]] = defaultdict(list)
    for r in rel_qs[:300]:
        bkey = f"REL|{r.era_classification}|{r.verification_status}"
        if len(rel_buckets[bkey]) < max_per_bucket:
            rel_buckets[bkey].append(r)
    for bkey, rels in rel_buckets.items():
        for r in rels:
            raw_items.append({
                "investigation": r.investigation,
                "item_key": f"bm_rel_{r.id}",
                "benchmark_category": bkey[:48],
                "era_classification": r.era_classification,
                "record_type": "relationship",
                "record_id": r.id,
                "syndication_cluster_key": f"rel_{r.investigation_id}_{r.rel_candidate_key}"[:96],
                "event_group_key": (
                    f"evgrp_{r.investigation_id}_{r.event_start_text}"[:96]
                    if (r.event_start_text and r.event_start_text != "UNKNOWN")
                    else ""
                ),
                "is_negative_example": r.verification_status in {"ALLEGED", "DISPUTED", "UNVERIFIED", "INSUFFICIENT_EVIDENCE", "REJECTED"},
            })

    if not raw_items:
        return {
            "dry_run": dry_run,
            "created": 0,
            "total_sampled": 0,
            "by_record_type": {},
            "by_era": {},
            "split_counts": {},
            "leakage_free": True,
            "leaked_syndication_clusters": [],
            "leaked_event_groups": [],
        }

    split_map = assign_leakage_free_splits(raw_items)
    created = 0
    for it in raw_items:
        sp = split_map[it["item_key"]]
        it["split"] = sp
        if not dry_run:
            _, was_created = EvaluationBenchmarkItem.objects.get_or_create(
                investigation=it["investigation"],
                item_key=it["item_key"],
                defaults={
                    "benchmark_category": it["benchmark_category"],
                    "split": sp,
                    "era_classification": it["era_classification"],
                    "record_type": it["record_type"],
                    "record_id": it["record_id"],
                    "syndication_cluster_key": it["syndication_cluster_key"],
                    "event_group_key": it["event_group_key"],
                    "is_negative_example": it["is_negative_example"],
                },
            )
            if was_created:
                created += 1

    iso = validate_split_isolation(raw_items)
    return {
        "dry_run": dry_run,
        "created": created,
        "total_sampled": len(raw_items),
        "by_record_type": dict(Counter(it["record_type"] for it in raw_items)),
        "by_era": dict(Counter(it["era_classification"] for it in raw_items)),
        "split_counts": dict(Counter(it["split"] for it in raw_items)),
        "leakage_free": iso["isolated"],
        "leaked_syndication_clusters": iso["leaked_syndication_clusters"],
        "leaked_event_groups": iso["leaked_event_groups"],
    }


def export_evaluation_dataset(*, include_held_out: bool = False) -> dict[str, Any]:
    """Phase A11.9 — Exportable, versioned evaluation dataset respecting HELD_OUT_TEST protection."""
    bm_qs = EvaluationBenchmarkItem.objects.select_related("investigation").all()
    if not include_held_out:
        bm_qs = bm_qs.exclude(split=BenchmarkSplit.HELD_OUT_TEST)

    bm_rows = list(bm_qs)
    held_out_ids = set(
        EvaluationBenchmarkItem.objects.filter(split=BenchmarkSplit.HELD_OUT_TEST).values_list("id", flat=True)
    )
    ann_qs = HumanEvaluationAnnotation.objects.select_related("investigation").order_by("id")
    if not include_held_out and held_out_ids:
        ann_qs = ann_qs.exclude(benchmark_item_id__in=held_out_ids)

    annotations = [
        {
            "id": a.id,
            "investigation_id": a.investigation.investigation_id,
            "benchmark_item_id": a.benchmark_item_id,
            "record_type": a.record_type,
            "record_id": a.record_id,
            "dimension": a.dimension,
            "label": a.label,
            "specific_label": a.specific_label,
            "rationale": a.rationale,
            "reviewer_id": a.reviewer_id,
            "annotation_version": a.annotation_version,
            "is_independent_review": a.is_independent_review,
            "adjudication_status": a.adjudication_status,
            "adjudicated_by": a.adjudicated_by,
            "adjudication_rationale": a.adjudication_rationale,
            "supersedes_id": a.supersedes_id,
            "created_at": a.created_at.isoformat(),
        }
        for a in ann_qs
    ]

    digest = hashlib.sha256(
        f"{len(bm_rows)}|{len(annotations)}|{include_held_out}".encode("utf-8")
    ).hexdigest()[:16]

    return {
        "dataset_version": f"cc_eval_v1_{digest}",
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "held_out_included": include_held_out,
        "benchmark_item_count": len(bm_rows),
        "annotation_count": len(annotations),
        "annotations": annotations,
    }
