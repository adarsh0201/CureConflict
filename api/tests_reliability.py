import json
from django.test import Client, SimpleTestCase


class Phase61ReliabilityTests(SimpleTestCase):
    """Phase 6.1 verification: snapshot transparency, 5-dimension reliability, and drill-downs."""

    databases = {"default"}

    def setUp(self):
        self.client = Client(HTTP_HOST="localhost")

    def test_exact_and_earlier_snapshot_transparency(self):
        # Exact year: Mughal Empire 1650
        r_ex = self.client.get("/api/dossier/history/?entity=Mughal Empire&year=1650")
        self.assertEqual(r_ex.status_code, 200)
        d_ex = json.loads(r_ex.content)
        self.assertEqual(d_ex["requested_year"], 1650)
        self.assertEqual(d_ex["actual_snapshot_year"], 1650)
        self.assertEqual(d_ex["snapshot_difference_years"], 0)
        self.assertEqual(d_ex["snapshot_direction"], "exact")
        self.assertTrue(d_ex["snapshot_available"])
        self.assertEqual(d_ex["selection_method"], "exact_match")
        self.assertEqual(d_ex["reliability_assessment"]["snapshot_notice"], "Exact-year boundary snapshot available.")

        # Earlier snapshot: Mughal Empire 1689 -> 1650 (39 years earlier)
        r_ap = self.client.get("/api/dossier/history/?entity=Mughal Empire&year=1689")
        self.assertEqual(r_ap.status_code, 200)
        d_ap = json.loads(r_ap.content)
        self.assertEqual(d_ap["requested_year"], 1689)
        self.assertEqual(d_ap["actual_snapshot_year"], 1650)
        self.assertEqual(d_ap["snapshot_difference_years"], 39)
        self.assertEqual(d_ap["snapshot_direction"], "earlier")
        self.assertEqual(d_ap["selection_method"], "closest_preceding_snapshot")
        self.assertIn("1689", d_ap["reliability_assessment"]["snapshot_notice"])
        self.assertIn("1650", d_ap["reliability_assessment"]["snapshot_notice"])
        self.assertIn("39 years earlier", d_ap["reliability_assessment"]["snapshot_notice"])

    def test_missing_snapshot_handling(self):
        r = self.client.get("/api/dossier/history/?entity=Mughal Empire&year=1400")
        self.assertEqual(r.status_code, 200)
        d = json.loads(r.content)
        self.assertFalse(d["snapshot_available"])
        self.assertIsNone(d["actual_snapshot_year"])
        self.assertEqual(d["snapshot_direction"], "unavailable")
        self.assertEqual(d["reliability_assessment"]["overall_classification"], "INSUFFICIENT EVIDENCE")

    def test_entity_reliability_api_and_invalid_geometry_detection(self):
        r_mg = self.client.get("/api/quality/entity-reliability/?entity=OTTOMAN EMP.&year=1700")
        self.assertEqual(r_mg.status_code, 200)
        d_mg = json.loads(r_mg.content)
        self.assertEqual(d_mg["entity_name"], "Ottoman Empire")
        self.assertEqual(d_mg["overall_classification"], "MODERATE CONFIDENCE")
        self.assertIn("temporal_coverage", d_mg["dimensions"])
        self.assertIn("spatial_integrity", d_mg["dimensions"])
        self.assertIn("source_provenance", d_mg["dimensions"])
        self.assertIn("entity_identity", d_mg["dimensions"])
        self.assertIn("lineage_evidence", d_mg["dimensions"])

        r_inv = self.client.get("/api/quality/entity-reliability/?entity=French Indochina&year=1871")
        self.assertEqual(r_inv.status_code, 200)
        d_inv = json.loads(r_inv.content)
        self.assertTrue(d_inv["dimensions"]["spatial_integrity"]["repair_required"])
        self.assertEqual(d_inv["overall_classification"], "LIMITED DATA")

    def test_quality_drilldown_pagination_and_metrics(self):
        for metric in [
            "invalid_geometries",
            "multi_code_entities",
            "canonical_registry",
            "boundary_snapshots",
            "lineage_verified",
            "provenance_coverage",
        ]:
            r = self.client.get(f"/api/quality/records/?metric={metric}&page=1&page_size=5")
            self.assertEqual(r.status_code, 200, f"Drilldown failed for {metric}")
            d = json.loads(r.content)
            self.assertLessEqual(len(d["results"]), 5)
            self.assertGreater(d["total"], 0)

        r_bad = self.client.get("/api/quality/records/?metric=nonexistent")
        self.assertEqual(r_bad.status_code, 400)
