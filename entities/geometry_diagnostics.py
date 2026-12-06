from __future__ import annotations

from collections import defaultdict
from django.db import connection

from entities.models import CanonicalHistoricalEntity, HistoricalEntityAlias


def build_geometry_diagnostics(boundary_matcher) -> dict:
    """
    Phase 8.4B1 Read-Only Geometry Diagnostics Layer.
    Emits warnings only — never rejects, repairs, simplifies, or replaces geometry.
    """
    zero_area_or_empty = []
    invalid_geometries = []
    severe_area_reductions = []
    suspicious_small_fragments = []
    long_running_identical_geometries = []

    with connection.cursor() as cur:
        # 1. Zero-area and empty geometries across all HistoricalBoundary rows
        cur.execute(
            """
            SELECT id, entity_name, iso3, start_year, source_dataset,
                   ST_IsEmpty(geom),
                   ROUND((ST_Area(ST_Transform(geom, 6933)) / 1000000.0)::numeric, 3) AS area_km2
            FROM entities_historicalboundary
            WHERE ST_IsEmpty(geom)
               OR ST_Area(ST_Transform(geom, 6933)) <= 0.0
            ORDER BY start_year, id
            """
        )
        for r in cur.fetchall():
            zero_area_or_empty.append(
                {
                    "hb_id": r[0],
                    "entity_name": r[1],
                    "iso3": r[2],
                    "start_year": r[3],
                    "source_dataset": r[4],
                    "is_empty": bool(r[5]),
                    "area_km2": float(r[6]) if r[6] is not None else 0.0,
                    "warning": "Zero-area or empty geometry (warning only; record preserved).",
                }
            )

        # 2. Invalid geometries across all HistoricalBoundary rows
        cur.execute(
            """
            SELECT id, entity_name, iso3, start_year, source_dataset, ST_IsValidReason(geom)
            FROM entities_historicalboundary
            WHERE NOT ST_IsValid(geom)
            ORDER BY start_year, id
            """
        )
        for r in cur.fetchall():
            invalid_geometries.append(
                {
                    "hb_id": r[0],
                    "entity_name": r[1],
                    "iso3": r[2],
                    "start_year": r[3],
                    "source_dataset": r[4],
                    "reason": r[5],
                    "warning": "Topologically invalid geometry (warning only; record preserved).",
                }
            )

    # 3-5. Per-canonical-entity valid snapshot diagnostics
    aliases_by_ent: dict[int, list[HistoricalEntityAlias]] = defaultdict(list)
    for alias in HistoricalEntityAlias.objects.all():
        aliases_by_ent[alias.entity_id].append(alias)

    entities = list(CanonicalHistoricalEntity.objects.all().order_by("canonical_id"))
    all_matched_ids: set[int] = set()
    ent_hb_ids: dict[str, list[int]] = {}
    for ent in entities:
        qs = boundary_matcher(ent, aliases_by_ent[ent.id])
        if ent.start_year is not None:
            qs = qs.filter(start_year__gte=ent.start_year)
        if ent.end_year is not None:
            qs = qs.filter(start_year__lte=ent.end_year)
        ids = list(qs.values_list("id", flat=True))
        ent_hb_ids[ent.canonical_id] = ids
        all_matched_ids.update(ids)

    hb_stats: dict[int, dict] = {}
    if all_matched_ids:
        with connection.cursor() as cur:
            cur.execute(
                """
                SELECT id, entity_name, iso3, start_year,
                       ROUND((ST_Area(ST_Transform(geom, 6933)) / 1000000.0)::numeric, 2) AS area_km2,
                       md5(ST_AsEWKB(geom)) AS geom_md5
                FROM entities_historicalboundary
                WHERE id = ANY(%s)
                """,
                [list(all_matched_ids)],
            )
            for r in cur.fetchall():
                hb_stats[r[0]] = {
                    "hb_id": r[0],
                    "entity_name": r[1],
                    "iso3": r[2],
                    "start_year": r[3],
                    "area_km2": float(r[4]) if r[4] is not None else 0.0,
                    "geom_md5": r[5][:12],
                }

    for ent in entities:
        snaps = sorted(
            (hb_stats[bid] for bid in ent_hb_ids[ent.canonical_id] if bid in hb_stats),
            key=lambda x: (x["start_year"], x["hb_id"]),
        )
        if not snaps:
            continue

        max_area = max(s["area_km2"] for s in snaps)

        # Severe area reductions (>= 80% drop between adjacent distinct years)
        by_year: dict[int, float] = {}
        for s in snaps:
            by_year[s["start_year"]] = max(by_year.get(s["start_year"], 0.0), s["area_km2"])
        ordered_years = sorted(by_year.items())
        for (y1, a1), (y2, a2) in zip(ordered_years, ordered_years[1:]):
            if a1 > 0 and ((a1 - a2) / a1) >= 0.80:
                pct = round(((a2 - a1) / a1) * 100.0, 1)
                severe_area_reductions.append(
                    {
                        "canonical_id": ent.canonical_id,
                        "entity_name": ent.primary_name,
                        "from_year": y1,
                        "from_area_km2": a1,
                        "to_year": y2,
                        "to_area_km2": a2,
                        "change_pct": pct,
                        "warning": f"Severe area reduction ({pct}%) between {y1} and {y2}.",
                    }
                )

        # Suspiciously small polygon fragments (< 2,000 km2 for polities with max_area >= 100,000 km2)
        if max_area >= 100_000.0:
            for s in snaps:
                if 0.0 < s["area_km2"] < 2_000.0:
                    suspicious_small_fragments.append(
                        {
                            "canonical_id": ent.canonical_id,
                            "entity_name": ent.primary_name,
                            "hb_id": s["hb_id"],
                            "start_year": s["start_year"],
                            "area_km2": s["area_km2"],
                            "entity_max_area_km2": max_area,
                            "warning": "Suspiciously small polygon fragment relative to entity scale.",
                        }
                    )

        # Long-running identical geometries (>= 3 distinct snapshot years sharing identical WKB hash)
        by_md5: dict[str, set[int]] = defaultdict(set)
        for s in snaps:
            by_md5[s["geom_md5"]].add(s["start_year"])
        for h, yrs in by_md5.items():
            if len(yrs) >= 3:
                sorted_yrs = sorted(yrs)
                long_running_identical_geometries.append(
                    {
                        "canonical_id": ent.canonical_id,
                        "entity_name": ent.primary_name,
                        "geom_md5": h,
                        "snapshot_count": len(sorted_yrs),
                        "years": sorted_yrs,
                        "warning": f"Identical geometry persisted unchanged across {len(sorted_yrs)} snapshots ({sorted_yrs[0]}..{sorted_yrs[-1]}).",
                    }
                )

    return {
        "counts": {
            "zero_area_or_empty": len(zero_area_or_empty),
            "invalid_geometries": len(invalid_geometries),
            "severe_area_reductions": len(severe_area_reductions),
            "suspicious_small_fragments": len(suspicious_small_fragments),
            "long_running_identical_geometries": len(long_running_identical_geometries),
        },
        "zero_area_or_empty": zero_area_or_empty,
        "invalid_geometries": invalid_geometries,
        "severe_area_reductions": severe_area_reductions,
        "suspicious_small_fragments": suspicious_small_fragments,
        "long_running_identical_geometries": long_running_identical_geometries,
    }
