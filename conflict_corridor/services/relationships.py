"""
Conflict Corridor — Country & Territory Relationship Intelligence (Read-Only).

Scope:
- Country and territory actors ONLY (non-state actors deferred to a future canonical Actor registry).
- Strict bilateral interactions only (primary_territory != secondary_territory); self-pairs are
  excluded from bilateral counts and disclosed separately.
- Reports raw and URL-deduplicated interaction counts separately.
- Explicitly distinguishes registered tracked TerritoryPairs from observed event co-occurrences.
"""
from __future__ import annotations

from collections import defaultdict
from typing import Any

from django.db.models import F

from entities.models import TerritoryPair
from events.models import ProcessedEvent
from conflict_corridor.services.event_intelligence import apply_event_filters


def build_country_relationships(params: dict[str, Any] | None = None) -> dict[str, Any]:
    params = params or {}
    try:
        limit = max(1, min(100, int(params.get("limit") or 30)))
    except (TypeError, ValueError):
        limit = 30

    base_qs = ProcessedEvent.objects.select_related(
        "raw_event", "raw_event__source", "primary_territory", "secondary_territory", "resolution_audit"
    )
    filtered_qs = apply_event_filters(base_qs, params)

    both_qs = filtered_qs.filter(
        primary_territory__isnull=False,
        secondary_territory__isnull=False,
    )
    self_pair_count = both_qs.filter(primary_territory_id=F("secondary_territory_id")).count()
    strict_qs = both_qs.exclude(primary_territory_id=F("secondary_territory_id"))

    tracked_lookup = {}
    for tp in TerritoryPair.objects.select_related("territory_a", "territory_b"):
        key = tuple(sorted((tp.territory_a.iso3, tp.territory_b.iso3)))
        tracked_lookup[key] = {
            "is_active": tp.is_active,
            "description": tp.description,
        }

    pair_buckets: dict[tuple[str, str], dict[str, Any]] = {}
    pair_urls: dict[tuple[str, str], set[str]] = defaultdict(set)
    pair_empty_url_cnt: dict[tuple[str, str], int] = defaultdict(int)
    pair_categories: dict[tuple[str, str], dict[str, int]] = defaultdict(lambda: defaultdict(int))

    for row in strict_qs.values(
        "id",
        "category",
        "primary_territory__iso3",
        "primary_territory__name",
        "secondary_territory__iso3",
        "secondary_territory__name",
        "raw_event__url",
        "raw_event__published_at",
        "raw_event__source__source_type",
    ):
        a_iso = row["primary_territory__iso3"]
        b_iso = row["secondary_territory__iso3"]
        a_name = row["primary_territory__name"]
        b_name = row["secondary_territory__name"]
        if a_iso <= b_iso:
            key = (a_iso, b_iso)
            names = (a_name, b_name)
        else:
            key = (b_iso, a_iso)
            names = (b_name, a_name)

        if key not in pair_buckets:
            tracked_info = tracked_lookup.get(key)
            pair_buckets[key] = {
                "pair_code": f"{key[0]}-{key[1]}",
                "territory_a": {"iso3": key[0], "name": names[0]},
                "territory_b": {"iso3": key[1], "name": names[1]},
                "is_tracked_pair": tracked_info is not None,
                "relationship_basis": (
                    "tracked_bilateral_pair" if tracked_info is not None else "observed_co_occurrence"
                ),
                "raw_event_count": 0,
                "url_deduplicated_count": 0,
                "latest_published_at": None,
                "sources": set(),
            }

        bucket = pair_buckets[key]
        bucket["raw_event_count"] += 1
        url = (row["raw_event__url"] or "").strip()
        if url:
            pair_urls[key].add(url)
        else:
            pair_empty_url_cnt[key] += 1

        pair_categories[key][row["category"]] += 1
        if row["raw_event__source__source_type"]:
            bucket["sources"].add(row["raw_event__source__source_type"])
        pub = row["raw_event__published_at"]
        if pub and (bucket["latest_published_at"] is None or pub > bucket["latest_published_at"]):
            bucket["latest_published_at"] = pub

    # Ensure all registered tracked pairs appear even if 0 events match current filter
    if not params.get("territory") and not params.get("pair") and not params.get("q"):
        for tp in TerritoryPair.objects.select_related("territory_a", "territory_b"):
            key = tuple(sorted((tp.territory_a.iso3, tp.territory_b.iso3)))
            if key not in pair_buckets:
                a_t, b_t = (
                    (tp.territory_a, tp.territory_b)
                    if tp.territory_a.iso3 <= tp.territory_b.iso3
                    else (tp.territory_b, tp.territory_a)
                )
                pair_buckets[key] = {
                    "pair_code": f"{key[0]}-{key[1]}",
                    "territory_a": {"iso3": a_t.iso3, "name": a_t.name},
                    "territory_b": {"iso3": b_t.iso3, "name": b_t.name},
                    "is_tracked_pair": True,
                    "relationship_basis": "tracked_bilateral_pair",
                    "raw_event_count": 0,
                    "url_deduplicated_count": 0,
                    "latest_published_at": None,
                    "sources": set(),
                }

    rows = []
    for key, b in pair_buckets.items():
        dedup_cnt = len(pair_urls[key]) + pair_empty_url_cnt[key]
        rows.append(
            {
                "pair_code": b["pair_code"],
                "territory_a": b["territory_a"],
                "territory_b": b["territory_b"],
                "is_tracked_pair": b["is_tracked_pair"],
                "relationship_basis": b["relationship_basis"],
                "raw_event_count": b["raw_event_count"],
                "url_deduplicated_count": dedup_cnt,
                "category_breakdown": dict(sorted(pair_categories[key].items(), key=lambda kv: (-kv[1], kv[0]))),
                "sources": sorted(b["sources"]),
                "latest_published_at": b["latest_published_at"].isoformat() if b["latest_published_at"] else None,
            }
        )

    rows.sort(
        key=lambda r: (
            -r["url_deduplicated_count"],
            -r["raw_event_count"],
            not r["is_tracked_pair"],
            r["pair_code"],
        )
    )

    total_raw_bilateral = sum(r["raw_event_count"] for r in rows)
    total_dedup_bilateral = sum(r["url_deduplicated_count"] for r in rows)

    return {
        "actor_scope": "countries_and_territories_only",
        "non_state_actors_note": (
            "Non-state actors (armed groups, IGOs, political organizations) are intentionally excluded "
            "from Phase 1–2 until a dedicated canonical Actor registry is implemented."
        ),
        "methodology_note": (
            "Bilateral rows count events where both primary and secondary territories resolved to distinct "
            "countries. Co-occurrence in news/GDELT reports indicates shared mention, not confirmed diplomatic "
            "or military causation."
        ),
        "summary": {
            "distinct_bilateral_pairs": len(rows),
            "tracked_pairs_count": sum(1 for r in rows if r["is_tracked_pair"]),
            "strict_bilateral_raw_total": total_raw_bilateral,
            "strict_bilateral_url_deduplicated_total": total_dedup_bilateral,
            "excluded_self_pair_events": self_pair_count,
        },
        "results": rows[:limit],
    }
