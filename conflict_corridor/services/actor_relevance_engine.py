"""
Phase A6A — Dynamic Actor Discovery, Identity Resolution & Relevance Engine.

Strict epistemic & integrity rules:
- ZERO hardcoded expected actor lists, country whitelists, or conflict participants.
- User-supplied starting countries (2..10) are retained unconditionally as CORE_PARTICIPANT.
- All additional actors are discovered dynamically from InvestigationClaim and
  EvidenceRecord text and classified using structural linguistic cues + read-only
  canonical Territory / HistoricalEntityAlias registries.
- Never merges distinct institutional/military/political actors into a country.
- Never fuzzy-merges similar names (e.g. Niger vs Nigeria) or resolves ambiguous names.
- Never treats article mention counts or co-occurrence as relevance.
- Historical-only actors remain CONTEXTUAL_ACTOR, never modern CORE_PARTICIPANT.
"""
from __future__ import annotations

import hashlib
import re
from collections import defaultdict
from typing import Any

from conflict_corridor.models import (
    ActorCandidate,
    ActorOrigin,
    ActorRelevanceCategory,
    CandidateEntityType,
    ClaimModality,
    ClaimVerificationStatus,
    ConflictInvestigation,
    EvidenceStance,
    IdentityResolutionStatus,
    InvestigationClaim,
)
from entities.models import HistoricalEntityAlias, Territory

# Structural linguistic category cues (entity categories ONLY — zero actor names!)
_GOV_CUES = re.compile(r"\b(ministry|government|parliament|senate|congress|cabinet|administration|presidency|foreign\s+affairs|state\s+department|embassy|chancellery)\b", re.IGNORECASE)
_MIL_CUES = re.compile(r"\b(army|navy|air\s+force|military|armed\s+forces|defense\s+forces|brigade|battalion|regiment|command|fleet|troops|border\s+units)\b", re.IGNORECASE)
_ARMED_CUES = re.compile(r"\b(militia|rebels|insurgents|fighters|paramilitary|armed\s+group|guerrilla|separatists|mercenary|faction)\b", re.IGNORECASE)
_IGO_CUES = re.compile(r"\b(united\s+nations|security\s+council|international|organization|alliance|treaty\s+organization|union|coalition\s+council|commission|tribunal|agency)\b", re.IGNORECASE)
_POL_CUES = re.compile(r"\b(party|front|political\s+bloc|movement|congress\s+party|federation\s+council)\b", re.IGNORECASE)
_OFFICIAL_CUES = re.compile(r"\b(president|prime\s+minister|minister|general|ambassador|envoy|spokesperson|chancellor|secretary|leader)\b", re.IGNORECASE)
_NONSTATE_CUES = re.compile(r"\b(corp|corporation|inc|ltd|company|bank|energy\s+firm|foundation|institute|ngo|committee|group)\b", re.IGNORECASE)

# Ambiguous geographic/entity terms that require explicit disambiguation context
_AMBIGUOUS_SINGLE_TOKENS = frozenset({
    "georgia", "jordan", "korea", "congo", "guinea", "china", "turkey", "niger",
    "union", "council", "ministry", "government", "forces", "officials", "delegates",
})

_NON_ACTOR_NOISE = frozenset({
    "reuters", "associated press", "bbc", "al jazeera", "afp", "cnn", "gdelt",
    "wire desk", "news desk", "unspecified actor", "reporters", "analysts",
    "sunny", "weather", "festival", "music", "trade notice", "commercial",
})

# Predicates indicating direct conflict / external / diplomatic roles
_CORE_MIL_PREDS = frozenset({"conducted military strike", "conducted armed attack", "occupied or seized"})
_EXT_SUPPORT_PREDS = frozenset({"provided material support", "imposed sanctions on", "imposed restriction on", "announced support"})
_DIPLOMATIC_PREDS = frozenset({"engaged in negotiations", "mediated", "condemned", "issued warning regarding"})


def _clean_name(raw: str | None) -> str:
    s = re.sub(r"\s+", " ", str(raw or "")).strip(" ,.;:-–—\"'()[]")
    return s[:240]


def _make_candidate_key(norm_name: str, entity_type: str) -> str:
    seed = f"{norm_name.lower()}|{entity_type.lower()}"
    return "ac_" + hashlib.sha256(seed.encode("utf-8")).hexdigest()[:16]


