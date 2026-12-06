import uuid
from celery import shared_task
from django.utils import timezone
from ingestion.management.commands.ingest_gdelt import Command as GdeltCommand
from ingestion.management.commands.ingest_rss import Command as RssCommand
from ingestion.models import IngestionRun, Source


def execute_tracked_ingestion(source_label: str, runner, source: Source | None = None, retry_count: int = 0) -> IngestionRun:
    """
    Execute an ingestion runner and record an auditable IngestionRun.
    Marks status FAILED if all fetches fail, PARTIAL if some fail, SUCCESS otherwise.
    """
    run = IngestionRun.objects.create(
        run_id=f"ing-{uuid.uuid4().hex[:12]}",
        source=source,
        source_label=source_label,
        status=IngestionRun.RunStatus.RUNNING,
        started_at=timezone.now(),
        retry_count=retry_count,
    )
    try:
        stats = runner() or {}
        fetched = int(stats.get("fetched", 0))
        created = int(stats.get("created", 0))
        dups = int(stats.get("duplicates", 0))
        processed = int(stats.get("processed", 0))
        failures = int(stats.get("failures", 0))
        err_msg = stats.get("error_details", "")
        latest_pub = stats.get("latest_published_at")

        if failures > 0 and fetched == 0 and created == 0:
            status = IngestionRun.RunStatus.FAILED
        elif failures > 0:
            status = IngestionRun.RunStatus.PARTIAL
        else:
            status = IngestionRun.RunStatus.SUCCESS

        run.status = status
        run.records_fetched = fetched
        run.records_created = created
        run.duplicates_detected = dups
        run.records_processed = processed
        run.failures = failures
        run.error_details = err_msg[:2000]
        run.latest_published_at = latest_pub
        run.completed_at = timezone.now()
        run.save()
        return run
    except Exception as exc:
        run.status = IngestionRun.RunStatus.FAILED
        run.failures = max(1, run.failures)
        run.error_details = str(exc)[:2000]
        run.completed_at = timezone.now()
        run.save()
        raise


@shared_task(bind=True, max_retries=3, default_retry_delay=60)
def ingest_rss_task(self):
    src = Source.objects.filter(source_type=Source.SourceType.RSS).first()
    cmd = RssCommand()

    def _run():
        cmd.handle(sync=False)
        return getattr(cmd, "last_run_stats", {})

    try:
        run = execute_tracked_ingestion(
            "RSS Feeds (BBC / Al Jazeera)",
            _run,
            source=src,
            retry_count=getattr(self.request, "retries", 0),
        )
        if run.status == IngestionRun.RunStatus.FAILED:
            raise RuntimeError(run.error_details or "All RSS feeds failed.")
        return f"RSS ingestion {run.status}: +{run.records_created} new, {run.duplicates_detected} dup"
    except Exception as exc:
        if getattr(self.request, "retries", 0) < self.max_retries:
            raise self.retry(exc=exc, countdown=min(300, 60 * (2 ** self.request.retries)))
        raise


@shared_task(bind=True, max_retries=3, default_retry_delay=60)
def ingest_gdelt_task(self):
    src = Source.objects.filter(source_type=Source.SourceType.GDELT).first()
    cmd = GdeltCommand()

    def _run():
        cmd.handle(latest=True, days=0, max_events=100, sync=False)
        return getattr(cmd, "last_run_stats", {})

    try:
        run = execute_tracked_ingestion(
            "GDELT 2.0 Events",
            _run,
            source=src,
            retry_count=getattr(self.request, "retries", 0),
        )
        if run.status == IngestionRun.RunStatus.FAILED:
            raise RuntimeError(run.error_details or "GDELT ingestion failed.")
        return f"GDELT ingestion {run.status}: +{run.records_created} new, {run.duplicates_detected} dup"
    except Exception as exc:
        if getattr(self.request, "retries", 0) < self.max_retries:
            raise self.retry(exc=exc, countdown=min(300, 60 * (2 ** self.request.retries)))
        raise


@shared_task
def daily_coverage_audit_task():
    """Daily scheduled UTC coverage check (non-training, monitoring only)."""
    from ingestion.monitoring import build_temporal_coverage_report

    cov = build_temporal_coverage_report(lookback_days=30)
    return (
        f"Track B UTC coverage: {cov['total_distinct_active_days']} total active days, "
        f"streak={cov['consecutive_day_streak']}, missing_in_30d={cov['missing_dates_count']}."
    )