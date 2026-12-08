"""
Phase A7.10 — Leakage-Free Benchmark Splitting & Reversible Calibration Guard.

Guarantees:
- Syndication clusters and event groups NEVER cross DEV / VALIDATION / HELD_OUT_TEST splits.
- Historical and modern evidence remain strictly separated.
- Calibration is blocked until minimum human-reviewed sample thresholds are satisfied.
- Any CalibrationSnapshot can be rolled back cleanly to a prior version.
"""
from __future__ import annotations

import hashlib
from collections import defaultdict
from typing import Any

from conflict_corridor.models import BenchmarkSplit, CalibrationSnapshot

MIN_CALIBRATION_HUMAN_SAMPLES = 30

DEFAULT_VERIFICATION_CONFIG = {
    "min_independent_clusters_for_supported_claim": 2,
    "min_independent_clusters_for_verified_relationship": 2,
    "rrf_k": 60,
    "semantic_min_cosine": 0.25,
    "syndication_min_title_tokens": 5,
    "syndication_jaccard_threshold": 0.80,
}


def assign_leakage_free_splits(
    items: list[dict[str, Any]],
    *,
    dev_ratio: float = 0.50,
    val_ratio: float = 0.25,
) -> dict[str, str]:
    """
    Deterministically assign items to DEV / VALIDATION / HELD_OUT_TEST grouped by
    connected components of (syndication_cluster_key, event_group_key) within each era
    so no syndicated cluster or underlying event can ever leak across splits.

    Returns {item_key: split_value}.
    """
    parent: dict[str, str] = {}

    def _find(x: str) -> str:
        while parent.get(x, x) != x:
            parent[x] = parent.get(parent[x], parent[x])
            x = parent[x]
        return x

    def _union(a: str, b: str) -> None:
        ra, rb = _find(a), _find(b)
        if ra != rb:
            if ra < rb:
                parent[rb] = ra
            else:
                parent[ra] = rb

    for item in items:
        ikey = str(item["item_key"])
        parent.setdefault(ikey, ikey)
        ck = str(item.get("syndication_cluster_key") or "").strip()
        ek = str(item.get("event_group_key") or "").strip()
        if ck:
            ck_node = f"ck:{ck}"
            parent.setdefault(ck_node, ck_node)
            _union(ikey, ck_node)
        if ek:
            ek_node = f"ek:{ek}"
            parent.setdefault(ek_node, ek_node)
            _union(ikey, ek_node)

    assignments: dict[str, str] = {}
    for item in items:
        ikey = str(item["item_key"])
        era = str(item.get("era_classification") or "MODERN").upper()
        root = _find(ikey)
        h = int(hashlib.sha256(f"{era}|{root}".encode("utf-8")).hexdigest()[:8], 16)
        frac = h / 0xFFFFFFFF
        if frac < dev_ratio:
            split = BenchmarkSplit.DEV
        elif frac < dev_ratio + val_ratio:
            split = BenchmarkSplit.VALIDATION
        else:
            split = BenchmarkSplit.HELD_OUT_TEST
        assignments[ikey] = split
    return assignments


def validate_split_isolation(items: list[dict[str, Any]]) -> dict[str, Any]:
    """Verify zero syndication-cluster or event-group leakage across splits."""
    cluster_splits: dict[str, set[str]] = defaultdict(set)
    event_splits: dict[str, set[str]] = defaultdict(set)

    for item in items:
        sp = str(item.get("split") or "")
        ck = str(item.get("syndication_cluster_key") or "").strip()
        ek = str(item.get("event_group_key") or "").strip()
        if ck:
            cluster_splits[ck].add(sp)
        if ek:
            event_splits[ek].add(sp)

    leaked_clusters = sorted(k for k, s in cluster_splits.items() if len(s) > 1)
    leaked_events = sorted(k for k, s in event_splits.items() if len(s) > 1)
    return {
        "isolated": not leaked_clusters and not leaked_events,
        "leaked_syndication_clusters": leaked_clusters,
        "leaked_event_groups": leaked_events,
    }


def evaluate_calibration_readiness(
    human_sample_count: int,
    *,
    min_required: int = MIN_CALIBRATION_HUMAN_SAMPLES,
) -> dict[str, Any]:
    ready = human_sample_count >= min_required
    return {
        "calibration_allowed": ready,
        "human_sample_count": human_sample_count,
        "min_required_samples": min_required,
        "missing_samples": max(0, min_required - human_sample_count),
        "status": "READY_FOR_CALIBRATION" if ready else "BLOCKED_INSUFFICIENT_HUMAN_LABELS",
        "policy": (
            "Verification thresholds are preserved unchanged until sufficient human-reviewed "
            "DEV/VALIDATION samples exist."
        ),
    }


def rollback_calibration_snapshot(target_version_key: str) -> CalibrationSnapshot:
    """
    Reversibly restore a previous CalibrationSnapshot as active while recording
    which active snapshot was rolled back.
    """
    current_active = CalibrationSnapshot.objects.filter(is_active=True).first()
    target = CalibrationSnapshot.objects.get(version_key=target_version_key)
    CalibrationSnapshot.objects.filter(is_active=True).update(is_active=False)
    target.is_active = True
    if current_active and current_active.id != target.id:
        target.rollback_from = current_active
    target.save(update_fields=["is_active", "rollback_from"])
    return target
