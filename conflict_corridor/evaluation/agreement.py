"""
Phase A7.4 — Inter-Annotator Agreement (IAA) Calculations.

Computes:
- Cohen's kappa (exact, for 2 independent reviewers)
- Fleiss' kappa (exact, for >= 3 independent reviewers with equal rater counts per item)
- Raw agreement percentage, disagreement count, and adjudication rate

Strict epistemic rules:
- Never computes agreement with < 2 independent reviewers (returns None + explicit status).
- Never invents a second reviewer.
- Keeps reviewer agreement conceptually distinct from ground-truth accuracy.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from typing import Any


def compute_cohens_kappa(paired_labels: list[tuple[str, str]]) -> float | None:
    """
    Exact Cohen's kappa for two independent reviewers over N paired items.
    Returns None if fewer than 2 paired items exist or denominator is 0.
    """
    n = len(paired_labels)
    if n < 2:
        return None
    agree = sum(1 for a, b in paired_labels if a == b)
    p_o = agree / n

    cats = sorted({a for a, _ in paired_labels} | {b for _, b in paired_labels})
    cnt_a = Counter(a for a, _ in paired_labels)
    cnt_b = Counter(b for _, b in paired_labels)
    p_e = sum((cnt_a[c] / n) * (cnt_b[c] / n) for c in cats)

    if abs(1.0 - p_e) < 1e-12:
        return 1.0 if abs(1.0 - p_o) < 1e-12 else 0.0
    return round((p_o - p_e) / (1.0 - p_e), 4)


def compute_fleiss_kappa(item_label_lists: list[list[str]]) -> float | None:
    """
    Exact Fleiss' kappa for N items each rated by k >= 2 independent reviewers.
    Returns None if fewer than 2 items or inconsistent/insufficient raters.
    """
    if len(item_label_lists) < 2:
        return None
    k_counts = {len(lst) for lst in item_label_lists}
    if len(k_counts) != 1:
        return None
    k = next(iter(k_counts))
    if k < 2:
        return None

    n_items = len(item_label_lists)
    cats = sorted({lbl for lst in item_label_lists for lbl in lst})
    if not cats:
        return None

    # P_i for each item
    p_i_sum = 0.0
    cat_totals = Counter()
    for lst in item_label_lists:
        c = Counter(lst)
        for cat, cnt in c.items():
            cat_totals[cat] += cnt
        p_i = (sum(cnt * cnt for cnt in c.values()) - k) / (k * (k - 1))
        p_i_sum += p_i

    p_bar = p_i_sum / n_items
    total_ratings = n_items * k
    p_e_bar = sum((cat_totals[cat] / total_ratings) ** 2 for cat in cats)

    if abs(1.0 - p_e_bar) < 1e-12:
        return 1.0 if abs(1.0 - p_bar) < 1e-12 else 0.0
    return round((p_bar - p_e_bar) / (1.0 - p_e_bar), 4)


def compute_agreement_summary(annotations: list[dict[str, Any]]) -> dict[str, Any]:
    """
    Summarize inter-annotator agreement across independent human annotations
    grouped by (record_type, record_id, dimension).
    """
    indep = [a for a in (annotations or []) if a.get("is_independent_review", True)]
    distinct_reviewers = sorted({str(a.get("reviewer_id") or "").strip() for a in indep if a.get("reviewer_id")})

    if len(distinct_reviewers) < 2:
        return {
            "status": "UNAVAILABLE_INSUFFICIENT_REVIEWERS",
            "reason": "At least 2 independent human reviewers are required to compute inter-annotator agreement.",
            "distinct_reviewer_count": len(distinct_reviewers),
            "paired_item_count": 0,
            "raw_agreement_rate": None,
            "disagreement_count": 0,
            "adjudicated_count": sum(1 for a in (annotations or []) if a.get("adjudication_status") == "ADJUDICATED"),
            "adjudication_rate": None,
            "cohens_kappa": None,
            "fleiss_kappa": None,
        }

    # Group latest independent label per reviewer per (record_type, record_id, dimension)
    by_item: dict[tuple, dict[str, str]] = defaultdict(dict)
    adjudicated_items: set[tuple] = set()
    for a in indep:
        key = (a.get("record_type"), a.get("record_id"), a.get("dimension"))
        rev = str(a.get("reviewer_id") or "").strip()
        if rev and a.get("label"):
            by_item[key][rev] = str(a["label"])
        if a.get("adjudication_status") == "ADJUDICATED":
            adjudicated_items.add(key)

    multi_rated = [rev_map for rev_map in by_item.values() if len(rev_map) >= 2]
    if not multi_rated:
        return {
            "status": "UNAVAILABLE_NO_OVERLAPPING_ITEMS",
            "reason": "Reviewers have not independently rated any overlapping items.",
            "distinct_reviewer_count": len(distinct_reviewers),
            "paired_item_count": 0,
            "raw_agreement_rate": None,
            "disagreement_count": 0,
            "adjudicated_count": len(adjudicated_items),
            "adjudication_rate": None,
            "cohens_kappa": None,
            "fleiss_kappa": None,
        }

    agreements = sum(1 for rm in multi_rated if len(set(rm.values())) == 1)
    disagreements = len(multi_rated) - agreements
    raw_rate = round(agreements / len(multi_rated), 4)
    adj_rate = round(len(adjudicated_items) / disagreements, 4) if disagreements > 0 else 0.0

    # Cohen's kappa when exactly 2 reviewers rated overlapping items
    cohen = None
    if len(distinct_reviewers) == 2:
        r1, r2 = distinct_reviewers[0], distinct_reviewers[1]
        pairs = [(rm[r1], rm[r2]) for rm in multi_rated if r1 in rm and r2 in rm]
        cohen = compute_cohens_kappa(pairs)

    # Fleiss' kappa when items have uniform rater count >= 2
    lists = [list(rm.values()) for rm in multi_rated]
    fleiss = compute_fleiss_kappa(lists)

    return {
        "status": "COMPUTED",
        "note": "Inter-annotator agreement measures reviewer consistency, not objective geopolitical ground truth.",
        "distinct_reviewer_count": len(distinct_reviewers),
        "paired_item_count": len(multi_rated),
        "raw_agreement_rate": raw_rate,
        "disagreement_count": disagreements,
        "adjudicated_count": len(adjudicated_items),
        "adjudication_rate": adj_rate,
        "cohens_kappa": cohen,
        "fleiss_kappa": fleiss,
    }
