"""
Reproducible Baseline Retrieval Runner (Phase A2).

Executes the benchmark queries against the retrieval engine inside an atomic
rolled-back savepoint so ZERO test records are committed to PostgreSQL or Neo4j.
Emits:
- Structural baseline metrics (counts, latency, URL coverage, duplicate rates, historical coverage)
- Labelled IR metrics ONLY where human-reviewed annotations exist
- Human-review annotation template entries (all defaulted to UNREVIEWED)
"""
from __future__ import annotations

import json
import os
import time
from datetime import datetime
from typing import Any

from django.db import transaction

from conflict_corridor.evaluation.metrics import compute_query_metrics
from conflict_corridor.evaluation.schemas import (
    EvidenceAnnotation,
    validate_benchmark_suite,
)
from conflict_corridor.models import (
    ActorOrigin,
    ActorValidationStatus,
    ConflictInvestigation,
    InvestigationCountry,
)
from conflict_corridor.services.research_engine import gather_investigation_sources
from entities.models import Territory

DEFAULT_BENCHMARK_PATH = os.path.join(os.path.dirname(__file__), "benchmark_queries.json")


def _parse_date(raw: str | None):
    if not raw:
        return None
    try:
        return datetime.strptime(raw[:10], "%Y-%m-%d").date()
    except ValueError:
        return None


def load_benchmark_queries(path: str = DEFAULT_BENCHMARK_PATH):
    with open(path, encoding="utf-8") as fh:
        raw = json.load(fh)
    queries, errors = validate_benchmark_suite(raw)
    if errors:
        raise ValueError("Invalid benchmark suite: " + " | ".join(errors))
    return queries


