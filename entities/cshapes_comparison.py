from __future__ import annotations

import datetime
from collections import Counter
from django.db import connection

from entities.gis_models import (
    CShapes2Feature,
    CShapesCanonicalCrosswalk,
    CShapesCrosswalkAdjudicationLog,
    HistoricalBoundary,
)
from entities.models import CanonicalHistoricalEntity


CSHAPES_COVERAGE_START_YEAR = 1886
CSHAPES_COVERAGE_END_YEAR = 2019
ANNUAL_REFERENCE_MONTH = 7
ANNUAL_REFERENCE_DAY = 1

DISCREPANCY_CLASSIFICATIONS = (
    "identity_mismatch",
    "temporal_mismatch",
    "different_political_definitions",
    "incomplete_source_geometry",
    "genuine_territorial_disagreement",
    "insufficient_evidence",
)

CSHAPES_LICENSING_AND_PROVENANCE = {
    "dataset_version": "CShapes-2.0",
    "coding_system": "gleditsch-ward",
    "official_url": "https://icr.ethz.ch/data/cshapes/CShapes-2.0.geojson",
    "sha256_checksum": "384b1ea90b9419f30a858d7ec237c85a22c60d1b35b5f85f215a1204f9989d42",
    "citation": (
        "Schvitz, G., Rüegger, S., Girardin, L., Cederman, L.-E., Weidmann, N., & Gleditsch, K. S. (2022). "
        "Mapping The International System, 1886–2017: The CShapes 2.0 Dataset. Journal of Conflict Resolution 66(1), 144–161."
    ),
    "license": "CC BY-NC-SA 4.0",
    "restrictions": (
        "Attribution–NonCommercial–ShareAlike 4.0 International. Commercial redistribution is prohibited; "
        "derived geometries or public derivative layers require ShareAlike compliance and legal review. "
        "Stored strictly in isolated internal staging tables separate from unrestricted historical-basemaps."
    ),
    "authority_notice": (
        "Neither CShapes 2.0 nor historical-basemaps is treated as automatically authoritative. "
        "Low IoU does not automatically prove one source is incorrect. "
        "Source comparisons are strictly decoupled from Track B risk and forecasting outputs."
    ),
}


def _classify_discrepancy(
    *,
    hb_pct_of_cs: float,
    cs_pct_of_hb: float,
    iou: float,
    temporal_compat: bool,
    status_compat: bool,
) -> str:
    if not temporal_compat:
        return "temporal_mismatch"
    if not status_compat:
        return "different_political_definitions"
    if hb_pct_of_cs < 5.0 and cs_pct_of_hb >= 30.0:
        return "incomplete_source_geometry"
    if iou < 0.75:
        return "genuine_territorial_disagreement"
    return "insufficient_evidence"


