"""
Phase A7 — Comprehensive Human Evaluation & Audit Engine.

Produces:
- 11-dimension Annotation Coverage Audit Table (Phase A7.1)
- Per-dimension evaluation metrics with explicit numerator, denominator,
  evaluation population, split tag, and false-positive safety rates (Phases A7.5-A7.9)
- Full investigation-scoped evaluation report (Phase A7.13)

Strict epistemic rules:
- Returns None + 'UNLABELLED_AWAITING_HUMAN_REVIEW' whenever denominator == 0.
- Never displays 0.0 as if it meant perfect or failed performance on unlabelled data.
- Never fabricates human annotations or treats automated labels as ground truth.
"""
from __future__ import annotations

from collections import Counter
from typing import Any

from conflict_corridor.evaluation.agreement import compute_agreement_summary
from conflict_corridor.evaluation.split_manager import evaluate_calibration_readiness
from conflict_corridor.models import (
    ActorCandidate,
    ActorRelationshipReviewAnnotation,
    ClaimContradiction,
    ClaimEvidenceLink,
    ClaimReviewAnnotation,
    ClaimVerificationStatus,
    ConflictInvestigation,
    EvaluationDimension,
    EvaluationOutcome,
    EvidenceRecord,
    HumanEvaluationAnnotation,
    InvestigationClaim,
    RelationshipVerificationStatus,
    VerifiedRelationshipCandidate,
)


def build_annotation_coverage_audit() -> dict[str, Any]:
    """Phase A7.1 — Audit annotation coverage across all required evaluation dimensions."""
    dim_specs = [
        (EvaluationDimension.RETRIEVAL_RELEVANCE, EvidenceRecord.objects.count()),
        (EvaluationDimension.CLAIM_EXTRACTION, InvestigationClaim.objects.count()),
        (EvaluationDimension.EVIDENCE_STANCE, ClaimEvidenceLink.objects.count()),
        (EvaluationDimension.CLAIM_VERIFICATION, InvestigationClaim.objects.count()),
        (EvaluationDimension.CONTRADICTION_DETECTION, ClaimContradiction.objects.count()),
        (EvaluationDimension.ACTOR_RELEVANCE, ActorCandidate.objects.count()),
        (EvaluationDimension.ENTITY_RESOLUTION, ActorCandidate.objects.count()),
        (EvaluationDimension.RELATIONSHIP_EXTRACTION, VerifiedRelationshipCandidate.objects.count()),
        (EvaluationDimension.RELATIONSHIP_VERIFICATION, VerifiedRelationshipCandidate.objects.count()),
        (EvaluationDimension.TEMPORAL_ACCURACY, InvestigationClaim.objects.count()),
        (EvaluationDimension.ATTRIBUTION, InvestigationClaim.objects.count()),
        (EvaluationDimension.SOURCE_INDEPENDENCE, EvidenceRecord.objects.count()),
    ]

    a7_counts = Counter(
        HumanEvaluationAnnotation.objects.values_list("dimension", flat=True)
    )
    legacy_claim_reviews = ClaimReviewAnnotation.objects.exclude(overall_status="UNREVIEWED").count()
    legacy_a6_reviews = ActorRelationshipReviewAnnotation.objects.exclude(overall_status="UNREVIEWED").count()

    rows = []
    total_human_labels = 0
    for dim, avail_cnt in dim_specs:
        existing = int(a7_counts.get(dim, 0))
        total_human_labels += existing
        rows.append(
            {
                "dimension": dim,
                "dimension_label": dim.label,
                "existing_labels": existing,
                "missing_labels": max(0, avail_cnt - existing),
                "available_records": avail_cnt,
            }
        )

    return {
        "dimensions": rows,
        "total_a7_human_annotations": total_human_labels,
        "legacy_claim_review_annotations": legacy_claim_reviews,
        "legacy_a6_review_annotations": legacy_a6_reviews,
        "calibration_readiness": evaluate_calibration_readiness(total_human_labels),
    }


