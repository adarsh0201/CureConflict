"""
Phase A8.9 — Research Gap Analysis Service.

Identifies unanswered questions after each research iteration and distinguishes
genuinely missing facts from information simply unavailable in the current dataset.
"""
from __future__ import annotations

import hashlib

from conflict_corridor.models import (
    ActorRelevanceCategory,
    ClaimModality,
    ClaimVerificationStatus,
    ConflictInvestigation,
    IdentityResolutionStatus,
    RelationshipVerificationStatus,
    ResearchGap,
    ResearchGapAvailability,
    ResearchGapStatus,
    ResearchTask,
)
from conflict_corridor.services.research_planner import external_search_provider_configured


def _gap_key(gap_type: str, seed: str) -> str:
    return "gap_" + hashlib.sha256(f"{gap_type}|{seed}".encode("utf-8")).hexdigest()[:16]


def analyze_research_gaps(
    investigation: ConflictInvestigation,
    *,
    related_task: ResearchTask | None = None,
) -> list[ResearchGap]:
    """
    Inspect current EvidenceRecords, InvestigationClaims, ActorCandidates,
    VerifiedRelationshipCandidates, and ContradictionAnalysisRecords to record
    structured ResearchGap entries.
    """
    gaps: list[ResearchGap] = []
    ext_avail = external_search_provider_configured()
    ext_tag = (
        ResearchGapAvailability.REQUIRES_EXTERNAL_PRIMARY_SOURCE
        if not ext_avail
        else ResearchGapAvailability.INVESTIGABLE_INTERNALLY
    )

    def _upsert(
        gap_type: str,
        seed: str,
        *,
        description: str,
        why_it_matters: str,
        missing_evidence_type: str,
        related_claim_ids: list[int] | None = None,
        related_actor_ids: list[int] | None = None,
        suggested_next_query: str = "",
        availability: str = ResearchGapAvailability.UNAVAILABLE_IN_CURRENT_DATASET,
    ) -> None:
        key = _gap_key(gap_type, seed)
        status = (
            ResearchGapStatus.UNRESOLVED_DATA_LIMITATION
            if availability in {
                ResearchGapAvailability.UNAVAILABLE_IN_CURRENT_DATASET,
                ResearchGapAvailability.REQUIRES_EXTERNAL_PRIMARY_SOURCE,
            }
            else ResearchGapStatus.OPEN
        )
        obj, _ = ResearchGap.objects.update_or_create(
            investigation=investigation,
            gap_key=key,
            defaults={
                "task": related_task,
                "gap_type": gap_type,
                "description": description,
                "why_it_matters": why_it_matters,
                "missing_evidence_type": missing_evidence_type,
                "related_claim_ids": related_claim_ids or [],
                "related_actor_ids": related_actor_ids or [],
                "suggested_next_query": suggested_next_query,
                "dataset_availability": availability,
                "status": status,
            },
        )
        gaps.append(obj)

    # 1. Zero evidence retrieved
    ev_qs = list(investigation.evidence_records.all())
    if not ev_qs:
        _upsert(
            "NO_INTERNAL_EVIDENCE",
            "empty_registry",
            description="No internal evidence records were retrieved for this investigation's starting countries and scope.",
            why_it_matters="Without retrieved source records, no claims, actors, or relationships can be verified.",
            missing_evidence_type="PRIMARY_OR_SECONDARY_EVENT_RECORDS",
            suggested_next_query=f"Expand date range or consult external primary sources for {investigation.title}.",
            availability=ResearchGapAvailability.UNAVAILABLE_IN_CURRENT_DATASET,
        )
        return gaps

    # 2. Missing URL provenance
    missing_url_evs = [e for e in ev_qs if e.url_provenance_status != "PRESENT"]
    if missing_url_evs:
        _upsert(
            "MISSING_SOURCE_PROVENANCE",
            f"missing_urls_{len(missing_url_evs)}",
            description=f"{len(missing_url_evs)} of {len(ev_qs)} evidence records lack a verified original source URL.",
            why_it_matters="Original URLs are needed for independent primary-source verification.",
            missing_evidence_type="ORIGINAL_SOURCE_URLS",
            suggested_next_query="Locate original publisher URLs or official documents for records with MISSING_URL.",
            availability=ResearchGapAvailability.UNAVAILABLE_IN_CURRENT_DATASET,
        )

    # 3. Single-cluster or uncorroborated claims & missing event dates
    claims = list(investigation.claims.all())
    single_cluster_claims = [
        c for c in claims
        if c.era_classification == "MODERN"
        and c.corroborating_cluster_count < 2
        and c.verification_status != ClaimVerificationStatus.SUPPORTED
    ]
    if single_cluster_claims:
        _upsert(
            "SINGLE_CLUSTER_CLAIMS",
            f"single_cluster_{len(single_cluster_claims)}",
            description=(
                f"{len(single_cluster_claims)} modern claim(s) have fewer than 2 independent corroborating "
                "source clusters and remain unconfirmed."
            ),
            why_it_matters="Single-cluster or syndicated reporting cannot establish verified geopolitical facts.",
            missing_evidence_type="INDEPENDENT_CORROBORATING_SOURCES",
            related_claim_ids=[c.id for c in single_cluster_claims[:10]],
            suggested_next_query=f"Search for independent primary or secondary confirmation of: {single_cluster_claims[0].claim_text[:120]}",
            availability=ext_tag,
        )

    missing_date_claims = [
        c for c in claims
        if c.era_classification == "MODERN" and (c.event_date_precision == "UNKNOWN" or not c.event_date_text or c.event_date_text == "UNKNOWN")
    ]
    if missing_date_claims:
        _upsert(
            "MISSING_EVENT_DATES",
            f"missing_dates_{len(missing_date_claims)}",
            description=f"{len(missing_date_claims)} modern claim(s) lack an explicit event occurrence date (publication date is not substituted).",
            why_it_matters="Accurate chronology requires separating when an event occurred from when an article was published.",
            missing_evidence_type="DATED_EVENT_DOCUMENTATION",
            related_claim_ids=[c.id for c in missing_date_claims[:10]],
            suggested_next_query="Verify explicit occurrence dates in official statements or dated reporting.",
            availability=ResearchGapAvailability.UNAVAILABLE_IN_CURRENT_DATASET,
        )

    # 4. Unclear or ambiguous actor roles
    unclear_actors = [
        a for a in investigation.actor_candidates.all()
        if a.resolution_status in {IdentityResolutionStatus.AMBIGUOUS, IdentityResolutionStatus.UNRESOLVED}
        or a.relevance_category in {ActorRelevanceCategory.UNVERIFIED_CANDIDATE, ActorRelevanceCategory.INSUFFICIENT_EVIDENCE}
    ]
    if unclear_actors:
        _upsert(
            "UNCLEAR_ACTOR_ROLES",
            f"unclear_actors_{len(unclear_actors)}",
            description=(
                f"{len(unclear_actors)} candidate actor(s) remain ambiguous, unresolved, or have insufficient "
                "evidence to confirm their conflict role."
            ),
            why_it_matters="Preventing unverified or ambiguous entities from being treated as confirmed participants.",
            missing_evidence_type="ENTITY_DISAMBIGUATION_AND_ROLE_EVIDENCE",
            related_actor_ids=[a.id for a in unclear_actors[:10]],
            suggested_next_query=f"Clarify identity and documented actions of: {', '.join(a.normalized_name for a in unclear_actors[:5])}",
            availability=ResearchGapAvailability.INVESTIGABLE_INTERNALLY,
        )

    # 5. Alleged or disputed relationships
    alleged_rels = [
        r for r in investigation.relationship_candidates.all()
        if r.verification_status in {
            RelationshipVerificationStatus.ALLEGED,
            RelationshipVerificationStatus.DISPUTED,
            RelationshipVerificationStatus.UNVERIFIED,
        }
    ]
    if alleged_rels:
        _upsert(
            "UNCORROBORATED_OR_DISPUTED_RELATIONSHIPS",
            f"alleged_rels_{len(alleged_rels)}",
            description=f"{len(alleged_rels)} proposed relationship(s) remain ALLEGED, DISPUTED, or UNVERIFIED.",
            why_it_matters="Allegations and disputed relationships must not be presented as verified connections.",
            missing_evidence_type="PRIMARY_CORROBORATION_OR_OFFICIAL_RECORDS",
            related_claim_ids=[r.claim_id for r in alleged_rels[:10] if r.claim_id],
            suggested_next_query="Seek independent corroboration or official primary records for alleged/disputed relationships.",
            availability=ext_tag,
        )

    # 6. Historical-to-modern relevance gap
    has_hist = any(e.era_classification == "HISTORICAL" for e in ev_qs)
    has_mod = any(e.era_classification == "MODERN" for e in ev_qs)
    if has_hist and has_mod:
        _upsert(
            "HISTORICAL_TO_MODERN_CONTINUITY",
            "hist_mod_separation",
            description="Both historical and modern evidence exist; historical connections are documented for context only and do not verify modern actions.",
            why_it_matters="Avoids conflating historical alliances or conflicts with present-day participation.",
            missing_evidence_type="MODERN_CONTINUITY_EVIDENCE",
            suggested_next_query="Confirm whether historical actors or disputes have documented modern continuity.",
            availability=ResearchGapAvailability.UNAVAILABLE_IN_CURRENT_DATASET,
        )

    # 7. External search unavailability disclosure
    if not ext_avail:
        _upsert(
            "EXTERNAL_SEARCH_UNAVAILABLE",
            "no_external_search_api",
            description="No external web or primary-source search API is configured; investigation relied strictly on Westphalia's internal PostgreSQL, Track A historical, and read-only lineage datasets.",
            why_it_matters="Absence of evidence in internal datasets does not prove an event or relationship did not occur.",
            missing_evidence_type="EXTERNAL_PRIMARY_SOURCES",
            suggested_next_query="Configure an approved external primary-source search provider to expand coverage beyond internal datasets.",
            availability=ResearchGapAvailability.REQUIRES_EXTERNAL_PRIMARY_SOURCE,
        )

    return gaps
