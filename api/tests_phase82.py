import json
from django.test import Client, SimpleTestCase

from entities.continuity_audit import CLASSIFICATIONS, build_global_continuity_audit


class Phase82ContinuityAuditTests(SimpleTestCase):
    """Phase 8.2 Global Historical Entity & Territorial Continuity Audit tests."""

    databases = {"default"}

    def setUp(self):
        self.client = Client(HTTP_HOST="localhost")

    def test_global_audit_covers_all_39_entities_and_valid_date_ranges(self):
        audit = build_global_continuity_audit()
        self.assertGreaterEqual(audit["total_entities_audited"], 39)
        self.assertEqual(
            audit["entities_with_valid_date_ranges"],
            audit["total_entities_audited"],
        )
        self.assertEqual(len(audit["priority_transitions"]), 9)
        self.assertIn("source_verification_coverage", audit["summary"])
        self.assertGreater(
            audit["summary"]["source_verification_coverage"]["total_sources"], 0
        )

    def test_audit_detects_pre_establishment_and_post_dissolution_snapshots(self):
        audit = build_global_continuity_audit()
        by_id = {e["canonical_id"]: e for e in audit["entities"]}

        self.assertEqual(by_id["ENT_INDIA"]["pre_establishment_years"], [1783, 1900, 1938, 1945])
        self.assertEqual(by_id["ENT_INDIA"]["audit_classification"], "ANACHRONISTIC")

        self.assertEqual(by_id["ENT_PAKISTAN"]["pre_establishment_years"], [1945])
        self.assertEqual(by_id["ENT_PAKISTAN"]["audit_classification"], "ANACHRONISTIC")

        self.assertIn(1914, by_id["ENT_QING_DYNASTY"]["post_dissolution_years"])
        self.assertEqual(by_id["ENT_QING_DYNASTY"]["audit_classification"], "ANACHRONISTIC")

        self.assertIn(500, by_id["ENT_WESTERN_ROMAN_EMPIRE"]["post_dissolution_years"])
        self.assertEqual(by_id["ENT_WESTERN_ROMAN_EMPIRE"]["audit_classification"], "ANACHRONISTIC")

        self.assertEqual(by_id["ENT_SOVIET_UNION"]["valid_snapshot_count"], 3)
        self.assertEqual(by_id["ENT_DOMINION_OF_INDIA"]["valid_snapshot_count"], 0)
        self.assertEqual(by_id["ENT_DOMINION_OF_PAKISTAN"]["valid_snapshot_count"], 0)

    def test_findings_use_canonical_classifications_and_severities(self):
        audit = build_global_continuity_audit()
        self.assertGreater(len(audit["findings"]), 0)
        for finding in audit["findings"]:
            self.assertIn(finding["classification"], CLASSIFICATIONS)
            self.assertIn(finding["severity"], ("confirmed", "suspected"))
            self.assertTrue(finding["summary"])
            self.assertTrue(finding["evidence"])

    def test_pre_establishment_and_raw_vs_valid_metadata_enforced_at_runtime(self):
        # India 1945: pre_entity, empty features, nearest_following_year == 1960, nearest_raw_preceding_year == 1945
        r_ind = self.client.get("/api/dossier/history/?entity=India&year=1945")
        self.assertEqual(r_ind.status_code, 200)
        d_ind = json.loads(r_ind.content)
        self.assertEqual(d_ind["snapshot_status"], "pre_entity")
        self.assertEqual(d_ind["geojson"]["features"], [])
        self.assertEqual(d_ind["nearest_raw_preceding_year"], 1945)
        self.assertIsNone(d_ind["nearest_preceding_year"])
        self.assertEqual(d_ind["nearest_following_year"], 1960)

        # Pakistan 1945: pre_entity, empty features, nearest_following_year == 1960
        r_pak = self.client.get("/api/dossier/history/?entity=Pakistan&year=1945")
        self.assertEqual(r_pak.status_code, 200)
        d_pak = json.loads(r_pak.content)
        self.assertEqual(d_pak["snapshot_status"], "pre_entity")
        self.assertEqual(d_pak["geojson"]["features"], [])
        self.assertEqual(d_pak["nearest_raw_preceding_year"], 1945)
        self.assertIsNone(d_pak["nearest_preceding_year"])
        self.assertEqual(d_pak["nearest_following_year"], 1960)

        # Dominion of India 1948: intermediate successor exists, must NOT inherit British Raj geometry
        r_dom = self.client.get("/api/dossier/history/?entity=Dominion of India&year=1948")
        self.assertIn(r_dom.status_code, (200, 404))
        d_dom = json.loads(r_dom.content)
        if r_dom.status_code == 200:
            self.assertEqual(d_dom["geojson"]["features"], [])
        else:
            self.assertNotIn("geojson", d_dom)

    def test_continuity_audit_api_endpoint_and_filters(self):
        r_all = self.client.get("/api/quality/continuity-audit/")
        self.assertEqual(r_all.status_code, 200)
        d_all = json.loads(r_all.content)
        self.assertGreaterEqual(d_all["total_entities_audited"], 39)
        self.assertGreater(d_all["filtered_findings_count"], 0)

        r_conf = self.client.get("/api/quality/continuity-audit/?severity=confirmed")
        self.assertEqual(r_conf.status_code, 200)
        d_conf = json.loads(r_conf.content)
        self.assertTrue(all(f["severity"] == "confirmed" for f in d_conf["findings"]))

        r_ind = self.client.get("/api/quality/continuity-audit/?entity=India&classification=ANACHRONISTIC")
        self.assertEqual(r_ind.status_code, 200)
        d_ind = json.loads(r_ind.content)
        self.assertGreater(len(d_ind["findings"]), 0)
        self.assertTrue(all(f["classification"] == "ANACHRONISTIC" for f in d_ind["findings"]))
