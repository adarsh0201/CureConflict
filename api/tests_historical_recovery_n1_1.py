"""
Phase N1.1 — Historical GDELT Recovery, Data Quality Monitoring, and API Pagination Tests.

Covers:
1. GDELT 2.0 column-60 field extraction & GDELT 1.0 fallback.
2. Non-destructive enrichment (never overwrites stronger existing metadata, preserves IDs/dates/CAMEO).
3. Dry-run non-mutation vs. --apply persistence & strict idempotency.
4. Unmatched historical records preserved untouched (never deleted).
5. Data quality monitoring metrics computation.
6. /api/events/ pagination (?limit=, ?offset=, total_curated_count, has_more).
7. CAMEO authoritative root-code coverage & unknown-code safety.
"""
from __future__ import annotations

import io
import zipfile
from datetime import datetime, timezone as dt_timezone
from unittest.mock import MagicMock, patch

from django.test import TestCase
from rest_framework.test import APIClient

from api.news_quality import CAMEO_ROOT_DESCRIPTIONS, describe_cameo
from events.models import ProcessedEvent
from ingestion.management.commands.recover_gdelt_metadata import (
    ENRICHMENT_VERSION,
    Command as RecoverGdeltCommand,
    apply_non_destructive_enrichment,
    compute_data_quality_metrics,
    extract_gdelt_v2_fields,
)
from ingestion.models import RawEvent, Source


def _build_gdelt_row(
    *,
    eid: str = "1337012050",
    date_str: str = "20261208",
    actor1: str = "",
    actor1_country: str = "",
    actor2: str = "KING",
    actor2_country: str = "JOR",
    cameo: str = "042",
    action_geo: str = "Amman, Jordan",
    action_geo_country: str = "JO",
    source_url: str = "https://www.reuters.com/world/middle-east/diplomatic-visit-2026/",
) -> list[str]:
    cols = [""] * 61
    cols[0] = eid
    cols[1] = date_str
    cols[6] = actor1
    cols[7] = actor1_country
    cols[16] = actor2
    cols[17] = actor2_country
    cols[26] = cameo
    cols[30] = "1.9"
    cols[52] = action_geo
    cols[53] = action_geo_country
    cols[60] = source_url
    return cols


