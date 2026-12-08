"""
Phase N1 — Live News Quality Improvement Test Suite.

Covers:
1. CAMEO human-readable description mapping (exact, root fallback, unknown never guessed).
2. 4-tier quality classification (COMPLETE, PARTIALLY_COMPLETE, EVENT_ONLY, INSUFFICIENT).
3. Strict separation between Published Articles and Structured Event Records.
4. Conservative deduplication & syndication annotation (exact URL collapse, likely syndication,
   structured event duplicate collapse, undetermined independence).
5. /api/events/ balanced prioritization & backward-compatible serializer payload.
6. GDELT 2.0 column-60 SOURCEURL & actor2 extraction in ingest_gdelt.py.
"""
from __future__ import annotations

import io
import zipfile
from datetime import datetime, timezone as dt_timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import TestCase
from rest_framework.test import APIClient

from api.news_quality import (
    KIND_ARTICLE,
    KIND_STRUCTURED_EVENT,
    TIER_COMPLETE,
    TIER_EVENT_ONLY,
    TIER_INSUFFICIENT,
    TIER_PARTIALLY_COMPLETE,
    classify_news_record,
    curate_news_feed,
    describe_cameo,
)
from events.models import ProcessedEvent
from ingestion.management.commands.ingest_gdelt import Command as IngestGdeltCommand
from ingestion.models import RawEvent, Source


def _make_fake_event(
    *,
    pe_id: int = 1,
    source_name: str = "BBC World News RSS",
    source_type: str = "RSS",
    title: str = "Diplomatic talks resume in Geneva over regional trade corridor",
    raw_content: str = "Envoys from both countries met in Geneva on Monday.",
    url: str = "https://www.bbc.com/news/articles/cg123456?at_medium=RSS",
    metadata: dict | None = None,
    published_at: datetime | None = None,
    ingested_at: datetime | None = None,
    cameo_code: str = "",
    category: str = "DIPLOMACY",
    primary_territory=None,
    secondary_territory=None,
):
    now = datetime(2026, 12, 8, 12, 0, 0, tzinfo=dt_timezone.utc)
    source = SimpleNamespace(name=source_name, source_type=source_type)
    raw = SimpleNamespace(
        source=source,
        title=title,
        raw_content=raw_content,
        url=url,
        metadata=metadata if metadata is not None else {},
        published_at=published_at if published_at is not None else now,
        ingested_at=ingested_at if ingested_at is not None else now,
    )
    return SimpleNamespace(
        id=pe_id,
        raw_event=raw,
        cameo_code=cameo_code,
        category=category,
        primary_territory=primary_territory,
        secondary_territory=secondary_territory,
        processed_at=now,
    )


class CameoMappingTests(TestCase):
    def test_exact_3_digit_codes(self):
        info = describe_cameo("042")
        self.assertEqual(info["description"], "Make a diplomatic visit")
        self.assertEqual(info["root_code"], "04")
        self.assertEqual(info["match_level"], "exact")

        info_180 = describe_cameo("180")
        self.assertEqual(info_180["description"], "Use unconventional violence")
        self.assertEqual(info_180["match_level"], "exact")

    def test_root_fallback_for_valid_unlisted_subcode(self):
        info = describe_cameo("049")
        self.assertEqual(info["description"], "Consult or hold diplomatic contact")
        self.assertEqual(info["match_level"], "root_fallback")

    def test_unknown_and_invalid_codes_are_never_guessed(self):
        for bad in ("", None, "999", "ABC", "000", "25", "12345"):
            info = describe_cameo(bad)
            self.assertIsNone(info["description"], f"Expected None for invalid CAMEO {bad!r}")
            self.assertEqual(info["match_level"], "unknown")