def compute_dimension_metrics(
    annotations: list[dict[str, Any]],
    *,
    dimension: str,
    population_count: int,
    split_tag: str = "ALL",
) -> dict[str, Any]:
    """
    Compute honest per-dimension human-labelled metrics with explicit numerator,
    denominator, evaluation population, and false-positive safety tracking.
    """
    relevant = [
        a for a in (annotations or [])
        if a.get("dimension") == dimension
        and a.get("label") in {
            EvaluationOutcome.CORRECT,
            EvaluationOutcome.INCORRECT,
            EvaluationOutcome.PARTIALLY_CORRECT,
            EvaluationOutcome.UNCERTAIN,
        }
    ]
    denom = len(relevant)
    if denom == 0:
        return {
            "dimension": dimension,
            "status": "UNLABELLED_AWAITING_HUMAN_REVIEW",
            "reason": "No human-reviewed annotations exist for this dimension.",
            "split": split_tag,
            "evaluation_population": population_count,
            "human_labelled_count": 0,
            "accuracy": None,
            "correct_numerator": 0,
            "partially_correct_numerator": 0,
            "incorrect_numerator": 0,
            "uncertain_numerator": 0,
            "denominator": 0,
            "false_positive_rate": None,
            "specific_label_breakdown": {},
        }

    correct_n = sum(1 for a in relevant if a["label"] == EvaluationOutcome.CORRECT)
    partial_n = sum(1 for a in relevant if a["label"] == EvaluationOutcome.PARTIALLY_CORRECT)
    incorrect_n = sum(1 for a in relevant if a["label"] == EvaluationOutcome.INCORRECT)
    uncertain_n = sum(1 for a in relevant if a["label"] == EvaluationOutcome.UNCERTAIN)
    spec_counts = dict(Counter(a.get("specific_label") for a in relevant if a.get("specific_label")))

    return {
        "dimension": dimension,
        "status": "HUMAN_REVIEWED",
        "split": split_tag,
        "evaluation_population": population_count,
        "human_labelled_count": denom,
        "accuracy": round(correct_n / denom, 4),
        "correct_numerator": correct_n,
        "partially_correct_numerator": partial_n,
        "incorrect_numerator": incorrect_n,
        "uncertain_numerator": uncertain_n,
        "denominator": denom,
        "false_positive_rate": round(incorrect_n / denom, 4),
        "specific_label_breakdown": spec_counts,
    }


def compute_false_verified_safety_metrics(
    claims: list[dict[str, Any]],
    relationships: list[dict[str, Any]],
    annotations: list[dict[str, Any]],
) -> dict[str, Any]:
    """
    Critical safety metrics (Sections 8 & 10):
    - False SUPPORTED claim rate: among claims marked SUPPORTED that were human-reviewed,
      how many were judged INCORRECT?
    - False VERIFIED relationship rate: among relationships marked VERIFIED that were
      human-reviewed, how many were judged INCORRECT?
    """
    supported_claim_ids = {
        c["id"] for c in claims if c.get("verification_status") == ClaimVerificationStatus.SUPPORTED
    }
    verified_rel_ids = {
        r["id"] for r in relationships if r.get("verification_status") == RelationshipVerificationStatus.VERIFIED
    }

    sup_claim_anns = [
        a for a in annotations
        if a.get("dimension") == EvaluationDimension.CLAIM_VERIFICATION
        and a.get("record_id") in supported_claim_ids
        and a.get("label") != EvaluationOutcome.NOT_APPLICABLE
    ]
    ver_rel_anns = [
        a for a in annotations
        if a.get("dimension") == EvaluationDimension.RELATIONSHIP_VERIFICATION
        and a.get("record_id") in verified_rel_ids
        and a.get("label") != EvaluationOutcome.NOT_APPLICABLE
    ]

    fp_claims_n = sum(1 for a in sup_claim_anns if a.get("label") == EvaluationOutcome.INCORRECT)
    fp_rels_n = sum(1 for a in ver_rel_anns if a.get("label") == EvaluationOutcome.INCORRECT)

    return {
        "false_supported_claim_rate": {
            "numerator": fp_claims_n,
            "denominator": len(sup_claim_anns),
            "population_supported_claims": len(supported_claim_ids),
            "rate": round(fp_claims_n / len(sup_claim_anns), 4) if sup_claim_anns else None,
            "status": "HUMAN_REVIEWED" if sup_claim_anns else "UNLABELLED_AWAITING_HUMAN_REVIEW",
        },
        "false_verified_relationship_rate": {
            "numerator": fp_rels_n,
            "denominator": len(ver_rel_anns),
            "population_verified_relationships": len(verified_rel_ids),
            "rate": round(fp_rels_n / len(ver_rel_anns), 4) if ver_rel_anns else None,
            "status": "HUMAN_REVIEWED" if ver_rel_anns else "UNLABELLED_AWAITING_HUMAN_REVIEW",
        },
    }


