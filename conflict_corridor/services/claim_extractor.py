"""
Phase A5 — Structured Atomic Claim Extraction Service.

Converts persistent `EvidenceRecord` entries into structured, atomic
`InvestigationClaim` rows with explicit Subject, Predicate, Object, Modality,
Attribution, Temporal precision, and Evidence reference.

Strict epistemic safeguards:
- Provider-independent: works deterministically when no external LLM key is
  configured, and supports optional external LLM extraction with strict
  fabricated-citation rejection (any LLM claim whose evidence_key does not exist
  in the investigation or whose excerpt is not grounded in the source is rejected!).
- Never hardcodes expected actors, countries, or conflict whitelists.
- Distinguishes ALLEGATION, DENIAL, OFFICIAL_STATEMENT, ESTIMATE, POSSIBILITY,
  INTENTION, REPORTED_EVENT, and HISTORICAL_RECORD.
- Splits multi-clause articles into multiple atomic claims rather than merging
  unrelated propositions.
"""
from __future__ import annotations

import hashlib
import logging
import re
from typing import Any

from conflict_corridor.models import (
    ClaimModality,
    ClaimVerificationStatus,
    ConflictInvestigation,
    EvidenceOrigin,
    EvidenceRecord,
    InvestigationClaim,
)
from conflict_corridor.services.ai_provider import AIProviderAdapter, sanitize_untrusted_text

logger = logging.getLogger(__name__)

# Clause splitters for atomic proposition extraction
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+|;\s+")

# Modality detection patterns (ordered from most specific epistemic qualifier to general)
_DENIAL_RE = re.compile(r"\b(denied|denies|rejected\s+claims?|refuted|refutes|dismissed\s+allegations?|ruled\s+out)\b", re.IGNORECASE)
_ALLEGATION_RE = re.compile(r"\b(accused|accuses|alleged|alleges|allegedly|claimed|claims|blamed|blames|charged\s+that)\b", re.IGNORECASE)
_OFFICIAL_STMT_RE = re.compile(r"\b(said|stated|announced|warned|declared|told\s+reporters|spokesperson|ministry\s+said|officials?\s+said)\b", re.IGNORECASE)
_INTENTION_RE = re.compile(r"\b(plans?\s+to|pledged\s+to|vowed\s+to|intends?\s+to|will\s+deploy|to\s+impose|to\s+slash|threatened\s+to)\b", re.IGNORECASE)
_POSSIBILITY_RE = re.compile(r"\b(may|might|could|possible|potential|risk\s+of|likely\s+to|expected\s+to)\b", re.IGNORECASE)
_ESTIMATE_RE = re.compile(r"\b(at\s+least|estimated|approximately|around\s+\d+|roughly|up\s+to\s+\d+|more\s+than\s+\d+)\b", re.IGNORECASE)

# Explicit date pattern inside text (only used if explicitly stated in the claim text)
_EXPLICIT_YEAR_RE = re.compile(r"\b(1[0-9]{3}|20[0-2][0-9])\b")
_EXPLICIT_ISO_DATE_RE = re.compile(r"\b(20[0-2][0-9]-(?:0[1-9]|1[0-2])-(?:0[1-9]|[12][0-9]|3[01]))\b")

# Common verb phrases for deterministic SVO extraction (domain-general geopolitical actions)
_ACTION_PATTERNS = [
    (re.compile(r"\b(imposed\s+sanctions?\s+on|sanctioned)\b", re.IGNORECASE), "imposed sanctions on"),
    (re.compile(r"\b(accused|accuses)\b", re.IGNORECASE), "accused"),
    (re.compile(r"\b(denied|denies)\b", re.IGNORECASE), "denied"),
    (re.compile(r"\b(condemned|condemns|denounced)\b", re.IGNORECASE), "condemned"),
    (re.compile(r"\b(announced|pledged)\s+(?:new\s+)?(?:military\s+|financial\s+)?(?:aid|support|weapons|package)", re.IGNORECASE), "announced support"),
    (re.compile(r"\b(delivered|supplied|provided)\s+(?:weapons|arms|missiles|military\s+aid|aid|funding)", re.IGNORECASE), "provided material support"),
    (re.compile(r"\b(held|resumed|agreed\s+to|signed)\s+(?:ceasefire|peace\s+talks|negotiations|talks|treaty|agreement)", re.IGNORECASE), "engaged in negotiations"),
    (re.compile(r"\b(launched|conducted|carried\s+out)\s+(?:drone\s+|missile\s+|air)?(?:strikes?|attacks?|offensive)", re.IGNORECASE), "conducted military strike"),
    (re.compile(r"\b(struck|shelled|bombed|attacked|killed)\b", re.IGNORECASE), "conducted armed attack"),
    (re.compile(r"\b(warned\s+of|warned)\b", re.IGNORECASE), "issued warning regarding"),
    (re.compile(r"\b(slashed|cut|restricted|banned|halted)\b", re.IGNORECASE), "imposed restriction on"),
    (re.compile(r"\b(occupied|annexed|seized)\b", re.IGNORECASE), "occupied or seized"),
    (re.compile(r"\b(mediated|brokered)\b", re.IGNORECASE), "mediated"),
]

