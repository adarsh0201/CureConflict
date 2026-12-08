"""
Phase A9.2 & A9.3 — Authoritative PostgreSQL Projection Eligibility Engine &
Centralized Verification Status Mapping.

Mandatory guarantees:
- PostgreSQL remains authoritative; NEVER mutates A5/A6 verification statuses.
- Strictly separates:
    pipeline_verification_status
    human_review_status (NOT_REVIEWED when zero qualifying human reviews exist)
    human_validation_count
    adjudication_status
    projection_eligibility_status
- Unrecognized statuses ALWAYS default to BLOCKED (never VERIFIED).
- Ambiguous / unresolved actors and unverified / rejected relationships are
  NEVER projected as established graph facts.
"""
from __future__ import annotations

from typing import Any

from conflict_corridor.models import (
    ActorCandidate,
    ActorRelevanceCategory,
    ActorRelationshipReviewAnnotation,
    AdjudicationStatus,
    ClaimReviewAnnotation,
    ConflictInvestigation,
    EvaluationOutcome,
    EvidenceRecord,
    HumanEvaluationAnnotation,
    IdentityResolutionStatus,
    InvestigationClaim,
    ProjectionEligibilityStatus,
    RelationshipVerificationStatus,
    VerifiedRelationshipCandidate,
)

# Centralized verification-status -> (eligibility_status, graph_representation_type) mapping
RELATIONSHIP_STATUS_MAPPING: dict[str, tuple[str, str]] = {
    RelationshipVerificationStatus.VERIFIED: (
        ProjectionEligibilityStatus.ELIGIBLE,
        "PIPELINE_VERIFIED_RELATIONSHIP",
    ),
    RelationshipVerificationStatus.PARTIALLY_SUPPORTED: (
        ProjectionEligibilityStatus.ELIGIBLE_AS_PROVISIONAL,
        "PROVISIONAL_RELATIONSHIP",
    ),
    RelationshipVerificationStatus.ALLEGED: (
        ProjectionEligibilityStatus.ELIGIBLE_AS_ALLEGATION,
        "ATTRIBUTED_ALLEGATION",
    ),
    RelationshipVerificationStatus.DISPUTED: (
        ProjectionEligibilityStatus.ELIGIBLE_AS_DISPUTED,
        "DISPUTED_RELATIONSHIP",
    ),
    RelationshipVerificationStatus.HISTORICALLY_DOCUMENTED: (
        ProjectionEligibilityStatus.ELIGIBLE_AS_HISTORICAL,
        "HISTORICAL_RELATIONSHIP",
    ),
    RelationshipVerificationStatus.UNVERIFIED: (
        ProjectionEligibilityStatus.BLOCKED,
        "NONE",
    ),
    RelationshipVerificationStatus.INSUFFICIENT_EVIDENCE: (
        ProjectionEligibilityStatus.BLOCKED,
        "NONE",
    ),
    RelationshipVerificationStatus.REJECTED: (
        ProjectionEligibilityStatus.BLOCKED,
        "NONE",
    ),
}

_ALLOWED_ACTOR_RESOLUTIONS = frozenset({
    IdentityResolutionStatus.EXACT_MATCH,
    IdentityResolutionStatus.KNOWN_ALIAS,
    IdentityResolutionStatus.CONTEXTUALLY_SUPPORTED,
})

_ALLOWED_ACTOR_RELEVANCE = frozenset({
    ActorRelevanceCategory.CORE_PARTICIPANT,
    ActorRelevanceCategory.DIRECT_EXTERNAL_ACTOR,
    ActorRelevanceCategory.DIPLOMATIC_OR_MEDIATING_ACTOR,
    ActorRelevanceCategory.INDIRECT_EXTERNAL_ACTOR,
    ActorRelevanceCategory.CONTEXTUAL_ACTOR,
})

_VALID_DIRECTIONS = frozenset({"DIRECTED", "MUTUAL"})