def compare_cshapes_vs_historical_boundary(
    *,
    gwcode: int,
    year: int,
    hb_id: int,
    expected_canonical_id: str,
    ref_month: int = ANNUAL_REFERENCE_MONTH,
    ref_day: int = ANNUAL_REFERENCE_DAY,
) -> dict:
    """
    Phase 8.5B: Independent read-only spatial and temporal comparison between a CShapes 2.0
    feature (strictly within 1886–2019, reference date YYYY-07-01 by default) and a single
    HistoricalBoundary record. Never modifies either dataset or treats either as ground truth.
    """
    if year < CSHAPES_COVERAGE_START_YEAR or year > CSHAPES_COVERAGE_END_YEAR:
        return {
            "comparable": False,
            "reason": "outside_cshapes_coverage",
            "discrepancy_classification": "temporal_mismatch",
            "year": year,
            "coverage": [CSHAPES_COVERAGE_START_YEAR, CSHAPES_COVERAGE_END_YEAR],
            "expected_canonical_id": expected_canonical_id,
            "hb_id": hb_id,
        }

    ref_date = datetime.date(year, ref_month, ref_day)
    year_start = datetime.date(year, 1, 1)
    year_end = datetime.date(year, 12, 31)

    within_year = list(
        CShapes2Feature.objects.filter(
            gwcode=gwcode,
            start_date__lte=year_end,
            end_date__gte=year_start,
        ).order_by("start_date")
    )
    active = CShapes2Feature.active_on(ref_date).filter(gwcode=gwcode).first()
    hb = HistoricalBoundary.objects.filter(id=hb_id).first()

    if not active or not hb:
        return {
            "comparable": False,
            "reason": "missing_record",
            "discrepancy_classification": "insufficient_evidence",
            "year": year,
            "reference_date": ref_date.isoformat(),
            "gwcode": gwcode,
            "hb_id": hb_id,
        }

    if hb.start_year != year:
        return {
            "comparable": False,
            "reason": "temporal_mismatch",
            "discrepancy_classification": "temporal_mismatch",
            "year": year,
            "hb_year": hb.start_year,
            "reference_date": ref_date.isoformat(),
        }

    canon = CanonicalHistoricalEntity.objects.filter(canonical_id=expected_canonical_id).first()
    cw = CShapesCanonicalCrosswalk.objects.filter(
        cshapes_gwcode=gwcode, candidate_entity=canon
    ).first() if canon else None

    canon_temporal_compat = True
    if canon:
        if canon.start_year is not None and year < canon.start_year:
            canon_temporal_compat = False
        if canon.end_year is not None and year > canon.end_year:
            canon_temporal_compat = False
    cshapes_temporal_compat = active.start_date <= ref_date <= active.end_date
    temporal_compat = canon_temporal_compat and cshapes_temporal_compat
    status_compat = active.political_status in ("independent", "independent_gw_state")

    with connection.cursor() as cur:
        cur.execute(
            """
            WITH cs AS (
                SELECT ST_Transform(geom, 6933) AS g, geom_is_valid, area_computed_km2
                FROM entities_cshapes2feature WHERE id = %s
            ),
            hb AS (
                SELECT ST_Transform(geom, 6933) AS g, ST_IsValid(geom) AS hb_valid,
                       ROUND((ST_Area(ST_Transform(geom, 6933)) / 1000000.0)::numeric, 2) AS hb_area
                FROM entities_historicalboundary WHERE id = %s
            )
            SELECT
                cs.geom_is_valid,
                hb.hb_valid,
                cs.area_computed_km2,
                hb.hb_area,
                ROUND((ST_Area(ST_Intersection(ST_MakeValid(cs.g), ST_MakeValid(hb.g))) / 1000000.0)::numeric, 2) AS inter_km2,
                ROUND((ST_Area(ST_Difference(ST_MakeValid(cs.g), ST_MakeValid(hb.g))) / 1000000.0)::numeric, 2) AS cs_only_km2,
                ROUND((ST_Area(ST_Difference(ST_MakeValid(hb.g), ST_MakeValid(cs.g))) / 1000000.0)::numeric, 2) AS hb_only_km2
            FROM cs, hb
            """,
            [active.id, hb.id],
        )
        row = cur.fetchone()

    cs_area = float(row[2] or 0.0)
    hb_area = float(row[3] or 0.0)
    inter = float(row[4] or 0.0)
    cs_only = float(row[5] or 0.0)
    hb_only = float(row[6] or 0.0)
    union_area = round(cs_area + hb_area - inter, 2)
    sym_diff = round(cs_only + hb_only, 2)
    iou = round(inter / union_area, 4) if union_area > 0 else 0.0
    hb_pct_of_cs = round((hb_area / cs_area) * 100.0, 2) if cs_area > 0 else 0.0
    pct_cs_covered_by_hb = round((inter / cs_area) * 100.0, 2) if cs_area > 0 else 0.0
    pct_hb_covered_by_cs = round((inter / hb_area) * 100.0, 2) if hb_area > 0 else 0.0

    discrepancy = _classify_discrepancy(
        hb_pct_of_cs=hb_pct_of_cs,
        cs_pct_of_hb=pct_hb_covered_by_cs,
        iou=iou,
        temporal_compat=temporal_compat,
        status_compat=status_compat,
    )

    return {
        "comparable": True,
        "expected_canonical_id": expected_canonical_id,
        "canonical_identity_confidence": {
            "entity_confidence": canon.identity_confidence if canon else None,
            "crosswalk_classification": cw.match_classification if cw else "unresolved",
            "crosswalk_review_status": cw.review_status if cw else "unresolved",
        },
        "year": year,
        "reference_date": ref_date.isoformat(),
        "temporal_interval_compatible": temporal_compat,
        "within_year_cshapes_transitions": len(within_year),
        "within_year_transitions_detail": [
            {
                "source_feature_id": f.source_feature_id,
                "start_date": f.start_date.isoformat(),
                "end_date": f.end_date.isoformat(),
                "area_computed_km2": f.area_computed_km2,
                "capname": f.capname,
            }
            for f in within_year
        ],
        "cshapes": {
            "source_feature_id": active.source_feature_id,
            "gwcode": active.gwcode,
            "cntry_name": active.cntry_name,
            "start_date": active.start_date.isoformat(),
            "end_date": active.end_date.isoformat(),
            "political_status": active.political_status,
            "capname": active.capname,
            "btype": active.btype,
            "geom_is_valid": bool(row[0]),
            "area_source": active.area_source,
            "area_computed_km2": cs_area,
        },
        "historical_basemaps": {
            "hb_id": hb.id,
            "entity_name": hb.entity_name,
            "iso3": hb.iso3,
            "start_year": hb.start_year,
            "source_dataset": hb.source_dataset,
            "geom_is_valid": bool(row[1]),
            "area_computed_km2": hb_area,
        },
        "comparison": {
            "intersection_km2": inter,
            "union_km2": union_area,
            "symmetric_difference_km2": sym_diff,
            "cshapes_only_km2": cs_only,
            "historical_basemaps_only_km2": hb_only,
            "iou": iou,
            "pct_of_cshapes_covered_by_hb": pct_cs_covered_by_hb,
            "pct_of_hb_covered_by_cshapes": pct_hb_covered_by_cs,
            "hb_area_pct_of_cshapes": hb_pct_of_cs,
            "discrepancy_classification": discrepancy,
            "note": "Low IoU is a diagnostic signal, not automatic proof that either source is incorrect.",
        },
    }