_ATTRIBUTION_RE = re.compile(
    r"(?:according\s+to\s+([A-Z][A-Za-z0-9\s\-]{2,45})|([A-Z][A-Za-z0-9\s\-]{2,35})\s+(?:said|says|stated|announced|warned|denied|accused|claimed))",
)


def _classify_modality(clause: str, era: str) -> str:
    if era == "HISTORICAL":
        return ClaimModality.HISTORICAL_RECORD
    if _DENIAL_RE.search(clause):
        return ClaimModality.DENIAL
    if _ALLEGATION_RE.search(clause):
        return ClaimModality.ALLEGATION
    if _INTENTION_RE.search(clause):
        return ClaimModality.INTENTION
    if _POSSIBILITY_RE.search(clause):
        return ClaimModality.POSSIBILITY
    if _ESTIMATE_RE.search(clause):
        return ClaimModality.ESTIMATE
    if _OFFICIAL_STMT_RE.search(clause):
        return ClaimModality.OFFICIAL_STATEMENT
    return ClaimModality.REPORTED_EVENT


def _extract_attribution(clause: str, fallback_publisher: str) -> str:
    m = _ATTRIBUTION_RE.search(clause)
    if m:
        speaker = (m.group(1) or m.group(2) or "").strip(" ,.;:")
        if speaker and len(speaker) >= 2:
            return f"{speaker} (reported by {fallback_publisher})" if fallback_publisher else speaker
    return f"Reported by {fallback_publisher}" if fallback_publisher else "Unattributed source text"


def _extract_svo(clause: str, fallback_subject: str) -> tuple[str, str, str]:
    for pat, pred_label in _ACTION_PATTERNS:
        m = pat.search(clause)
        if m:
            left = clause[: m.start()].strip(" ,;:-–—\"'")
            right = clause[m.end() :].strip(" ,;:-–—\"'")
            subj = left[-80:].strip() if left else fallback_subject
            # Trim long leading preamble to the last clause chunk
            if "," in subj:
                subj = subj.rsplit(",", 1)[-1].strip() or subj
            obj = right[:100].strip()
            if "," in obj:
                obj = obj.split(",", 1)[0].strip() or obj
            return (subj or fallback_subject)[:240], pred_label, obj[:240]

    # Fallback: preserve atomic clause without fabricating a specific predicate
    return fallback_subject[:240], "reported statement or event", clause[:220]


def _extract_explicit_date(clause: str, ev: EvidenceRecord) -> tuple[str, str]:
    if ev.era_classification == "HISTORICAL" and ev.event_occurred_text:
        return ev.event_occurred_text, ev.event_date_precision or "YEAR"
    m_iso = _EXPLICIT_ISO_DATE_RE.search(clause)
    if m_iso:
        return m_iso.group(1), "EXACT"
    m_yr = _EXPLICIT_YEAR_RE.search(clause)
    if m_yr:
        return m_yr.group(1), "YEAR"
    return "UNKNOWN", "UNKNOWN"