def map_relationship_verification_status(
    verification_status: str | None,
    era_classification: str = "MODERN",
) -> tuple[str, str]:
    """
    Centralized status-to-graph mapping.
    Unrecognized statuses strictly default to BLOCKED (never VERIFIED).
    Historical records cannot be mapped to modern VERIFIED.
    """
    st = str(verification_status or "").strip().upper()
    if st not in RELATIONSHIP_STATUS_MAPPING:
        return ProjectionEligibilityStatus.BLOCKED, "NONE"

    elig, rep = RELATIONSHIP_STATUS_MAPPING[st]
    if str(era_classification or "").upper() == "HISTORICAL" and st == RelationshipVerificationStatus.VERIFIED:
        return ProjectionEligibilityStatus.ELIGIBLE_AS_HISTORICAL, "HISTORICAL_RELATIONSHIP"
    return elig, rep


def get_human_review_state(
    investigation: ConflictInvestigation,
    record_type: str,
    record_id: int,
) -> dict[str, Any]:
    """
    Inspect Phase A7 HumanEvaluationAnnotation (and legacy A5/A6 review annotations)
    for `(record_type, record_id)` without conflating automated verification with
    human validation.
    """
    a7_rows = list(
        HumanEvaluationAnnotation.objects.filter(
            investigation=investigation,
            record_type=record_type.lower(),
            record_id=record_id,
        ).order_by("annotation_version", "id")
    )

    if a7_rows:
        adjudicated = [r for r in a7_rows if r.adjudication_status == AdjudicationStatus.ADJUDICATED and not r.is_independent_review]
        disagreed = any(r.adjudication_status == AdjudicationStatus.DISAGREED for r in a7_rows)
        if adjudicated:
            final = adjudicated[-1]
            if final.label == EvaluationOutcome.CORRECT:
                return {
                    "human_review_status": "HUMAN_VALIDATED",
                    "human_validation_count": len({r.reviewer_id for r in a7_rows}),
                    "adjudication_status": AdjudicationStatus.ADJUDICATED,
                }
            if final.label == EvaluationOutcome.INCORRECT:
                return {
                    "human_review_status": "HUMAN_REJECTED",
                    "human_validation_count": len({r.reviewer_id for r in a7_rows}),
                    "adjudication_status": AdjudicationStatus.ADJUDICATED,
                }
            return {
                "human_review_status": "REVIEWED_QUALIFIED",
                "human_validation_count": len({r.reviewer_id for r in a7_rows}),
                "adjudication_status": AdjudicationStatus.ADJUDICATED,
            }

        if disagreed:
            return {
                "human_review_status": "REVIEW_DISAGREED",
                "human_validation_count": len({r.reviewer_id for r in a7_rows}),
                "adjudication_status": AdjudicationStatus.DISAGREED,
            }

        latest = a7_rows[-1]
        if latest.label == EvaluationOutcome.INCORRECT:
            return {
                "human_review_status": "HUMAN_REJECTED",
                "human_validation_count": len({r.reviewer_id for r in a7_rows}),
                "adjudication_status": latest.adjudication_status,
            }
        if latest.label == EvaluationOutcome.CORRECT:
            return {
                "human_review_status": "HUMAN_VALIDATED",
                "human_validation_count": len({r.reviewer_id for r in a7_rows}),
                "adjudication_status": latest.adjudication_status,
            }
        return {
            "human_review_status": "REVIEWED_UNCERTAIN",
            "human_validation_count": len({r.reviewer_id for r in a7_rows}),
            "adjudication_status": latest.adjudication_status,
        }

    # Check legacy A5/A6 completed human review annotations
    if record_type.lower() == "claim":
        leg = list(
            ClaimReviewAnnotation.objects.filter(investigation=investigation, claim_id=record_id)
            .exclude(overall_status="UNREVIEWED")
            .order_by("id")
        )
    elif record_type.lower() == "actor":
        leg = list(
            ActorRelationshipReviewAnnotation.objects.filter(
                investigation=investigation, actor_candidate_id=record_id
            )
            .exclude(overall_status="UNREVIEWED")
            .order_by("id")
        )
    elif record_type.lower() == "relationship":
        leg = list(
            ActorRelationshipReviewAnnotation.objects.filter(
                investigation=investigation, relationship_candidate_id=record_id
            )
            .exclude(overall_status="UNREVIEWED")
            .order_by("id")
        )
    else:
        leg = []

    if leg:
        last = leg[-1]
        if last.overall_status == "INCORRECT":
            return {
                "human_review_status": "HUMAN_REJECTED",
                "human_validation_count": len(leg),
                "adjudication_status": "NONE",
            }
        if last.overall_status == "CORRECT":
            return {
                "human_review_status": "HUMAN_VALIDATED",
                "human_validation_count": len(leg),
                "adjudication_status": "NONE",
            }
        return {
            "human_review_status": "REVIEWED_QUALIFIED",
            "human_validation_count": len(leg),
            "adjudication_status": "NONE",
        }

    return {
        "human_review_status": "NOT_REVIEWED",
        "human_validation_count": 0,
        "adjudication_status": "NONE",
    }


