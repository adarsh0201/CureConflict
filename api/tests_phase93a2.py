import json
from datetime import datetime, timedelta, timezone as dt_tz
from django.conf import settings
from django.test import Client, SimpleTestCase
from django.utils import timezone

from ingestion.models import IngestionRun, RawEvent, Source
from ingestion.monitoring import build_ingestion_health_report, build_temporal_coverage_report
from ingestion.tasks import execute_tracked_ingestion, ingest_gdelt_task, ingest_rss_task


class Phase93A2ContinuityMonitoringTests(SimpleTestCase):
    """Phase 9.3A.2: Celery Beat schedules, IngestionRun audit, retries, UTC coverage, and health API."""

    databases = {"default"}

    def setUp(self):
        self.client = Client(HTTP_HOST="localhost")

    def test_celery_beat_schedules_and_retry_config(self):
        sched = getattr(settings, "CELERY_BEAT_SCHEDULE", {})
        self.assertIn("ingest-rss-every-30-minutes", sched)
        self.assertIn("ingest-gdelt-every-hour", sched)
        self.assertIn("daily-ingestion-coverage-audit", sched)
        self.assertEqual(getattr(settings, "CELERY_TIMEZONE", "UTC"), "UTC")
        self.assertEqual(ingest_rss_task.max_retries, 3)
        self.assertEqual(ingest_gdelt_task.max_retries, 3)

    def test_tracked_ingestion_run_success_partial_failed_and_duplicates(self):
        src = Source.objects.first()
        pub_ts = datetime(2026, 12, 4, 12, 0, tzinfo=dt_tz.utc)

        r_ok = execute_tracked_ingestion(
            "TEST_SRC_OK",
            lambda: {"fetched": 10, "created": 4, "duplicates": 6, "processed": 4, "failures": 0, "latest_published_at": pub_ts},
            source=src,
        )
        r_part = execute_tracked_ingestion(
            "TEST_SRC_PARTIAL",
            lambda: {"fetched": 5, "created": 2, "duplicates": 3, "processed": 2, "failures": 1, "error_details": "1 feed failed"},
            source=src,
        )
        r_fail = execute_tracked_ingestion(
            "TEST_SRC_FAIL",
            lambda: {"fetched": 0, "created": 0, "duplicates": 0, "processed": 0, "failures": 1, "error_details": "Network timeout"},
            source=src,
        )
        try:
            self.assertEqual(r_ok.status, IngestionRun.RunStatus.SUCCESS)
            self.assertEqual(r_ok.duplicates_detected, 6)
            self.assertEqual(r_ok.latest_published_at, pub_ts)
            self.assertEqual(r_part.status, IngestionRun.RunStatus.PARTIAL)
            self.assertEqual(r_fail.status, IngestionRun.RunStatus.FAILED)

            health = build_ingestion_health_report(lookback_days=30)
            self.assertGreaterEqual(health["total_runs_recorded"], 3)
            self.assertTrue(any(f["run_id"] == r_fail.run_id for f in health["recent_failures"]))
        finally:
            r_ok.delete()
            r_part.delete()
            r_fail.delete()

    def test_utc_coverage_distinguishes_zero_event_vs_no_successful_ingestion(self):
        # Create a successful IngestionRun on a date with zero ProcessedEvents (2026-11-15 UTC)
        target_day = datetime(2026, 11, 15, 10, 0, tzinfo=dt_tz.utc)
        run = IngestionRun.objects.create(
            run_id="TEST_ZERO_EV_DAY",
            source_label="TEST",
            status=IngestionRun.RunStatus.SUCCESS,
            started_at=target_day,
            completed_at=target_day + timedelta(minutes=1),
        )
        try:
            cov = build_temporal_coverage_report(lookback_days=30, end_date=datetime(2026, 12, 4, tzinfo=dt_tz.utc).date())
            self.assertEqual(cov["timezone"], "UTC")
            by_date = {x["date"]: x["status"] for x in cov["daily_series"]}
            self.assertEqual(by_date["2026-11-15"], "zero_qualifying_events")
            self.assertEqual(by_date["2026-11-14"], "no_successful_ingestion")
            self.assertEqual(by_date["2026-12-04"], "observed_events")
            self.assertGreaterEqual(cov["territory_attribution"]["strict_bilateral_events"], 207)
        finally:
            run.delete()

    def test_ingestion_health_api_endpoint(self):
        r = self.client.get("/api/ingestion/health/?days=30")
        self.assertEqual(r.status_code, 200)
        d = json.loads(r.content)
        self.assertEqual(d["celery_timezone"], "UTC")
        self.assertIn("ingest-rss-every-30-minutes", d["schedules"])
        self.assertIn("ingest-gdelt-every-hour", d["schedules"])
        self.assertIn("daily-ingestion-coverage-audit", d["schedules"])
        self.assertGreaterEqual(d["temporal_coverage"]["territory_attribution"]["strict_bilateral_events"], 207)
