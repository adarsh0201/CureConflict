"""
Phase A4 — Hybrid Ranking using Reciprocal Rank Fusion (RRF).

Formula:
    RRF(d) = sum_{b in branches(d)}  1.0 / (k + rank_b(d))

Epistemic & integrity guarantees:
- Transparent, configurable `k` (default 60); zero arbitrary branch weights.
- RRF score is strictly a rank-fusion ordering signal — NEVER a probability,
  confidence score, or calibrated relevance percentage.
- Preserves each branch's original rank (`metadata_rank`, `keyword_rank`,
  `semantic_rank`), keyword matches, semantic cosine similarity, and explanations.
- Deduplicates by underlying `original_source_id` (zero duplicate evidence objects
  for the same source record) while preserving distinct records and running
  Phase A2 `SyndicationTracker` across the fused output.
- Deterministic tie-breaking: (-rrf_score, -branch_count, -(semantic_score or -1), -(fts_rank or -1), original_source_id).
"""
from __future__ import annotations

from dataclasses import replace
from typing import Any

from conflict_corridor.services.evidence_hygiene import SyndicationTracker
from conflict_corridor.services.retrieved_evidence import RetrievedEvidence

DEFAULT_RRF_K = 60


def fuse_with_rrf(
    *,
    metadata_results: list[RetrievedEvidence],
    keyword_results: list[RetrievedEvidence],
    semantic_results: list[RetrievedEvidence],
    k: int = DEFAULT_RRF_K,
    limit: int = 90,
) -> tuple[list[RetrievedEvidence], dict[str, Any]]:
    """
    Fuse up to three ranked retrieval branches using Reciprocal Rank Fusion (RRF).
    """
    if k <= 0:
        raise ValueError("RRF parameter k must be positive.")

    merged: dict[str, dict[str, Any]] = {}

    def _ingest_branch(items: list[RetrievedEvidence], branch_name: str) -> None:
        for rank_idx, ev in enumerate(items, start=1):
            key = ev.original_source_id or ev.evidence_id
            slot = merged.get(key)
            if slot is None:
                slot = {
                    "base": ev,
                    "methods": set(ev.retrieval_methods),
                    "branches": set(),
                    "keyword_matches": {fld: list(terms) for fld, terms in (ev.keyword_matches or {}).items()},
                    "explanations": [ev.retrieval_explanation] if ev.retrieval_explanation else [],
                    "fts_rank": ev.fts_rank,
                    "semantic_score": ev.semantic_score,
                    "semantic_model_name": ev.semantic_model_name,
                    "metadata_rank": None,
                    "keyword_rank": None,
                    "semantic_rank": None,
                    "rrf_score": 0.0,
                }
                merged[key] = slot
            else:
                slot["methods"].update(ev.retrieval_methods)
                for fld, terms in (ev.keyword_matches or {}).items():
                    existing_t = slot["keyword_matches"].setdefault(fld, [])
                    for t in terms:
                        if t not in existing_t:
                            existing_t.append(t)
                if ev.retrieval_explanation and ev.retrieval_explanation not in slot["explanations"]:
                    slot["explanations"].append(ev.retrieval_explanation)
                if ev.fts_rank is not None and (slot["fts_rank"] is None or ev.fts_rank > slot["fts_rank"]):
                    slot["fts_rank"] = ev.fts_rank
                if ev.semantic_score is not None and (
                    slot["semantic_score"] is None or ev.semantic_score > slot["semantic_score"]
                ):
                    slot["semantic_score"] = ev.semantic_score
                if ev.semantic_model_name and not slot["semantic_model_name"]:
                    slot["semantic_model_name"] = ev.semantic_model_name

            if branch_name not in slot["branches"]:
                slot["branches"].add(branch_name)
                slot["rrf_score"] += 1.0 / (k + rank_idx)
                if branch_name == "metadata":
                    slot["metadata_rank"] = rank_idx
                elif branch_name == "keyword":
                    slot["keyword_rank"] = rank_idx
                elif branch_name == "semantic":
                    slot["semantic_rank"] = rank_idx

    _ingest_branch(metadata_results, "metadata")
    _ingest_branch(keyword_results, "keyword")
    _ingest_branch(semantic_results, "semantic")

    # Deterministic tie-breaking
    def _sort_key(slot: dict[str, Any]):
        rrf_val = round(slot["rrf_score"], 10)
        b_cnt = len(slot["branches"])
        sem = slot["semantic_score"] if slot["semantic_score"] is not None else -1.0
        fts = slot["fts_rank"] if slot["fts_rank"] is not None else -1.0
        orig_id = slot["base"].original_source_id
        return (-rrf_val, -b_cnt, -sem, -fts, orig_id)

    ordered = sorted(merged.values(), key=_sort_key)[:limit]

    # Re-run conservative SyndicationTracker across the fused ordered list
    syn_tracker = SyndicationTracker()
    fused_results: list[RetrievedEvidence] = []

    keyword_only = 0
    semantic_only = 0
    metadata_only = 0
    keyword_and_semantic = 0
    all_three = 0
    unresolved_cnt = 0

    for rrf_rank_idx, slot in enumerate(ordered, start=1):
        base: RetrievedEvidence = slot["base"]
        branches = sorted(slot["branches"])
        bset = slot["branches"]
        if bset == {"keyword"}:
            keyword_only += 1
        elif bset == {"semantic"}:
            semantic_only += 1
        elif bset == {"metadata"}:
            metadata_only += 1
        if "keyword" in bset and "semantic" in bset:
            keyword_and_semantic += 1
        if len(bset) == 3:
            all_three += 1
        if base.territory_attribution_status in {"unresolved", "ambiguous"}:
            unresolved_cnt += 1

        pub_day = base.published_at[:10] if base.published_at else ""
        syn = syn_tracker.classify(
            source_key=base.evidence_id.removeprefix("ev_"),
            canonical_url=base.canonical_url,
            title=base.title,
            excerpt=base.excerpt,
            publisher=base.publisher,
            published_day=pub_day,
            country_pair=tuple(sorted(base.attributed_iso3)),
        )

        rrf_rounded = round(slot["rrf_score"], 6)
        fused_ev = replace(
            base,
            syndication_status=syn["syndication_status"],
            syndication_cluster_id=syn["syndication_cluster_id"],
            syndication_basis=syn["syndication_basis"],
            is_duplicate=syn["is_duplicate"],
            counts_as_independent_corroboration=syn["counts_as_independent_corroboration"],
            retrieval_methods=sorted(slot["methods"]),
            keyword_matches=slot["keyword_matches"],
            retrieval_explanation=(
                f"Hybrid RRF (k={k}, score={rrf_rounded}, rank=#{rrf_rank_idx}, branches={branches}) | "
                + " ; ".join(slot["explanations"])
            ),
            fts_rank=slot["fts_rank"],
            semantic_score=slot["semantic_score"],
            semantic_model_name=slot["semantic_model_name"],
            metadata_rank=slot["metadata_rank"],
            keyword_rank=slot["keyword_rank"],
            semantic_rank=slot["semantic_rank"],
            rrf_score=rrf_rounded,
            rrf_rank=rrf_rank_idx,
            retrieval_branches=branches,
        )
        fused_results.append(fused_ev)

    diagnostics = {
        "rrf_k": k,
        "total_returned": len(fused_results),
        "unresolved_or_ambiguous_retrieved": unresolved_cnt,
        "keyword_only_retrieved": keyword_only,
        "semantic_only_retrieved": semantic_only,
        "metadata_only_retrieved": metadata_only,
        "keyword_and_semantic_retrieved": keyword_and_semantic,
        "all_three_branches_retrieved": all_three,
    }
    return fused_results, diagnostics