class NewsClassificationTests(TestCase):
    def test_complete_rss_article(self):
        pe = _make_fake_event()
        meta = classify_news_record(pe)
        self.assertEqual(meta["record_kind"], KIND_ARTICLE)
        self.assertEqual(meta["quality_tier"], TIER_COMPLETE)
        self.assertEqual(meta["publisher_name"], "BBC World News")
        self.assertEqual(meta["summary_source"], "publisher")
        self.assertTrue(meta["article_url"].startswith("https://www.bbc.com/"))
        self.assertIsNotNone(meta["published_at"])
        self.assertIsNone(meta["event_occurred_at"])

    def test_partially_complete_rss_article_without_url(self):
        pe = _make_fake_event(url="")
        meta = classify_news_record(pe)
        self.assertEqual(meta["record_kind"], KIND_ARTICLE)
        self.assertEqual(meta["quality_tier"], TIER_PARTIALLY_COMPLETE)
        self.assertEqual(meta["article_url"], "")
        self.assertIn("unavailable", meta["attribution_note"].lower())

    def test_gdelt_generic_event_with_actor2_becomes_human_readable_event_only(self):
        pe = _make_fake_event(
            source_name="GDELT 2.0 Events",
            source_type="GDELT",
            title="GDELT Geopolitical Event #1337012050 [CAMEO: 042]",
            raw_content="CAMEO classification: 042. Goldstein score: 1.9.",
            url="",
            metadata={"actor1": "", "actor2": "KING", "event_code": "042", "source_url": ""},
            cameo_code="042",
        )
        meta = classify_news_record(pe)
        self.assertEqual(meta["record_kind"], KIND_STRUCTURED_EVENT)
        self.assertEqual(meta["quality_tier"], TIER_EVENT_ONLY)
        self.assertEqual(meta["display_headline"], "Make a diplomatic visit involving King")
        self.assertNotIn("1337012050", meta["display_headline"])
        self.assertIsNone(meta["published_at"])
        self.assertIsNotNone(meta["event_occurred_at"])
        self.assertIn("no linked news article", meta["attribution_note"].lower())

    def test_gdelt_with_valid_source_url_remains_structured_event_partially_complete(self):
        pe = _make_fake_event(
            source_name="GDELT 2.0 Events",
            source_type="GDELT",
            title="Geopolitical event involving INDIA [CAMEO: 043]",
            raw_content="Event involving primary actor INDIA.",
            url="https://reuters.example.com/world/india-talks-2026",
            metadata={"actor1": "INDIA", "actor2": "", "event_code": "043"},
            cameo_code="043",
        )
        meta = classify_news_record(pe)
        self.assertEqual(meta["record_kind"], KIND_STRUCTURED_EVENT)
        self.assertEqual(meta["quality_tier"], TIER_PARTIALLY_COMPLETE)
        self.assertEqual(meta["article_url"], "https://reuters.example.com/world/india-talks-2026")
        self.assertEqual(meta["display_headline"], "Host a diplomatic visit involving India")

    def test_insufficient_gdelt_record_with_no_actors_no_territory_no_url(self):
        pe = _make_fake_event(
            source_name="GDELT 2.0 Events",
            source_type="GDELT",
            title="GDELT Geopolitical Event #9999999999 [CAMEO: 042]",
            raw_content="CAMEO classification: 042.",
            url="",
            metadata={"actor1": "", "actor2": "", "event_code": "042", "source_url": ""},
            cameo_code="042",
        )
        meta = classify_news_record(pe)
        self.assertEqual(meta["quality_tier"], TIER_INSUFFICIENT)