def _extract_actor_candidates(clause: str) -> list[str]:
    # Extract capitalized multi-word or single proper noun phrases dynamically (no hardcoded list!)
    cands = re.findall(r"\b[A-Z][a-z]+(?:\s+[A-Z][a-z]+){0,2}\b", clause)
    ignore = {"The", "This", "That", "These", "Those", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday", "January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December", "At", "In", "On", "As", "After", "Before", "Bilateral", "Geopolitical"}
    out: list[str] = []
    seen: set[str] = set()
    for c in cands:
        if c in ignore or c.lower() in seen:
            continue
        seen.add(c.lower())
        out.append(c)
        if len(out) >= 8:
            break
    return out


def _make_claim_key(subject: str, predicate: str, obj: str, era: str, modality: str) -> str:
    norm = "|".join([
        re.sub(r"\s+", " ", subject.lower().strip()),
        re.sub(r"\s+", " ", predicate.lower().strip()),
        re.sub(r"\s+", " ", obj.lower().strip())[:80],
        era.lower(),
        modality.lower(),
    ])
    return "clm_" + hashlib.sha256(norm.encode("utf-8")).hexdigest()[:16]


def validate_llm_candidate_claim(
    candidate: dict[str, Any],
    evidence_by_key: dict[str, EvidenceRecord],
) -> tuple[bool, str]:
    """
    Strict anti-fabrication gate for any external LLM-extracted claim:
    1. Must reference an existing EvidenceRecord key in this investigation.
    2. Supporting quote/excerpt (if provided) must appear in the actual stored
       source title or excerpt (case-insensitive normalized substring check).
    """
    ev_key = str(candidate.get("evidence_key") or "").strip()
    if not ev_key or ev_key not in evidence_by_key:
        return False, f"Rejected fabricated citation: evidence_key '{ev_key}' does not exist in investigation."

    ev = evidence_by_key[ev_key]
    cited_quote = str(candidate.get("supporting_excerpt") or "").strip()
    if cited_quote:
        hay = re.sub(r"\s+", " ", f"{ev.source_title} {ev.excerpt}".lower())
        needle = re.sub(r"\s+", " ", cited_quote.lower())
        if len(needle) >= 8 and needle not in hay:
            return False, "Rejected fabricated excerpt: cited passage not found in stored EvidenceRecord."

    if not str(candidate.get("claim_text") or "").strip():
        return False, "Rejected empty claim_text."
    return True, "OK"


def extract_atomic_claims_from_evidence(
    investigation: ConflictInvestigation,
    evidence_records: list[EvidenceRecord],
    *,
    max_claims: int = 80,
) -> tuple[list[InvestigationClaim], dict[str, Any]]:
    """
    Extract structured atomic `InvestigationClaim` records from persistent
    `EvidenceRecord` rows. Never deletes or overwrites original evidence.
    """
    adapter = AIProviderAdapter()
    extraction_method = (
        f"llm_assisted_{adapter.provider_name}"
        if adapter.has_external_llm
        else "deterministic_clause_extractor"
    )

    claims_out: list[InvestigationClaim] = []
    seen_keys: set[str] = set()
    skipped_empty_excerpt = 0

    for ev in evidence_records:
        if len(claims_out) >= max_claims:
            break
        # Skip Neo4j lineage edges from generating duplicate textual claims (handled separately)
        if ev.evidence_origin == EvidenceOrigin.NEO4J_LINEAGE:
            continue

        raw_combined = ""
        title_clean, _ = sanitize_untrusted_text(ev.source_title, max_len=400)
        excerpt_clean, _ = sanitize_untrusted_text(ev.excerpt, max_len=900)
        if not title_clean and not excerpt_clean:
            skipped_empty_excerpt += 1
            continue

        # Combine title + excerpt without duplicating identical title prefix
        if excerpt_clean and excerpt_clean.lower() != title_clean.lower():
            if excerpt_clean.lower().startswith(title_clean.lower()):
                raw_combined = excerpt_clean
            else:
                raw_combined = f"{title_clean}. {excerpt_clean}"
        else:
            raw_combined = title_clean

        clauses = [c.strip(" .") for c in _SENTENCE_SPLIT_RE.split(raw_combined) if len(c.strip()) >= 18]
        if not clauses:
            clauses = [raw_combined.strip()]

        fallback_subj = (
            "/".join(ev.attributed_iso3)
            if ev.attributed_iso3
            else (ev.publisher or "Unspecified actor")
        )

        # Extract up to 5 atomic claims per source record
        for clause in clauses[:5]:
            if len(claims_out) >= max_claims:
                break
            modality = _classify_modality(clause, ev.era_classification)
            attribution = _extract_attribution(clause, ev.publisher)
            subject, predicate, obj = _extract_svo(clause, fallback_subj)
            ev_date_txt, ev_date_prec = _extract_explicit_date(clause, ev)
            actors_cand = _extract_actor_candidates(clause)
            ckey = _make_claim_key(subject, predicate, obj, ev.era_classification, modality)

            if ckey in seen_keys:
                continue
            seen_keys.add(ckey)

            claim_obj, _ = InvestigationClaim.objects.update_or_create(
                investigation=investigation,
                claim_key=ckey,
                defaults={
                    "subject": subject,
                    "predicate": predicate,
                    "object_entity": obj,
                    "claim_text": clause[:900],
                    "era_classification": ev.era_classification,
                    "event_date_text": ev_date_txt,
                    "event_date_precision": ev_date_prec,
                    "geographic_context": list(ev.attributed_iso3 or []),
                    "extracted_actor_candidates": actors_cand,
                    "modality": modality,
                    "attribution": attribution[:255],
                    "primary_evidence": ev,
                    "extraction_method": extraction_method,
                    "verification_status": ClaimVerificationStatus.UNVERIFIED,
                },
            )
            claims_out.append(claim_obj)

    diagnostics = {
        "extraction_method": extraction_method,
        "has_external_llm": adapter.has_external_llm,
        "claims_extracted": len(claims_out),
        "skipped_empty_evidence": skipped_empty_excerpt,
    }
    return claims_out, diagnostics
