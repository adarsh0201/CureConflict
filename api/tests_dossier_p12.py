import json
from pathlib import Path
from django.test import Client, SimpleTestCase


class StateDossierP12LineageNavigationTests(SimpleTestCase):
    """
    State Dossier P1-2 Regression Suite:
    Verifies lineage target metadata enrichment, temporal consistency across
    historical entity transitions (British Raj, Dominion of India, Dominion of
    Pakistan, India), no future-snapshot leakage, and unified frontend wiring.
    """

    databases = {"default"}

    def setUp(self):
        self.client = Client(HTTP_HOST="localhost")

    def test_british_raj_to_dominions_lineage_target_metadata(self):
        r = self.client.get("/api/dossier/history/?entity=British%20Raj&year=1938")
        self.assertEqual(r.status_code, 200)
        d = json.loads(r.content)
        self.assertEqual(d["snapshot_status"], "exact")
        self.assertEqual(d["snapshot_year"], 1938)

        succs = {s["to_name"]: s for s in d["lineage_graph"]["successors"]}
        self.assertIn("Dominion of India", succs)
        self.assertIn("Dominion of Pakistan", succs)

        dom_ind = succs["Dominion of India"]["target_meta"]
        self.assertEqual(dom_ind["start_year"], 1947)
        self.assertEqual(dom_ind["end_year"], 1950)
        self.assertIs(dom_ind["has_geometry"], False)
        self.assertEqual(dom_ind["snapshot_years"], [])

        dom_pak = succs["Dominion of Pakistan"]["target_meta"]
        self.assertEqual(dom_pak["start_year"], 1947)
        self.assertEqual(dom_pak["end_year"], 1956)
        self.assertIs(dom_pak["has_geometry"], False)
        self.assertEqual(dom_pak["snapshot_years"], [])

    def test_dominion_of_india_to_india_and_british_raj_lineage_metadata(self):
        r = self.client.get("/api/dossier/history/?entity=Dominion%20of%20India&year=1947")
        self.assertEqual(r.status_code, 200)
        d = json.loads(r.content)
        self.assertIs(d["has_geometry"], False)
        self.assertEqual(d["snapshot_status"], "no_geometry")
        self.assertEqual(d["geojson"]["features"], [])

        succs = {s["to_name"]: s for s in d["lineage_graph"]["successors"]}
        self.assertIn("India", succs)
        ind_meta = succs["India"]["target_meta"]
        self.assertEqual(ind_meta["start_year"], 1950)
        self.assertIsNone(ind_meta["end_year"])
        self.assertIs(ind_meta["has_geometry"], True)
        self.assertGreater(len(ind_meta["snapshot_years"]), 0)
        self.assertTrue(all(y >= 1950 for y in ind_meta["snapshot_years"]))

        preds = {p["from_name"]: p for p in d["lineage_graph"]["predecessors"]}
        self.assertIn("British Raj", preds)
        raj_meta = preds["British Raj"]["target_meta"]
        self.assertEqual(raj_meta["start_year"], 1858)
        self.assertEqual(raj_meta["end_year"], 1947)
        self.assertIs(raj_meta["has_geometry"], True)
        self.assertTrue(all(1858 <= y <= 1947 for y in raj_meta["snapshot_years"]))

    def test_exact_preceding_and_no_future_snapshot_leakage(self):
        # Exact snapshot: India @ 1960
        r_exact = self.client.get("/api/dossier/history/?entity=India&year=1960")
        self.assertEqual(r_exact.status_code, 200)
        d_exact = json.loads(r_exact.content)
        self.assertEqual(d_exact["snapshot_status"], "exact")
        self.assertEqual(d_exact["snapshot_year"], 1960)
        self.assertGreater(len(d_exact["geojson"]["features"]), 0)

        # Preceding snapshot: British Raj @ 1920 -> must use preceding <= 1920 (never future!)
        r_prec = self.client.get("/api/dossier/history/?entity=British%20Raj&year=1920")
        self.assertEqual(r_prec.status_code, 200)
        d_prec = json.loads(r_prec.content)
        self.assertIsNotNone(d_prec["snapshot_year"])
        self.assertLessEqual(d_prec["snapshot_year"], 1920)
        self.assertGreaterEqual(d_prec["snapshot_year"], 1858)

        # Inside lifespan but before earliest valid snapshot: India @ 1955 -> NO future 1960 leakage!
        r_no_fut = self.client.get("/api/dossier/history/?entity=India&year=1955")
        self.assertEqual(r_no_fut.status_code, 200)
        d_no_fut = json.loads(r_no_fut.content)
        self.assertIsNone(d_no_fut["snapshot_year"])
        self.assertEqual(d_no_fut["geojson"]["features"], [])

    def test_search_endpoint_exposes_valid_snapshot_years_without_pre_entity_leakage(self):
        r = self.client.get("/api/lineage/entities/?q=India&limit=10")
        self.assertEqual(r.status_code, 200)
        d = json.loads(r.content)
        by_name = {x["primary_name"]: x for x in d["results"]}
        self.assertIn("India", by_name)
        self.assertTrue(all(y >= 1950 for y in by_name["India"]["snapshot_years"]))
        self.assertIn("Dominion of India", by_name)
        self.assertEqual(by_name["Dominion of India"]["snapshot_years"], [])

    def test_frontend_unified_navigation_wiring(self):
        base_dir = Path(__file__).resolve().parent.parent
        js = (base_dir / "static" / "js" / "explore.js").read_text(encoding="utf-8")

        for token in (
            "function chooseTargetYearForEntity(",
            "async function navigateToAtlasEntity(",
            "activeNavigationRequestId",
            "navigationAbortCtrl",
            "lineageTargetMetaMap",
            "navigateToAtlasEntity(target, meta",
            "navigateToAtlasEntity(targetName, item",
            "selectAtlasEntity(entityName, selectedYear, false)",
        ):
            self.assertIn(token, js, f"Missing expected P1-2 wiring token: {token}")
