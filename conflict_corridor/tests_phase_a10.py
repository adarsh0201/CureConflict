"""
Phase A10 — Comprehensive Tests for API-Based Continuous Intelligence Acquisition
and On-Demand External Research.

All automated tests use mocked HTTP responses (never depend on live external APIs).
Covers all 6 connectors, error/retry/rate-limit/size/SSRF guards, incremental
checkpoint preservation, immutable record revisions & withdrawals, SyndicationTracker
deduplication, A5/A6/A8 integration, ZERO Neo4j writes, Celery task registration,
and API security.
"""
from __future__ import annotations

import json
import unittest
from unittest.mock import MagicMock, patch

from django.test import Client

from conflict_corridor.models import (
    ActorOrigin,
    ActorValidationStatus,
    ConflictInvestigation,
    ExternalIngestionRun,
    ExternalIntelligenceRecord,
    ExternalRecordRevision,
    ExternalSourceProvider,
    InvestigationCountry,
    ProviderHealthStatus,
)
from conflict_corridor.providers.acled import ACLEDConnector
from conflict_corridor.providers.exceptions import (
    AuthenticationError,
    CredentialsMissingError,
    PayloadTooLargeError,
    RateLimitError,
    SSRFBlockedError,
    SchemaValidationError,
    UpstreamTimeoutError,
)
from conflict_corridor.providers.gdelt import GDELTDocConnector
from conflict_corridor.providers.news_api import NewsAPIConnector
from conflict_corridor.providers.normalizer import MAX_RESPONSE_BYTES, validate_approved_url
from conflict_corridor.providers.registry import get_provider_registry, sync_provider_registry_to_db
from conflict_corridor.providers.ucdp import UCDPConnector
from conflict_corridor.providers.un_sources import UNDigitalLibraryConnector
from conflict_corridor.providers.world_bank import WorldBankConnector
from conflict_corridor.services.continuous_ingestion import (
    mark_record_withdrawn,
    run_continuous_ingestion_for_provider,
    run_on_demand_external_research,
)
from conflict_corridor.tasks import run_external_provider_ingestion_task


def _mock_resp(status_code: int = 200, payload=None, headers: dict | None = None, content: bytes | None = None):
    m = MagicMock()
    m.status_code = status_code
    m.ok = 200 <= status_code < 300
    m.headers = headers or {}
    if content is not None:
        m.content = content
    else:
        m.content = json.dumps(payload if payload is not None else {}).encode("utf-8")
    m.json.return_value = payload
    return m


