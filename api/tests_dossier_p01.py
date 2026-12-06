import json
from django.test import Client, SimpleTestCase

from entities.gis_models import HistoricalBoundary
from entities.models import CanonicalHistoricalEntity


class StateDossierP01GeometrylessEntityTests(SimpleTestCase):
    """
    State Dossier P0-1 Regression Suite:
    Verifies geometry-less canonical historical entities (e.g., Dominion of India,
    Dominion of Pakistan) return structured HTTP 200 dossier/analytics responses
    without fabricating geometry, while genuinely unknown entities retain HTTP 404
    and geometry-backed / historical validity protections remain intact.
    """

    databases = {"default"}

    def setUp(self):
        self.client = Client(HTTP_HOST="localhost")

    def _assert_geometryless_entity(self, entity_name: str, active_year: int, expected_start: int, expected_end: int):
        # Verify canonical record exists and truly has 0 HistoricalBoundary rows
        canon = CanonicalHistoricalEntity.objects.filter(primary_name__iexact=entity_name).first()
        self.assertIsNotNone(canon, f"Expected canonical entity '{entity_name}' to exist")
        self.assertEqual(
            HistoricalBoundary.objects.filter(entity_name__iexact=entity_name).count(),
            0,
            f"Expected 0 HistoricalBoundary rows for '{entity_name}'",
        )

        # 1. Main dossier history endpoint -> HTTP 200, has_geometry=False, snapshots=[]
        r_hist = self.client.get(f"/api/dossier/history/?entity={entity_name}&year={active_year}")
        self.assertEqual(r_hist.status_code, 200)
        d = json.loads(r_hist.content)
        self.assertEqual(d["entity_name"], canon.primary_name)
        self.assertEqual(d["canonical_id"], canon.canonical_id)
        self.assertIs(d["has_geometry"], False)
        self.assertEqual(d["geometry_availability"], "unavailable")
        self.assertEqual(d["snapshots"], [])
        self.assertIsNone(d["snapshot_year"])
        self.assertIs(d["snapshot_available"], False)
        self.assertEqual(d["snapshot_status"], "no_geometry")
        self.assertEqual(d["geojson"], {"type": "FeatureCollection", "features": []})
        self.assertEqual(d["entity_validity"], [expected_start, expected_end])
        self.assertIsNotNone(d["canonical_entity"])
        self.assertEqual(d["canonical_entity"]["canonical_id"], canon.canonical_id)
        self.assertIn("lineage_graph", d)
        self.assertIn("historical_events", d)
        self.assertIsNotNone(d["reliability_assessment"])
        self.assertIs(d["reliability_assessment"]["has_geometry"], False)
        self.assertEqual(d["reliability_assessment"]["overall_classification"], "INSUFFICIENT EVIDENCE")

        # 2. GeoJSON history endpoint -> HTTP 200, empty features, has_geometry=False
        r_geo = self.client.get(f"/api/dossier/entity-history/?entity_name={entity_name}&year={active_year}")
        self.assertEqual(r_geo.status_code, 200)
        dg = json.loads(r_geo.content)
        self.assertEqual(dg["type"], "FeatureCollection")
        self.assertEqual(dg["features"], [])
        self.assertIs(dg["has_geometry"], False)

        # 3. Territorial change endpoint -> HTTP 200, available=False, reason=no_historical_geometry
        r_tc = self.client.get(
            f"/api/dossier/territorial-change/?entity={entity_name}&start_year={expected_start}&end_year={expected_end}&include_geojson=0"
        )
        self.assertEqual(r_tc.status_code, 200)
        dtc = json.loads(r_tc.content)
        self.assertIs(dtc["available"], False)
        self.assertIs(dtc["has_geometry"], False)
        self.assertEqual(dtc["reason"], "no_historical_geometry")
        self.assertEqual(dtc["available_years"], [])

        # 4. Entity reliability endpoint -> HTTP 200, available=False, has_geometry=False
        r_rel = self.client.get(f"/api/quality/entity-reliability/?entity={entity_name}&year={active_year}")
        self.assertEqual(r_rel.status_code, 200)
        drel = json.loads(r_rel.content)
        self.assertIs(drel["available"], False)
        self.assertIs(drel["has_geometry"], False)
        self.assertEqual(drel["reason"], "no_historical_geometry")
        self.assertEqual(drel["overall_classification"], "INSUFFICIENT EVIDENCE")

        # 5. Historical intelligence profile -> HTTP 200, has_geometry=False, empty evolution
        r_int = self.client.get(f"/api/intelligence/entity/{entity_name}/")
        self.assertEqual(r_int.status_code, 200)
        dint = json.loads(r_int.content)
        self.assertIs(dint["has_geometry"], False)
        self.assertEqual(dint.get("territorial_evolution", []), [])

    def test_dominion_of_india_geometryless_dossier_and_analytics(self):
        self._assert_geometryless_entity("Dominion of India", active_year=1948, expected_start=1947, expected_end=1950)

    def test_dominion_of_pakistan_geometryless_dossier_and_analytics(self):
        self._assert_geometryless_entity("Dominion of Pakistan", active_year=1950, expected_start=1947, expected_end=1956)

    def test_unknown_entity_retains_404_across_all_endpoints(self):
        unknown = "NonExistentPolityXYZ999"
        self.assertEqual(self.client.get(f"/api/dossier/history/?entity={unknown}&year=1950").status_code, 404)
        self.assertEqual(self.client.get(f"/api/dossier/entity-history/?entity_name={unknown}&year=1950").status_code, 404)
        self.assertEqual(
            self.client.get(f"/api/dossier/territorial-change/?entity={unknown}&start_year=1900&end_year=1950").status_code,
            404,
        )
        self.assertEqual(self.client.get(f"/api/quality/entity-reliability/?entity={unknown}&year=1950").status_code, 404)
        self.assertEqual(self.client.get(f"/api/intelligence/entity/{unknown}/").status_code, 404)

    def test_geometry_backed_entity_contract_unchanged(self):
        r = self.client.get("/api/dossier/history/?entity=India&year=1960")
        self.assertEqual(r.status_code, 200)
        d = json.loads(r.content)
        self.assertEqual(d["entity_name"], "India")
        self.assertIs(d["has_geometry"], True)
        self.assertGreater(len(d["snapshots"]), 0)
        self.assertEqual(d["snapshot_status"], "exact")
        self.assertEqual(d["snapshot_year"], 1960)
        self.assertGreater(len(d["geojson"]["features"]), 0)

        r_int = self.client.get("/api/intelligence/entity/India/")
        self.assertEqual(r_int.status_code, 200)
        d_int = json.loads(r_int.content)
        self.assertIs(d_int["has_geometry"], True)
        self.assertGreater(len(d_int.get("territorial_evolution", [])), 0)

    def test_historical_validity_protections_preserved(self):
        # Geometry-backed pre-establishment protection: India in 1945
        r_pre = self.client.get("/api/dossier/history/?entity=India&year=1945")
        self.assertEqual(r_pre.status_code, 200)
        d_pre = json.loads(r_pre.content)
        self.assertIs(d_pre["has_geometry"], True)
        self.assertEqual(d_pre["snapshot_status"], "pre_entity")
        self.assertIsNone(d_pre["snapshot_year"])
        self.assertEqual(d_pre["geojson"]["features"], [])

        # Geometry-backed post-dissolution protection: British Raj in 1970
        r_post = self.client.get("/api/dossier/history/?entity=British Raj&year=1970")
        self.assertEqual(r_post.status_code, 200)
        d_post = json.loads(r_post.content)
        self.assertIs(d_post["has_geometry"], True)
        self.assertEqual(d_post["snapshot_status"], "entity_dissolved")
        self.assertIsNone(d_post["snapshot_year"])
        self.assertEqual(d_post["geojson"]["features"], [])

        # Geometry-less entity pre-establishment & post-dissolution disclosures
        r_dom_pre = self.client.get("/api/dossier/history/?entity=Dominion of India&year=1940")
        self.assertEqual(r_dom_pre.status_code, 200)
        d_dom_pre = json.loads(r_dom_pre.content)
        self.assertIs(d_dom_pre["has_geometry"], False)
        self.assertEqual(d_dom_pre["snapshot_status"], "pre_entity")
        self.assertIsNotNone(d_dom_pre["pre_entity_start_warning"])
        self.assertEqual(d_dom_pre["geojson"]["features"], [])

        r_dom_post = self.client.get("/api/dossier/history/?entity=Dominion of India&year=1960")
        self.assertEqual(r_dom_post.status_code, 200)
        d_dom_post = json.loads(r_dom_post.content)
        self.assertIs(d_dom_post["has_geometry"], False)
        self.assertEqual(d_dom_post["snapshot_status"], "entity_dissolved")
        self.assertIsNotNone(d_dom_post["post_dissolution_warning"])
        self.assertEqual(d_dom_post["geojson"]["features"], [])
