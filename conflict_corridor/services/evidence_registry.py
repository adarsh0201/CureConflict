"""
Phase A5 — Persistent Investigation-Scoped Evidence Registry Service.

Converts retrieved InvestigationSource / RetrievedEvidence records into
traceable, immutable-origin `EvidenceRecord` rows scoped strictly to an
investigation. Never manufactures missing URLs, dates, or excerpts.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from conflict_corridor.models import (
    ConflictInvestigation,
    EvidenceOrigin,
    EvidenceRecord,
    InvestigationSource,
)


def _parse_dt(raw: Any):
    if raw is None:
        return None
    if isinstance(raw, datetime):
        return raw
    try:
        return datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    except Exception:
        return None


def _origin_for_source_type(source_type: str) -> str:
    st = (source_type or "").upper()
    if st in {"CURECONFLICT_GDELT", "CURECONFLICT_RSS"}:
        return EvidenceOrigin.MODERN_EVENT
    if st == "CURECONFLICT_HISTORICAL":
        return EvidenceOrigin.HISTORICAL_EVENT
    if st == "CURECONFLICT_NEO4J_LINEAGE":
        return EvidenceOrigin.NEO4J_LINEAGE
    return EvidenceOrigin.EXTERNAL_SOURCE


def register_investigation_evidence(investigation: ConflictInvestigation) -> list[EvidenceRecord]:
    """
    Persist all InvestigationSource rows for `investigation` into the structured
    Phase A5 Evidence Registry (`EvidenceRecord`), preserving complete provenance
    and explicitly recording missing fields / limitations.
    """
    records: list[EvidenceRecord] = []
    for src in investigation.sources.all():
        meta = dict(src.metadata or {})
        origin = _origin_for_source_type(src.source_type)
        era = str(
            meta.get("era_classification")
            or ("HISTORICAL" if origin in {EvidenceOrigin.HISTORICAL_EVENT, EvidenceOrigin.NEO4J_LINEAGE} else "MODERN")
        ).upper()

        url_status = str(meta.get("url_provenance_status") or ("PRESENT" if src.url else "MISSING_URL"))
        orig_source_id = str(meta.get("original_source_id") or f"InvestigationSource:{src.id}")

        # Never infer modern event occurrence date from publication date!
        event_occ_raw = meta.get("event_occurred_at")
        if era == "MODERN" and event_occ_raw and src.published_at and str(event_occ_raw) == src.published_at.isoformat():
            event_occ_text = ""
            event_prec = "UNKNOWN"
        else:
            event_occ_text = str(event_occ_raw or "")[:64]
            event_prec = str(meta.get("event_date_precision") or ("YEAR" if event_occ_text else "UNKNOWN"))

        limitations: list[str] = []
        if url_status != "PRESENT":
            limitations.append(f"Source URL unavailable ({url_status}).")
        if not (src.raw_excerpt or "").strip():
            limitations.append("Supporting excerpt text is empty or missing.")
        if era == "MODERN" and not event_occ_text:
            limitations.append("Event occurrence date is unknown (publication date is not treated as occurrence date).")
        attr_status = str(meta.get("territory_attribution_status") or "unknown")
        if attr_status in {"unresolved", "ambiguous"}:
            limitations.append(f"Territory attribution is '{attr_status}'; textual mention does not establish responsibility.")
        syn_status = str(meta.get("syndication_status") or "INDEPENDENCE_UNDETERMINED")
        if syn_status in {"EXACT_URL_DUPLICATE", "LIKELY_SYNDICATION"}:
            limitations.append(f"Flagged as {syn_status}; excluded from independent corroboration counts.")

        ranks = {
            "metadata_rank": meta.get("metadata_rank"),
            "keyword_rank": meta.get("keyword_rank"),
            "semantic_rank": meta.get("semantic_rank"),
            "rrf_rank": meta.get("rrf_rank"),
            "rrf_score": meta.get("rrf_score"),
            "fts_rank": meta.get("fts_rank"),
            "semantic_score": meta.get("semantic_score"),
        }
        methods = list(meta.get("retrieval_methods") or [])
        if not methods:
            methods = [str(meta.get("retrieval_method") or src.source_type)]

        ev_rec, _ = EvidenceRecord.objects.update_or_create(
            investigation=investigation,
            evidence_key=f"ev_{src.source_key}",
            defaults={
                "source": src,
                "original_source_id": orig_source_id[:128],
                "original_source_type": src.source_type,
                "evidence_origin": origin,
                "era_classification": era,
                "source_title": src.title[:512],
                "publisher": src.publisher[:255],
                "canonical_url": src.canonical_url[:1024],
                "original_url": src.url[:1024],
                "url_provenance_status": url_status[:32],
                "source_domain": str(meta.get("source_domain") or "")[:255],
                "excerpt": src.raw_excerpt or "",
                "published_at": src.published_at,
                "event_occurred_text": event_occ_text,
                "event_date_precision": event_prec[:24],
                "ingested_at": _parse_dt(meta.get("ingested_at")),
                "processed_at": _parse_dt(meta.get("processed_at")),
                "retrieval_methods": methods,
                "retrieval_ranks": ranks,
                "retrieval_metadata": {
                    "keyword_matches": meta.get("keyword_matches") or {},
                    "retrieval_branches": meta.get("retrieval_branches") or [],
                    "semantic_model_name": meta.get("semantic_model_name"),
                    "retrieval_explanation": meta.get("retrieval_explanation") or "",
                },
                "syndication_status": syn_status[:32],
                "syndication_cluster_id": str(meta.get("syndication_cluster_id") or f"cl_{src.source_key}")[:64],
                "syndication_basis": str(meta.get("syndication_basis") or ""),
                "is_duplicate": bool(src.is_duplicate),
                "counts_as_independent_corroboration": bool(meta.get("counts_as_independent_corroboration", not src.is_duplicate)),
                "territory_attribution_status": attr_status[:32],
                "attributed_iso3": list(meta.get("attributed_iso3") or []),
                "provenance_limitations": limitations,
            },
        )
        records.append(ev_rec)

    return records