def evaluate_actor_eligibility(
    investigation: ConflictInvestigation,
    actor: ActorCandidate,
) -> dict[str, Any]:
    """Evaluate projection eligibility for a single ActorCandidate."""
    reasons: list[str] = []
    human = get_human_review_state(investigation, "actor", actor.id)

    if actor.investigation_id != investigation.id:
        reasons.append("INVALID_INVESTIGATION_OWNERSHIP")
    if human["human_review_status"] == "HUMAN_REJECTED":
        reasons.append("HUMAN_REVIEW_REJECTED")
    if not actor.entity_type:
        reasons.append("MISSING_ENTITY_TYPE")

    if not actor.is_starting_country:
        if actor.resolution_status not in _ALLOWED_ACTOR_RESOLUTIONS:
            reasons.append(f"IDENTITY_NOT_RESOLVED:{actor.resolution_status}")
        if actor.relevance_category not in _ALLOWED_ACTOR_RELEVANCE:
            reasons.append(f"RELEVANCE_NOT_ELIGIBLE:{actor.relevance_category}")
        if not (actor.supporting_claim_ids or actor.supporting_evidence_ids):
            reasons.append("MISSING_SUPPORTING_EVIDENCE_OR_CLAIM")

    if reasons:
        elig = (
            ProjectionEligibilityStatus.REQUIRES_REVIEW
            if human["human_review_status"] == "REVIEW_DISAGREED"
            else ProjectionEligibilityStatus.BLOCKED
        )
        rep = "NONE"
    else:
        if actor.is_starting_country:
            elig = ProjectionEligibilityStatus.ELIGIBLE
            rep = "STARTING_COUNTRY_ACTOR"
            reasons.append("USER_SUPPLIED_STARTING_COUNTRY")
        elif actor.relevance_category == ActorRelevanceCategory.CONTEXTUAL_ACTOR:
            elig = ProjectionEligibilityStatus.ELIGIBLE_AS_HISTORICAL
            rep = "HISTORICAL_CONTEXT_ACTOR"
            reasons.append("HISTORICAL_CONTEXT_ONLY")
        else:
            elig = ProjectionEligibilityStatus.ELIGIBLE
            rep = "RESOLVED_INVESTIGATION_ACTOR"
            reasons.append("RESOLVED_AND_EVIDENCE_BACKED")

    return {
        "candidate_type": "ACTOR",
        "postgres_record_id": actor.id,
        "candidate_key": actor.candidate_key,
        "normalized_name": actor.normalized_name,
        "pipeline_verification_status": f"{actor.resolution_status}|{actor.relevance_category}",
        "human_review_status": human["human_review_status"],
        "human_validation_count": human["human_validation_count"],
        "adjudication_status": human["adjudication_status"],
        "projection_eligibility_status": elig,
        "graph_representation_type": rep,
        "reasons": reasons,
    }


