import json
from django.test import Client, SimpleTestCase


class ConflictCorridorPhase1Tests(SimpleTestCase):
    """
    Conflict Corridor Phase 1 + Historical Context Regression Suite.
    Strictly read-only against live PostgreSQL + Neo4j + Redis.
    """

    databases = {"default"}

    def setUp(self):
        self.client = Client(HTTP_HOST="localhost")

    def test_overview_endpoint_raw_and_dedup_counts_and_timestamps(self):
        r = self.client.get("/api/conflict-corridor/overview/")
        self.assertEqual(r.status_code, 200)
        d = json.loads(r.content)
        self.assertEqual(d["scope"], "country_territory_actors_only")
        c = d["counts"]
        self.assertGreater(c["raw_processed_events"], 0)
        self.assertGreater(c["url_deduplicated_events"], 0)
        self.assertLessEqual(c["url_deduplicated_events"], c["raw_processed_events"])
        self.assertLessEqual(c["strict_bilateral_url_deduplicated"], c["strict_bilateral_raw"])
        self.assertIn("min_published_at", d["timestamps"])
        self.assertIn("min_ingested_at", d["timestamps"])
        self.assertIn("daily_series_published", d)
        self.assertIn("daily_series_ingested", d)
        self.assertIn("data_sufficiency", d)

    def test_events_endpoint_pagination_dedupe_and_provenance(self):
        r_raw = self.client.get("/api/conflict-corridor/events/?page=1&page_size=10&dedupe_urls=0")
        self.assertEqual(r_raw.status_code, 200)
        d_raw = json.loads(r_raw.content)
        self.assertEqual(d_raw["page"], 1)
        self.assertEqual(d_raw["page_size"], 10)
        self.assertIs(d_raw["dedupe_urls_applied"], False)
        self.assertLessEqual(len(d_raw["results"]), 10)
        self.assertLessEqual(d_raw["url_deduplicated_total"], d_raw["raw_total"])

        if d_raw["results"]:
            ev = d_raw["results"][0]
            for field in ("published_at", "ingested_at", "processed_at", "category", "source_name", "resolution_audit"):
                self.assertIn(field, ev)

        r_dedup = self.client.get("/api/conflict-corridor/events/?page=1&page_size=10&dedupe_urls=1")
        self.assertEqual(r_dedup.status_code, 200)
        d_dedup = json.loads(r_dedup.content)
        self.assertIs(d_dedup["dedupe_urls_applied"], True)
        urls = [x["url"] for x in d_dedup["results"] if x["url"]]
        self.assertEqual(len(urls), len(set(urls)))

    def test_relationships_endpoint_strict_bilateral_country_actors_only(self):
        r = self.client.get("/api/conflict-corridor/relationships/?limit=20")
        self.assertEqual(r.status_code, 200)
        d = json.loads(r.content)
        self.assertEqual(d["actor_scope"], "countries_and_territories_only")
        self.assertIn("excluded_self_pair_events", d["summary"])
        for row in d["results"]:
            self.assertNotEqual(row["territory_a"]["iso3"], row["territory_b"]["iso3"])
            self.assertIn(row["relationship_basis"], ("tracked_bilateral_pair", "observed_co_occurrence"))
            self.assertLessEqual(row["url_deduplicated_count"], row["raw_event_count"])

    def test_historical_context_mapped_unmapped_and_404(self):
        # Mapped pair: IND-PAK
        r_pair = self.client.get("/api/conflict-corridor/historical-context/?pair=IND-PAK")
        self.assertEqual(r_pair.status_code, 200)
        d_pair = json.loads(r_pair.content)
        self.assertTrue(d_pair["found"])
        self.assertEqual(len(d_pair["contexts"]), 2)
        self.assertTrue(all(ctx["has_historical_context"] for ctx in d_pair["contexts"]))
        self.assertIn("does not prove modern conflict causation", d_pair["context_disclaimer"])

        # Unmapped modern territory: Brazil (BRA) -> honest empty historical context (not fabricated!)
        r_bra = self.client.get("/api/conflict-corridor/historical-context/?territory=BRA")
        self.assertEqual(r_bra.status_code, 200)
        d_bra = json.loads(r_bra.content)
        self.assertTrue(d_bra["found"])
        self.assertEqual(len(d_bra["contexts"]), 1)
        self.assertIs(d_bra["contexts"][0]["has_historical_context"], False)
        self.assertIsNone(d_bra["contexts"][0]["canonical_entity"])

        # Missing params -> 400; unknown territory -> 404
        self.assertEqual(self.client.get("/api/conflict-corridor/historical-context/").status_code, 400)
        self.assertEqual(self.client.get("/api/conflict-corridor/historical-context/?territory=ZZZ999").status_code, 404)

    def test_data_quality_and_read_only_method_enforcement(self):
        r = self.client.get("/api/conflict-corridor/data-quality/?days=30")
        self.assertEqual(r.status_code, 200)
        d = json.loads(r.content)
        self.assertIn("corpus_summary", d)
        self.assertIn("attribution_audit_breakdown", d)
        self.assertIn("track_b_gate", d)
        self.assertEqual(d["track_b_gate"]["production_status"], "insufficient_data")

        # POST must be rejected (405 Method Not Allowed)
        self.assertEqual(self.client.post("/api/conflict-corridor/overview/").status_code, 405)
        self.assertEqual(self.client.post("/api/conflict-corridor/events/").status_code, 405)

    def test_conflict_corridor_page_renders_ai_investigation_agent_and_removes_old_dashboard(self):
        r = self.client.get("/conflict-corridor/")
        self.assertEqual(r.status_code, 200)
        html = r.content.decode("utf-8")
        for token in (
            "Investigate a Conflict",
            'id="cci-tab-graph"',
            'id="cci-tab-report"',
            'id="cci-tab-timeline"',
            'id="cci-tab-evidence"',
            'id="cci-tab-followup"',
        ):
            self.assertIn(token, html)
        for removed in ("cc-tab-overview", "cc-tab-events", "cc-tab-quality"):
            self.assertNotIn(removed, html)
