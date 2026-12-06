import json
from django.core.management import call_command
from django.test import Client, SimpleTestCase
from linking.lineage_graph import TemporalLineageGraph


class HistoricalLineageAndRegistryTests(SimpleTestCase):
    """Phase 5 verification: Canonical Entity Registry, Neo4j Lineage, and Evolution APIs."""

    databases = {"default"}

    def setUp(self):
        self.client = Client(HTTP_HOST="localhost")

    def test_five_core_entities_lineage(self):
        cases = [
            ("Ottoman Empire", 0, 1),
            ("Mughal Empire", 0, 2),
            ("Russian Empire", 1, 1),
            ("France", 1, 0),
            ("Great Khanate", 1, 0),
        ]
        for name, min_preds, min_succs in cases:
            r = self.client.get(f"/api/lineage/entity/{name}/")
            self.assertEqual(r.status_code, 200, f"Failed for {name}")
            d = json.loads(r.content)
            self.assertEqual(d["canonical_entity"]["primary_name"], name)
            self.assertGreaterEqual(len(d["predecessors"]), min_preds, f"{name} predecessors")
            self.assertGreaterEqual(len(d["successors"]), min_succs, f"{name} successors")
            self.assertGreater(len(d["boundary_snapshots"]), 0, f"{name} snapshots")

    def test_alias_and_truncated_code_resolution(self):
        for alias, expected in [
            ("OTTOMAN EMP.", "Ottoman Empire"),
            ("Sublime Ottoman State", "Ottoman Empire"),
            ("Yuan Dynasty", "Great Khanate"),
            ("GREAT KHANAT", "Great Khanate"),
            ("KINGDOM OF FRANC", "Kingdom of France"),
        ]:
            r = self.client.get(f"/api/lineage/entity/{alias}/")
            self.assertEqual(r.status_code, 200, f"Alias failed: {alias}")
            d = json.loads(r.content)
            self.assertEqual(d["canonical_entity"]["primary_name"], expected)

    def test_search_predecessors_successors_and_404(self):
        rs = self.client.get("/api/lineage/entities/?q=Ottoman")
        self.assertEqual(rs.status_code, 200)
        self.assertGreaterEqual(json.loads(rs.content)["count"], 2)

        rp = self.client.get("/api/lineage/entity/ENT_GREAT_KHANATE/predecessors/")
        self.assertEqual(rp.status_code, 200)
        preds = json.loads(rp.content)["predecessors"]
        self.assertEqual(preds[0]["from_name"], "Mongol Empire")
        self.assertEqual(preds[0]["relationship"], "FRACTURED_INTO")

        rsucc = self.client.get("/api/lineage/entity/ENT_MUGHAL_EMPIRE/successors/")
        self.assertEqual(rsucc.status_code, 200)
        succs = json.loads(rsucc.content)["successors"]
        self.assertEqual({s["to_name"] for s in succs}, {"Maratha Confederacy", "British Raj"})

        r404 = self.client.get("/api/lineage/entity/NonExistentPolity999/")
        self.assertEqual(r404.status_code, 404)

    def test_territorial_change_via_truncated_alias(self):
        r = self.client.get("/api/dossier/territorial-change/?entity=OTTOMAN EMP.&start_year=1700&end_year=1914&include_geojson=0")
        self.assertEqual(r.status_code, 200)
        d = json.loads(r.content)
        self.assertEqual(d["entity_name"], "Ottoman Empire")
        self.assertGreater(len(d["lineage"]), 0)

    def test_idempotent_neo4j_sync_no_duplicates(self):
        lg = TemporalLineageGraph()
        before = lg.get_graph_counts()
        lg.close()
        call_command("seed_historical_lineage")
        lg2 = TemporalLineageGraph()
        after = lg2.get_graph_counts()
        lg2.close()
        self.assertEqual(before, after)
