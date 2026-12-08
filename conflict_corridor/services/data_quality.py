"""
Conflict Corridor — Data Quality, Provenance & Sufficiency Service (Read-Only).

Exposes live ingestion health, duplicate URL/title counts, territory attribution
audit breakdown, and Track B 30-day forecasting gate status without modifying
Track B models or ingestion pipelines.
"""
from __future__ import annotations

from typing import Any

from django.db.models import Count

from entities.models import Territory, TerritoryPair
from events.models import ProcessedEvent, TerritoryResolutionAudit
from ingestion.models import IngestionRun, RawEvent
from ingestion.monitoring import build_ingestion_health_report, build_temporal_coverage_report
from prediction.registry import get_approved_model
from prediction.tasks import MIN_OBSERVATION_DAYS, evaluate_pair_eligibility, evaluate_territory_eligibility


def build_conflict_data_quality(days: int = 30) -> dict[str, Any]:
    days = max(7, min(90, int(days)))

    raw_total = RawEvent.objects.count()
    processed_total = ProcessedEvent.objects.count()
    pending_raw = RawEvent.objects.filter(status=RawEvent.ProcessingStatus.PENDING).count()
    failed_raw = RawEvent.objects.filter(status=RawEvent.ProcessingStatus.FAILED).count()

    dup_url_groups = (
        RawEvent.objects.exclude(url="")
        .values("url")
        .annotate(c=Count("id"))
        .filter(c__gt=1)
        .count()
    )
    dup_title_groups = (
        RawEvent.objects.exclude(title="")
        .values("title")
        .annotate(c=Count("id"))
        .filter(c__gt=1)
        .count()
    )

    audit_breakdown = [
        {
            "status": r["resolution_status"],
            "confidence": r["resolution_confidence"],
            "count": r["cnt"],
        }
        for r in TerritoryResolutionAudit.objects.values("resolution_status", "resolution_confidence")
        .annotate(cnt=Count("id"))
        .order_by("-cnt")
    ]

    recent_runs = [
        {
            "source_label": r.source_label,
            "status": r.status,
            "started_at": r.started_at.isoformat() if r.started_at else None,
            "completed_at": r.completed_at.isoformat() if r.completed_at else None,
            "records_fetched": r.records_fetched,
            "records_created": r.records_created,
            "duplicates_detected": r.duplicates_detected,
            "failures": r.failures,
        }
        for r in IngestionRun.objects.order_by("-started_at")[:10]
    ]

    ing_health = build_ingestion_health_report(lookback_days=days)
    temp_cov = build_temporal_coverage_report(lookback_days=days)

    pair_elig = []
    for tp in TerritoryPair.objects.select_related("territory_a", "territory_b").order_by(
        "territory_a__iso3", "territory_b__iso3"
    ):
        el = evaluate_pair_eligibility(tp)
        pair_elig.append(
            {
                "pair": f"{tp.territory_a.iso3}-{tp.territory_b.iso3}",
                "eligible": el["eligible"],
                "status": el["status"],
                "distinct_observation_days": el["distinct_observation_days"],
                "resolved_event_count": el["resolved_event_count"],
                "reasons": el["reasons"],
            }
        )

    approved_model = get_approved_model()
    eligible_pairs_count = sum(1 for p in pair_elig if p["eligible"])
    prod_status = "active" if approved_model else "insufficient_data"
    disclosure = (
        f"Approved production model active ({approved_model.model_name} v{approved_model.version})."
        if approved_model
        else (
            f"Production forecasts are disabled (insufficient_data): minimum {MIN_OBSERVATION_DAYS} "
            f"distinct observation days and an approved calibrated model are required before forecasting."
        )
    )

    return {
        "corpus_summary": {
            "raw_events_total": raw_total,
            "processed_events_total": processed_total,
            "pending_raw_events": pending_raw,
            "failed_raw_events": failed_raw,
            "duplicate_url_groups": dup_url_groups,
            "duplicate_title_groups": dup_title_groups,
        },
        "attribution_audit_breakdown": audit_breakdown,
        "ingestion_health": ing_health,
        "temporal_coverage": {
            "lookback_days": temp_cov.get("lookback_days"),
            "consecutive_day_streak": temp_cov.get("consecutive_day_streak"),
            "missing_dates_count": temp_cov.get("missing_dates_count"),
            "active_days_count": temp_cov.get("active_days_count"),
        },
        "recent_ingestion_runs": recent_runs,
        "track_b_gate": {
            "production_status": prod_status,
            "disclosure": disclosure,
            "eligible_pairs_count": eligible_pairs_count,
            "pair_eligibility": pair_elig,
            "minimum_gate_days": MIN_OBSERVATION_DAYS,
        },
        "epistemic_notes": [
            "Published timestamps (published_at) and ingestion timestamps (ingested_at) are stored and displayed separately.",
            "Raw event counts and URL-deduplicated counts are always distinguished to expose syndication/duplication.",
            "Track A Historical Context is strictly separated from Track B modern observed event series.",
            "Game Theory models remain independent and are not connected to Conflict Corridor event metrics.",
        ],
    }
