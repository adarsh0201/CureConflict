import json
from django.core.management import call_command
from django.test import Client, SimpleTestCase

from entities.continuity_audit import (
    NON_SOVEREIGN_LABEL_CLASSIFICATIONS,
    build_global_continuity_audit,
)
from entities.gis_models import HistoricalBoundary
from entities.models import (
    CanonicalHistoricalEntity,
    HistoricalEntityAlias,
    HistoricalSource,
    LineageVerificationRecord,
)
from linking.lineage_graph import TemporalLineageGraph


class Phase83RemediationTests(SimpleTestCase):
    """Phase 8.3 Controlled Implementation tests (Approved Steps 1-4 + Track B compatibility)."""

    databases = {"default"}

    def setUp(self):
        self.client = Client(HTTP_HOST="localhost")

    def test_stage0_separate_counting_units_and_no_event_edges_in_lineage(self):
        audit = build_global_continuity_audit()
        summary = audit["summary"]
        self.assertIn("counts", summary)
        counts = summary["counts"]
        self.assertEqual(counts["findings"], summary["total_findings"])
        self.assertGreater(counts["affected_records"], 0)
        self.assertGreater(counts["affected_entities"], 0)
        self.assertIn("entities_with_populated_date_ranges", audit)
        self.assertIn("entities_with_evidence_supported_date_ranges", audit)
        self.assertLessEqual(
            audit["entities_with_evidence_supported_date_ranges"],
            audit["entities_with_populated_date_ranges"],
        )
        event_edge_findings = [
            f for f in audit["findings"]
            if f["finding_type"] == "unverified_transition"
            and f.get("details", {}).get("rel_type") in ("PARTICIPATED_IN", "INVOLVES", "INVOLVED_IN")
        ]
        self.assertEqual(event_edge_findings, [])

    def test_step1_turkey_canonical_consolidation_and_audit_preservation(self):
        # Duplicate entity removed in PostgreSQL
        self.assertFalse(
            CanonicalHistoricalEntity.objects.filter(canonical_id="ENT_REPUBLIC_OF_TURKEY_1930").exists()
        )
        turkey = CanonicalHistoricalEntity.objects.get(canonical_id="ENT_TURKEY")
        self.assertEqual(turkey.start_year, 1923)
        self.assertIsNone(turkey.end_year)
        self.assertTrue(
            HistoricalEntityAlias.objects.filter(
                entity=turkey, alias_name="Republic of Turkey", dataset_code="TURKEY"
            ).exists()
        )
        # Original HistoricalBoundary record preserved verbatim
        self.assertTrue(
            HistoricalBoundary.objects.filter(entity_name="Republic of Turkey", start_year=1930).exists()
        )
        # Ottoman Sultanate -> Turkey reassessed as partially_verified (not auto-upgraded)
        lvr = LineageVerificationRecord.objects.get(
            source_entity_id="ENT_OTTOMAN_SULTANATE",
            target_entity_id="ENT_TURKEY",
            relationship_type="DISSOLVED_INTO",
            transition_year=1923,
        )
        self.assertEqual(lvr.verification_status, "partially_verified")
        # Historical audit trail for retired ENT_REPUBLIC_OF_TURKEY_1930 preserved in LineageVerificationRecord
        self.assertTrue(
            LineageVerificationRecord.objects.filter(
                source_entity_id="ENT_REPUBLIC_OF_TURKEY_1930",
                conflict_notes__icontains="SUPERSEDED",
            ).exists()
        )

        # Neo4j consistency: duplicate node & artificial RENAMED_AS 1938 gone, Ottoman -> Turkey present
        lg = TemporalLineageGraph()
        drv = lg.connect()
        try:
            with drv.session() as s:
                dup_cnt = s.run(
                    "MATCH (n:HistoricalEntity {entity_id: 'ENT_REPUBLIC_OF_TURKEY_1930'}) RETURN count(n) AS c"
                ).single()["c"]
                self.assertEqual(dup_cnt, 0)
                ren_cnt = s.run(
                    "MATCH ()-[r:RENAMED_AS {year: 1938}]->(:HistoricalEntity {entity_id: 'ENT_TURKEY'}) RETURN count(r) AS c"
                ).single()["c"]
                self.assertEqual(ren_cnt, 0)
                ott_edge = s.run(
                    "MATCH (:HistoricalEntity {entity_id: 'ENT_OTTOMAN_SULTANATE'})-[r:DISSOLVED_INTO {year: 1923}]->(:HistoricalEntity {entity_id: 'ENT_TURKEY'}) RETURN r.verification_status AS v"
                ).single()
                self.assertIsNotNone(ott_edge)
                self.assertEqual(ott_edge["v"], "partially_verified")
        finally:
            lg.close()

    def test_step1_idempotent_neo4j_seeding_does_not_recreate_duplicate(self):
        lg = TemporalLineageGraph()
        lg.connect()
        before = lg.get_graph_counts()
        lg.close()

        call_command("seed_historical_lineage")
        call_command("seed_historical_lineage")

        lg2 = TemporalLineageGraph()
        drv2 = lg2.connect()
        try:
            after = lg2.get_graph_counts()
            self.assertEqual(before, after)
            with drv2.session() as s:
                dup_cnt = s.run(
                    "MATCH (n:HistoricalEntity {entity_id: 'ENT_REPUBLIC_OF_TURKEY_1930'}) RETURN count(n) AS c"
                ).single()["c"]
                self.assertEqual(dup_cnt, 0)
        finally:
            lg2.close()

    def test_step2_nine_approved_central_european_entities_and_deferred_excluded(self):
        expected = {
            "ENT_AUSTRIAN_EMPIRE": ("Austrian Empire", 1804, 1867, "Empire"),
            "ENT_AUSTRIA_HUNGARY": ("Austria-Hungary", 1867, 1918, "Dual Monarchy"),
            "ENT_NORTH_GERMAN_CONFEDERATION": ("North German Confederation", 1867, 1871, "Federal Confederation"),
            "ENT_GERMAN_EMPIRE": ("German Empire", 1871, 1918, "Federal Empire"),
            "ENT_WEST_GERMANY": ("Federal Republic of Germany", 1949, 1990, "Federal Republic"),
            "ENT_EAST_GERMANY": ("German Democratic Republic", 1949, 1990, "Socialist Republic"),
            "ENT_CZECHOSLOVAKIA": ("Czechoslovakia", 1918, 1992, "Republic"),
            "ENT_CZECH_REPUBLIC": ("Czech Republic", 1993, None, "Sovereign State"),
            "ENT_SLOVAKIA": ("Slovakia", 1993, None, "Sovereign State"),
        }
        for cid, (name, sy, ey, cls) in expected.items():
            ent = CanonicalHistoricalEntity.objects.get(canonical_id=cid)
            self.assertEqual(ent.primary_name, name)
            self.assertEqual(ent.start_year, sy)
            self.assertEqual(ent.end_year, ey)
            self.assertEqual(ent.classification, cls)
            # Must not be automatically upgraded to verified
            self.assertEqual(ent.verification_status, "provisional")

        # Explicitly deferred entities must NOT exist
        for deferred_id in ("ENT_GERMANY", "ENT_PRUSSIA", "ENT_AUSTRIA", "ENT_HUNGARY", "ENT_YUGOSLAVIA"):
            self.assertFalse(
                CanonicalHistoricalEntity.objects.filter(canonical_id=deferred_id).exists(),
                f"Deferred entity {deferred_id} must not be created",
            )

        # Generic 'GERMANY' dataset code must not collide on ENT_GERMAN_EMPIRE
        self.assertFalse(
            HistoricalEntityAlias.objects.filter(
                entity__canonical_id="ENT_GERMAN_EMPIRE", dataset_code="GERMANY"
            ).exists()
        )

        # Pre-establishment protection for Austrian Empire (1800 < 1804)
        r_aus = self.client.get("/api/dossier/history/?entity=Austrian Empire&year=1800")
        self.assertEqual(r_aus.status_code, 200)
        d_aus = json.loads(r_aus.content)
        self.assertEqual(d_aus["snapshot_status"], "pre_entity")
        self.assertEqual(d_aus["geojson"]["features"], [])

    def test_step3_british_raj_dominion_chain_and_shortcuts_removed(self):
        lg = TemporalLineageGraph()
        drv = lg.connect()
        try:
            with drv.session() as s:
                shortcuts = s.run(
                    """
                    MATCH (:HistoricalEntity {entity_id: 'ENT_BRITISH_RAJ'})-[r]->(dst:HistoricalEntity)
                    WHERE dst.entity_id IN ['ENT_INDIA', 'ENT_PAKISTAN']
                    RETURN count(r) AS c
                    """
                ).single()["c"]
                self.assertEqual(shortcuts, 0)

                chain = s.run(
                    """
                    MATCH (:HistoricalEntity {entity_id: 'ENT_BRITISH_RAJ'})-[:EVOLVED_INTO {year: 1947}]->(:HistoricalEntity {entity_id: 'ENT_DOMINION_OF_INDIA'})-[:EVOLVED_INTO {year: 1950}]->(:HistoricalEntity {entity_id: 'ENT_INDIA'})
                    MATCH (:HistoricalEntity {entity_id: 'ENT_BRITISH_RAJ'})-[:FRACTURED_INTO {year: 1947}]->(:HistoricalEntity {entity_id: 'ENT_DOMINION_OF_PAKISTAN'})-[:EVOLVED_INTO {year: 1956}]->(:HistoricalEntity {entity_id: 'ENT_PAKISTAN'})
                    RETURN count(*) AS c
                    """
                ).single()["c"]
                self.assertEqual(chain, 1)
        finally:
            lg.close()

        # Audit history preserved on superseded LineageVerificationRecord rows
        self.assertTrue(
            LineageVerificationRecord.objects.filter(
                source_entity_id="ENT_BRITISH_RAJ",
                target_entity_id="ENT_INDIA",
                conflict_notes__icontains="SUPERSEDED",
            ).exists()
        )

    def test_step4_provenance_and_boundary_preservation(self):
        # Existing 5 sources preserved with unchanged statuses
        self.assertEqual(HistoricalSource.objects.get(dataset_key="cshapes-2.0").verification_status, "verified")
        self.assertEqual(HistoricalSource.objects.get(dataset_key="historical-basemaps").verification_status, "partially_verified")
        self.assertEqual(HistoricalSource.objects.get(dataset_key="loc-archives").verification_status, "verified")
        self.assertEqual(HistoricalSource.objects.get(dataset_key="uk-parliament-archives").verification_status, "verified")
        self.assertEqual(HistoricalSource.objects.get(dataset_key="wikidata").verification_status, "partially_verified")

        # 5 new institutional sources recorded as partially_verified
        for key in (
            "alex-onb-rgbl",
            "bundesarchiv-verfassungen",
            "gesetze-im-internet-gg-einigvtr",
            "un-treaty-series",
            "czech-parliament-542-1992",
        ):
            src = HistoricalSource.objects.get(dataset_key=key)
            self.assertEqual(src.verification_status, "partially_verified")
            self.assertTrue(bool(src.source_url))

        # Original boundary labels preserved without reassignment
        self.assertTrue(HistoricalBoundary.objects.filter(entity_name="India", start_year=1945).exists())
        self.assertTrue(HistoricalBoundary.objects.filter(entity_name="Pakistan", start_year=1945).exists())
        self.assertTrue(HistoricalBoundary.objects.filter(entity_name="USSR", start_year=1920).exists())
        self.assertTrue(HistoricalBoundary.objects.filter(entity_name="Austrian Empire", start_year=1650).exists())

    def test_soviet_union_pre_entity_and_track_b_compatibility(self):
        r20 = self.client.get("/api/dossier/history/?entity=Soviet Union&year=1920")
        self.assertEqual(r20.status_code, 200)
        d20 = json.loads(r20.content)
        self.assertEqual(d20["snapshot_status"], "pre_entity")
        self.assertEqual(d20["geojson"]["features"], [])
        self.assertEqual(d20["nearest_following_year"], 1938)

        r38 = self.client.get("/api/dossier/history/?entity=Soviet Union&year=1938")
        self.assertEqual(r38.status_code, 200)
        self.assertEqual(json.loads(r38.content)["snapshot_status"], "exact")

        # Non-sovereign classifications intact
        self.assertEqual(NON_SOVEREIGN_LABEL_CLASSIFICATIONS["germany (soviet)"], "occupation_zone")

        # Track B endpoints unaffected
        self.assertEqual(self.client.get("/api/ingestion/health/").status_code, 200)
        self.assertEqual(self.client.get("/api/prediction/evaluation-status/").status_code, 200)
        self.assertEqual(self.client.get("/api/prediction/forecast/").status_code, 200)