def classify_entity_type(name: str, territory_lookup: dict[str, Territory]) -> str:
    """Dynamically classify an entity's category using structural linguistic cues & Territory registry."""
    low = name.lower().strip()
    # Check institutional/military/political modifiers FIRST so "Country X Ministry" is NOT classified as COUNTRY!
    if _MIL_CUES.search(low):
        return CandidateEntityType.MILITARY_ORG
    if _ARMED_CUES.search(low):
        return CandidateEntityType.ARMED_GROUP
    if _GOV_CUES.search(low):
        return CandidateEntityType.GOVERNMENT_INSTITUTION
    if _IGO_CUES.search(low):
        return CandidateEntityType.INTERNATIONAL_ORG
    if _POL_CUES.search(low):
        return CandidateEntityType.POLITICAL_ORG
    if _OFFICIAL_CUES.search(low):
        return CandidateEntityType.PUBLIC_OFFICIAL
    if _NONSTATE_CUES.search(low):
        return CandidateEntityType.NON_STATE_ORG
    if low in territory_lookup:
        return CandidateEntityType.COUNTRY
    return CandidateEntityType.OTHER


def resolve_actor_identity(
    original_name: str,
    entity_type: str,
    mention_context: str,
    territory_lookup: dict[str, Territory],
    alias_lookup: dict[str, list[dict[str, Any]]],
) -> dict[str, Any]:
    """
    Evidence-based entity identity resolution.
    Never fuzzy-merges similar names and never forces modern non-state actors
    into the Track A historical registry.
    """
    clean = _clean_name(original_name)
    low = clean.lower()

    # Institutional/military/armed/official entities stay distinct from sovereign countries
    if entity_type in {
        CandidateEntityType.GOVERNMENT_INSTITUTION,
        CandidateEntityType.MILITARY_ORG,
        CandidateEntityType.ARMED_GROUP,
        CandidateEntityType.POLITICAL_ORG,
        CandidateEntityType.NON_STATE_ORG,
        CandidateEntityType.PUBLIC_OFFICIAL,
        CandidateEntityType.INTERNATIONAL_ORG,
    }:
        if low in _AMBIGUOUS_SINGLE_TOKENS or len(clean.split()) == 1 and low in {"ministry", "army", "party", "forces", "council"}:
            return {
                "normalized_name": clean,
                "resolution_status": IdentityResolutionStatus.AMBIGUOUS,
                "resolved_iso3": "",
                "resolved_canonical_id": "",
                "resolution_method": "generic_institutional_ambiguity_guard",
                "resolution_explanation": f"'{clean}' is too generic/ambiguous to resolve to a unique organization without disambiguating context.",
                "aliases_matched": [],
            }
        return {
            "normalized_name": clean,
            "resolution_status": IdentityResolutionStatus.CONTEXTUALLY_SUPPORTED,
            "resolved_iso3": "",
            "resolved_canonical_id": "",
            "resolution_method": "dynamic_structural_entity_preservation",
            "resolution_explanation": f"Preserved dynamically as {entity_type} distinct from sovereign state records.",
            "aliases_matched": [],
        }

    # Ambiguity check for known ambiguous geographic names (e.g., "Georgia" in US-state context)
    if low == "georgia" and re.search(r"\b(atlanta|u\.?s\.?\s+state|governor|county|senator)\b", mention_context or "", re.IGNORECASE):
        return {
            "normalized_name": clean,
            "resolution_status": IdentityResolutionStatus.AMBIGUOUS,
            "resolved_iso3": "",
            "resolved_canonical_id": "",
            "resolution_method": "ambiguous_toponym_guard",
            "resolution_explanation": "Context suggests sub-national US state rather than sovereign Republic of Georgia; held as AMBIGUOUS.",
            "aliases_matched": [],
        }
    if low == "korea":
        return {
            "normalized_name": clean,
            "resolution_status": IdentityResolutionStatus.AMBIGUOUS,
            "resolved_iso3": "",
            "resolved_canonical_id": "",
            "resolution_method": "ambiguous_sovereign_guard",
            "resolution_explanation": "'Korea' is ambiguous between North Korea (PRK) and South Korea (KOR); not merged.",
            "aliases_matched": [],
        }

    # Exact canonical Territory match (name or ISO3)
    if low in territory_lookup:
        terr = territory_lookup[low]
        return {
            "normalized_name": terr.name,
            "resolution_status": IdentityResolutionStatus.EXACT_MATCH,
            "resolved_iso3": terr.iso3.upper(),
            "resolved_canonical_id": "",
            "resolution_method": "canonical_territory_exact_match",
            "resolution_explanation": f"Exact match to canonical Territory '{terr.name}' ({terr.iso3.upper()}).",
            "aliases_matched": [clean] if clean.lower() != terr.name.lower() else [],
        }

    # Read-only curated HistoricalEntityAlias lookup (respecting is_ambiguous!)
    alias_hits = alias_lookup.get(low) or []
    if alias_hits:
        non_ambig = [a for a in alias_hits if not a["is_ambiguous"]]
        distinct_cids = {a["canonical_id"] for a in non_ambig}
        if len(distinct_cids) == 1:
            hit = non_ambig[0]
            return {
                "normalized_name": hit["primary_name"],
                "resolution_status": IdentityResolutionStatus.KNOWN_ALIAS,
                "resolved_iso3": "",
                "resolved_canonical_id": hit["canonical_id"],
                "resolution_method": "curated_historical_alias_readonly",
                "resolution_explanation": f"Matched non-ambiguous curated alias '{clean}' -> '{hit['primary_name']}' ({hit['canonical_id']}).",
                "aliases_matched": [clean],
            }
        return {
            "normalized_name": clean,
            "resolution_status": IdentityResolutionStatus.AMBIGUOUS,
            "resolved_iso3": "",
            "resolved_canonical_id": "",
            "resolution_method": "ambiguous_alias_collision",
            "resolution_explanation": f"Alias '{clean}' is flagged ambiguous or maps to multiple canonical entities; held as AMBIGUOUS.",
            "aliases_matched": [a["primary_name"] for a in alias_hits[:4]],
        }

    return {
        "normalized_name": clean,
        "resolution_status": IdentityResolutionStatus.UNRESOLVED,
        "resolved_iso3": "",
        "resolved_canonical_id": "",
        "resolution_method": "unmatched_candidate_retained",
        "resolution_explanation": f"No canonical identity match for '{clean}'; retained separately as UNRESOLVED.",
        "aliases_matched": [],
    }


