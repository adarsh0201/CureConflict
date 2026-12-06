from datetime import date, timedelta, timezone as dt_timezone
from django.db import connection
from django.db.models import Count, F, Max, Q
from django.db.models.functions import TruncDate
from django.utils import timezone

from entities.models import Territory, TerritoryPair
from events.models import ProcessedEvent, TerritoryResolutionAudit
from ingestion.models import IngestionRun, RawEvent, Source


def build_ingestion_health_report(lookback_days: int = 30) -> dict:
    """
    Phase 9.3A.2: Source-level ingestion health and recent IngestionRun history.
    """
    sources = list(Source.objects.all().order_by("name"))
    raw_stats = {}
    for row in (
        RawEvent.objects.values("source_id", "status")
        .annotate(c=Count("id"), max_pub=Max("published_at"))
    ):
        sid = row["source_id"]
        raw_stats.setdefault(sid, {"PROCESSED": 0, "PENDING": 0, "IGNORED": 0, "FAILED": 0, "latest_published_at": None})
        raw_stats[sid][row["status"]] = row["c"]
        if row["max_pub"] and (
            raw_stats[sid]["latest_published_at"] is None or row["max_pub"] > raw_stats[sid]["latest_published_at"]
        ):
            raw_stats[sid]["latest_published_at"] = row["max_pub"]

    source_health = []
    for s in sources:
        st = raw_stats.get(s.id, {"PROCESSED": 0, "PENDING": 0, "IGNORED": 0, "FAILED": 0, "latest_published_at": None})
        latest_run = IngestionRun.objects.filter(Q(source=s) | Q(source_label=s.name)).order_by("-started_at").first()
        latest_success = (
            IngestionRun.objects.filter(Q(source=s) | Q(source_label=s.name), status__in=["SUCCESS", "PARTIAL"])
            .order_by("-started_at")
            .first()
        )
        source_health.append({
            "name": s.name,
            "source_type": s.source_type,
            "is_active": s.is_active,
            "raw_counts": {
                "processed": st.get("PROCESSED", 0),
                "pending": st.get("PENDING", 0),
                "ignored_duplicates": st.get("IGNORED", 0),
                "failed": st.get("FAILED", 0),
            },
            "latest_published_at": st["latest_published_at"].isoformat() if st["latest_published_at"] else None,
            "latest_run_status": latest_run.status if latest_run else "NO_RUNS_RECORDED",
            "latest_run_at": latest_run.started_at.isoformat() if latest_run else None,
            "latest_success_at": latest_success.started_at.isoformat() if latest_success else None,
        })

    recent_runs = [
        {
            "run_id": r.run_id,
            "source_label": r.source_label,
            "status": r.status,
            "started_at": r.started_at.isoformat(),
            "completed_at": r.completed_at.isoformat() if r.completed_at else None,
            "records_fetched": r.records_fetched,
            "records_created": r.records_created,
            "duplicates_detected": r.duplicates_detected,
            "records_processed": r.records_processed,
            "failures": r.failures,
            "error_details": r.error_details,
            "latest_published_at": r.latest_published_at.isoformat() if r.latest_published_at else None,
            "retry_count": r.retry_count,
        }
        for r in IngestionRun.objects.all()[:20]
    ]
    recent_failures = [r for r in recent_runs if r["status"] in ("FAILED", "PARTIAL")][:10]
    latest_success_global = (
        IngestionRun.objects.filter(status__in=["SUCCESS", "PARTIAL"]).order_by("-started_at").first()
    )

    return {
        "latest_successful_ingestion_at": latest_success_global.started_at.isoformat() if latest_success_global else None,
        "sources": source_health,
        "recent_runs": recent_runs,
        "recent_failures": recent_failures,
        "total_runs_recorded": IngestionRun.objects.count(),
    }


