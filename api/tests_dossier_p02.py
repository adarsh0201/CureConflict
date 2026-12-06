import json
from pathlib import Path
from django.test import Client, SimpleTestCase


class StateDossierP02EntitySearchTests(SimpleTestCase):
    """
    State Dossier P0-2 Regression Suite:
    Verifies entity search across canonical names, aliases, codes, geometry-less
    entities, deterministic ordering, limits, duplicate prevention, and frontend
    search UI wiring.
    """

    databases = {"default"}

    def setUp(self):
        self.client = Client(HTTP_HOST="localhost")

    def test_british_raj_search(self):
        r = self.client.get("/api/lineage/entities/?q=British%20Raj&limit=15&include_boundaries=1")
        self.assertEqual(r.status_code, 200)
        d = json.loads(r.content)
        self.assertGreaterEqual(d["count"], 1)
        top = d["results"][0]
        self.assertEqual(top["primary_name"], "British Raj")
        self.assertEqual(top["canonical_id"], "ENT_BRITISH_RAJ")
        self.assertTrue(top["is_canonical"])
        self.assertTrue(top["has_geometry"])
        self.assertEqual(top["geometry_availability"], "available")
        self.assertGreater(top["snapshot_count"], 0)
        self.assertEqual(top["start_year"], 1858)
        self.assertEqual(top["end_year"], 1947)
        self.assertEqual(top["historical_status"], "historical")
        self.assertIsNotNone(top["earliest_snapshot_year"])
        self.assertIsNotNone(top["latest_snapshot_year"])

    def test_dominion_of_india_and_pakistan_geometryless_results(self):
        for name, cid, start_y, end_y in [
            ("Dominion of India", "ENT_DOMINION_OF_INDIA", 1947, 1950),
            ("Dominion of Pakistan", "ENT_DOMINION_OF_PAKISTAN", 1947, 1956),
        ]:
            r = self.client.get(f"/api/lineage/entities/?q={name}&limit=10&include_boundaries=1")
            self.assertEqual(r.status_code, 200)
            d = json.loads(r.content)
            self.assertGreaterEqual(d["count"], 1, f"Expected search result for {name}")
            top = d["results"][0]
            self.assertEqual(top["primary_name"], name)
            self.assertEqual(top["canonical_id"], cid)
            self.assertIs(top["has_geometry"], False)
            self.assertEqual(top["geometry_availability"], "unavailable")
            self.assertEqual(top["snapshot_count"], 0)
            self.assertIsNone(top["earliest_snapshot_year"])
            self.assertIsNone(top["latest_snapshot_year"])
            self.assertEqual(top["start_year"], start_y)
            self.assertEqual(top["end_year"], end_y)

    def test_alias_and_code_matching(self):
        for query, expected_name in [
            ("Sublime Ottoman State", "Ottoman Empire"),
            ("OTTOMAN EMP.", "Ottoman Empire"),
            ("Yuan Dynasty", "Great Khanate"),
            ("ENT_BRITISH_RAJ", "British Raj"),
        ]:
            r = self.client.get(f"/api/lineage/entities/?q={query}&limit=10")
            self.assertEqual(r.status_code, 200)
            d = json.loads(r.content)
            names = [item["primary_name"] for item in d["results"]]
            self.assertIn(expected_name, names, f"Query '{query}' should return '{expected_name}'")

    def test_case_insensitive_and_partial_matching(self):
        r1 = self.client.get("/api/lineage/entities/?q=dominion%20of")
        self.assertEqual(r1.status_code, 200)
        names1 = {item["primary_name"] for item in json.loads(r1.content)["results"]}
        self.assertIn("Dominion of India", names1)
        self.assertIn("Dominion of Pakistan", names1)

        r2 = self.client.get("/api/lineage/entities/?q=BRItish%20r")
        self.assertEqual(r2.status_code, 200)
        names2 = [item["primary_name"] for item in json.loads(r2.content)["results"]]
        self.assertIn("British Raj", names2)

    def test_empty_unknown_and_malformed_queries(self):
        # Empty query returns bounded canonical list deterministically
        r_empty = self.client.get("/api/lineage/entities/?q=")
        self.assertEqual(r_empty.status_code, 200)
        d_empty = json.loads(r_empty.content)
        self.assertGreater(d_empty["count"], 0)
        self.assertLessEqual(d_empty["count"], 50)

        # Whitespace-only query handled safely
        r_ws = self.client.get("/api/lineage/entities/?q=%20%20%20&limit=5")
        self.assertEqual(r_ws.status_code, 200)
        self.assertLessEqual(json.loads(r_ws.content)["count"], 5)

        # Unknown query returns empty results with 200
        r_unk = self.client.get("/api/lineage/entities/?q=NonExistentPolityXYZ999&include_boundaries=1")
        self.assertEqual(r_unk.status_code, 200)
        d_unk = json.loads(r_unk.content)
        self.assertEqual(d_unk["count"], 0)
        self.assertEqual(d_unk["results"], [])

        # Malformed limits safely clamped / defaulted without 500
        for bad_limit in ("abc", "-10", "0", "9999"):
            r_lim = self.client.get(f"/api/lineage/entities/?q=India&limit={bad_limit}")
            self.assertEqual(r_lim.status_code, 200)
            d_lim = json.loads(r_lim.content)
            self.assertGreaterEqual(d_lim["limit"], 1)
            self.assertLessEqual(d_lim["limit"], 50)

    def test_duplicate_prevention_limits_and_deterministic_ordering(self):
        r1 = self.client.get("/api/lineage/entities/?q=India&limit=15&include_boundaries=1")
        r2 = self.client.get("/api/lineage/entities/?q=India&limit=15&include_boundaries=1")
        self.assertEqual(r1.status_code, 200)
        self.assertEqual(r2.status_code, 200)
        d1 = json.loads(r1.content)
        d2 = json.loads(r2.content)

        # Deterministic ordering
        self.assertEqual(
            [(x["canonical_id"], x["primary_name"]) for x in d1["results"]],
            [(x["canonical_id"], x["primary_name"]) for x in d2["results"]],
        )
        # Exact match 'India' ranked first
        self.assertEqual(d1["results"][0]["primary_name"], "India")

        # No duplicate canonical_ids and no duplicate primary_names
        canon_ids = [x["canonical_id"] for x in d1["results"] if x["canonical_id"]]
        self.assertEqual(len(canon_ids), len(set(canon_ids)))
        lower_names = [x["primary_name"].lower() for x in d1["results"]]
        self.assertEqual(len(lower_names), len(set(lower_names)))

        # Limit strictly respected
        r_lim = self.client.get("/api/lineage/entities/?q=a&limit=3&include_boundaries=1")
        self.assertEqual(r_lim.status_code, 200)
        self.assertLessEqual(len(json.loads(r_lim.content)["results"]), 3)

    def test_frontend_dossier_search_markup_and_script_wiring(self):
        base_dir = Path(__file__).resolve().parent.parent
        html = (base_dir / "templates" / "explore.html").read_text(encoding="utf-8")
        js = (base_dir / "static" / "js" / "explore.js").read_text(encoding="utf-8")

        # Accessible search UI controls in State Dossier sidebar
        for token in (
            'id="dossier-search-wrap"',
            'id="dossier-entity-search"',
            'id="dossier-search-results"',
            'id="dossier-search-clear"',
            'id="dossier-search-spinner"',
            'role="combobox"',
            'role="listbox"',
            'aria-controls="dossier-search-results"',
        ):
            self.assertIn(token, html, f"Missing expected search UI token: {token}")

        # Debounced search, race protection, keyboard navigation, and selectAtlasEntity reuse
        for token in (
            "function initDossierEntitySearch()",
            "function chooseTargetYearForSearchResult(",
            "dossierSearchRequestId",
            "dossierSearchAbortCtrl",
            "include_boundaries=1",
            "ArrowDown",
            "ArrowUp",
            "Escape",
            "No historical geometry",
            "navigateToAtlasEntity(targetName, item",
            "selectAtlasEntity(resolvedName, targetYear",
        ):
            self.assertIn(token, js, f"Missing expected search JS wiring: {token}")

        # Dead eager-cache variable removed
        self.assertNotIn("dossierEntitiesCache", js)
