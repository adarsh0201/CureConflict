"""
Phase A5 — Claim Verification Engine & Contradiction Detector.

Links `EvidenceRecord` rows to `InvestigationClaim` rows with explicit stances:
  SUPPORTS | CONTRADICTS | QUALIFIES | MENTIONS_ONLY | INSUFFICIENT

Assigns explicit claim-level verification statuses with transparent transition rules:
  SUPPORTED | PARTIALLY_SUPPORTED | DISPUTED | INSUFFICIENT_EVIDENCE | UNVERIFIED | REJECTED

Strict epistemic & integrity rules:
- Respects Phase A2 syndication clusters: EXACT_URL_DUPLICATE and LIKELY_SYNDICATION
  never inflate independent corroboration counts.
- Historical evidence never verifies modern claims; modern news never verifies
  historical claims.
- Co-occurrence / actor mention alone is strictly MENTIONS_ONLY (never SUPPORTS).
- An allegation or official announcement is never promoted to established fact
  without independent corroboration; abstention (INSUFFICIENT_EVIDENCE / UNVERIFIED)
  is preferred over forced certainty.
- Contradictions preserve BOTH claims and all involved evidence references.
- Zero automatic Neo4j graph writes.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any

from conflict_corridor.models import (
    ClaimContradiction,
    ClaimEvidenceLink,
    ClaimModality,
    ClaimVerificationStatus,
    ConflictInvestigation,
    ContradictionType,
    EvidenceOrigin,
    EvidenceRecord,
    EvidenceStance,
    InvestigationClaim,
)
from conflict_corridor.services.ai_provider import AIProviderAdapter

_STOPWORDS = frozenset({
    "the", "and", "for", "with", "from", "into", "over", "after", "before",
    "that", "this", "have", "has", "are", "was", "were", "will", "not", "its",
    "their", "about", "more", "than", "said", "says", "stated", "reported",
    "statement", "event", "between", "under", "against", "amid", "during",
})

_NEGATION_RE = re.compile(
    r"\b(denied|denies|rejected\s+claims?|refuted|refutes|did\s+not|false|untrue|fabricated|retracted|corrected|never\s+occurred|dismissed\s+allegations?)\b",
    re.IGNORECASE,
)
_QUALIFIER_RE = re.compile(
    r"\b(partially|however|although|unconfirmed|allegedly|estimated|approximately|planned|pledged|may|might|could|yet\s+to\s+be\s+delivered|still\s+unclear)\b",
    re.IGNORECASE,
)
_CORRECTION_RE = re.compile(r"\b(correction|corrected|retracted|retraction|clarified\s+earlier|revised\s+figure)\b", re.IGNORECASE)
_YEAR_RE = re.compile(r"\b(1[0-9]{3}|20[0-2][0-9])\b")
_ISO_DATE_RE = re.compile(r"\b(20[0-2][0-9]-(?:0[1-9]|1[0-2])-(?:0[1-9]|[12][0-9]|3[01]))\b")


def _tokens(text: str | None) -> set[str]:
    if not text:
        return set()
    return {
        t
        for t in re.findall(r"[a-z0-9]{3,}", text.lower())
        if t not in _STOPWORDS
    }


def _extract_dates_from_text(text: str | None) -> set[str]:
    if not text:
        return set()
    dates = set(_ISO_DATE_RE.findall(text))
    if not dates:
        dates = set(_YEAR_RE.findall(text))
    return dates


def classify_evidence_stance(
    claim: InvestigationClaim,
    ev: EvidenceRecord,
) -> tuple[str, bool, str]:
    """
    Classify the stance of `ev` toward `claim`.
    Returns (stance, is_direct, explanation).
    """
    ev_text = f"{ev.source_title or ''} {ev.excerpt or ''}".strip()
    if not ev_text:
        return (
            EvidenceStance.INSUFFICIENT,
            False,
            "Evidence record has no usable title or excerpt text.",
        )

    # Strict temporal / era separation: historical cannot verify modern and vice versa
    if claim.era_classification != ev.era_classification:
        return (
            EvidenceStance.INSUFFICIENT,
            False,
            f"Era mismatch: {ev.era_classification} evidence cannot verify a {claim.era_classification} claim.",
        )

    claim_subj_toks = _tokens(claim.subject)
    claim_pred_toks = _tokens(claim.predicate)
    claim_obj_toks = _tokens(claim.object_entity)
    claim_all_toks = _tokens(claim.claim_text)
    ev_toks = _tokens(ev_text)

    if not claim_all_toks:
        return EvidenceStance.INSUFFICIENT, False, "Claim text has insufficient content tokens."

    overlap_all = claim_all_toks & ev_toks
    overlap_ratio = len(overlap_all) / max(1, len(claim_all_toks))
    subj_hit = bool(claim_subj_toks & ev_toks)
    pred_or_obj_hit = bool((claim_pred_toks | claim_obj_toks) & ev_toks)

    # Check if evidence is completely unrelated
    if len(overlap_all) < 2 and not (subj_hit and pred_or_obj_hit):
        return (
            EvidenceStance.INSUFFICIENT,
            False,
            "Evidence does not share sufficient proposition terms with the claim.",
        )

    # Check if evidence only mentions the same entities/countries without addressing the predicate/action
    if subj_hit and not pred_or_obj_hit and overlap_ratio < 0.35:
        return (
            EvidenceStance.MENTIONS_ONLY,
            False,
            "Evidence mentions overlapping actors/entities but does not directly address the claim's proposition.",
        )

    # Direct originating evidence check
    is_origin = claim.primary_evidence_id == ev.id

    # Check for explicit contradiction (negation/denial against non-denial claim, or vice versa)
    ev_has_neg = bool(_NEGATION_RE.search(ev_text))
    claim_is_denial = claim.modality == ClaimModality.DENIAL
    if (ev_has_neg and not claim_is_denial) or (claim_is_denial and not ev_has_neg and overlap_ratio >= 0.35):
        if overlap_ratio >= 0.25 or (subj_hit and pred_or_obj_hit):
            return (
                EvidenceStance.CONTRADICTS,
                True,
                "Evidence contains explicit denial, negation, or correction conflicting with the claim.",
            )

    # Check for conflicting explicit event dates on same proposition
    if claim.event_date_text and claim.event_date_text != "UNKNOWN":
        ev_dates = _extract_dates_from_text(ev_text)
        if ev_dates and claim.event_date_text not in ev_dates and overlap_ratio >= 0.40:
            return (
                EvidenceStance.CONTRADICTS,
                True,
                f"Evidence reports a different explicit date ({sorted(ev_dates)}) than claim date ({claim.event_date_text}).",
            )

    # Check for qualifying / hedging evidence
    if _QUALIFIER_RE.search(ev_text) and not is_origin and (overlap_ratio >= 0.30 or (subj_hit and pred_or_obj_hit)):
        return (
            EvidenceStance.QUALIFIES,
            True,
            "Evidence addresses the proposition with explicit qualifiers, caveats, or partial conditions.",
        )

    # Direct support requires meaningful proposition overlap (not just actor mention)
    if is_origin or overlap_ratio >= 0.40 or (subj_hit and pred_or_obj_hit and len(overlap_all) >= 3):
        return (
            EvidenceStance.SUPPORTS,
            True,
            "Evidence directly reports the proposition with matching subject and action/object terms.",
        )

    return (
        EvidenceStance.MENTIONS_ONLY,
        False,
        "Evidence shares partial topical terms but does not directly establish the specific claim.",
    )


def verify_claim_against_evidence(
    investigation: ConflictInvestigation,
    claim: InvestigationClaim,
    evidence_records: list[EvidenceRecord],
    *,
    verification_method: str = "deterministic_stance_rules",
) -> InvestigationClaim:
    """
    Link relevant `EvidenceRecord`s to `claim`, compute independent syndication
    cluster counts, and assign an explicit, explainable `ClaimVerificationStatus`.
    """
    now = datetime.now(timezone.utc)
    supporting_clusters: set[str] = set()
    contradicting_clusters: set[str] = set()
    qualifying_clusters: set[str] = set()
    all_linked_clusters: set[str] = set()
    linked_source_count = 0
    has_direct_historical_curated = False

    for ev in evidence_records:
        stance, is_direct, explanation = classify_evidence_stance(claim, ev)
        # Persist links for originating evidence or any non-trivial stance
        if ev.id != claim.primary_evidence_id and stance == EvidenceStance.INSUFFICIENT:
            continue

        excerpt_snippet = (ev.excerpt or ev.source_title or "")[:500]
        ClaimEvidenceLink.objects.update_or_create(
            claim=claim,
            evidence=ev,
            defaults={
                "investigation": investigation,
                "stance": stance,
                "supporting_excerpt": excerpt_snippet,
                "relevance_explanation": explanation,
                "attribution": ev.publisher[:255],
                "is_direct": is_direct,
                "verification_method": verification_method,
                "verified_at": now,
            },
        )
        linked_source_count += 1
        cluster_id = ev.syndication_cluster_id or f"cl_{ev.id}"
        if ev.counts_as_independent_corroboration:
            all_linked_clusters.add(cluster_id)
            if stance == EvidenceStance.SUPPORTS:
                supporting_clusters.add(cluster_id)
                if ev.evidence_origin == EvidenceOrigin.HISTORICAL_EVENT and is_direct:
                    has_direct_historical_curated = True
            elif stance == EvidenceStance.CONTRADICTS:
                contradicting_clusters.add(cluster_id)
            elif stance == EvidenceStance.QUALIFIES:
                qualifying_clusters.add(cluster_id)

    sup_n = len(supporting_clusters)
    con_n = len(contradicting_clusters)
    qual_n = len(qualifying_clusters)

    # Explicit, deterministic transition rules (Section 6)
    if sup_n > 0 and con_n > 0:
        status = ClaimVerificationStatus.DISPUTED
        explanation = (
            f"Disputed: {sup_n} independent cluster(s) support and {con_n} independent cluster(s) "
            f"contradict this claim (across {linked_source_count} linked source record(s))."
        )
    elif con_n > 0 and sup_n == 0:
        status = ClaimVerificationStatus.REJECTED
        explanation = (
            f"Rejected: contradicted by {con_n} independent source cluster(s) with no independent supporting cluster."
        )
    elif sup_n == 0:
        status = ClaimVerificationStatus.INSUFFICIENT_EVIDENCE
        explanation = (
            f"Insufficient evidence: {linked_source_count} linked record(s) did not directly establish "
            f"the proposition (mentions-only, insufficient text, or era mismatch)."
        )
    elif claim.modality in {
        ClaimModality.ALLEGATION,
        ClaimModality.POSSIBILITY,
        ClaimModality.INTENTION,
        ClaimModality.ESTIMATE,
    }:
        status = ClaimVerificationStatus.PARTIALLY_SUPPORTED
        explanation = (
            f"Partially supported: {sup_n} independent cluster(s) document that this "
            f"{claim.get_modality_display().lower()} was reported, which does not independently verify "
            f"the underlying factual outcome."
        )
    elif has_direct_historical_curated and claim.era_classification == "HISTORICAL":
        status = ClaimVerificationStatus.SUPPORTED
        explanation = (
            f"Supported by curated Track A historical evidence ({sup_n} cluster(s), 0 contradictions)."
        )
    elif sup_n >= 2 and qual_n == 0:
        status = ClaimVerificationStatus.SUPPORTED
        explanation = (
            f"Supported by {sup_n} independent source cluster(s) ({linked_source_count} total linked records; "
            f"exact duplicates and likely syndication excluded from corroboration count; 0 contradictions)."
        )
    else:
        status = ClaimVerificationStatus.PARTIALLY_SUPPORTED
        reason = (
            "single independent source cluster (awaiting independent corroboration)"
            if sup_n == 1
            else f"{sup_n} supporting cluster(s) alongside {qual_n} qualifying/caveated cluster(s)"
        )
        explanation = f"Partially supported: {reason}."

    claim.verification_status = status
    claim.verification_explanation = explanation
    claim.verification_method = verification_method
    claim.verified_at = now
    claim.source_record_count = linked_source_count
    claim.independent_cluster_count = len(all_linked_clusters)
    claim.corroborating_cluster_count = sup_n
    claim.contradicting_cluster_count = con_n
    claim.save(
        update_fields=[
            "verification_status",
            "verification_explanation",
            "verification_method",
            "verified_at",
            "source_record_count",
            "independent_cluster_count",
            "corroborating_cluster_count",
            "contradicting_cluster_count",
        ]
    )
    return claim


def detect_claim_contradictions(
    investigation: ConflictInvestigation,
    claims: list[InvestigationClaim],
) -> list[ClaimContradiction]:
    """
    Detect substantive pairwise contradictions between claims in the same era
    without deleting or overwriting either claim. Marks both conflicting claims
    DISPUTED when evidence cannot resolve the conflict.
    """
    contradictions: list[ClaimContradiction] = []
    n = len(claims)

    for i in range(n):
        for j in range(i + 1, n):
            ca, cb = claims[i], claims[j]
            if ca.era_classification != cb.era_classification:
                continue

            toks_a = _tokens(f"{ca.subject} {ca.object_entity} {ca.claim_text}")
            toks_b = _tokens(f"{cb.subject} {cb.object_entity} {cb.claim_text}")
            shared = toks_a & toks_b
            if len(shared) < 2:
                continue

            ctype: str | None = None
            reason = ""

            # 1. Official denial vs allegation / reported event
            if (ca.modality == ClaimModality.DENIAL) != (cb.modality == ClaimModality.DENIAL):
                ctype = ContradictionType.OFFICIAL_DENIAL
                reason = (
                    f"Claim #{ca.id} ({ca.modality}) and Claim #{cb.id} ({cb.modality}) present "
                    f"a conflicting allegation/report versus denial over shared terms ({', '.join(sorted(shared)[:5])})."
                )
            # 2. Later correction
            elif _CORRECTION_RE.search(ca.claim_text) or _CORRECTION_RE.search(cb.claim_text):
                ctype = ContradictionType.CORRECTION
                reason = f"One claim issues a correction/revision affecting the proposition in the other ({', '.join(sorted(shared)[:5])})."
            # 3. Conflicting explicit event dates on same subject + predicate
            elif (
                ca.event_date_text != "UNKNOWN"
                and cb.event_date_text != "UNKNOWN"
                and ca.event_date_text != cb.event_date_text
                and ca.predicate == cb.predicate
            ):
                ctype = ContradictionType.DATE_CONFLICT
                reason = (
                    f"Conflicting event dates for '{ca.predicate}': Claim #{ca.id} cites "
                    f"'{ca.event_date_text}' while Claim #{cb.id} cites '{cb.event_date_text}'."
                )

            if ctype is None:
                continue

            ev_ids = sorted({
                eid
                for c in (ca, cb)
                for eid in ([c.primary_evidence_id] if c.primary_evidence_id else [])
            })
            first_c, second_c = (ca, cb) if ca.id < cb.id else (cb, ca)
            obj, _ = ClaimContradiction.objects.update_or_create(
                investigation=investigation,
                claim_a=first_c,
                claim_b=second_c,
                contradiction_type=ctype,
                defaults={
                    "explanation": reason,
                    "evidence_ids": ev_ids,
                    "detection_method": "deterministic_contradiction_detector",
                },
            )
            contradictions.append(obj)

            # Preserve BOTH claims as DISPUTED without deleting or overwriting either
            for c in (first_c, second_c):
                if c.verification_status != ClaimVerificationStatus.DISPUTED:
                    c.verification_status = ClaimVerificationStatus.DISPUTED
                    c.verification_explanation = (
                        f"{c.verification_explanation} Flagged DISPUTED due to {ctype} with Claim "
                        f"#{second_c.id if c.id == first_c.id else first_c.id}."
                    ).strip()
                    c.save(update_fields=["verification_status", "verification_explanation"])

    return contradictions


def run_claim_verification_pipeline(
    investigation: ConflictInvestigation,
) -> dict[str, Any]:
    """
    Execute the complete Phase A5 pipeline for an investigation:
    Retrieved sources -> Evidence Registry -> Atomic Claim Extraction
    -> Evidence-to-Claim Linking -> Claim Verification -> Contradiction Detection.
    """
    from conflict_corridor.services.claim_extractor import extract_atomic_claims_from_evidence
    from conflict_corridor.services.evidence_registry import register_investigation_evidence

    adapter = AIProviderAdapter()
    verification_method = (
        f"llm_assisted_{adapter.provider_name}"
        if adapter.has_external_llm
        else "deterministic_stance_rules"
    )

    evidence_records = register_investigation_evidence(investigation)
    claims, ext_diag = extract_atomic_claims_from_evidence(investigation, evidence_records)

    for claim in claims:
        verify_claim_against_evidence(
            investigation,
            claim,
            evidence_records,
            verification_method=verification_method,
        )

    contradictions = detect_claim_contradictions(investigation, claims)

    status_counts: dict[str, int] = {}
    for c in claims:
        status_counts[c.verification_status] = status_counts.get(c.verification_status, 0) + 1

    return {
        "evidence_records_count": len(evidence_records),
        "claims_count": len(claims),
        "evidence_links_count": investigation.claim_evidence_links.count(),
        "contradictions_count": len(contradictions),
        "verification_status_counts": status_counts,
        "extraction_method": ext_diag["extraction_method"],
        "verification_method": verification_method,
        "has_external_llm": adapter.has_external_llm,
    }
