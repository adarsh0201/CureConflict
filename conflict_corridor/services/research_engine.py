"""
Stage B + Phase A2 + Phase A3 — Grounded Multi-Source Research Engine.

Integrates:
- Conservative Query Planning & Read-Only Alias Expansion (query_planner.py)
- PostgreSQL Full-Text Keyword + Metadata Retrieval (keyword_retriever.py)
  across BOTH Modern (RawEvent/ProcessedEvent, including unresolved attribution
  preserved honestly) and Historical (Track A HistoricalEvent/CanonicalHistoricalEntity)
- Standardized RetrievedEvidence output contract (retrieved_evidence.py)
- Phase A2 Evidence Hygiene (GDELT URL fallback & conservative syndication detection)
- Read-only Neo4j lineage context & optional Wikipedia REST summary API

Strictly preserves all original RawEvent, ProcessedEvent, Track A, and Neo4j records.
"""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Any
from urllib.parse import quote

from django.conf import settings

from conflict_corridor.models import (
    ConflictInvestigation,
    InvestigationSource,
)
from conflict_corridor.services.ai_provider import (
    canonicalize_url,
    make_stable_key,
    sanitize_untrusted_text,
)
from conflict_corridor.services.evidence_hygiene import SYNDICATION_UNDETERMINED
from conflict_corridor.services.hybrid_ranker import DEFAULT_RRF_K, fuse_with_rrf
from conflict_corridor.services.keyword_retriever import (
    retrieve_historical_evidence,
    retrieve_modern_evidence,
)
from conflict_corridor.services.query_planner import build_query_plan
from conflict_corridor.services.semantic_retriever import retrieve_semantic_modern_evidence
from events.models import ProcessedEvent

logger = logging.getLogger(__name__)

_WIKI_LIMITS = {"QUICK": 2, "STANDARD": 3, "DEEP": 5}


def _parse_iso_dt(raw: str | None):
    if not raw:
        return None
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except Exception:
        return None