def evaluate_relationship_eligibility(
    investigation: ConflictInvestigation,
    rel: VerifiedRelationshipCandidate,
    *,
    eligible_actor_ids: set[int],
    valid_evidence_ids: set[int],
) -> dict[str, Any]:
    """Evaluate all 12 Phase A9.2 eligibility gates for a VerifiedRelationshipCandidate."""
    reasons: list[str] = []
    human = get_human_review_state(investigation, "relationship", rel.id)

    if rel.investigation_id != investigation.id:
        reasons.append("INVALID_INVESTIGATION_OWNERSHIP")
    if human["human_review_status"] == "HUMAN_REJECTED":
        reasons.append("HUMAN_REVIEW_REJECTED")
    if not rel.source_actor_id or rel.source_actor_id not in eligible_actor_ids:
        reasons.append("SOURCE_ACTOR_NOT_ELIGIBLE_OR_UNRESOLVED")
    if not rel.target_actor_id or rel.target_actor_id not in eligible_actor_ids:
        reasons.append("TARGET_ACTOR_NOT_ELIGIBLE_OR_UNRESOLVED")
    if rel.source_actor_id and rel.source_actor_id == rel.target_actor_id:
        reasons.append("SELF_LOOP_ENDPOINT_COLLISION")
    if not rel.claim_id:
        reasons.append("MISSING_UNDERLYING_CLAIM")
    elif rel.claim and rel.claim.investigation_id != investigation.id:
        reasons.append("CLAIM_INVESTIGATION_MISMATCH")

    rel_ev_ids = [eid for eid in (rel.evidence_ids or []) if eid in valid_evidence_ids]
    if not rel_ev_ids:
        reasons.append("MISSING_TRACEABLE_EVIDENCE_RECORDS")

    if not (rel.original_predicate or "").strip():
        reasons.append("MISSING_PREDICATE")
    if (rel.direction or "").upper() not in _VALID_DIRECTIONS:
        reasons.append(f"INVALID_DIRECTION:{rel.direction}")

    mapped_elig, mapped_rep = map_relationship_verification_status(
        rel.verification_status,
        rel.era_classification,
    )
    if mapped_elig == ProjectionEligibilityStatus.BLOCKED:
        reasons.append(f"VERIFICATION_STATUS_BLOCKED:{rel.verification_status}")

    if reasons:
        elig = (
            ProjectionEligibilityStatus.REQUIRES_REVIEW
            if human["human_review_status"] == "REVIEW_DISAGREED"
            else ProjectionEligibilityStatus.BLOCKED
        )
        rep = "NONE"
    else:
        elig = mapped_elig
        rep = mapped_rep
        reasons.append(f"MAPPED_FROM:{rel.verification_status}")

    return {
        "candidate_type": "RELATIONSHIP",
        "postgres_record_id": rel.id,
        "rel_candidate_key": rel.rel_candidate_key,
        "pipeline_verification_status": rel.verification_status,
        "human_review_status": human["human_review_status"],
        "human_validation_count": human["human_validation_count"],
        "adjudication_status": human["adjudication_status"],
        "projection_eligibility_status": elig,
        "graph_representation_type": rep,
        "reasons": reasons,
        "valid_evidence_ids": rel_ev_ids,
    }


