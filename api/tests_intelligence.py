import json
from django.test import Client, SimpleTestCase


class HistoricalIntelligenceEngineTests(SimpleTestCase):
    """Phase 8 verification: readiness audit, entity intelligence, event patterns, and comparative analysis."""

    databases = {"default"}

    def setUp(self):
        self.client = Client(HTTP_HOST="localhost")

    def test_readiness_audit_api(self):
        r = self.client.get("/api/intelligence/readiness/")
        self.assertEqual(r.status_code, 200)
        d = json.loads(r.content)
        self.assertGreaterEqual(d["total_canonical_entities"], 35)
        self.assertGreaterEqual(d["total_historical_events"], 40)
        self.assertIn("Curated sample warning", d["sample_size_warning"])
        self.assertGreater(d["comparative_ready_count"], 0)

    def test_entity_intelligence_profiles_and_findings_traceability(self):
        for ent in ["Mughal Empire", "Ottoman Empire", "France", "Russian Empire", "Qing Dynasty", "Portugal"]:
            r = self.client.get(f"/api/intelligence/entity/{ent}/")
            self.assertEqual(r.status_code, 200, f"Failed for {ent}")
            d = json.loads(r.content)
            self.assertEqual(d["entity_name"], ent)
            self.assertGreater(len(d["territorial_evolution"]), 0)
            self.assertGreater(len(d["findings"]), 0)
            for f in d["findings"]:
                for key in ["title", "description", "entities", "period", "methodology", "record_ids", "source_references", "classification"]:
                    self.assertIn(key, f)
                self.assertIn(f["classification"], {"descriptive", "correlated", "inferred"})

        # Entity with 0 curated historical events (Madagascar)
        r_md = self.client.get("/api/intelligence/entity/Madagascar/")
        self.assertEqual(r_md.status_code, 200)
        d_md = json.loads(r_md.content)
        self.assertEqual(len(d_md["historical_events"]), 0)

    def test_event_patterns_and_validation(self):
        r_era = self.client.get("/api/intelligence/event-patterns/?group_by=era")
        self.assertEqual(r_era.status_code, 200)
        de = json.loads(r_era.content)
        self.assertGreaterEqual(de["total_events"], 40)
        self.assertIn("Early Modern", de["by_period"])
        self.assertIn("Curated sample warning", de["sample_size_warning"])

        r_cen = self.client.get("/api/intelligence/event-patterns/?group_by=century&category=TREATY")
        self.assertEqual(r_cen.status_code, 200)
        dc = json.loads(r_cen.content)
        self.assertGreater(dc["total_events"], 0)
        self.assertEqual(list(dc["by_category"].keys()), ["TREATY"])

        r_bad = self.client.get("/api/intelligence/event-patterns/?start_year=1900&end_year=1800")
        self.assertEqual(r_bad.status_code, 400)

    def test_comparative_entity_analysis(self):
        r = self.client.get("/api/intelligence/compare/?entity_a=Mughal Empire&entity_b=Ottoman Empire")
        self.assertEqual(r.status_code, 200)
        d = json.loads(r.content)
        self.assertEqual(d["entity_a"]["entity_name"], "Mughal Empire")
        self.assertEqual(d["entity_b"]["entity_name"], "Ottoman Empire")
        self.assertGreater(d["entity_a"]["peak_area_km2"], 0)
        self.assertGreater(d["entity_b"]["peak_area_km2"], 0)
        self.assertTrue(d["comparable_period"]["available"])
        self.assertEqual(d["comparable_period"]["overlap_span"], [1530, 1715])
        self.assertIn("not a measure of military, economic, or political superiority", d["peak_area_note"])
        self.assertIn("distinct HistoricalEvent records", d["event_counting_methodology"])
        self.assertTrue(any("Unequal snapshot coverage" in w for w in d["comparative_warnings"]))
        self.assertIn("max_gap_years", d["entity_a"])
        self.assertIn("event_counts_by_association", d["entity_a"])

        # Non-overlapping lifespans warning (Great Khanate 1279-1400 vs India 1783-2012)
        r_non = self.client.get("/api/intelligence/compare/?entity_a=Great Khanate&entity_b=India")
        self.assertEqual(r_non.status_code, 200)
        dn = json.loads(r_non.content)
        self.assertFalse(dn["comparable_period"]["available"])
        self.assertTrue(any("chronologically disjoint" in w for w in dn["comparative_warnings"]))

        r_400 = self.client.get("/api/intelligence/compare/?entity_a=France")
        self.assertEqual(r_400.status_code, 400)

    def test_phase81_expansion_verification_and_quality_metrics(self):
        from django.db import IntegrityError
        from entities.models import CanonicalHistoricalEntity
        from events.models import HistoricalEvent

        # 1. Canonical entity expansion & alias resolution (Qing Dynasty unifies Manchu Empire + Qing Empire = 14 snaps)
        r_qing = self.client.get("/api/intelligence/entity/Qing Dynasty/")
        self.assertEqual(r_qing.status_code, 200)
        dq = json.loads(r_qing.content)
        self.assertEqual(len(dq["territorial_evolution"]), 14)

        # 2. Verification-status classification & conflicting evidence
        statuses = set(HistoricalEvent.objects.values_list("evidence_verification_status", flat=True))
        self.assertTrue(
            {"source_recorded", "partially_corroborated", "independently_corroborated", "conflicting_evidence"}.issubset(statuses)
        )
        r_conf = self.client.get("/api/historical-events/WD_Q43540/")
        self.assertEqual(r_conf.status_code, 200)
        self.assertEqual(json.loads(r_conf.content)["evidence_verification_status"], "conflicting_evidence")

        # 3. Duplicate event prevention
        with self.assertRaises(IntegrityError):
            HistoricalEvent.objects.create(
                event_code="WD_Q193243",
                name="Duplicate Test",
                category="TREATY",
                start_year=1923,
                description="Duplicate",
            )

        # 4. Data Quality overview new Phase 8.1 metrics
        r_qual = self.client.get("/api/quality/overview/")
        self.assertEqual(r_qual.status_code, 200)
        qo = json.loads(r_qual.content)
        for k in [
            "canonical_coverage_pct",
            "event_source_distribution",
            "event_verification_distribution",
            "insufficient_snapshot_entities_count",
            "incomplete_provenance_entities_count",
            "historical_period_coverage",
            "entity_event_association_coverage",
            "provenance_accuracy_note",
        ]:
            self.assertIn(k, qo)
        self.assertIn("does NOT mean 100% historical boundary accuracy", qo["provenance_accuracy_note"])
