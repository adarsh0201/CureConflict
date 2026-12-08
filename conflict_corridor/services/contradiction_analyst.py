"""
Phase A8.8 — Contradiction & Competing-Explanation Analyst.

Examines Phase A5 ClaimContradiction rows, disputed/alleged/denied claims,
and temporal/attribution divergences to preserve BOTH sides of every disagreement
and generate structured challenge questions — never forcing a single winner.
"""
from __future__ import annotations

import hashlib
from typing import Any

from conflict_corridor.models import (
    ClaimContradiction,
    ClaimModality,
    ClaimVerificationStatus,
    ConflictInvestigation,
    ContradictionAnalysisRecord,
    ContradictionCategory,
    ContradictionType,
)


def _map_contradiction_category(ctype: str) -> str:
    key = str(ctype or "").upper()
    mapping = {
        "DIRECT_CONFLICT": ContradictionCategory.DIRECT_CONTRADICTION,
        "DIRECT_CONTRADICTION": ContradictionCategory.DIRECT_CONTRADICTION,
        "OFFICIAL_DENIAL": ContradictionCategory.DIRECT_CONTRADICTION,
        "LATER_CORRECTION": ContradictionCategory.DIRECT_CONTRADICTION,
        "DATE_CONFLICT": ContradictionCategory.DIFFERENT_TEMPORAL_SCOPE,
        "DATE_DISAGREEMENT": ContradictionCategory.DIFFERENT_TEMPORAL_SCOPE,
        "ATTRIBUTION_CONFLICT": ContradictionCategory.DIFFERENT_ATTRIBUTION,
        "ATTRIBUTION_DISAGREEMENT": ContradictionCategory.DIFFERENT_ATTRIBUTION,
        "SCOPE_CONFLICT": ContradictionCategory.DIFFERENT_DEFINITIONS,
    }
    return mapping.get(key, ContradictionCategory.UNRESOLVED_DISAGREEMENT)


def _standard_challenge_questions(claim_text: str, category: str) -> list[str]:
    base = [
        "Is there an official denial or competing primary statement?",
        "Is there a later correction or retraction?",
        "Are multiple reports repeating the same original wire or syndicated source?",
        "Do the competing reports refer to the exact same event and date?",
    ]
    if category == ContradictionCategory.DIFFERENT_ATTRIBUTION:
        base.append("Is the disagreement about responsibility/attribution rather than whether the event occurred?")
    elif category == ContradictionCategory.DIFFERENT_TEMPORAL_SCOPE:
        base.append("Do the sources conflate publication dates with event occurrence dates or distinct periods?")
    else:
        base.append("Is the underlying claim an unverified allegation rather than an established fact?")
    return base


def analyze_contradictions(investigation: ConflictInvestigation) -> list[ContradictionAnalysisRecord]:
    """
    Analyze all ClaimContradiction rows and disputed/alleged/denied claims for
    `investigation`, persisting structured ContradictionAnalysisRecord entries.
    """
    records: list[ContradictionAnalysisRecord] = []

    # 1. Analyze explicit Phase A5 ClaimContradiction pairs
    for ct in investigation.claim_contradictions.select_related("claim_a", "claim_b").all():
        cat = _map_contradiction_category(ct.contradiction_type)
        key = "ca_" + hashlib.sha256(f"ct|{ct.id}|{ct.claim_a_id}|{ct.claim_b_id}".encode("utf-8")).hexdigest()[:16]
        claim_ids = [ct.claim_a_id] + ([ct.claim_b_id] if ct.claim_b_id else [])
        side_a = ct.claim_a.claim_text if ct.claim_a else ""
        side_b = ct.claim_b.claim_text if ct.claim_b else (ct.explanation or "Refuting evidence recorded.")
        questions = _standard_challenge_questions(side_a, cat)
        notes = (
            f"Preserving both sides of {cat}. Neither account is automatically selected as true "
            f"based on recency or repetition count. Detection basis: {ct.explanation}"
        )
        rec, _ = ContradictionAnalysisRecord.objects.update_or_create(
            investigation=investigation,
            analysis_key=key,
            defaults={
                "contradiction": ct,
                "contradiction_category": cat,
                "side_a_summary": side_a[:600],
                "side_b_summary": side_b[:600],
                "claim_ids": claim_ids,
                "evidence_ids": list(ct.evidence_ids or []),
                "follow_up_questions": questions,
                "assessment_notes": notes,
            },
        )
        records.append(rec)

    # 2. Check disputed or denied/alleged claims not yet paired in ClaimContradiction
    covered_claim_ids = {cid for r in records for cid in (r.claim_ids or [])}
    for clm in investigation.claims.all():
        if clm.id in covered_claim_ids:
            continue
        if clm.verification_status == ClaimVerificationStatus.DISPUTED or clm.modality in {
            ClaimModality.DENIAL,
            ClaimModality.ALLEGATION,
        }:
            cat = (
                ContradictionCategory.DIRECT_CONTRADICTION
                if clm.verification_status == ClaimVerificationStatus.DISPUTED
                else ContradictionCategory.DIFFERENT_INTERPRETATION
            )
            key = "ca_" + hashlib.sha256(f"clm|{clm.id}|{clm.modality}".encode("utf-8")).hexdigest()[:16]
            ev_ids = list(clm.evidence_links.values_list("evidence_id", flat=True))
            rec, _ = ContradictionAnalysisRecord.objects.update_or_create(
                investigation=investigation,
                analysis_key=key,
                defaults={
                    "contradiction": None,
                    "contradiction_category": cat,
                    "side_a_summary": clm.claim_text[:600],
                    "side_b_summary": (
                        "Competing or uncorroborated account: claim modality is "
                        f"{clm.modality} and verification status is {clm.verification_status}."
                    ),
                    "claim_ids": [clm.id],
                    "evidence_ids": ev_ids,
                    "follow_up_questions": _standard_challenge_questions(clm.claim_text, cat),
                    "assessment_notes": (
                        "Claim flagged for competing-explanation review. Preserved as non-established "
                        "until independent corroborating or refuting primary evidence is available."
                    ),
                },
            )
            records.append(rec)

    return records