def build_crosswalk_review_summary() -> dict:
    """Summarize all 258 CShapes crosswalk candidates without auto-approving any mapping."""
    all_rows = list(
        CShapesCanonicalCrosswalk.objects.select_related("candidate_entity")
        .all()
        .order_by("match_classification", "cshapes_gwcode")
    )
    by_class = Counter(r.match_classification for r in all_rows)
    by_review = Counter(r.review_status for r in all_rows)
    prioritized = [
        {
            "cshapes_gwcode": r.cshapes_gwcode,
            "cshapes_name": r.cshapes_name,
            "cshapes_status": r.cshapes_status,
            "cshapes_start_date": r.cshapes_start_date.isoformat(),
            "cshapes_end_date": r.cshapes_end_date.isoformat(),
            "candidate_entity_id": r.candidate_entity.canonical_id if r.candidate_entity else None,
            "candidate_entity_name": r.candidate_entity.primary_name if r.candidate_entity else None,
            "candidate_entity_validity": (
                [r.candidate_entity.start_year, r.candidate_entity.end_year]
                if r.candidate_entity
                else None
            ),
            "match_classification": r.match_classification,
            "temporal_compatible": r.temporal_compatible,
            "political_status_compatible": r.political_status_compatible,
            "proposed_valid_from": r.proposed_valid_from.isoformat() if r.proposed_valid_from else None,
            "proposed_valid_to": r.proposed_valid_to.isoformat() if r.proposed_valid_to else None,
            "evidence_quality": r.evidence_quality,
            "evidence_references": r.evidence_references,
            "political_identity_interpretation": r.political_identity_interpretation,
            "territorial_continuity_note": r.territorial_continuity_note,
            "contradictory_evidence": r.contradictory_evidence,
            "review_status": r.review_status,
            "review_rationale": r.review_rationale,
            "reviewer_identity": r.reviewer_identity,
            "matching_rationale": r.matching_rationale,
        }
        for r in all_rows
        if r.match_classification != "unresolved"
    ]
    approved = [p for p in prioritized if p["review_status"] in ("approved_date_bounded", "approved_full_period")]
    proposed = [p for p in prioritized if p["review_status"] == "pending_review"]
    return {
        "total_candidates": len(all_rows),
        "by_classification": dict(by_class),
        "by_review_status": dict(by_review),
        "approved_count": len(approved),
        "proposed_pending_count": len(proposed),
        "approved_mappings": approved,
        "proposed_mappings": proposed,
        "prioritized_candidates": prioritized,
        "unresolved_count": by_class.get("unresolved", 0),
        "adjudication_log_count": CShapesCrosswalkAdjudicationLog.objects.count(),
    }