def build_investigation_evaluation_report(investigation: ConflictInvestigation) -> dict[str, Any]:
    """Phase A7.13 — Complete investigation-scoped evaluation report."""
    ev_cnt = investigation.evidence_records.count()
    claims_qs = list(investigation.claims.values("id", "verification_status"))
    links_cnt = investigation.claim_evidence_links.count()
    contra_cnt = investigation.claim_contradictions.count()
    actors_cnt = investigation.actor_candidates.count()
    rels_qs = list(investigation.relationship_candidates.values("id", "verification_status"))

    anns = list(
        investigation.human_evaluation_annotations.order_by("annotation_version", "id").values(
            "id", "record_type", "record_id", "dimension", "label", "specific_label",
            "reviewer_id", "is_independent_review", "adjudication_status",
        )
    )

    dim_populations = {
        EvaluationDimension.RETRIEVAL_RELEVANCE: ev_cnt,
        EvaluationDimension.CLAIM_EXTRACTION: len(claims_qs),
        EvaluationDimension.EVIDENCE_STANCE: links_cnt,
        EvaluationDimension.CLAIM_VERIFICATION: len(claims_qs),
        EvaluationDimension.CONTRADICTION_DETECTION: contra_cnt,
        EvaluationDimension.ACTOR_RELEVANCE: actors_cnt,
        EvaluationDimension.ENTITY_RESOLUTION: actors_cnt,
        EvaluationDimension.RELATIONSHIP_EXTRACTION: len(rels_qs),
        EvaluationDimension.RELATIONSHIP_VERIFICATION: len(rels_qs),
        EvaluationDimension.TEMPORAL_ACCURACY: len(claims_qs),
        EvaluationDimension.ATTRIBUTION: len(claims_qs),
        EvaluationDimension.SOURCE_INDEPENDENCE: ev_cnt,
    }

    per_dimension = {
        dim: compute_dimension_metrics(anns, dimension=dim, population_count=pop)
        for dim, pop in dim_populations.items()
    }

    return {
        "investigation_id": investigation.investigation_id,
        "automated_candidate_counts": {
            "evidence_records": ev_cnt,
            "claims": len(claims_qs),
            "evidence_stance_links": links_cnt,
            "contradictions": contra_cnt,
            "actor_candidates": actors_cnt,
            "relationship_candidates": len(rels_qs),
        },
        "human_review_summary": {
            "total_annotations": len(anns),
            "uncertain_count": sum(1 for a in anns if a["label"] == EvaluationOutcome.UNCERTAIN),
            "adjudicated_count": sum(1 for a in anns if a["adjudication_status"] == "ADJUDICATED"),
        },
        "inter_annotator_agreement": compute_agreement_summary(anns),
        "safety_false_positive_metrics": compute_false_verified_safety_metrics(claims_qs, rels_qs, anns),
        "dimensions": per_dimension,
        "calibration_readiness": evaluate_calibration_readiness(len(anns)),
        "limitations": [
            "Metrics with denominator=0 return None (UNLABELLED_AWAITING_HUMAN_REVIEW) and are never fabricated.",
            "Inter-annotator agreement measures reviewer consistency, not objective geopolitical ground truth.",
        ],
    }
