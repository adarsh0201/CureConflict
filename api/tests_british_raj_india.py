import json
from django.test import Client, SimpleTestCase


class BritishRajIndiaHistoricalAccuracyTests(SimpleTestCase):
    """Historical Accuracy Audit: British Raj (1858-1947) vs Independent India/Pakistan (1947-1970)."""

    databases = {"default"}

    def setUp(self):
        self.client = Client(HTTP_HOST="localhost")

    def test_british_raj_1970_dissolved_and_1938_exact(self):
        # 1. British Raj in 1970 -> entity_dissolved, empty GeoJSON, 32y gap, successors
        r70 = self.client.get("/api/dossier/history/?entity=British Raj&year=1970")
        self.assertEqual(r70.status_code, 200)
        d70 = json.loads(r70.content)
        self.assertEqual(d70["snapshot_status"], "entity_dissolved")
        self.assertIsNone(d70["snapshot_year"])
        self.assertEqual(d70["latest_available_snapshot_year"], 1938)
        self.assertEqual(d70["temporal_gap_years"], 32)
        self.assertEqual(d70["entity_validity"], [1858, 1947])
        self.assertEqual(d70["geojson"]["features"], [])
        self.assertIn("1947", d70["post_dissolution_warning"])
        succ_names = {s["to_name"] for s in d70["suggested_successors"]}
        self.assertIn("Dominion of India", succ_names)
        self.assertIn("Dominion of Pakistan", succ_names)

        # Comparison 1871 -> 1970 must NOT reuse 1938 as 1970 British Raj territory
        rcmp = self.client.get("/api/dossier/territorial-change/?entity=British Raj&start_year=1871&end_year=1970&include_geojson=0")
        self.assertEqual(rcmp.status_code, 200)
        dcmp = json.loads(rcmp.content)
        self.assertFalse(dcmp["available"])
        self.assertEqual(dcmp["reason"], "entity_dissolved")
        self.assertEqual(dcmp["latest_available_snapshot_year"], 1938)
        self.assertEqual(dcmp["temporal_gap_years"], 32)

        # 2. British Raj in 1938 -> exact snapshot
        r38 = self.client.get("/api/dossier/history/?entity=British Raj&year=1938")
        self.assertEqual(r38.status_code, 200)
        d38 = json.loads(r38.content)
        self.assertEqual(d38["snapshot_status"], "exact")
        self.assertEqual(d38["snapshot_year"], 1938)
        self.assertGreater(len(d38["geojson"]["features"]), 0)

        # British Raj in 1947 -> preceding 1938 (9y gap)
        r47 = self.client.get("/api/dossier/history/?entity=British Raj&year=1947")
        d47 = json.loads(r47.content)
        self.assertEqual(d47["snapshot_status"], "preceding_snapshot")
        self.assertEqual(d47["snapshot_year"], 1938)
        self.assertEqual(d47["temporal_gap_years"], 9)

        # Pre-earliest missing snapshot (1800) -> unavailable
        r1800 = self.client.get("/api/dossier/history/?entity=British Raj&year=1800")
        d1800 = json.loads(r1800.content)
        self.assertIsNone(d1800["snapshot_year"])
        self.assertEqual(d1800["geojson"]["features"], [])

    def test_india_1945_1950_1960_1970_and_pakistan_1945_1956_1960_1970(self):
        # India 1945 -> pre_entity (1945 < canonical start_year 1950), empty GeoJSON, raw=1945, valid following=1960
        ri45 = self.client.get("/api/dossier/history/?entity=India&year=1945")
        self.assertEqual(ri45.status_code, 200)
        di45 = json.loads(ri45.content)
        self.assertEqual(di45["snapshot_status"], "pre_entity")
        self.assertIsNone(di45["snapshot_year"])
        self.assertEqual(di45["geojson"]["features"], [])
        self.assertEqual(di45["nearest_raw_preceding_year"], 1945)
        self.assertIsNone(di45["nearest_preceding_year"])
        self.assertEqual(di45["nearest_following_year"], 1960)
        self.assertTrue(bool(di45["pre_entity_start_warning"]))

        # India 1950 -> unavailable (only 1945 precedes, < 1950), empty GeoJSON, raw=1945, valid following=1960
        ri50 = self.client.get("/api/dossier/history/?entity=India&year=1950")
        self.assertEqual(ri50.status_code, 200)
        di50 = json.loads(ri50.content)
        self.assertEqual(di50["snapshot_status"], "unavailable")
        self.assertIsNone(di50["snapshot_year"])
        self.assertEqual(di50["geojson"]["features"], [])
        self.assertEqual(di50["nearest_raw_preceding_year"], 1945)
        self.assertIsNone(di50["nearest_preceding_year"])
        self.assertEqual(di50["nearest_following_year"], 1960)
        self.assertTrue(bool(di50["pre_entity_start_warning"]))

        # India 1960 -> exact snapshot
        ri60 = self.client.get("/api/dossier/history/?entity=India&year=1960")
        di60 = json.loads(ri60.content)
        self.assertEqual(di60["snapshot_status"], "exact")
        self.assertEqual(di60["snapshot_year"], 1960)
        self.assertGreater(len(di60["geojson"]["features"]), 0)

        # India 1970 -> preceding 1960 (10y gap), following 1994
        ri70 = self.client.get("/api/dossier/history/?entity=India&year=1970")
        di70 = json.loads(ri70.content)
        self.assertEqual(di70["snapshot_status"], "preceding_snapshot")
        self.assertEqual(di70["snapshot_year"], 1960)
        self.assertEqual(di70["temporal_gap_years"], 10)
        self.assertEqual(di70["nearest_following_year"], 1994)

        # Pakistan 1945 -> pre_entity (< 1956), empty GeoJSON, raw=1945, valid following=1960
        rp45 = self.client.get("/api/dossier/history/?entity=Pakistan&year=1945")
        dp45 = json.loads(rp45.content)
        self.assertEqual(dp45["snapshot_status"], "pre_entity")
        self.assertIsNone(dp45["snapshot_year"])
        self.assertEqual(dp45["geojson"]["features"], [])
        self.assertEqual(dp45["nearest_raw_preceding_year"], 1945)
        self.assertIsNone(dp45["nearest_preceding_year"])
        self.assertEqual(dp45["nearest_following_year"], 1960)
        self.assertTrue(bool(dp45["pre_entity_start_warning"]))

        # Pakistan 1956 -> unavailable (only 1945 precedes, < 1956), empty GeoJSON, raw=1945, valid following=1960
        rp56 = self.client.get("/api/dossier/history/?entity=Pakistan&year=1956")
        dp56 = json.loads(rp56.content)
        self.assertEqual(dp56["snapshot_status"], "unavailable")
        self.assertIsNone(dp56["snapshot_year"])
        self.assertEqual(dp56["geojson"]["features"], [])
        self.assertEqual(dp56["nearest_raw_preceding_year"], 1945)
        self.assertIsNone(dp56["nearest_preceding_year"])
        self.assertEqual(dp56["nearest_following_year"], 1960)
        self.assertTrue(bool(dp56["pre_entity_start_warning"]))

        # Pakistan 1960 -> exact snapshot
        rp60 = self.client.get("/api/dossier/history/?entity=Pakistan&year=1960")
        dp60 = json.loads(rp60.content)
        self.assertEqual(dp60["snapshot_status"], "exact")
        self.assertEqual(dp60["snapshot_year"], 1960)
        self.assertGreater(len(dp60["geojson"]["features"]), 0)

        # Pakistan 1970 -> preceding 1960 (10y gap), following 1994
        rp70 = self.client.get("/api/dossier/history/?entity=Pakistan&year=1970")
        dp70 = json.loads(rp70.content)
        self.assertEqual(dp70["snapshot_status"], "preceding_snapshot")
        self.assertEqual(dp70["snapshot_year"], 1960)
        self.assertEqual(dp70["temporal_gap_years"], 10)
        self.assertEqual(dp70["nearest_following_year"], 1994)

    def test_successor_lineage_and_british_raj_valid_area_calc(self):
        rs1 = self.client.get("/api/lineage/entity/ENT_BRITISH_RAJ/successors/")
        self.assertEqual(rs1.status_code, 200)
        s1_names = {s["to_name"] for s in json.loads(rs1.content)["successors"]}
        self.assertTrue({"Dominion of India", "Dominion of Pakistan"}.issubset(s1_names))

        rs2 = self.client.get("/api/lineage/entity/ENT_DOMINION_OF_INDIA/successors/")
        self.assertEqual(rs2.status_code, 200)
        s2_names = {s["to_name"] for s in json.loads(rs2.content)["successors"]}
        self.assertEqual(s2_names, {"India"})

        # Valid 1871 -> 1938 British Raj area calculation
        rc = self.client.get("/api/dossier/territorial-change/?entity=British Raj&start_year=1871&end_year=1938&include_geojson=0")
        self.assertEqual(rc.status_code, 200)
        dc = json.loads(rc.content)
        self.assertTrue(dc["available"])
        self.assertGreater(dc["metrics"]["start_area_km2"], 0)
        self.assertGreater(dc["metrics"]["end_area_km2"], 0)
