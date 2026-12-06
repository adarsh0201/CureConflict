import json
from django.db import IntegrityError, transaction
from django.test import Client, SimpleTestCase
from entities.models import CanonicalHistoricalEntity, HistoricalEntityAlias, LineageVerificationRecord


class HistoricalDataQualityTests(SimpleTestCase):
    """Phase 6 verification: coverage audit, provenance, lineage verification, and quality APIs."""

    databases = {"default"}

    def setUp(self):
        self.client = Client(HTTP_HOST="localhost")

    def test_quality_overview_api(self):
        r = self.client.get("/api/quality/overview/")
        self.assertEqual(r.status_code, 200)
        d = json.loads(r.content)
        self.assertEqual(d["total_boundary_records"], 11171)
        self.assertEqual(d["total_historical_entities"], 3005)
        self.assertGreaterEqual(d["canonical_entity_count"], 37)
        self.assertEqual(d["invalid_geometry_count"], 14)
        self.assertEqual(d["source_provenance_coverage_pct"], 100.0)
        self.assertGreater(len(d["expansion_candidates"]), 0)
        self.assertGreater(len(d["data_quality_warnings"]), 0)

    def test_coverage_audit_russian_empire_and_404(self):
        r = self.client.get("/api/quality/coverage/?entity=Russian Empire")
        self.assertEqual(r.status_code, 200)
        d = json.loads(r.content)
        self.assertGreater(len(d["area_anomalies"]), 0)
        self.assertEqual(d["iso3_variants"], ["RUSSIA", "RUSSIAN EMPIRE"])
        self.assertEqual(d["provenance"][0]["dataset_key"], "historical-basemaps")

        r404 = self.client.get("/api/quality/coverage/?entity=NonExistentPolityXYZ")
        self.assertEqual(r404.status_code, 404)

    def test_source_provenance_in_territorial_change(self):
        r = self.client.get("/api/dossier/territorial-change/?entity=Mughal Empire&start_year=1600&end_year=1650&include_geojson=0")
        self.assertEqual(r.status_code, 200)
        d = json.loads(r.content)
        prov = d["validation"]["source_provenance"]
        self.assertEqual(len(prov), 1)
        self.assertEqual(prov[0]["dataset_key"], "historical-basemaps")
        self.assertIn("github.com/aourednik/historical-basemaps", prov[0]["source_url"])

    def test_lineage_audit_api_and_chronology_validation(self):
        r = self.client.get("/api/quality/lineage-audit/")
        self.assertEqual(r.status_code, 200)
        d = json.loads(r.content)
        self.assertGreater(d["summary"]["verified"], 0)
        self.assertEqual(d["summary"]["conflicting"], 0)

        # Verify LineageVerificationRecord supports conflicting/unverified states without auto-verifying
        rec = LineageVerificationRecord(
            source_entity_id="TEST_SRC",
            target_entity_id="TEST_DST",
            relationship_type="EVOLVED_INTO",
            transition_year=999,
            verification_status="conflicting",
            chronology_valid=False,
            has_evidence=False,
            conflict_notes="Chronological contradiction test",
        )
        self.assertFalse(rec.chronology_valid)
        self.assertEqual(rec.verification_status, "conflicting")

    def test_duplicate_alias_prevented(self):
        canon = CanonicalHistoricalEntity.objects.get(canonical_id="ENT_OTTOMAN_EMPIRE")
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                HistoricalEntityAlias.objects.create(
                    entity=canon,
                    alias_name="Ottoman Empire",
                    dataset_code="OTTOMAN EMPIRE",
                    source_dataset="historical-basemaps",
                )