def evaluate_investigation_projection_eligibility(
    investigation: ConflictInvestigation,
) -> dict[str, Any]:
    """
    Evaluate all PostgreSQL candidates (Actors, Relationships, Claims, Evidence)
    for `investigation` without performing any Neo4j writes or mutating A5/A6 statuses.
    """
    actors = list(investigation.actor_candidates.all())
    rels = list(
        investigation.relationship_candidates.select_related("source_actor", "target_actor", "claim").all()
    )
    ev_records = list(investigation.evidence_records.all())
    valid_ev_ids = {e.id for e in ev_records}

    actor_decisions = [evaluate_actor_eligibility(investigation, a) for a in actors]
    eligible_actor_ids = {
        d["postgres_record_id"]
        for d in actor_decisions
        if d["projection_eligibility_status"] != ProjectionEligibilityStatus.BLOCKED
        and d["projection_eligibility_status"] != ProjectionEligibilityStatus.REQUIRES_REVIEW
    }

    rel_decisions = [
        evaluate_relationship_eligibility(
            investigation,
            r,
            eligible_actor_ids=eligible_actor_ids,
            valid_evidence_ids=valid_ev_ids,
        )
        for r in rels
    ]

    # Collect only claims and evidence referenced by at least one eligible/provisional/alleged/disputed/historical rel or actor
    referenced_claim_ids: set[int] = set()
    referenced_ev_ids: set[int] = set()
    for a in actors:
        if a.id in eligible_actor_ids:
            referenced_claim_ids.update(a.supporting_claim_ids or [])
            referenced_ev_ids.update(e for e in (a.supporting_evidence_ids or []) if e in valid_ev_ids)
    for r, d in zip(rels, rel_decisions):
        if d["projection_eligibility_status"] not in {
            ProjectionEligibilityStatus.BLOCKED,
            ProjectionEligibilityStatus.REQUIRES_REVIEW,
        }:
            if r.claim_id:
                referenced_claim_ids.add(r.claim_id)
            referenced_ev_ids.update(d["valid_evidence_ids"])

    claims = list(investigation.claims.filter(id__in=referenced_claim_ids))
    claim_decisions = []
    for c in claims:
        human = get_human_review_state(investigation, "claim", c.id)
        blocked = human["human_review_status"] == "HUMAN_REJECTED"
        claim_decisions.append(
            {
                "candidate_type": "CLAIM",
                "postgres_record_id": c.id,
                "pipeline_verification_status": c.verification_status,
                "human_review_status": human["human_review_status"],
                "human_validation_count": human["human_validation_count"],
                "adjudication_status": human["adjudication_status"],
                "projection_eligibility_status": (
                    ProjectionEligibilityStatus.BLOCKED if blocked else ProjectionEligibilityStatus.ELIGIBLE
                ),
                "graph_representation_type": "NONE" if blocked else "INVESTIGATION_CLAIM",
                "reasons": ["HUMAN_REVIEW_REJECTED"] if blocked else ["REFERENCED_BY_ELIGIBLE_ELEMENT"],
            }
        )

    evidence_decisions = [
        {
            "candidate_type": "EVIDENCE",
            "postgres_record_id": e.id,
            "pipeline_verification_status": e.syndication_status,
            "human_review_status": "NOT_REVIEWED",
            "human_validation_count": 0,
            "adjudication_status": "NONE",
            "projection_eligibility_status": ProjectionEligibilityStatus.ELIGIBLE,
            "graph_representation_type": "INVESTIGATION_EVIDENCE",
            "reasons": ["REFERENCED_BY_ELIGIBLE_ELEMENT"],
        }
        for e in ev_records
        if e.id in referenced_ev_ids
    ]

    summary = {
        "actors_total": len(actor_decisions),
        "actors_eligible": sum(1 for d in actor_decisions if d["projection_eligibility_status"] not in {ProjectionEligibilityStatus.BLOCKED, ProjectionEligibilityStatus.REQUIRES_REVIEW}),
        "actors_blocked": sum(1 for d in actor_decisions if d["projection_eligibility_status"] in {ProjectionEligibilityStatus.BLOCKED, ProjectionEligibilityStatus.REQUIRES_REVIEW}),
        "relationships_total": len(rel_decisions),
        "relationships_eligible_verified": sum(1 for d in rel_decisions if d["projection_eligibility_status"] == ProjectionEligibilityStatus.ELIGIBLE),
        "relationships_provisional": sum(1 for d in rel_decisions if d["projection_eligibility_status"] == ProjectionEligibilityStatus.ELIGIBLE_AS_PROVISIONAL),
        "relationships_allegation": sum(1 for d in rel_decisions if d["projection_eligibility_status"] == ProjectionEligibilityStatus.ELIGIBLE_AS_ALLEGATION),
        "relationships_disputed": sum(1 for d in rel_decisions if d["projection_eligibility_status"] == ProjectionEligibilityStatus.ELIGIBLE_AS_DISPUTED),
        "relationships_historical": sum(1 for d in rel_decisions if d["projection_eligibility_status"] == ProjectionEligibilityStatus.ELIGIBLE_AS_HISTORICAL),
        "relationships_blocked": sum(1 for d in rel_decisions if d["projection_eligibility_status"] in {ProjectionEligibilityStatus.BLOCKED, ProjectionEligibilityStatus.REQUIRES_REVIEW}),
        "claims_eligible": sum(1 for d in claim_decisions if d["projection_eligibility_status"] == ProjectionEligibilityStatus.ELIGIBLE),
        "evidence_eligible": len(evidence_decisions),
    }

    return {
        "investigation_id": investigation.investigation_id,
        "summary": summary,
        "actor_decisions": actor_decisions,
        "relationship_decisions": rel_decisions,
        "claim_decisions": claim_decisions,
        "evidence_decisions": evidence_decisions,
    }