class DeduplicationAndPrioritizationTests(TestCase):
    def test_exact_url_duplicates_collapse_and_articles_precede_structured_events(self):
        older = datetime(2026, 12, 7, 10, 0, 0, tzinfo=dt_timezone.utc)
        newer = datetime(2026, 12, 8, 18, 0, 0, tzinfo=dt_timezone.utc)

        gdelt_newer = _make_fake_event(
            pe_id=10,
            source_name="GDELT 2.0 Events",
            source_type="GDELT",
            title="Geopolitical event involving BAHAMA [CAMEO: 180]",
            raw_content="CAMEO classification: 180.",
            url="",
            metadata={"actor1": "BAHAMA", "actor2": "", "event_code": "180"},
            cameo_code="180",
            published_at=newer,
        )
        rss_1 = _make_fake_event(
            pe_id=11,
            url="https://www.bbc.com/news/articles/c123?at_medium=RSS&at_campaign=rss",
            published_at=older,
        )
        rss_1_dup = _make_fake_event(
            pe_id=12,
            url="https://www.bbc.com/news/articles/c123?utm_source=twitter",
            published_at=older,
        )
        insufficient = _make_fake_event(
            pe_id=13,
            source_name="GDELT 2.0 Events",
            source_type="GDELT",
            title="GDELT Geopolitical Event #1111 [CAMEO: 042]",
            url="",
            metadata={"actor1": "", "actor2": "", "event_code": "042"},
            cameo_code="042",
            published_at=newer,
        )

        curated = curate_news_feed([gdelt_newer, rss_1, rss_1_dup, insufficient])
        items = curated["items"]
        stats = curated["stats"]

        self.assertEqual(len(items), 2)
        self.assertEqual(items[0][1]["record_kind"], KIND_ARTICLE)
        self.assertEqual(items[0][1]["duplicate_count"], 2)
        self.assertEqual(items[1][1]["record_kind"], KIND_STRUCTURED_EVENT)
        self.assertEqual(stats["suppressed_insufficient_count"], 1)
        self.assertEqual(stats["collapsed_duplicate_count"], 1)

    def test_likely_syndicated_headline_flagged_conservatively(self):
        a1 = _make_fake_event(
            pe_id=20,
            source_name="BBC World News RSS",
            title="Ceasefire talks stall after border shelling intensifies",
            url="https://www.bbc.com/news/world-1",
        )
        a2 = _make_fake_event(
            pe_id=21,
            source_name="Al Jazeera English RSS",
            title="Reuters: Ceasefire talks stall after border shelling intensifies",
            url="https://www.aljazeera.com/news/2026/12/8/ceasefire-talks-stall",
        )
        curated = curate_news_feed([a1, a2])
        statuses = [meta["independence_status"] for _, meta in curated["items"]]
        self.assertIn("LIKELY_SYNDICATED", statuses)

    def test_duplicate_structured_events_collapse(self):
        e1 = _make_fake_event(
            pe_id=30,
            source_name="GDELT 2.0 Events",
            source_type="GDELT",
            title="Geopolitical event involving INDIA [CAMEO: 042]",
            url="",
            metadata={"actor1": "INDIA", "actor2": "JAPAN", "event_code": "042"},
            cameo_code="042",
        )
        e2 = _make_fake_event(
            pe_id=31,
            source_name="GDELT 2.0 Events",
            source_type="GDELT",
            title="Geopolitical event involving INDIA [CAMEO: 042]",
            url="",
            metadata={"actor1": "JAPAN", "actor2": "INDIA", "event_code": "042"},
            cameo_code="042",
        )
        curated = curate_news_feed([e1, e2])
        self.assertEqual(len(curated["items"]), 1)
        self.assertEqual(curated["items"][0][1]["duplicate_count"], 2)