def _zip_tsv(rows: list[list[str]]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("20261208160000.export.CSV", "\n".join("\t".join(r) for r in rows))
    return buf.getvalue()


class HistoricalRecoveryUnitTests(TestCase):
    def test_extract_gdelt_v2_fields_reads_col_60(self):
        row = _build_gdelt_row()
        parsed = extract_gdelt_v2_fields(row)
        self.assertEqual(parsed["external_id"], "1337012050")
        self.assertEqual(parsed["source_url"], "https://www.reuters.com/world/middle-east/diplomatic-visit-2026/")
        self.assertEqual(parsed["actor2"], "KING")
        self.assertEqual(parsed["actor2_country"], "JOR")
        self.assertEqual(parsed["action_geo"], "Amman, Jordan")
        self.assertEqual(parsed["action_geo_country"], "JO")

    def test_non_destructive_enrichment_preserves_stronger_existing_metadata(self):
        src, _ = Source.objects.get_or_create(
            name="N1.1 Unit GDELT",
            defaults={"source_type": Source.SourceType.GDELT, "base_url": "http://data.gdeltproject.org/gdeltv2/"},
        )
        raw = RawEvent(
            source=src,
            external_id="1337012050",
            url="https://existing-authoritative.example.com/article",
            title="Existing Meaningful Title",
            raw_content="Existing content",
            published_at=datetime(2026, 12, 8, 0, 0, 0, tzinfo=dt_timezone.utc),
            metadata={"actor1": "EXISTING ACTOR", "event_code": "042"},
        )
        # Weaker recovered payload (blank actor1, different URL) must NOT overwrite existing values
        recovered = {
            "source_url": "https://other.example.com/different",
            "actor1": "",
            "actor1_country": "IND",
            "actor2": "KING",
            "actor2_country": "JOR",
            "action_geo": "Amman, Jordan",
            "action_geo_country": "JO",
            "event_code": "042",
        }
        changed, fields = apply_non_destructive_enrichment(
            raw, recovered, "http://data.gdeltproject.org/gdeltv2/test.export.CSV.zip", "2026-12-08T19:00:00+00:00"
        )
        self.assertTrue(changed)
        self.assertEqual(raw.url, "https://existing-authoritative.example.com/article")
        self.assertEqual(raw.title, "Existing Meaningful Title")
        self.assertEqual(raw.metadata["actor1"], "EXISTING ACTOR")
        self.assertEqual(raw.metadata["action_geo"], "Amman, Jordan")
        self.assertEqual(raw.metadata["enrichment_version"], ENRICHMENT_VERSION)
        self.assertNotIn("url", fields)
        self.assertNotIn("title", fields)

    def test_cameo_all_20_root_codes_mapped_and_invalid_unidentified(self):
        for i in range(1, 21):
            code = f"{i:02d}"
            self.assertIn(code, CAMEO_ROOT_DESCRIPTIONS)
            info = describe_cameo(code)
            self.assertIsNotNone(info["description"])
        for bad in ("00", "21", "999", "XYZ", ""):
            self.assertIsNone(describe_cameo(bad)["description"])
            self.assertEqual(describe_cameo(bad)["match_level"], "unknown")


class HistoricalRecoveryCommandTests(TestCase):
    def setUp(self):
        self.src, _ = Source.objects.get_or_create(
            name="N1.1 Cmd GDELT",
            defaults={"source_type": Source.SourceType.GDELT, "base_url": "http://data.gdeltproject.org/gdeltv2/"},
        )
        self.ingested_dt = datetime(2026, 12, 8, 16, 4, 0, tzinfo=dt_timezone.utc)
        self.raw_match = RawEvent.objects.create(
            source=self.src,
            external_id="n11-match-001",
            url="",
            title="GDELT Geopolitical Event #n11-match-001 [CAMEO: 042]",
            raw_content="CAMEO classification: 042.",
            published_at=datetime(2026, 12, 8, 0, 0, 0, tzinfo=dt_timezone.utc),
            status=RawEvent.ProcessingStatus.PROCESSED,
            metadata={"actor1": "", "actor2": "KING", "event_code": "042", "source_url": ""},
        )
        RawEvent.objects.filter(pk=self.raw_match.pk).update(ingested_at=self.ingested_dt)

        self.raw_unmatched = RawEvent.objects.create(
            source=self.src,
            external_id="n11-unmatched-002",
            url="",
            title="GDELT Geopolitical Event #n11-unmatched-002 [CAMEO: 043]",
            raw_content="CAMEO classification: 043.",
            published_at=datetime(2026, 12, 8, 0, 0, 0, tzinfo=dt_timezone.utc),
            status=RawEvent.ProcessingStatus.PROCESSED,
            metadata={"actor1": "", "actor2": "GOVERNMENT", "event_code": "043", "source_url": ""},
        )
        RawEvent.objects.filter(pk=self.raw_unmatched.pk).update(ingested_at=self.ingested_dt)

    def _mock_requests_get(self, url, timeout=25):
        resp = MagicMock()
        if "20261208160000.export.CSV.zip" in url:
            resp.status_code = 200
            resp.content = _zip_tsv([_build_gdelt_row(eid="n11-match-001")])
        else:
            resp.status_code = 404
            resp.content = b""
        return resp

    def test_dry_run_does_not_mutate_and_apply_is_idempotent_without_deleting(self):
        cmd = RecoverGdeltCommand()
        with patch("ingestion.management.commands.recover_gdelt_metadata.requests.get", side_effect=self._mock_requests_get):
            # 1. Dry-run (default)
            cmd.handle(apply=False, metrics_only=False, limit_buckets=0, timeout=10)
            self.raw_match.refresh_from_db()
            self.assertEqual(self.raw_match.url, "")
            self.assertEqual(cmd.last_recovery_stats["records_updated"], 0)
            self.assertGreaterEqual(cmd.last_recovery_stats["recoverable_with_url"], 1)

            # 2. Apply recovery
            cmd.handle(apply=True, metrics_only=False, limit_buckets=0, timeout=10)
            self.raw_match.refresh_from_db()
            self.raw_unmatched.refresh_from_db()
            self.assertEqual(
                self.raw_match.url,
                "https://www.reuters.com/world/middle-east/diplomatic-visit-2026/",
            )
            self.assertEqual(self.raw_match.metadata["action_geo"], "Amman, Jordan")
            self.assertEqual(self.raw_match.metadata["enrichment_version"], ENRICHMENT_VERSION)
            self.assertIn("20261208160000.export.CSV.zip", self.raw_match.metadata["enrichment_source"])
            self.assertNotIn("GDELT Geopolitical Event #", self.raw_match.title)

            # Unmatched record must NEVER be deleted
            self.assertTrue(RawEvent.objects.filter(pk=self.raw_unmatched.pk).exists())
            self.assertEqual(self.raw_unmatched.url, "")

            # 3. Second --apply run must be idempotent for already-recovered row
            cmd.handle(apply=True, metrics_only=False, limit_buckets=0, timeout=10)
            self.assertEqual(cmd.last_recovery_stats["records_updated"], 0)


class EventsPaginationAndMetricsTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.rss_src, _ = Source.objects.get_or_create(
            name="N1.1 Pagination RSS",
            defaults={"source_type": Source.SourceType.RSS, "base_url": "https://rss.example.com/feed"},
        )
        for i in range(4):
            raw = RawEvent.objects.create(
                source=self.rss_src,
                external_id=f"n11-page-rss-{i}",
                url=f"https://news.example.com/n11-story-{i}",
                title=f"N11Paginate Story {i}: Diplomatic summit concludes in Vienna",
                raw_content=f"Summary text for N11Paginate Story {i}.",
                published_at=datetime(2026, 12, 8, 10 + i, 0, 0, tzinfo=dt_timezone.utc),
                status=RawEvent.ProcessingStatus.PROCESSED,
            )
            ProcessedEvent.objects.create(raw_event=raw, category="DIPLOMACY", cameo_code="")

    def test_events_api_pagination_slices_without_overlap(self):
        r1 = self.client.get("/api/events/?search=N11Paginate&limit=2&offset=0")
        self.assertEqual(r1.status_code, 200)
        d1 = r1.json()
        self.assertEqual(d1["count"], 2)
        self.assertEqual(d1["total_curated_count"], 4)
        self.assertTrue(d1["has_more"])

        r2 = self.client.get("/api/events/?search=N11Paginate&limit=2&offset=2")
        self.assertEqual(r2.status_code, 200)
        d2 = r2.json()
        self.assertEqual(d2["count"], 2)
        self.assertFalse(d2["has_more"])

        ids1 = {item["id"] for item in d1["results"]}
        ids2 = {item["id"] for item in d2["results"]}
        self.assertEqual(len(ids1 & ids2), 0)

    def test_compute_data_quality_metrics_structure(self):
        metrics = compute_data_quality_metrics()
        for key in (
            "processed_total",
            "articles_usable_url_pct",
            "articles_meaningful_headline_pct",
            "articles_publisher_attribution_pct",
            "articles_description_pct",
            "structured_events_total",
            "quality_tiers",
            "rss_exact_url_duplicates_collapsed",
            "rss_likely_syndicated",
        ):
            self.assertIn(key, metrics)
