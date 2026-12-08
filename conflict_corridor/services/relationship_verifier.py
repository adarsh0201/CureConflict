"""
Phase A6B — Claim-Derived Relationship Extraction & Verification Engine.

Strict epistemic & integrity rules:
- Every VerifiedRelationshipCandidate MUST reference a specific InvestigationClaim.
- NEVER creates relationships from raw co-occurrence, article titles alone, or
  historical lineage proximity.
- Preserves original_predicate verbatim alongside an extensible normalized taxonomy.
- Strict verification statuses:
    VERIFIED | PARTIALLY_SUPPORTED | DISPUTED | ALLEGED |
    HISTORICALLY_DOCUMENTED | UNVERIFIED | INSUFFICIENT_EVIDENCE | REJECTED
- Allegations remain ALLEGED; intentions/denials remain UNVERIFIED; historical
  records remain HISTORICALLY_DOCUMENTED (never modern VERIFIED); disputed claims
  remain DISPUTED.
- Zero automatic Neo4j writes during Phase A6 (PostgreSQL-only gated boundary).
"""
from __future__ import annotations

import hashlib
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any

from conflict_corridor.models import (
    ActorCandidate,
    ClaimModality,
    ClaimVerificationStatus,
    ConflictInvestigation,
    EvidenceStance,
    IdentityResolutionStatus,
    InvestigationClaim,
    RelationshipVerificationStatus,
    VerifiedRelationshipCandidate,
)
from conflict_corridor.services.actor_relevance_engine import (
    _build_lookup_tables,
    _clean_name,
    _make_candidate_key,
    classify_entity_type,
    resolve_actor_identity,
)

_PREDICATE_TAXONOMY = {
    "conducted military strike": ("MILITARY_ACTION", "DIRECTED"),
    "conducted armed attack": ("MILITARY_ACTION", "DIRECTED"),
    "occupied or seized": ("TERRITORIAL_CONTROL_OR_CONTESTATION", "DIRECTED"),
    "provided material support": ("MATERIAL_SUPPORT", "DIRECTED"),
    "announced support": ("ANNOUNCED_SUPPORT_INTENTION", "DIRECTED"),
    "imposed sanctions on": ("SANCTIONS_OR_RESTRICTION", "DIRECTED"),
    "imposed restriction on": ("SANCTIONS_OR_RESTRICTION", "DIRECTED"),
    "engaged in negotiations": ("DIPLOMATIC_NEGOTIATION", "MUTUAL"),
    "mediated": ("MEDIATION", "DIRECTED"),
    "condemned": ("DIPLOMATIC_CRITICISM", "DIRECTED"),
    "issued warning regarding": ("DIPLOMATIC_WARNING", "DIRECTED"),
    "accused": ("ALLEGATION_DIRECTED_AT", "DIRECTED"),
    "denied": ("DENIAL_DIRECTED_AT", "DIRECTED"),
}


def _normalize_predicate(predicate: str, era: str) -> tuple[str, str]:
    low = (predicate or "").strip().lower()
    if era == "HISTORICAL" and low not in _PREDICATE_TAXONOMY:
        return "HISTORICAL_ASSOCIATION", "MUTUAL"
    return _PREDICATE_TAXONOMY.get(low, ("OTHER_DOCUMENTED_ACTION", "DIRECTED"))


def _make_rel_key(src_key: str, tgt_key: str, pred: str, claim_id: int) -> str:
    seed = f"{src_key}|{pred.lower()}|{tgt_key}|{claim_id}"
    return "rc_" + hashlib.sha256(seed.encode("utf-8")).hexdigest()[:16]


