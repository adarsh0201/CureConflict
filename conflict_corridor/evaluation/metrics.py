"""
Retrieval Evaluation Metrics Module (Phase A2).

Strict epistemic rule:
- Precision@K, Recall@K, MRR, and nDCG@K are computed ONLY when human-reviewed
  annotations exist for the query.
- Unlabelled runs return None for label-dependent metrics with status
  'UNLABELLED_AWAITING_HUMAN_REVIEW' — never fabricated scores.
"""
from __future__ import annotations

import math
from typing import Any


def compute_query_metrics(
    retrieved_keys: list[str],
    annotations_by_key: dict[str, dict[str, Any]],
    *,
    latency_ms: float,
    independent_cluster_count: int,
    era_leakage_count: int = 0,
    k_values: tuple[int, ...] = (5, 10, 20),
) -> dict[str, Any]:
    total = len(retrieved_keys)
    reviewed_labels = [
        annotations_by_key[k]["relevance_label"]
        for k in retrieved_keys
        if k in annotations_by_key and annotations_by_key[k].get("relevance_label") != "UNREVIEWED"
    ]
    total_known_relevant = sum(
        1 for a in annotations_by_key.values() if a.get("relevance_label") == "RELEVANT"
    )

    structural = {
        "retrieved_count": total,
        "independent_cluster_count": independent_cluster_count,
        "source_diversity_ratio": round(independent_cluster_count / total, 4) if total else None,
        "era_leakage_count": era_leakage_count,
        "era_leakage_rate": round(era_leakage_count / total, 4) if total else 0.0,
        "latency_ms": round(latency_ms, 2),
        "reviewed_count": len(reviewed_labels),
        "unreviewed_count": total - len(reviewed_labels),
    }

    if not reviewed_labels:
        return {
            "label_status": "UNLABELLED_AWAITING_HUMAN_REVIEW",
            "structural": structural,
            "precision_at_k": {f"P@{k}": None for k in k_values},
            "recall_at_k": {f"R@{k}": None for k in k_values},
            "mrr": None,
            "ndcg_at_10": None,
            "relevant_rate": None,
            "mentions_only_rate": None,
            "irrelevant_rate": None,
            "uncertain_rate": None,
        }

    def _is_rel(key: str) -> int:
        lbl = (annotations_by_key.get(key) or {}).get("relevance_label")
        return 1 if lbl == "RELEVANT" else 0

    precision_at_k = {}
    recall_at_k = {}
    for k in k_values:
        top = retrieved_keys[:k]
        denom = len(top)
        hits = sum(_is_rel(x) for x in top)
        precision_at_k[f"P@{k}"] = round(hits / denom, 4) if denom else 0.0
        recall_at_k[f"R@{k}"] = round(hits / total_known_relevant, 4) if total_known_relevant else None

    mrr = 0.0
    for idx, key in enumerate(retrieved_keys, start=1):
        if _is_rel(key):
            mrr = round(1.0 / idx, 4)
            break

    # nDCG@10 (RELEVANT=2, MENTIONS_ONLY=1, others=0)
    def _gain(key: str) -> float:
        lbl = (annotations_by_key.get(key) or {}).get("relevance_label")
        if lbl == "RELEVANT":
            return 2.0
        if lbl == "MENTIONS_ONLY":
            return 1.0
        return 0.0

    dcg = sum(_gain(k) / math.log2(i + 2) for i, k in enumerate(retrieved_keys[:10]))
    ideal_gains = sorted((_gain(k) for k in annotations_by_key.keys()), reverse=True)[:10]
    idcg = sum(g / math.log2(i + 2) for i, g in enumerate(ideal_gains))
    ndcg_10 = round(dcg / idcg, 4) if idcg > 0 else None

    n_rev = len(reviewed_labels)
    rel_cnt = sum(1 for x in reviewed_labels if x == "RELEVANT")
    men_cnt = sum(1 for x in reviewed_labels if x == "MENTIONS_ONLY")
    irr_cnt = sum(1 for x in reviewed_labels if x == "IRRELEVANT")
    unc_cnt = sum(1 for x in reviewed_labels if x == "UNCERTAIN")

    return {
        "label_status": "LABELLED_PARTIAL" if len(reviewed_labels) < total else "LABELLED_COMPLETE",
        "structural": structural,
        "precision_at_k": precision_at_k,
        "recall_at_k": recall_at_k,
        "mrr": mrr,
        "ndcg_at_10": ndcg_10,
        "relevant_rate": round(rel_cnt / n_rev, 4),
        "mentions_only_rate": round(men_cnt / n_rev, 4),
        "irrelevant_rate": round(irr_cnt / n_rev, 4),
        "uncertain_rate": round(unc_cnt / n_rev, 4),
    }


def compute_claim_review_metrics(annotations: list[dict[str, Any]]) -> dict[str, Any]:
    """
    Phase A5 — Compute human-reviewed claim verification metrics.
    Returns unavailable (None) when no human-reviewed annotations exist; never fabricates scores.
    """
    reviewed = [a for a in (annotations or []) if a.get("overall_status") and a.get("overall_status") != "UNREVIEWED"]
    if not reviewed:
        return {
            "label_status": "UNLABELLED_AWAITING_HUMAN_REVIEW",
            "reviewed_count": 0,
            "correct_rate": None,
            "partially_correct_rate": None,
            "incorrect_rate": None,
            "uncertain_rate": None,
        }
    n = len(reviewed)
    return {
        "label_status": "HUMAN_REVIEWED",
        "reviewed_count": n,
        "correct_rate": round(sum(1 for a in reviewed if a["overall_status"] == "RELEVANT") / n, 4),
        "partially_correct_rate": round(sum(1 for a in reviewed if a["overall_status"] == "PARTIALLY_CORRECT") / n, 4),
        "incorrect_rate": round(sum(1 for a in reviewed if a["overall_status"] == "INCORRECT") / n, 4),
        "uncertain_rate": round(sum(1 for a in reviewed if a["overall_status"] == "UNCERTAIN") / n, 4),
    }