def gather_investigation_sources(
    investigation: ConflictInvestigation,
    *,
    fetch_external_wikipedia: bool = True,
    retrieval_mode: str = "hybrid_rrf",
    rrf_k: int = DEFAULT_RRF_K,
) -> dict[str, Any]:
    """
    Execute Phase A3 Keyword + Metadata retrieval across Modern and Historical branches,
    persist InvestigationSource records with full RetrievedEvidence provenance,
    and return structured buckets for downstream actor/relationship validation.
    """
    plan = build_query_plan(investigation)
    iso3_list = plan.starting_iso3
    country_names = [c.name for c in investigation.countries.all() if c.name]

    warnings: list[str] = []
    injection_flags = 0

    modern_records: list[dict[str, Any]] = []
    historical_records: list[dict[str, Any]] = []
    neo4j_lineage_records: list[dict[str, Any]] = []
    wiki_records: list[dict[str, Any]] = []

    def _upsert_source(
        *,
        source_key: str,
        source_type: str,
        title: str,
        url: str,
        canonical_url: str,
        publisher: str,
        published_at: Any,
        raw_excerpt: str,
        metadata: dict[str, Any],
        is_duplicate: bool = False,
    ) -> InvestigationSource:
        nonlocal injection_flags
        clean_title, f1 = sanitize_untrusted_text(title, max_len=480)
        clean_excerpt, f2 = sanitize_untrusted_text(raw_excerpt, max_len=1200)
        if f1 or f2:
            injection_flags += 1

        obj, _ = InvestigationSource.objects.update_or_create(
            investigation=investigation,
            source_key=source_key,
            defaults={
                "source_type": source_type,
                "title": clean_title or "Untitled Source",
                "url": (url or "")[:1000],
                "canonical_url": (canonical_url or "")[:1000],
                "publisher": (publisher or "")[:250],
                "published_at": published_at,
                "raw_excerpt": clean_excerpt,
                "metadata": metadata,
                "is_duplicate": is_duplicate,
            },
        )
        return obj

    # 1. Modern Branch (baseline | keyword_only | combined | semantic_only | hybrid_rrf)
    semantic_diag: dict[str, Any] = {}
    rrf_diag: dict[str, Any] = {}
    depth_limit = {"QUICK": 40, "STANDARD": 90, "DEEP": 160}.get(investigation.depth, 90)

    if retrieval_mode == "semantic_only":
        modern_evidence, semantic_diag = retrieve_semantic_modern_evidence(investigation, plan)
        modern_diag = {
            "total_returned": len(modern_evidence),
            "unresolved_or_ambiguous_retrieved": semantic_diag.get("unresolved_or_ambiguous_retrieved", 0),
            "keyword_only_retrieved": 0,
            "semantic_only_retrieved": len(modern_evidence),
            "both_branches_retrieved": 0,
            "all_three_branches_retrieved": 0,
        }
        if semantic_diag.get("status") != "OK":
            warnings.append(f"Semantic retrieval unavailable: {semantic_diag.get('error', 'unknown')}")
    elif retrieval_mode == "hybrid_rrf":
        meta_ev, _ = retrieve_modern_evidence(investigation, plan, retrieval_mode="baseline")
        kw_ev, _ = retrieve_modern_evidence(investigation, plan, retrieval_mode="keyword_only")
        sem_ev, semantic_diag = retrieve_semantic_modern_evidence(investigation, plan)
        if semantic_diag.get("status") != "OK":
            warnings.append(
                f"Semantic retrieval unavailable ({semantic_diag.get('error', 'model unavailable')}); "
                "Hybrid RRF fused keyword + metadata branches only."
            )
        modern_evidence, rrf_diag = fuse_with_rrf(
            metadata_results=meta_ev,
            keyword_results=kw_ev,
            semantic_results=sem_ev,
            k=rrf_k,
            limit=depth_limit,
        )
        modern_diag = {
            "total_returned": rrf_diag["total_returned"],
            "unresolved_or_ambiguous_retrieved": rrf_diag["unresolved_or_ambiguous_retrieved"],
            "keyword_only_retrieved": rrf_diag["keyword_only_retrieved"],
            "semantic_only_retrieved": rrf_diag["semantic_only_retrieved"],
            "both_branches_retrieved": rrf_diag["keyword_and_semantic_retrieved"],
            "all_three_branches_retrieved": rrf_diag["all_three_branches_retrieved"],
        }
    else:
        modern_evidence, modern_diag = retrieve_modern_evidence(
            investigation,
            plan,
            retrieval_mode=retrieval_mode,
        )

    # Prefetch lightweight ProcessedEvent metadata needed by downstream actor_validation
    pe_ids = [
        int(ev.evidence_id.replace("ev_pe_", ""))
        for ev in modern_evidence
        if ev.evidence_id.startswith("ev_pe_") and ev.evidence_id.replace("ev_pe_", "").isdigit()
    ]
    pe_by_source_key: dict[str, ProcessedEvent] = {}
    if modern_evidence:
        raw_ids = [
            int(ev.original_source_id.split(":", 1)[1])
            for ev in modern_evidence
            if ev.original_source_id.startswith("RawEvent:") and ev.original_source_id.split(":", 1)[1].isdigit()
        ]
        for pe in ProcessedEvent.objects.select_related("primary_territory", "secondary_territory").filter(raw_event_id__in=raw_ids):
            pe_by_source_key[f"RawEvent:{pe.raw_event_id}"] = pe

    missing_url_modern = 0
    for ev in modern_evidence:
        if ev.url_provenance_status != "PRESENT":
            missing_url_modern += 1
        skey = ev.evidence_id.removeprefix("ev_")
        pub_dt = _parse_iso_dt(ev.published_at)
        pe = pe_by_source_key.get(ev.original_source_id)
        p_iso = pe.primary_territory.iso3 if (pe and pe.primary_territory) else ""
        p_name = pe.primary_territory.name if (pe and pe.primary_territory) else ""
        s_iso = pe.secondary_territory.iso3 if (pe and pe.secondary_territory) else ""
        s_name = pe.secondary_territory.name if (pe and pe.secondary_territory) else ""

        src_obj = _upsert_source(
            source_key=skey,
            source_type=ev.source_type,
            title=ev.title,
            url=ev.original_url,
            canonical_url=ev.canonical_url,
            publisher=ev.publisher,
            published_at=pub_dt,
            raw_excerpt=ev.excerpt,
            metadata=ev.to_dict(),
            is_duplicate=ev.is_duplicate,
        )
        modern_records.append(
            {
                "source_id": src_obj.id,
                "processed_event_id": pe.id if pe else src_obj.id,
                "title": src_obj.title,
                "excerpt": src_obj.raw_excerpt,
                "url": src_obj.url,
                "publisher": src_obj.publisher,
                "published_at": pub_dt,
                "category": pe.category if pe else "OTHER",
                "cameo_code": (pe.cameo_code or "") if pe else "",
                "goldstein_scale": getattr(pe, "goldstein_score", None) if pe else None,
                "primary_iso3": p_iso,
                "primary_name": p_name,
                "secondary_iso3": s_iso,
                "secondary_name": s_name,
                "territory_attribution_status": ev.territory_attribution_status,
                "retrieval_methods": ev.retrieval_methods,
                "is_duplicate": src_obj.is_duplicate,
                "syndication_status": ev.syndication_status,
                "syndication_cluster_id": ev.syndication_cluster_id,
                "counts_as_independent_corroboration": ev.counts_as_independent_corroboration,
            }
        )

    if not modern_records:
        warnings.append(
            f"No modern GDELT/RSS events found in Westphalia PostgreSQL for starting countries ({', '.join(iso3_list)}) within the selected filters."
        )
    elif missing_url_modern > 0:
        warnings.append(
            f"{missing_url_modern} of {len(modern_records)} retrieved modern event record(s) have no source URL available (missing URL provenance preserved; URLs were not invented)."
        )

    # 2. Historical Branch (Strictly separated Track A canonical + HistoricalEvent FTS;
    #    no modern embeddings are ever mixed into historical retrieval!)
    hist_mode = "combined" if retrieval_mode in {"semantic_only", "hybrid_rrf"} else retrieval_mode
    hist_evidence, hist_diag = retrieve_historical_evidence(
        investigation,
        plan,
        retrieval_mode=hist_mode,
    )
    for hev in hist_evidence:
        skey = hev.evidence_id.removeprefix("ev_")
        src_obj = _upsert_source(
            source_key=skey,
            source_type=InvestigationSource.SourceType.CURECONFLICT_HISTORICAL,
            title=hev.title,
            url=hev.original_url,
            canonical_url=hev.canonical_url,
            publisher=hev.publisher,
            published_at=None,
            raw_excerpt=hev.excerpt,
            metadata=hev.to_dict(),
            is_duplicate=False,
        )
        year_int = int(hev.event_occurred_at) if (hev.event_occurred_at and hev.event_occurred_at.lstrip("-").isdigit()) else None
        historical_records.append(
            {
                "source_id": src_obj.id,
                "event_id": hev.original_source_id.removeprefix("HistoricalEvent:"),
                "name": hev.title,
                "year": year_int,
                "date_precision": hev.event_date_precision,
                "event_type": "HISTORICAL",
                "summary": hev.excerpt,
                "territory_iso3": hev.attributed_iso3[0] if len(hev.attributed_iso3) == 1 else "",
                "shared_iso3": hev.attributed_iso3 if len(hev.attributed_iso3) >= 2 else [],
                "retrieval_methods": hev.retrieval_methods,
            }
        )

    # 3. CureConflict Neo4j Lineage & Strategic Graph (STRICTLY READ-ONLY)
    try:
        from neo4j import GraphDatabase

        driver = GraphDatabase.driver(
            settings.NEO4J_URI,
            auth=(settings.NEO4J_USER, settings.NEO4J_PASSWORD),
        )
        with driver.session() as session:
            cypher = """
            MATCH (a)-[r]->(b)
            WHERE (a:Country OR a:HistoricalEntity)
              AND (a.iso3 IN $iso3_list OR b.iso3 IN $iso3_list)
              AND NOT a:ConflictActor AND NOT b:ConflictActor
            RETURN
                labels(a) AS a_labels, a.name AS a_name, a.iso3 AS a_iso3, a.entity_id AS a_eid,
                type(r) AS rel_type, properties(r) AS rel_props,
                labels(b) AS b_labels, b.name AS b_name, b.iso3 AS b_iso3, b.entity_id AS b_eid
            LIMIT 60
            """
            rows = list(session.run(cypher, iso3_list=iso3_list))
            for row in rows:
                a_name = row["a_name"] or row["a_iso3"] or "Unknown"
                b_name = row["b_name"] or row["b_iso3"] or "Unknown"
                rel_type = row["rel_type"]
                rel_props = dict(row["rel_props"] or {})
                stmt = f"{a_name} -[{rel_type}]-> {b_name}"
                skey = make_stable_key("neo4j_ro", a_name, rel_type, b_name)
                src_obj = _upsert_source(
                    source_key=skey,
                    source_type=InvestigationSource.SourceType.CURECONFLICT_NEO4J_LINEAGE,
                    title=f"Westphalia Lineage Graph: {stmt}",
                    url="",
                    canonical_url="",
                    publisher="Westphalia Neo4j Knowledge Graph (Read-Only)",
                    published_at=None,
                    raw_excerpt=f"{stmt} ({rel_props})",
                    metadata={
                        "original_source_id": f"Neo4j:{a_name}:{rel_type}:{b_name}",
                        "a_iso3": row["a_iso3"] or "",
                        "b_iso3": row["b_iso3"] or "",
                        "rel_type": rel_type,
                        "era_classification": "HISTORICAL",
                        "retrieval_source": "neo4j_read_only_lineage",
                        "retrieval_methods": ["NEO4J_READ_ONLY_LINEAGE"],
                        "syndication_status": SYNDICATION_UNDETERMINED,
                        "syndication_cluster_id": f"neo4j_{skey}",
                        "syndication_basis": "Read-only CureConflict Neo4j lineage reference.",
                        "counts_as_independent_corroboration": True,
                    },
                    is_duplicate=False,
                )
                neo4j_lineage_records.append(
                    {
                        "source_id": src_obj.id,
                        "a_labels": list(row["a_labels"] or []),
                        "a_name": a_name,
                        "a_iso3": row["a_iso3"] or "",
                        "a_entity_id": row["a_eid"] or "",
                        "rel_type": rel_type,
                        "rel_props": rel_props,
                        "b_labels": list(row["b_labels"] or []),
                        "b_name": b_name,
                        "b_iso3": row["b_iso3"] or "",
                        "b_entity_id": row["b_eid"] or "",
                    }
                )
        driver.close()
    except Exception as exc:
        logger.warning("Read-only Neo4j lineage lookup skipped: %s", exc)
        warnings.append("Read-only Neo4j lineage context was unavailable during source gathering.")

    # 4. Optional Wikipedia REST Summary API (graceful timeout, zero fabrication)
    if fetch_external_wikipedia:
        wiki_limit = _WIKI_LIMITS.get(investigation.depth, 3)
        try:
            import requests

            wiki_targets = [investigation.title] + country_names[: max(1, wiki_limit - 1)]
            headers = {"User-Agent": "CureConflict-InvestigationAgent/1.0 (https://cureconflict.local)"}
            for target in wiki_targets[:wiki_limit]:
                clean_target = target.strip()
                if not clean_target:
                    continue
                endpoint = f"https://en.wikipedia.org/api/rest_v1/page/summary/{quote(clean_target.replace(' ', '_'))}"
                try:
                    resp = requests.get(endpoint, headers=headers, timeout=4)
                    if resp.ok:
                        data = resp.json()
                        extract = (data.get("extract") or "").strip()
                        page_url = (data.get("content_urls", {}).get("desktop", {}).get("page") or "").strip()
                        page_title = (data.get("title") or clean_target).strip()
                        if extract and page_url:
                            canon = canonicalize_url(page_url)
                            skey = make_stable_key("wiki", page_title)
                            src_obj = _upsert_source(
                                source_key=skey,
                                source_type=InvestigationSource.SourceType.WIKIPEDIA_API,
                                title=f"Wikipedia: {page_title}",
                                url=page_url,
                                canonical_url=canon,
                                publisher="Wikipedia REST Summary API",
                                published_at=None,
                                raw_excerpt=extract[:1100],
                                metadata={
                                    "original_source_id": f"Wikipedia:{page_title}",
                                    "wiki_title": page_title,
                                    "description": data.get("description") or "",
                                    "era_classification": "MODERN",
                                    "retrieval_methods": ["WIKIPEDIA_SUMMARY_API"],
                                    "url_origin": "WIKIPEDIA_API",
                                    "url_provenance_status": "PRESENT",
                                    "syndication_status": SYNDICATION_UNDETERMINED,
                                    "syndication_cluster_id": f"wiki_{skey}",
                                    "syndication_basis": "Encyclopedic summary reference.",
                                    "counts_as_independent_corroboration": True,
                                },
                                is_duplicate=False,
                            )
                            wiki_records.append(
                                {
                                    "source_id": src_obj.id,
                                    "title": page_title,
                                    "url": page_url,
                                    "excerpt": src_obj.raw_excerpt,
                                }
                            )
                except Exception:
                    continue
        except Exception:
            pass

        if not wiki_records:
            warnings.append(
                "External Wikipedia REST summary enrichment returned no reachable pages (offline or no exact title match); investigation relied on Westphalia's verified internal datasets."
            )

    if injection_flags > 0:
        warnings.append(
            f"Prompt/Cypher-injection sanitizer neutralized {injection_flags} untrusted text fragment(s) during source ingestion."
        )

    # Phase A10.1 — Reuse legitimately matched continuously-ingested global ExternalIntelligenceRecords
    from conflict_corridor.services.continuous_ingestion import (
        retrieve_stored_external_records_for_investigation,
    )

    stored_external_sources = retrieve_stored_external_records_for_investigation(investigation, limit=20)

    return {
        "modern_records": modern_records,
        "historical_records": historical_records,
        "neo4j_lineage_records": neo4j_lineage_records,
        "wiki_records": wiki_records,
        "stored_external_source_ids": [s.id for s in stored_external_sources],
        "retrieved_evidence": [e.to_dict() for e in modern_evidence + hist_evidence],
        "query_plan": plan.to_dict(),
        "retrieval_diagnostics": {
            "retrieval_mode": retrieval_mode,
            "modern": modern_diag,
            "semantic": semantic_diag,
            "rrf": rrf_diag,
            "historical_fts_hits": hist_diag.get("historical_fts_hits", 0),
            "historical_semantic_status": "UNAVAILABLE_NO_HISTORICAL_EMBEDDINGS",
        },
        "keywords": plan.context_terms,
        "warnings": warnings,
    }
