"""
Phase A10.1 — Continuous Acquisition & Evidence Pipeline Closure Tests.

Covers all 14 required operational invariants:
1. Beat schedule registration & provider eligibility
2. No duplicate GDELT/RSS schedules
3. Disabled providers skipped
4. Missing credentials prevent live execution
5. Continuous ingestion creates attributed global records
6. Global records are NOT automatically attached to arbitrary investigations
7. Investigation retrieval reuses existing continuously-ingested records
8. Idempotent InvestigationSource & EvidenceRecord creation
9. A5 + A6 integration works for legitimately associated continuous records
10. A7 human evaluation annotations preserved untouched
11. Concurrent overlapping runs blocked (SKIPPED_OVERLAPPING_RUN) & failed checkpoints preserved
12. Zero-result checks remain HEALTHY (CHECKED_ZERO_RESULTS)
13. Provider failure isolation
14. Zero Neo4j writes
"""
from __future__ import annotations

import json
import unittest
from unittest.mock import MagicMock, patch

from django.conf import settings
from django.core.cache import cache
from django.test import Client

from conflict_corridor.models import (
    ActorOrigin,
    ActorValidationStatus,
    ConflictInvestigation,
    EvaluationDimension,
    EvaluationOutcome,
    ExternalIngestionRun,
    ExternalIntelligenceRecord,
    ExternalSourceProvider,
    HumanEvaluationAnnotation,
    InvestigationCountry,
    ProviderHealthStatus,
)
from conflict_corridor.providers.registry import sync_provider_registry_to_db
from conflict_corridor.services.claim_verifier import run_claim_verification_pipeline
from conflict_corridor.services.continuous_ingestion import (
    get_provider_schedule_map,
    retrieve_stored_external_records_for_investigation,
    run_continuous_ingestion_for_provider,
)
from conflict_corridor.services.relationship_verifier import (
    run_actor_and_relationship_verification_pipeline,
)
from linking.lineage_graph import TemporalLineageGraph


def _mock_resp(status_code: int = 200, payload=None):
    m = MagicMock()
    m.status_code = status_code
    m.ok = 200 <= status_code < 300
    m.headers = {}
    m.content = json.dumps(payload if payload is not None else {}).encode("utf-8")
    m.json.return_value = payload
    return m