def build_temporal_coverage_report(lookback_days: int = 30, end_date: date | None = None) -> dict:
    """
    Phase 9.3A.2: Publication-time UTC temporal coverage monitoring.
    Never uses ingested_at as observation date. Distinguishes observed_events,
    zero_qualifying_events, and no_successful_ingestion.
    """
    utc_today = end_date or timezone.now().astimezone(dt_timezone.utc).date()
    start_date = utc_today - timedelta(days=lookback_days - 1)

    with connection.cursor() as cur:
        cur.execute(
            """
            SELECT (COALESCE(r.published_at, p.processed_at) AT TIME ZONE 'UTC')::date AS pub_day,
                   COUNT(*) AS cnt
            FROM events_processedevent p
            LEFT JOIN ingestion_rawevent r ON p.raw_event_id = r.id
            GROUP BY 1
            ORDER BY 1 ASC
            """
        )
        all_day_rows = cur.fetchall()

    day_counts = {d: int(c) for d, c in all_day_rows if d is not None}
    total_distinct_days = len(day_counts)

    # Successful IngestionRun UTC dates
    run_success_days = set(
        IngestionRun.objects.filter(status__in=["SUCCESS", "PARTIAL"])
        .annotate(run_day=TruncDate("started_at", tzinfo=dt_timezone.utc))
        .values_list("run_day", flat=True)
    )

    daily_series = []
    missing_dates = []
    for i in range(lookback_days):
        d = start_date + timedelta(days=i)
        cnt = day_counts.get(d, 0)
        if cnt > 0:
            day_status = "observed_events"
        elif d in run_success_days:
            day_status = "zero_qualifying_events"
            missing_dates.append({"date": d.isoformat(), "reason": day_status})
        else:
            day_status = "no_successful_ingestion"
            missing_dates.append({"date": d.isoformat(), "reason": day_status})
        daily_series.append({"date": d.isoformat(), "event_count": cnt, "status": day_status})

    # Consecutive-day streak ending at utc_today (or latest active day if today has 0)
    streak = 0
    cursor_day = utc_today if day_counts.get(utc_today, 0) > 0 else (max(day_counts.keys()) if day_counts else utc_today)
    while day_counts.get(cursor_day, 0) > 0:
        streak += 1
        cursor_day -= timedelta(days=1)

    total_pe = ProcessedEvent.objects.count()
    attr_pe = ProcessedEvent.objects.exclude(primary_territory__isnull=True, secondary_territory__isnull=True).count()
    strict_bi = (
        ProcessedEvent.objects.filter(
            primary_territory__isnull=False,
            secondary_territory__isnull=False,
            resolution_audit__resolution_status="resolved",
            resolution_audit__requires_human_review=False,
        )
        .exclude(primary_territory=F("secondary_territory"))
        .count()
    )
    audit_dist = {
        row["resolution_status"]: row["c"]
        for row in TerritoryResolutionAudit.objects.values("resolution_status").annotate(c=Count("id"))
    }
    src_dist = {
        row["raw_event__source__source_type"] or "UNKNOWN": row["c"]
        for row in ProcessedEvent.objects.values("raw_event__source__source_type").annotate(c=Count("id"))
    }

    return {
        "timezone": "UTC",
        "timestamp_basis": "COALESCE(raw_event.published_at, processed_at) AT TIME ZONE 'UTC'",
        "window_start": start_date.isoformat(),
        "window_end": utc_today.isoformat(),
        "lookback_days": lookback_days,
        "total_distinct_active_days": total_distinct_days,
        "active_days_in_window": sum(1 for x in daily_series if x["event_count"] > 0),
        "consecutive_day_streak": streak,
        "missing_dates_count": len(missing_dates),
        "missing_dates": missing_dates,
        "daily_series": daily_series,
        "source_distribution": src_dist,
        "territory_attribution": {
            "total_processed_events": total_pe,
            "attributed_events": attr_pe,
            "attribution_pct": round((attr_pe / total_pe) * 100.0, 2) if total_pe else 0.0,
            "strict_bilateral_events": strict_bi,
            "unresolved_count": audit_dist.get("unresolved", 0),
            "ambiguous_count": audit_dist.get("ambiguous", 0),
            "not_applicable_count": audit_dist.get("not_applicable", 0),
        },
    }