def extract_and_verify_relationships(
    investigation: ConflictInvestigation,
    actor_candidates: list[ActorCandidate],
) -> tuple[list[VerifiedRelationshipCandidate], dict[str, Any]]:
    """
    Build time-aware, claim-grounded VerifiedRelationshipCandidate records from
    Phase A5 InvestigationClaims and A6A ActorCandidates.
    """
    terr_lookup, alias_lookup = _build_lookup_tables()
    actor_by_key = {a.candidate_key: a for a in actor_candidates}

    def _lookup_actor(raw_name: str, context_text: str) -> ActorCandidate | None:
        cleaned = _clean_name(raw_name)
        if len(cleaned) < 3 or len(cleaned.split()) > 5:
            return None
        etype = classify_entity_type(cleaned, terr_lookup)
        res = resolve_actor_identity(cleaned, etype, context_text, terr_lookup, alias_lookup)
        ckey = _make_candidate_key(res["normalized_name"], etype)
        return actor_by_key.get(ckey)

    contradicted_claim_ids = set(
        investigation.claim_contradictions.values_list("claim_a_id", flat=True)
    ) | set(
        investigation.claim_contradictions.values_list("claim_b_id", flat=True)
    )

    claims = list(
        investigation.claims.prefetch_related("evidence_links__evidence").all()
    )

    now = datetime.now(timezone.utc)
    persisted: list[VerifiedRelationshipCandidate] = []
    status_counts: dict[str, int] = defaultdict(int)

    for clm in claims:
        # Skip non-relational fallback claims (no stated relationship predicate!)
        if not clm.predicate or clm.predicate == "reported statement or event":
            continue
        if not clm.subject or not clm.object_entity:
            continue

        src_actor = _lookup_actor(clm.subject, clm.claim_text)
        tgt_actor = _lookup_actor(clm.object_entity, clm.claim_text)
        if src_actor is None or tgt_actor is None or src_actor.id == tgt_actor.id:
            continue

        norm_type, direction = _normalize_predicate(clm.predicate, clm.era_classification)

        # Gather source-independence counters from ClaimEvidenceLinks
        ev_ids: set[int] = set()
        all_clusters: set[str] = set()
        sup_clusters: set[str] = set()
        con_clusters: set[str] = set()
        unk_indep: set[int] = set()

        for lk in clm.evidence_links.all():
            ev = lk.evidence
            ev_ids.add(ev.id)
            cid = ev.syndication_cluster_id or f"cl_{ev.id}"
            if ev.syndication_status == "INDEPENDENCE_UNDETERMINED":
                unk_indep.add(ev.id)
            if ev.counts_as_independent_corroboration:
                all_clusters.add(cid)
                if lk.stance == EvidenceStance.SUPPORTS:
                    sup_clusters.add(cid)
                elif lk.stance == EvidenceStance.CONTRADICTS:
                    con_clusters.add(cid)

        sup_n = len(sup_clusters)
        con_n = len(con_clusters)
        has_ambig_actor = (
            src_actor.resolution_status in {IdentityResolutionStatus.AMBIGUOUS, IdentityResolutionStatus.UNRESOLVED}
            or tgt_actor.resolution_status in {IdentityResolutionStatus.AMBIGUOUS, IdentityResolutionStatus.UNRESOLVED}
        )

        # Strict Section 8 Verification Transition Rules
        if clm.verification_status == ClaimVerificationStatus.DISPUTED or clm.id in contradicted_claim_ids or (sup_n > 0 and con_n > 0):
            vstatus = RelationshipVerificationStatus.DISPUTED
            vexp = (
                f"Disputed: underlying Claim #{clm.id} is disputed or contradicted "
                f"({sup_n} supporting vs {con_n} contradicting independent cluster(s))."
            )
        elif clm.verification_status == ClaimVerificationStatus.REJECTED or (con_n > 0 and sup_n == 0):
            vstatus = RelationshipVerificationStatus.REJECTED
            vexp = f"Rejected: underlying Claim #{clm.id} is contradicted without supporting evidence."
        elif clm.modality == ClaimModality.ALLEGATION:
            vstatus = RelationshipVerificationStatus.ALLEGED
            vexp = (
                f"Alleged: Claim #{clm.id} has ALLEGATION modality ('{clm.predicate}'); "
                "an allegation is not treated as a verified relationship."
            )
        elif clm.modality in {ClaimModality.INTENTION, ClaimModality.POSSIBILITY, ClaimModality.DENIAL, ClaimModality.UNKNOWN}:
            vstatus = RelationshipVerificationStatus.UNVERIFIED
            vexp = (
                f"Unverified: Claim #{clm.id} has {clm.modality} modality; "
                "announced intentions, possibilities, or denials do not establish an executed relationship."
            )
        elif clm.era_classification == "HISTORICAL":
            if clm.verification_status == ClaimVerificationStatus.SUPPORTED and sup_n >= 1:
                vstatus = RelationshipVerificationStatus.HISTORICALLY_DOCUMENTED
                vexp = (
                    f"Historically documented (period: {clm.event_date_text}) via curated Track A evidence; "
                    "does not imply an active modern relationship."
                )
            else:
                vstatus = RelationshipVerificationStatus.INSUFFICIENT_EVIDENCE
                vexp = "Insufficient curated historical evidence to document this historical relationship."
        elif sup_n == 0 or clm.verification_status in {ClaimVerificationStatus.INSUFFICIENT_EVIDENCE, ClaimVerificationStatus.UNVERIFIED}:
            vstatus = RelationshipVerificationStatus.INSUFFICIENT_EVIDENCE
            vexp = f"Insufficient evidence: Claim #{clm.id} lacks independent supporting evidence."
        elif has_ambig_actor:
            vstatus = RelationshipVerificationStatus.UNVERIFIED
            vexp = (
                f"Unverified: one or both endpoints ({src_actor.resolution_status}, {tgt_actor.resolution_status}) "
                "have ambiguous/unresolved identity."
            )
        elif clm.verification_status == ClaimVerificationStatus.SUPPORTED and sup_n >= 2:
            vstatus = RelationshipVerificationStatus.VERIFIED
            vexp = (
                f"Verified for period '{clm.event_date_text}': supported by {sup_n} independent source cluster(s) "
                f"with 0 contradictions via Claim #{clm.id}."
            )
        else:
            vstatus = RelationshipVerificationStatus.PARTIALLY_SUPPORTED
            vexp = (
                f"Partially supported for period '{clm.event_date_text}': {sup_n} independent supporting cluster(s) "
                f"via Claim #{clm.id} (awaiting independent multi-source corroboration)."
            )

        rkey = _make_rel_key(src_actor.candidate_key, tgt_actor.candidate_key, clm.predicate, clm.id)
        obj, _ = VerifiedRelationshipCandidate.objects.update_or_create(
            investigation=investigation,
            rel_candidate_key=rkey,
            defaults={
                "source_actor": src_actor,
                "target_actor": tgt_actor,
                "original_predicate": clm.predicate[:255],
                "normalized_relationship_type": norm_type,
                "direction": direction,
                "claim": clm,
                "original_claim_text": clm.claim_text,
                "evidence_ids": sorted(ev_ids),
                "attribution": clm.attribution[:255],
                "modality": clm.modality,
                "era_classification": clm.era_classification,
                "event_start_text": clm.event_date_text or "UNKNOWN",
                "event_end_text": clm.event_date_text or "UNKNOWN",
                "event_date_precision": clm.event_date_precision or "UNKNOWN",
                "geographic_context": list(clm.geographic_context or []),
                "source_record_count": len(ev_ids),
                "independent_cluster_count": len(all_clusters),
                "supporting_cluster_count": sup_n,
                "contradicting_cluster_count": con_n,
                "unknown_independence_count": len(unk_indep),
                "verification_status": vstatus,
                "verification_explanation": vexp,
                "verification_method": "deterministic_a6_rel_verifier",
                "verified_at": now,
            },
        )
        persisted.append(obj)
        status_counts[vstatus] += 1

    return persisted, {
        "total_relationship_candidates": len(persisted),
        "by_verification_status": dict(status_counts),
    }


def run_actor_and_relationship_verification_pipeline(
    investigation: ConflictInvestigation,
) -> dict[str, Any]:
    """
    Execute complete Phase A6 pipeline (PostgreSQL-only gated boundary; zero Neo4j writes):
    Phase A5 Claims -> A6A Dynamic Actor Discovery/Resolution/Relevance
    -> A6B Claim-Derived Relationship Extraction & Verification.
    """
    from conflict_corridor.services.actor_relevance_engine import discover_and_classify_actors

    actors, actor_diag = discover_and_classify_actors(investigation)
    rels, rel_diag = extract_and_verify_relationships(investigation, actors)
    return {
        "actor_candidates_count": actor_diag["total_candidates"],
        "actors_by_relevance": actor_diag["by_relevance_category"],
        "relationship_candidates_count": rel_diag["total_relationship_candidates"],
        "relationships_by_status": rel_diag["by_verification_status"],
        "neo4j_writes_performed": 0,
    }