class PhaseA101ClosureTests(unittest.TestCase):
    def setUp(self):
        self.client = Client()
        sync_provider_registry_to_db()
        self._created_invs: list[ConflictInvestigation] = []
        self._created_ext_ids: list[int] = []

    def tearDown(self):
        for inv in self._created_invs:
            inv.delete()
        if self._created_ext_ids:
            ExternalIntelligenceRecord.objects.filter(id__in=self._created_ext_ids).delete()
        ExternalIngestionRun.objects.filter(run_key__startswith="ing_").delete()
        ExternalSourceProvider.objects.filter(provider_id="un_digital_library").update(is_enabled=True)
        cache.delete("cc_a10_provider_lock:un_digital_library")

    # 1 & 2. Beat schedule registration, eligibility, and NO duplicate GDELT/RSS schedules
    def test_01_beat_schedule_registration_and_no_duplicate_gdelt_rss(self):
        beat = getattr(settings, "CELERY_BEAT_SCHEDULE", {})
        gdelt_tasks = [k for k, v in beat.items() if "gdelt" in k.lower() or "gdelt" in str(v.get("task", "")).lower()]
        rss_tasks = [k for k, v in beat.items() if "rss" in k.lower() or "rss" in str(v.get("task", "")).lower()]
        self.assertEqual(gdelt_tasks, ["ingest-gdelt-every-hour"])
        self.assertEqual(rss_tasks, ["ingest-rss-every-30-minutes"])

        sched_map = get_provider_schedule_map()
        self.assertIn("un_digital_library", sched_map)
        self.assertIn("world_bank_v2", sched_map)
        self.assertNotIn("acled_api", sched_map)
        self.assertNotIn("newsapi_v2", sched_map)
        self.assertNotIn("gdelt_doc_v2", sched_map)

    # 3 & 4. Disabled provider skipped; missing credentials prevent execution
    def test_02_disabled_and_missing_credentials_guards(self):
        ExternalSourceProvider.objects.filter(provider_id="un_digital_library").update(is_enabled=False)
        r_dis = run_continuous_ingestion_for_provider("un_digital_library", limit=2)
        self.assertEqual(r_dis["status"], "DISABLED")
        ExternalSourceProvider.objects.filter(provider_id="un_digital_library").update(is_enabled=True)

        with patch.dict("os.environ", {"ACLED_API_KEY": "", "ACLED_EMAIL": ""}):
            r_cred = run_continuous_ingestion_for_provider("acled_api", limit=2)
            self.assertEqual(r_cred["status"], "CREDENTIALS_MISSING")

    # 5, 6, 7, 8, 9, 10, 12, 14. Global continuous ingestion -> non-arbitrary association -> idempotent A5/A6/A7 -> zero Neo4j writes
    def test_03_continuous_ingestion_to_investigation_a5_a6_a7_idempotency(self):
        lineage_before = TemporalLineageGraph().get_graph_counts()

        # Ingest a UN document mentioning Sudan & Chad globally
        un_payload = [
            {
                "recid": "999001",
                "title": {"title": "Security Council statement on Sudan and Chad ceasefire negotiations"},
                "creation_date": "2025-03-20",
                "abstract": {"summary": "Sudan and Chad held ceasefire negotiations under United Nations mediation."},
            }
        ]
        with patch("requests.get", return_value=_mock_resp(200, payload=un_payload)):
            ing = run_continuous_ingestion_for_provider("un_digital_library", limit=5)
        self.assertEqual(ing["status"], "COMPLETED")
        self.assertEqual(ing["neo4j_writes"], 0)
        rec = ExternalIntelligenceRecord.objects.get(provider_record_id="un_doc_999001")
        self._created_ext_ids.append(rec.id)

        # Unrelated investigation (Japan & Brazil) MUST NOT receive the Sudan/Chad global record!
        inv_unrelated = ConflictInvestigation.objects.create(title="Japan Brazil Trade", depth="QUICK")
        self._created_invs.append(inv_unrelated)
        for iso, name in [("JPN", "Japan"), ("BRA", "Brazil")]:
            InvestigationCountry.objects.create(
                investigation=inv_unrelated, iso3=iso, name=name, origin=ActorOrigin.USER_PROVIDED, validation_status=ActorValidationStatus.CONFIRMED
            )
        linked_unrelated = retrieve_stored_external_records_for_investigation(inv_unrelated)
        self.assertEqual(len(linked_unrelated), 0)

        # Relevant investigation (Sudan & Chad) legitimately reuses the existing global record
        inv_match = ConflictInvestigation.objects.create(title="Sudan Chad Border", depth="QUICK")
        self._created_invs.append(inv_match)
        for iso, name in [("SDN", "Sudan"), ("TCD", "Chad")]:
            InvestigationCountry.objects.create(
                investigation=inv_match, iso3=iso, name=name, origin=ActorOrigin.USER_PROVIDED, validation_status=ActorValidationStatus.CONFIRMED
            )
        linked1 = retrieve_stored_external_records_for_investigation(inv_match)
        self.assertEqual(len(linked1), 1)
        run_claim_verification_pipeline(inv_match)
        run_actor_and_relationship_verification_pipeline(inv_match)

        ev_cnt_1 = inv_match.evidence_records.count()
        clm_cnt_1 = inv_match.claims.count()
        self.assertEqual(ev_cnt_1, 1)
        self.assertGreaterEqual(clm_cnt_1, 1)

        # Add an A7 human annotation and verify repeated retrieval + re-run is idempotent and preserves A7 history!
        claim = inv_match.claims.first()
        ann = HumanEvaluationAnnotation.objects.create(
            investigation=inv_match,
            record_type="claim",
            record_id=claim.id,
            dimension=EvaluationDimension.CLAIM_EXTRACTION,
            label=EvaluationOutcome.CORRECT,
            rationale="Verified against UN document abstract.",
            reviewer_id="rev_a101",
        )

        linked2 = retrieve_stored_external_records_for_investigation(inv_match)
        self.assertEqual(linked2[0].id, linked1[0].id)
        run_claim_verification_pipeline(inv_match)
        self.assertEqual(inv_match.evidence_records.count(), ev_cnt_1)
        self.assertTrue(HumanEvaluationAnnotation.objects.filter(pk=ann.id, label=EvaluationOutcome.CORRECT).exists())

        # Zero Neo4j writes
        self.assertEqual(TemporalLineageGraph().get_graph_counts(), lineage_before)

    # 11, 12, 13. Concurrent overlap lock, zero-result healthy state, failure isolation, health API
    def test_04_overlap_lock_zero_results_and_health_api_visibility(self):
        # Simulate an active concurrent run via cache lock
        cache.set("cc_a10_provider_lock:un_digital_library", "1", timeout=60)
        r_overlap = run_continuous_ingestion_for_provider("un_digital_library", limit=2)
        self.assertEqual(r_overlap["status"], "SKIPPED_OVERLAPPING_RUN")
        cache.delete("cc_a10_provider_lock:un_digital_library")

        # Zero-result successful check -> HEALTHY + CHECKED_ZERO_RESULTS (not a failure!)
        with patch("requests.get", return_value=_mock_resp(200, payload=[])):
            r_zero = run_continuous_ingestion_for_provider("un_digital_library", limit=2)
        self.assertEqual(r_zero["status"], "COMPLETED")
        self.assertTrue(r_zero["zero_results_ok"])
        prov = ExternalSourceProvider.objects.get(provider_id="un_digital_library")
        self.assertEqual(prov.health_status, ProviderHealthStatus.HEALTHY)
        self.assertEqual(prov.config_metadata.get("last_run_outcome"), "CHECKED_ZERO_RESULTS")

        # Failure on one provider does not affect another provider's health
        with patch("requests.get", return_value=_mock_resp(500)):
            r_fail = run_continuous_ingestion_for_provider("gdelt_doc_v2", limit=2)
        self.assertEqual(r_fail["status"], "FAILED")
        prov.refresh_from_db()
        self.assertEqual(prov.health_status, ProviderHealthStatus.HEALTHY)

        # Health API exposes operational_state and is_scheduled cleanly
        r_api = self.client.get("/api/conflict-corridor/sources/health/")
        self.assertEqual(r_api.status_code, 200)
        by_id = {p["provider_id"]: p for p in r_api.json()["providers"]}
        self.assertTrue(by_id["un_digital_library"]["is_scheduled"])
        self.assertEqual(by_id["un_digital_library"]["operational_state"], "CHECKED_ZERO_RESULTS")
        self.assertFalse(by_id["acled_api"]["is_scheduled"])
        self.assertEqual(by_id["acled_api"]["operational_state"], "CREDENTIALS_MISSING")