class EventsEndpointN1Tests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.rss_src, _ = Source.objects.get_or_create(
            name="N1 Test BBC RSS",
            defaults={"source_type": Source.SourceType.RSS, "base_url": "https://bbc.example.com/rss"},
        )
        self.gdelt_src, _ = Source.objects.get_or_create(
            name="N1 Test GDELT",
            defaults={"source_type": Source.SourceType.GDELT, "base_url": "http://data.gdeltproject.org/gdeltv2/"},
        )
        self.raw_rss = RawEvent.objects.create(
            source=self.rss_src,
            external_id="n1-test-rss-1",
            url="https://www.bbc.com/news/articles/n1-test-article",
            title="N1 Test Headline: Regional ministers sign transit accord",
            raw_content="Ministers signed a cross-border rail and port agreement on Tuesday.",
            published_at=datetime(2026, 12, 8, 9, 0, 0, tzinfo=dt_timezone.utc),
            status=RawEvent.ProcessingStatus.PROCESSED,
        )
        self.pe_rss = ProcessedEvent.objects.create(
            raw_event=self.raw_rss,
            category="DIPLOMACY",
            cameo_code="",
        )
        self.raw_gdelt_good = RawEvent.objects.create(
            source=self.gdelt_src,
            external_id="n1-test-gdelt-1",
            url="",
            title="GDELT Geopolitical Event #888888 [CAMEO: 042]",
            raw_content="CAMEO classification: 042.",
            published_at=datetime(2026, 12, 8, 23, 0, 0, tzinfo=dt_timezone.utc),
            status=RawEvent.ProcessingStatus.PROCESSED,
            metadata={"actor1": "", "actor2": "DIPLOMAT", "event_code": "042", "source_url": ""},
        )
        self.pe_gdelt_good = ProcessedEvent.objects.create(
            raw_event=self.raw_gdelt_good,
            category="DIPLOMACY",
            cameo_code="042",
        )
        self.raw_gdelt_insuff = RawEvent.objects.create(
            source=self.gdelt_src,
            external_id="n1-test-gdelt-insuff",
            url="",
            title="GDELT Geopolitical Event #777777 [CAMEO: 042]",
            raw_content="CAMEO classification: 042.",
            published_at=datetime(2026, 12, 8, 23, 30, 0, tzinfo=dt_timezone.utc),
            status=RawEvent.ProcessingStatus.PROCESSED,
            metadata={"actor1": "", "actor2": "", "event_code": "042", "source_url": ""},
        )
        self.pe_gdelt_insuff = ProcessedEvent.objects.create(
            raw_event=self.raw_gdelt_insuff,
            category="DIPLOMACY",
            cameo_code="042",
        )

    def test_events_endpoint_prioritizes_articles_and_suppresses_insufficient(self):
        resp = self.client.get("/api/events/?search=N1 Test Headline")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertGreaterEqual(data["count"], 1)
        first = data["results"][0]
        # Backward-compatible keys preserved
        self.assertIn("title", first)
        self.assertIn("source_name", first)
        self.assertIn("url", first)
        self.assertIn("timestamp", first)
        # Phase N1 keys populated
        self.assertEqual(first["record_kind"], KIND_ARTICLE)
        self.assertEqual(first["quality_tier"], TIER_COMPLETE)
        self.assertEqual(first["publisher_name"], "N1 Test BBC")
        self.assertIn("cross-border rail", first["summary"])

    def test_events_endpoint_filters_insufficient_gdelt_by_default(self):
        resp = self.client.get("/api/events/?search=777777")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["count"], 0)
        self.assertGreaterEqual(resp.json()["suppressed_insufficient_count"], 1)

        resp_inc = self.client.get("/api/events/?search=777777&include_insufficient=1")
        self.assertEqual(resp_inc.status_code, 200)
        self.assertEqual(resp_inc.json()["count"], 1)
        self.assertEqual(resp_inc.json()["results"][0]["quality_tier"], TIER_INSUFFICIENT)


class IngestGdeltColumn60Tests(TestCase):
    def test_gdelt_v2_extracts_column_60_sourceurl_and_actor2(self):
        cols = [""] * 61
        cols[0] = "9999000123"
        cols[1] = "20261208"
        cols[6] = ""
        cols[16] = "FOREIGN MINISTER"
        cols[17] = "IND"
        cols[26] = "042"
        cols[30] = "1.9"
        cols[52] = "New Delhi, Delhi, India"
        cols[53] = "IN"
        cols[60] = "https://www.reuters.com/world/india/diplomatic-visit-2026-12-08/"
        tsv_line = "\t".join(cols)

        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("20261208000000.export.CSV", tsv_line)

        mock_resp = MagicMock()
        mock_resp.content = buf.getvalue()
        mock_resp.raise_for_status = MagicMock()

        cmd = IngestGdeltCommand()
        with patch.object(cmd, "_fetch_latest_update", return_value=["http://example.com/test.export.CSV.zip"]), \
             patch("ingestion.management.commands.ingest_gdelt.requests.get", return_value=mock_resp), \
             patch.object(cmd, "_trigger_nlp", return_value=True):
            cmd.handle(days=0, max_events=5, sync=True)

        raw = RawEvent.objects.get(external_id="9999000123")
        self.assertEqual(raw.url, "https://www.reuters.com/world/india/diplomatic-visit-2026-12-08/")
        self.assertEqual(raw.metadata["source_url"], raw.url)
        self.assertEqual(raw.metadata["action_geo"], "New Delhi, Delhi, India")
        self.assertIn("FOREIGN MINISTER", raw.title)
        self.assertNotIn("GDELT Geopolitical Event #", raw.title)
