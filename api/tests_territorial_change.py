import json
from django.test import Client, SimpleTestCase


class TerritorialChangePostGISTests(SimpleTestCase):
    """Automated PostGIS verification suite against real HistoricalBoundary records."""

    databases = {"default"}

    def setUp(self):
        self.client = Client(HTTP_HOST="localhost")

    def _fetch(self, entity: str, start_year: int, end_year: int):
        resp = self.client.get(
            f"/api/dossier/territorial-change/?entity={entity}&start_year={start_year}&end_year={end_year}&include_geojson=0"
        )
        return resp.status_code, json.loads(resp.content)

    def _assert_identities(self, data: dict):
        m = data["metrics"]
        audit = data["validation"]["calculation_audit"]
        self.assertTrue(audit["is_consistent"], f"Consistency failed: {audit}")
        self.assertTrue(audit["start_identity_ok"])
        self.assertTrue(audit["end_identity_ok"])
        self.assertTrue(audit["net_identity_ok"])
        tol = audit["tolerance_km2"]
        self.assertLessEqual(abs(m["start_area_km2"] - (m["retained_area_km2"] + m["lost_area_km2"])), tol)
        self.assertLessEqual(abs(m["end_area_km2"] - (m["retained_area_km2"] + m["gained_area_km2"])), tol)
        self.assertLessEqual(abs(m["net_change_km2"] - (m["gained_area_km2"] - m["lost_area_km2"])), tol)

    def test_a_identical_geometries(self):
        code, data = self._fetch("Ottoman Empire", 1914, 1914)
        self.assertEqual(code, 200)
        self.assertTrue(data["available"])
        m = data["metrics"]
        self.assertEqual(m["gained_area_km2"], 0.0)
        self.assertEqual(m["lost_area_km2"], 0.0)
        self.assertEqual(m["retained_area_km2"], m["start_area_km2"])
        self._assert_identities(data)

    def test_b_complete_expansion(self):
        code, data = self._fetch("Ottoman Empire", 1400, 1700)
        self.assertEqual(code, 200)
        self.assertTrue(data["available"])
        m = data["metrics"]
        self.assertEqual(m["lost_area_km2"], 0.0)
        self.assertGreater(m["gained_area_km2"], 0.0)
        self.assertAlmostEqual(m["retained_area_km2"], m["start_area_km2"], delta=0.1)
        self._assert_identities(data)

    def test_c_complete_contraction(self):
        code, data = self._fetch("Ottoman Empire", 1700, 1400)
        self.assertEqual(code, 200)
        self.assertTrue(data["available"])
        m = data["metrics"]
        self.assertEqual(m["gained_area_km2"], 0.0)
        self.assertGreater(m["lost_area_km2"], 0.0)
        self.assertAlmostEqual(m["retained_area_km2"], m["end_area_km2"], delta=0.1)
        self._assert_identities(data)

    def test_d_partial_territorial_change(self):
        for entity, y1, y2 in [("Mughal Empire", 1600, 1650), ("France", 1789, 1815)]:
            code, data = self._fetch(entity, y1, y2)
            self.assertEqual(code, 200)
            self.assertTrue(data["available"])
            m = data["metrics"]
            self.assertGreater(m["gained_area_km2"], 0.0)
            self.assertGreater(m["lost_area_km2"], 0.0)
            self.assertGreater(m["retained_area_km2"], 0.0)
            self._assert_identities(data)

    def test_e_invalid_geometry_repaired(self):
        code, data = self._fetch("French Indochina", 1871, 1878)
        self.assertEqual(code, 200)
        self.assertTrue(data["start_snapshot"]["repaired_invalid_geometry"])
        self.assertEqual(data["validation"]["reliability_level"], "caution")
        self._assert_identities(data)

    def test_f_unavailable_snapshot_and_unknown_entity(self):
        code, data = self._fetch("India", 1700, 1914)
        self.assertEqual(code, 200)
        self.assertFalse(data["available"])
        self.assertEqual(data["reason"], "unavailable_snapshot")

        code_404, _ = self._fetch("NonExistentEmpire123", 1600, 1700)
        self.assertEqual(code_404, 404)

    def test_g_mutual_disjointness_and_coverage(self):
        from django.db import connection

        for entity, y1, y2 in [("France", 1279, 1812), ("Mughal Empire", 1600, 1650), ("Ottoman Empire", 1700, 1914)]:
            resp = self.client.get(
                f"/api/dossier/territorial-change/?entity={entity}&start_year={y1}&end_year={y2}&include_geojson=1"
            )
            self.assertEqual(resp.status_code, 200)
            data = json.loads(resp.content)
            self._assert_identities(data)

            gj = data["geojson"]
            g = json.dumps(gj["gained"]["features"][0]["geometry"]) if gj["gained"]["features"] else None
            l = json.dumps(gj["lost"]["features"][0]["geometry"]) if gj["lost"]["features"] else None
            r = json.dumps(gj["retained"]["features"][0]["geometry"]) if gj["retained"]["features"] else None

            with connection.cursor() as cur:
                def overlap(a, b):
                    if not a or not b:
                        return 0.0
                    cur.execute(
                        "SELECT COALESCE(ST_Area(ST_Transform(ST_Intersection(ST_MakeValid(ST_SetSRID(ST_GeomFromGeoJSON(%s),4326)), ST_MakeValid(ST_SetSRID(ST_GeomFromGeoJSON(%s),4326))), 6933))/1e6, 0.0)",
                        [a, b],
                    )
                    return float(cur.fetchone()[0] or 0.0)

                self.assertLess(overlap(g, l), 0.05, f"{entity} gained∩lost overlap")
                self.assertLess(overlap(g, r), 0.05, f"{entity} gained∩retained overlap")
                self.assertLess(overlap(l, r), 0.05, f"{entity} lost∩retained overlap")

    def test_h_dataset_completeness_russian_empire(self):
        code, data = self._fetch("Russian Empire", 1783, 1914)
        self.assertEqual(code, 200)
        val = data["validation"]
        self.assertEqual(val["geometry_coverage_status"], "incomplete_or_fragmented")
        self.assertEqual(val["reliability_level"], "caution")
        self.assertTrue(len(val["completeness_warnings"]) >= 1)
        self.assertTrue(len(val["unmatched_or_suspect_codes"]) >= 1)
        self.assertIn("start", val["snapshot_feature_count"])
        self.assertIn("end", val["snapshot_feature_count"])
        self._assert_identities(data)