def _build_lookup_tables():
    terr_lookup: dict[str, Territory] = {}
    for t in Territory.objects.all().only("id", "iso3", "iso2", "name"):
        terr_lookup[t.name.lower()] = t
        if t.iso3:
            terr_lookup[t.iso3.lower()] = t
        # Safe algorithmic short form (same rule as Phase A3 query planner)
        short = re.sub(r",?\s*(Islamic Republic of|Republic of|Federation)$", "", t.name, flags=re.IGNORECASE).strip(" ,")
        if short and len(short) >= 4 and short.lower() not in terr_lookup:
            terr_lookup[short.lower()] = t
        if t.name.lower() == "russian federation":
            terr_lookup["russia"] = t

    alias_lookup: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for al in HistoricalEntityAlias.objects.select_related("entity").all():
        alias_lookup[al.alias_name.lower()].append(
            {
                "canonical_id": al.entity.canonical_id,
                "primary_name": al.entity.primary_name,
                "is_ambiguous": bool(al.is_ambiguous),
            }
        )
    return terr_lookup, alias_lookup


def discover_and_classify_actors(
    investigation: ConflictInvestigation,
) -> tuple[list[ActorCandidate], dict[str, Any]]:
    """
    Execute Phase A6A:
    1. Retain all user-provided starting countries as CORE_PARTICIPANT.
    2. Dynamically extract candidate entities from Phase A5 InvestigationClaims.
    3. Resolve identities without fuzzy merging or fake canonical IDs.
    4. Classify qualitative relevance strictly from verified/linked claim roles & evidence.
    """
    terr_lookup, alias_lookup = _build_lookup_tables()
    claims = list(
        investigation.claims.prefetch_related("evidence_links__evidence").select_related("primary_evidence")
    )

    # Accumulator keyed by candidate_key
    acc: dict[str, dict[str, Any]] = {}

    # 1. Seed mandatory user-provided starting countries (never dropped by relevance filtering!)
    for c in investigation.countries.filter(origin=ActorOrigin.USER_PROVIDED):
        iso = c.iso3.upper()
        terr = terr_lookup.get(iso.lower())
        norm_name = terr.name if terr else c.name
        ckey = _make_candidate_key(norm_name, CandidateEntityType.COUNTRY)
        acc[ckey] = {
            "original_name": c.name,
            "normalized_name": norm_name,
            "entity_type": CandidateEntityType.COUNTRY,
            "is_starting_country": True,
            "resolution": {
                "normalized_name": norm_name,
                "resolution_status": IdentityResolutionStatus.EXACT_MATCH,
                "resolved_iso3": iso,
                "resolved_canonical_id": "",
                "resolution_method": "user_provided_starting_country",
                "resolution_explanation": f"Mandatory starting country supplied by user ({iso}).",
                "aliases_matched": [],
            },
            "claims": [],
            "mention_contexts": [],
            "direct_role_claims": [],
            "mention_only_claims": [],
        }

    # 2. Dynamically extract candidates from InvestigationClaim subject, object_entity, extracted_actor_candidates
    for clm in claims:
        raw_names: list[tuple[str, bool]] = []
        if clm.subject and clm.subject.strip():
            raw_names.append((clm.subject.strip(), True))
        if clm.object_entity and clm.object_entity.strip():
            raw_names.append((clm.object_entity.strip(), True))
        for cand in (clm.extracted_actor_candidates or []):
            if cand and str(cand).strip():
                raw_names.append((str(cand).strip(), False))

        seen_in_claim: set[str] = set()
        for raw_name, is_svo_slot in raw_names:
            cleaned = _clean_name(raw_name)
            low = cleaned.lower()
            if len(cleaned) < 3 or low in _NON_ACTOR_NOISE:
                continue
            # Avoid extracting entire clauses (> 5 words) as a single entity name
            if len(cleaned.split()) > 5:
                continue

            etype = classify_entity_type(cleaned, terr_lookup)
            res = resolve_actor_identity(cleaned, etype, clm.claim_text, terr_lookup, alias_lookup)
            norm_name = res["normalized_name"]
            ckey = _make_candidate_key(norm_name, etype)
            if ckey in seen_in_claim:
                continue
            seen_in_claim.add(ckey)

            slot = acc.get(ckey)
            if slot is None:
                slot = {
                    "original_name": cleaned,
                    "normalized_name": norm_name,
                    "entity_type": etype,
                    "is_starting_country": False,
                    "resolution": res,
                    "claims": [],
                    "mention_contexts": [],
                    "direct_role_claims": [],
                    "mention_only_claims": [],
                }
                acc[ckey] = slot

            slot["claims"].append(clm)
            if len(slot["mention_contexts"]) < 3:
                slot["mention_contexts"].append(clm.claim_text[:220])
            if is_svo_slot and clm.predicate != "reported statement or event":
                slot["direct_role_claims"].append(clm)
            else:
                slot["mention_only_claims"].append(clm)

    # 3. Classify relevance & persist ActorCandidate rows
    persisted: list[ActorCandidate] = []
    category_counts: dict[str, int] = defaultdict(int)

    for ckey, slot in acc.items():
        clm_list: list[InvestigationClaim] = slot["claims"]
        direct_claims: list[InvestigationClaim] = slot["direct_role_claims"]

        sup_ev_ids: set[int] = set()
        con_ev_ids: set[int] = set()
        all_ev_ids: set[int] = set()
        sup_clusters: set[str] = set()
        con_clusters: set[str] = set()
        all_clusters: set[str] = set()
        unk_indep_ev: set[int] = set()

        documented_roles: list[dict[str, Any]] = []
        temporal_ctx: set[str] = set()

        modern_direct_claims = []
        hist_only_claims = []
        substantive_direct_claims = []

        for clm in clm_list:
            if clm.event_date_text and clm.event_date_text != "UNKNOWN":
                temporal_ctx.add(clm.event_date_text)
            for lk in clm.evidence_links.all():
                ev = lk.evidence
                all_ev_ids.add(ev.id)
                cid = ev.syndication_cluster_id or f"cl_{ev.id}"
                if ev.syndication_status == "INDEPENDENCE_UNDETERMINED":
                    unk_indep_ev.add(ev.id)
                if ev.counts_as_independent_corroboration:
                    all_clusters.add(cid)
                    if lk.stance == EvidenceStance.SUPPORTS:
                        sup_ev_ids.add(ev.id)
                        sup_clusters.add(cid)
                    elif lk.stance == EvidenceStance.CONTRADICTS:
                        con_ev_ids.add(ev.id)
                        con_clusters.add(cid)

        for clm in direct_claims:
            documented_roles.append(
                {
                    "role": clm.predicate,
                    "modality": clm.modality,
                    "period": clm.event_date_text,
                    "era": clm.era_classification,
                    "claim_id": clm.id,
                    "claim_status": clm.verification_status,
                }
            )
            if clm.era_classification == "HISTORICAL":
                hist_only_claims.append(clm)
            else:
                modern_direct_claims.append(clm)
                if clm.verification_status in {
                    ClaimVerificationStatus.SUPPORTED,
                    ClaimVerificationStatus.PARTIALLY_SUPPORTED,
                } and clm.modality not in {ClaimModality.ALLEGATION, ClaimModality.POSSIBILITY}:
                    substantive_direct_claims.append(clm)

        res = slot["resolution"]
        res_status = res["resolution_status"]

        # Deterministic qualitative relevance rules (Section 5 — NO numerical importance scores!)
        if slot["is_starting_country"]:
            rel_cat = ActorRelevanceCategory.CORE_PARTICIPANT
            rel_exp = "User-provided starting country retained as CORE_PARTICIPANT."
        elif res_status in {IdentityResolutionStatus.AMBIGUOUS, IdentityResolutionStatus.UNRESOLVED} and not substantive_direct_claims:
            rel_cat = ActorRelevanceCategory.UNVERIFIED_CANDIDATE
            rel_exp = f"Identity status is {res_status}; held as UNVERIFIED_CANDIDATE until disambiguated and corroborated."
        elif not sup_clusters and not con_clusters:
            rel_cat = ActorRelevanceCategory.INSUFFICIENT_EVIDENCE
            rel_exp = "Zero independent supporting or contradicting evidence clusters; abstaining as INSUFFICIENT_EVIDENCE."
        elif hist_only_claims and not modern_direct_claims:
            rel_cat = ActorRelevanceCategory.CONTEXTUAL_ACTOR
            rel_exp = "Documented exclusively in historical background claims (no current modern role); classified as CONTEXTUAL_ACTOR."
        elif not direct_claims:
            rel_cat = ActorRelevanceCategory.MENTION_ONLY
            rel_exp = "Appears only as an extracted mention without an attributed direct conflict/diplomatic action; classified as MENTION_ONLY."
        elif not substantive_direct_claims:
            rel_cat = ActorRelevanceCategory.UNVERIFIED_CANDIDATE
            rel_exp = "Referenced only in unverified, disputed, or allegation-modality claims; held as UNVERIFIED_CANDIDATE."
        else:
            preds = {c.predicate for c in substantive_direct_claims}
            if preds & _CORE_MIL_PREDS and len(sup_clusters) >= 2:
                rel_cat = ActorRelevanceCategory.CORE_PARTICIPANT
                rel_exp = f"Direct military/operational participation corroborated across {len(sup_clusters)} independent cluster(s)."
            elif preds & _EXT_SUPPORT_PREDS:
                rel_cat = ActorRelevanceCategory.DIRECT_EXTERNAL_ACTOR
                rel_exp = f"Direct material support, sanctions, or policy action documented across {len(sup_clusters)} independent cluster(s)."
            elif preds & _DIPLOMATIC_PREDS:
                rel_cat = ActorRelevanceCategory.DIPLOMATIC_OR_MEDIATING_ACTOR
                rel_exp = f"Diplomatic, negotiation, or mediation role documented across {len(sup_clusters)} independent cluster(s)."
            elif len(sup_clusters) >= 1:
                rel_cat = ActorRelevanceCategory.INDIRECT_EXTERNAL_ACTOR
                rel_exp = f"Documented indirect/secondary involvement in {len(substantive_direct_claims)} claim(s)."
            else:
                rel_cat = ActorRelevanceCategory.INSUFFICIENT_EVIDENCE
                rel_exp = "Insufficient evidence to assign an active role."

        obj, _ = ActorCandidate.objects.update_or_create(
            investigation=investigation,
            candidate_key=ckey,
            defaults={
                "original_name": slot["original_name"],
                "normalized_name": slot["normalized_name"],
                "entity_type": slot["entity_type"],
                "is_starting_country": slot["is_starting_country"],
                "resolution_status": res_status,
                "resolved_iso3": res["resolved_iso3"],
                "resolved_canonical_id": res["resolved_canonical_id"],
                "resolution_method": res["resolution_method"],
                "resolution_explanation": res["resolution_explanation"],
                "aliases_matched": res["aliases_matched"],
                "relevance_category": rel_cat,
                "documented_roles": documented_roles[:20],
                "temporal_context": sorted(temporal_ctx)[:15],
                "relevance_explanation": rel_exp,
                "classification_method": "deterministic_a6_relevance",
                "supporting_claim_ids": sorted({c.id for c in clm_list}),
                "supporting_evidence_ids": sorted(sup_ev_ids),
                "contradicting_evidence_ids": sorted(con_ev_ids),
                "mention_context": " | ".join(slot["mention_contexts"])[:700],
                "source_record_count": len(all_ev_ids),
                "independent_cluster_count": len(all_clusters),
                "supporting_cluster_count": len(sup_clusters),
                "contradicting_cluster_count": len(con_clusters),
                "unknown_independence_count": len(unk_indep_ev),
                "extraction_method": "dynamic_claim_actor_discovery",
            },
        )
        persisted.append(obj)
        category_counts[rel_cat] += 1

    return persisted, {
        "total_candidates": len(persisted),
        "by_relevance_category": dict(category_counts),
    }