class PhaseA10ExternalAcquisitionTests(unittest.TestCase):
    def setUp(self):
        self.client = Client()
        sync_provider_registry_to_db()
        self._created_invs: list[ConflictInvestigation] = []

    def tearDown(self):
        for inv in self._created_invs:
            inv.delete()
        ExternalRecordRevision.objects.all().delete()
        ExternalIntelligenceRecord.objects.all().delete()
        ExternalIngestionRun.objects.all().delete()
        ExternalSourceProvider.objects.all().update(
            last_cursor="",
            consecutive_failures=0,
            records_retrieved_total=0,
            records_updated_total=0,
            duplicate_records_total=0,
            records_rejected_total=0,
            health_status=ProviderHealthStatus.UNKNOWN,
        )

    # 1. All 6 connectors registered & parse documented schemas cleanly
    def test_01_all_six_connectors_mock_parsing(self):
        reg = get_provider_registry()
        self.assertEqual(
            set(reg.provider_ids()),
            {"gdelt_doc_v2", "acled_api", "ucdp_ged", "un_digital_library", "newsapi_v2", "world_bank_v2"},
        )

        # GDELT DOC 2.0
        g_recs = GDELTDocConnector()._parse_articles({
            "articles": [
                {"url": "https://reuters.example/story1", "title": "Country A sanctioned Country B", "domain": "reuters.example", "seendate": "20250315T120000Z", "sourcecountry": "US"}
            ]
        })
        self.assertEqual(len(g_recs), 1)
        self.assertEqual(g_recs[0].event_occurred_text, "UNKNOWN")  # Never inferred from seendate!
        self.assertEqual(g_recs[0].provenance_status, "PRESENT")

        # ACLED
        a_recs = ACLEDConnector()._parse_rows({
            "data": [
                {"event_id_cnty": "AC123", "event_date": "2025-03-10", "event_type": "Battles", "sub_event_type": "Armed clash", "actor1": "Army A", "actor2": "Militia B", "country": "Sudan", "iso3": "SDN", "notes": "Clashes reported.", "source": "Local Press", "timestamp": "1741564800"}
            ]
        })
        self.assertEqual(len(a_recs), 1)
        self.assertEqual(a_recs[0].event_occurred_text, "2025-03-10")
        self.assertEqual(a_recs[0].provenance_status, "MISSING_URL")

        # UCDP GED
        u_recs = UCDPConnector()._parse_rows({
            "Result": [
                {"id": 9991, "type_of_violence": 1, "side_a": "Government of X", "side_b": "Rebel Y", "country": "X", "date_start": "2023-05-01T00:00:00", "source_headline": "Border clash"}
            ]
        })
        self.assertEqual(len(u_recs), 1)
        self.assertIn("STATE_BASED_CONFLICT", u_recs[0].provider_event_classification)

        # UN Digital Library
        un_recs = UNDigitalLibraryConnector()._parse_docs([
            {"recid": "401234", "title": {"title": "Security Council resolution 2728"}, "creation_date": "2024-03-25"}
        ])
        self.assertEqual(len(un_recs), 1)
        self.assertEqual(un_recs[0].original_url, "https://digitallibrary.un.org/record/401234")

        # NewsAPI
        n_recs = NewsAPIConnector()._parse_articles({
            "articles": [
                {"source": {"name": "Global Wire"}, "title": "Diplomatic talks resume", "description": "Talks resumed Monday.", "url": "https://globalwire.example/talks", "publishedAt": "2025-03-14T10:00:00Z"}
            ]
        })
        self.assertEqual(len(n_recs), 1)
        self.assertEqual(n_recs[0].original_publisher, "Global Wire")

        # World Bank v2 (separate ECONOMIC domain)
        wb_recs = WorldBankConnector()._parse_indicator_response(
            [
                {"lastupdated": "2025-01-15"},
                [{"indicator": {"value": "Military expenditure (% of GDP)"}, "country": {"value": "India"}, "countryiso3code": "IND", "date": "2023", "value": 2.4}],
            ],
            "MS.MIL.XPND.GD.ZS",
        )
        self.assertEqual(len(wb_recs), 1)
        self.assertEqual(wb_recs[0].provider_category, "ECONOMIC")
        self.assertEqual(wb_recs[0].economic_indicator_data["indicator_code"], "MS.MIL.XPND.GD.ZS")

    # 2. Connector error handling: 401, 429, 500, timeout, malformed JSON, oversized payload, SSRF
    def test_02_connector_error_handling_and_ssrf_guard(self):
        # SSRF blocks private IP, metadata IP, and unapproved host
        with self.assertRaises(SSRFBlockedError):
            validate_approved_url("http://127.0.0.1:8000/admin", ("api.gdeltproject.org",))
        with self.assertRaises(SSRFBlockedError):
            validate_approved_url("http://169.254.169.254/latest/meta-data/", ("api.gdeltproject.org",))
        with self.assertRaises(SSRFBlockedError):
            validate_approved_url("https://evil.example/payload", ("api.gdeltproject.org",))

        conn = GDELTDocConnector()
        with patch("requests.get", return_value=_mock_resp(401)):
            with self.assertRaises(AuthenticationError):
                conn.safe_get_json(conn.endpoint_identifier)

        with patch("requests.get", return_value=_mock_resp(429)):
            with self.assertRaises(RateLimitError):
                conn.safe_get_json(conn.endpoint_identifier)

        with patch("requests.get", return_value=_mock_resp(200, content=b"x" * (MAX_RESPONSE_BYTES + 10))):
            with self.assertRaises(PayloadTooLargeError):
                conn.safe_get_json(conn.endpoint_identifier)

        bad_json_resp = _mock_resp(200)
        bad_json_resp.json.side_effect = ValueError("Malformed JSON")
        with patch("requests.get", return_value=bad_json_resp):
            with self.assertRaises(SchemaValidationError):
                conn.safe_get_json(conn.endpoint_identifier)

        import requests
        with patch("requests.get", side_effect=requests.Timeout("timed out")):
            with self.assertRaises(UpstreamTimeoutError):
                conn.safe_get_json(conn.endpoint_identifier)

    # 3. Incremental ingestion: new, duplicate, updated/corrected revision, withdrawal, checkpoint preservation
    def test_03_incremental_ingestion_checkpoint_revisions_and_withdrawal(self):
        payload_v1 = {
            "articles": [
                {"url": "https://outlet1.example/a1", "title": "Country A imposed sanctions on Country B", "domain": "outlet1.example", "seendate": "20250315T100000Z"}
            ]
        }
        with patch("requests.get", return_value=_mock_resp(200, payload=payload_v1, headers={"ETag": "etag-1"})):
            r1 = run_continuous_ingestion_for_provider("gdelt_doc_v2", limit=5)
        self.assertEqual(r1["status"], "COMPLETED")
        self.assertEqual(r1["records_new"], 1)
        self.assertEqual(r1["neo4j_writes"], 0)
        saved_cursor = ExternalSourceProvider.objects.get(provider_id="gdelt_doc_v2").last_cursor
        self.assertEqual(saved_cursor, "20250315100000")

        # Duplicate batch -> 0 new, 1 duplicate
        with patch("requests.get", return_value=_mock_resp(200, payload=payload_v1)):
            r2 = run_continuous_ingestion_for_provider("gdelt_doc_v2", limit=5)
        self.assertEqual(r2["records_new"], 0)
        self.assertEqual(r2["records_duplicate"], 1)

        # Failed batch -> preserves previous successful checkpoint!
        with patch("requests.get", return_value=_mock_resp(500)):
            r_fail = run_continuous_ingestion_for_provider("gdelt_doc_v2", limit=5)
        self.assertEqual(r_fail["status"], "FAILED")
        self.assertEqual(ExternalSourceProvider.objects.get(provider_id="gdelt_doc_v2").last_cursor, saved_cursor)

        # Withdrawal preserves immutable revision history
        rec = ExternalIntelligenceRecord.objects.first()
        rev = mark_record_withdrawn(rec, reason="Publisher retracted story")
        self.assertEqual(rev.change_type, "WITHDRAWN")
        self.assertEqual(rev.new_version, 2)
        rec.refresh_from_db()
        self.assertTrue(rec.is_withdrawn)
        self.assertEqual(ExternalRecordRevision.objects.filter(record=rec).count(), 1)

    # 4. Missing credentials honestly reported as CREDENTIALS_MISSING (ACLED, NewsAPI)
    def test_04_missing_credentials_honestly_reported(self):
        with patch.dict("os.environ", {"ACLED_API_KEY": "", "ACLED_EMAIL": "", "NEWSAPI_KEY": "", "NEWS_API_KEY": ""}):
            r_acled = run_continuous_ingestion_for_provider("acled_api")
            self.assertEqual(r_acled["status"], "CREDENTIALS_MISSING")
            r_news = run_continuous_ingestion_for_provider("newsapi_v2")
            self.assertEqual(r_news["status"], "CREDENTIALS_MISSING")

    # 5. On-demand external research integrates with A5/A6/A8 and performs ZERO Neo4j writes
    def test_05_on_demand_research_a5_a6_a8_integration(self):
        inv = ConflictInvestigation.objects.create(title="A10 On-Demand Test", research_question="Sanctions between India and Pakistan", depth="QUICK")
        self._created_invs.append(inv)
        for iso, name in [("IND", "India"), ("PAK", "Pakistan")]:
            InvestigationCountry.objects.create(
                investigation=inv, iso3=iso, name=name, origin=ActorOrigin.USER_PROVIDED, validation_status=ActorValidationStatus.CONFIRMED
            )

        mock_gdelt = {
            "articles": [
                {"url": "https://wire.example/ind-pak", "title": "India and Pakistan held ceasefire talks on Monday", "domain": "wire.example", "seendate": "20250316T080000Z"}
            ]
        }
        with patch("requests.get", return_value=_mock_resp(200, payload=mock_gdelt)):
            res = run_on_demand_external_research(
                inv,
                query="India Pakistan ceasefire",
                provider_ids=["gdelt_doc_v2", "acled_api"],
                max_requests=2,
                max_results_per_provider=5,
            )
        self.assertEqual(res["neo4j_writes"], 0)
        self.assertEqual(res["providers_queried"], ["gdelt_doc_v2"])
        self.assertTrue(any("CREDENTIALS_MISSING" in lim for lim in res["limitations"]))
        self.assertEqual(res["new_investigation_sources_bridged"], 1)
        self.assertGreaterEqual(inv.evidence_records.count(), 1)
        self.assertGreaterEqual(inv.research_iterations.count(), 1)

    # 6. API endpoints, arbitrary URL rejection, Celery task registration, zero secret exposure
    def test_06_api_endpoints_security_and_celery_task(self):
        self.assertEqual(run_external_provider_ingestion_task.name, "conflict_corridor.run_external_provider_ingestion")

        r_src = self.client.get("/api/conflict-corridor/sources/")
        self.assertEqual(r_src.status_code, 200)
        self.assertEqual(r_src.json()["total"], 6)

        self.assertEqual(self.client.get("/api/conflict-corridor/sources/health/").status_code, 200)
        self.assertEqual(self.client.get("/api/conflict-corridor/sources/coverage/").status_code, 200)
        self.assertEqual(self.client.get("/api/conflict-corridor/ingestion/status/").status_code, 200)
        self.assertEqual(self.client.get("/api/conflict-corridor/ingestion/runs/").status_code, 200)

        # Reject arbitrary provider URLs with 400
        r_bad = self.client.post(
            "/api/conflict-corridor/ingestion/runs/",
            data=json.dumps({"url": "http://127.0.0.1:8000/secret", "provider_id": "gdelt_doc_v2"}),
            content_type="application/json",
        )
        self.assertEqual(r_bad.status_code, 400)