def run_baseline_evaluation(
    *,
    benchmark_path: str = DEFAULT_BENCHMARK_PATH,
    annotations_path: str | None = None,
    disable_wikipedia: bool = True,
    retrieval_mode: str = "combined",
    max_queries: int | None = None,
) -> dict[str, Any]:
    """
    Run the retrieval benchmark reproducibly without committing any rows to PostgreSQL.
    """
    queries = load_benchmark_queries(benchmark_path)
    if max_queries:
        queries = queries[:max_queries]

    annotations_by_query: dict[str, dict[str, dict[str, Any]]] = {}
    if annotations_path and os.path.exists(annotations_path):
        with open(annotations_path, encoding="utf-8") as fh:
            raw_ann = json.load(fh)
        for item in raw_ann:
            qid = item.get("query_id")
            ekey = item.get("evidence_key")
            if qid and ekey:
                annotations_by_query.setdefault(qid, {})[ekey] = item

    territory_map = {t.iso3.upper(): t for t in Territory.objects.all()}
    per_query_results: list[dict[str, Any]] = []
    annotation_templates: list[dict[str, Any]] = []

    for q in queries:
        t0 = time.perf_counter()
        bundle: dict[str, Any] = {}
        sources_snapshot: list[dict[str, Any]] = []

        # Execute inside a rolled-back transaction so live DB stays 100% untouched
        with transaction.atomic():
            inv = ConflictInvestigation.objects.create(
                title=q.title,
                research_question=q.research_question,
                start_date=_parse_date(q.start_date),
                end_date=_parse_date(q.end_date),
                depth=q.depth,
                historical_emphasis=q.historical_emphasis,
            )
            for iso in q.starting_countries:
                terr = territory_map.get(iso.upper())
                InvestigationCountry.objects.create(
                    investigation=inv,
                    territory=terr,
                    iso3=iso.upper(),
                    name=terr.name if terr else iso.upper(),
                    origin=ActorOrigin.USER_PROVIDED,
                    validation_status=ActorValidationStatus.CONFIRMED,
                )

            try:
                bundle = gather_investigation_sources(
                    inv,
                    fetch_external_wikipedia=not disable_wikipedia,
                    retrieval_mode=retrieval_mode,
                )
            except TypeError:
                bundle = gather_investigation_sources(inv)

            for s in inv.sources.all():
                sources_snapshot.append(
                    {
                        "source_key": s.source_key,
                        "source_type": s.source_type,
                        "title": s.title,
                        "excerpt": s.raw_excerpt,
                        "url": s.url,
                        "canonical_url": s.canonical_url,
                        "publisher": s.publisher,
                        "published_at": s.published_at.isoformat() if s.published_at else None,
                        "is_duplicate": s.is_duplicate,
                        "metadata": dict(s.metadata or {}),
                    }
                )
            transaction.set_rollback(True)

        latency_ms = (time.perf_counter() - t0) * 1000.0
        # Single-source-of-truth persisted InvestigationSource category counts
        modern_cnt = sum(
            1 for s in sources_snapshot
            if s["source_type"] in {"CURECONFLICT_GDELT", "CURECONFLICT_RSS"}
        )
        hist_cnt = sum(1 for s in sources_snapshot if s["source_type"] == "CURECONFLICT_HISTORICAL")
        neo4j_cnt = sum(1 for s in sources_snapshot if s["source_type"] == "CURECONFLICT_NEO4J_LINEAGE")
        wiki_cnt = sum(1 for s in sources_snapshot if s["source_type"] == "WIKIPEDIA_API")
        raw_neo4j_edges_cnt = len(bundle.get("neo4j_lineage_records") or [])
        url_present = sum(1 for s in sources_snapshot if s["url"])
        dup_cnt = sum(1 for s in sources_snapshot if s["is_duplicate"])

        # Count independent clusters if syndication_cluster_id is present, else non-duplicate count
        cluster_ids = {
            (s["metadata"].get("syndication_cluster_id") or s["source_key"])
            for s in sources_snapshot
            if not s["is_duplicate"]
        }

        # Check era leakage: if end_date < 2015-01-01 and modern_cnt > 0, or historical_emphasis=False and hist_cnt > 0
        era_leakage = 0
        if q.end_date and q.end_date < "2015-01-01":
            era_leakage += modern_cnt
        if not q.historical_emphasis and hist_cnt > 0:
            era_leakage += hist_cnt

        retrieved_keys = [s["source_key"] for s in sources_snapshot]
        metrics = compute_query_metrics(
            retrieved_keys=retrieved_keys,
            annotations_by_key=annotations_by_query.get(q.query_id, {}),
            latency_ms=latency_ms,
            independent_cluster_count=len(cluster_ids),
            era_leakage_count=era_leakage,
        )

        # Build human-review annotation template (top 10 per query with full Part 8 review fields)
        for s in sources_snapshot[:10]:
            meta = s["metadata"] or {}
            era = (
                "HISTORICAL"
                if s["source_type"] in {"CURECONFLICT_HISTORICAL", "CURECONFLICT_NEO4J_LINEAGE"}
                else "MODERN"
            )
            annotation_templates.append(
                EvidenceAnnotation(
                    query_id=q.query_id,
                    evidence_key=s["source_key"],
                    source_type=s["source_type"],
                    era=era,
                    title=s["title"],
                    excerpt=(s.get("excerpt") or "")[:400],
                    publisher=s["publisher"],
                    url=s["url"],
                    published_at=s["published_at"],
                    retrieval_methods=list(meta.get("retrieval_methods") or []),
                    keyword_matches=dict(meta.get("keyword_matches") or {}),
                    semantic_score=meta.get("semantic_score"),
                    rrf_rank=meta.get("rrf_rank"),
                    territory_attribution_status=str(meta.get("territory_attribution_status") or "unknown"),
                    syndication_status=str(meta.get("syndication_status") or "INDEPENDENCE_UNDETERMINED"),
                    relevance_label="UNREVIEWED",
                ).to_dict()
            )

        diag_modern = (bundle.get("retrieval_diagnostics") or {}).get("modern") or {}
        domains = sorted({
            str((s["metadata"] or {}).get("source_domain") or "").strip()
            for s in sources_snapshot
            if (s["metadata"] or {}).get("source_domain")
        })
        syn_dist: dict[str, int] = {}
        for s in sources_snapshot:
            st = str((s["metadata"] or {}).get("syndication_status") or "INDEPENDENCE_UNDETERMINED")
            syn_dist[st] = syn_dist.get(st, 0) + 1

        per_query_results.append(
            {
                "query_id": q.query_id,
                "category": q.category,
                "title": q.title,
                "starting_countries": q.starting_countries,
                "counts": {
                    "total_sources": len(sources_snapshot),
                    "modern": modern_cnt,
                    "historical": hist_cnt,
                    "neo4j_lineage": neo4j_cnt,
                    "raw_neo4j_lineage_edges": raw_neo4j_edges_cnt,
                    "wikipedia": wiki_cnt,
                    "with_url": url_present,
                    "missing_url": len(sources_snapshot) - url_present,
                    "exact_duplicates": dup_cnt,
                    "independent_clusters": len(cluster_ids),
                    "distinct_domains": len(domains),
                    "syndication_distribution": syn_dist,
                    "unresolved_or_ambiguous": int(diag_modern.get("unresolved_or_ambiguous_retrieved", 0)),
                    "keyword_only": int(diag_modern.get("keyword_only_retrieved", 0)),
                    "semantic_only": int(diag_modern.get("semantic_only_retrieved", 0)),
                    "both_branches": int(diag_modern.get("both_branches_retrieved", 0)),
                    "all_three_branches": int(diag_modern.get("all_three_branches_retrieved", 0)),
                },
                "metrics": metrics,
            }
        )

    total_sources_all = sum(r["counts"]["total_sources"] for r in per_query_results)
    total_with_url = sum(r["counts"]["with_url"] for r in per_query_results)
    total_hist = sum(r["counts"]["historical"] for r in per_query_results)
    total_modern = sum(r["counts"]["modern"] for r in per_query_results)
    total_era_leakage = sum(r["metrics"]["structural"]["era_leakage_count"] for r in per_query_results)
    avg_latency = (
        round(sum(r["metrics"]["structural"]["latency_ms"] for r in per_query_results) / len(per_query_results), 2)
        if per_query_results
        else 0.0
    )

    total_neo4j = sum(r["counts"]["neo4j_lineage"] for r in per_query_results)
    total_raw_neo4j = sum(r["counts"]["raw_neo4j_lineage_edges"] for r in per_query_results)
    total_wiki = sum(r["counts"]["wikipedia"] for r in per_query_results)
    total_unresolved = sum(r["counts"]["unresolved_or_ambiguous"] for r in per_query_results)
    total_kw_only = sum(r["counts"]["keyword_only"] for r in per_query_results)
    total_sem_only = sum(r["counts"]["semantic_only"] for r in per_query_results)
    total_both = sum(r["counts"]["both_branches"] for r in per_query_results)
    total_all3 = sum(r["counts"]["all_three_branches"] for r in per_query_results)
    total_dups = sum(r["counts"]["exact_duplicates"] for r in per_query_results)
    total_clusters = sum(r["counts"]["independent_clusters"] for r in per_query_results)
    agg_syn: dict[str, int] = {}
    for r in per_query_results:
        for k_syn, v_syn in (r["counts"].get("syndication_distribution") or {}).items():
            agg_syn[k_syn] = agg_syn.get(k_syn, 0) + v_syn

    reconciled_sum = total_modern + total_hist + total_neo4j + total_wiki

    return {
        "generated_at": datetime.utcnow().isoformat() + "Z",
        "retrieval_mode": retrieval_mode,
        "benchmark_query_count": len(per_query_results),
        "label_note": "Precision@K, Recall@K, MRR, and nDCG@10 are reported ONLY where human-reviewed annotations exist; unlabelled queries report None.",
        "summary": {
            "total_sources_retrieved": total_sources_all,
            "total_modern": total_modern,
            "total_historical": total_hist,
            "total_neo4j_lineage": total_neo4j,
            "total_raw_neo4j_lineage_edges_pre_dedup": total_raw_neo4j,
            "total_wikipedia": total_wiki,
            "category_sum_reconciled": reconciled_sum == total_sources_all,
            "total_with_url": total_with_url,
            "url_coverage_ratio": round(total_with_url / total_sources_all, 4) if total_sources_all else 0.0,
            "duplicate_rate": round(total_dups / total_sources_all, 4) if total_sources_all else 0.0,
            "total_independent_clusters": total_clusters,
            "syndication_distribution": agg_syn,
            "total_unresolved_or_ambiguous": total_unresolved,
            "total_keyword_only": total_kw_only,
            "total_semantic_only": total_sem_only,
            "total_both_branches": total_both,
            "total_all_three_branches": total_all3,
            "total_era_leakage": total_era_leakage,
            "avg_latency_ms": avg_latency,
        },
        "queries": per_query_results,
        "annotation_template_count": len(annotation_templates),
        "annotation_templates_sample": annotation_templates[:15],
    }