def build_priority_comparison_report() -> dict:
    """Run independent comparisons for the 3 priority cases + out-of-coverage + crosswalk review."""
    priority_cases = [
        ("Russia 2000", 365, 2000, 9133, "ENT_RUSSIA"),
        ("Russia 2010", 365, 2010, 9327, "ENT_RUSSIA"),
        ("Russia 2012", 365, 2012, 9522, "ENT_RUSSIA"),
        ("Russian Empire 1914", 365, 1914, 7857, "ENT_RUSSIAN_EMPIRE"),
        ("Turkey 1930 (X_TURKEY fragment)", 640, 1930, 8196, "ENT_TURKEY"),
        ("Turkey 1930 (Republic of Turkey)", 640, 1930, 8197, "ENT_TURKEY"),
    ]
    out_of_coverage_cases = [
        ("France 1871–1880", 220, 1871, 6571, "ENT_FRANCE"),
        ("Russian Empire 1871–1880", 365, 1871, 6682, "ENT_RUSSIAN_EMPIRE"),
        ("Qing Dynasty 1815", 710, 1815, 6202, "ENT_QING_DYNASTY"),
        ("Holy Roman Empire 1279", 255, 1279, 476, "ENT_HOLY_ROMAN_EMPIRE"),
        ("Western Roman Empire 500", 325, 500, 9778, "ENT_WESTERN_ROMAN_EMPIRE"),
    ]

    return {
        "licensing_and_provenance": CSHAPES_LICENSING_AND_PROVENANCE,
        "reference_date_convention": f"YYYY-{ANNUAL_REFERENCE_MONTH:02d}-{ANNUAL_REFERENCE_DAY:02d} (mid-year)",
        "cshapes_coverage": [CSHAPES_COVERAGE_START_YEAR, CSHAPES_COVERAGE_END_YEAR],
        "priority_comparisons": [
            {
                "label": label,
                **compare_cshapes_vs_historical_boundary(
                    gwcode=gw, year=yr, hb_id=hbid, expected_canonical_id=cid
                ),
            }
            for label, gw, yr, hbid, cid in priority_cases
        ],
        "out_of_coverage": [
            {
                "label": label,
                **compare_cshapes_vs_historical_boundary(
                    gwcode=gw, year=yr, hb_id=hbid, expected_canonical_id=cid
                ),
            }
            for label, gw, yr, hbid, cid in out_of_coverage_cases
        ],
        "crosswalk_review": build_crosswalk_review_summary(),
    }
