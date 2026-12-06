import json
from django.test import Client, SimpleTestCase

from entities.cshapes_evidence_audit import (
    EVIDENCE_ASSESSMENT_OUTCOMES,
    EVIDENCE_CATEGORIES,
    build_cshapes_evidence_audit,
)
from entities.gis_models import (
    CShapes2Feature,
    CShapesCanonicalCrosswalk,
    CShapesCrosswalkAdjudicationLog,
    HistoricalBoundary,
)
from entities.models import CanonicalHistoricalEntity, HistoricalEntityAlias, HistoricalSource
from linking.lineage_graph import TemporalLineageGraph


class Phase85C1EvidenceAuditTests(SimpleTestCase):
    """Phase 8.5C.1: Strictly read-only documentary evidence audit tests."""

    databases = {"default"}

    def setUp(self):
        self.client = Client(HTTP_HOST="localhost")

    def test_all_24_proposals_have_traceable_evidence_and_no_unsupported_primary_statutory(self):
        audit = build_cshapes_evidence_audit()
        summary = audit["summary"]
        proposals = audit["proposals"]

        self.assertEqual(summary["total_pending_audited"], 24)
        self.assertEqual(summary["approved_date_bounded"], 0)
        self.assertEqual(summary["approved_full_period"], 0)
        self.assertEqual(len(proposals), 24)

        for p in proposals:
            self.assertIn(p["evidence_assessment"], EVIDENCE_ASSESSMENT_OUTCOMES)
            self.assertIn(p["audited_evidence_category"], EVIDENCE_CATEGORIES)
            self.assertEqual(p["approval_status"], "pending_review")
            self.assertIsNone(p["human_adjudication_decision"])
            self.assertTrue(bool(p["exact_evidence_source_title"]))
            self.assertTrue(bool(p["exact_url_or_doc_id"]))
            # Unsupported or unavailable URLs must never be labeled primary_statutory
            if p["exact_url_or_doc_id"] == "evidence_unavailable":
                self.assertNotEqual(p["audited_evidence_category"], "primary_statutory")
            if p["evidence_assessment"] in ("temporal_mismatch", "evidence_unavailable"):
                self.assertNotEqual(p["audited_evidence_category"], "primary_statutory")

    def test_conflicting_and_indefensible_proposals_explicitly_flagged(self):
        audit = build_cshapes_evidence_audit()
        by_key = {(p["cshapes_gwcode"], p["canonical_entity_id"]): p for p in audit["proposals"]}

        # Persia 1914 endpoint is indefensible -> temporal_mismatch & unsupported
        persia = by_key[(630, "ENT_PERSIA")]
        self.assertEqual(persia["evidence_assessment"], "temporal_mismatch")
        self.assertEqual(persia["audited_evidence_category"], "unsupported")
        self.assertTrue(persia["revised_dates_needed"])

        # Ottoman Sultanate, Russia (2014 Crimea), Ethiopia (1936-1941 occupation) -> evidence_conflicting
        self.assertEqual(by_key[(640, "ENT_OTTOMAN_SULTANATE")]["evidence_assessment"], "evidence_conflicting")
        self.assertEqual(by_key[(365, "ENT_RUSSIA")]["evidence_assessment"], "evidence_conflicting")
        self.assertEqual(by_key[(530, "ENT_ETHIOPIA")]["evidence_assessment"], "evidence_conflicting")

        # France/Spain/Portugal have no primary constitutional source in registry -> evidence_unavailable
        for gw, cid in ((220, "ENT_FRANCE"), (230, "ENT_SPAIN"), (235, "ENT_PORTUGAL")):
            self.assertEqual(by_key[(gw, cid)]["evidence_assessment"], "evidence_unavailable")

    def test_api_endpoint_and_strict_database_immutability(self):
        r = self.client.get("/api/quality/cshapes-evidence-audit/")
        self.assertEqual(r.status_code, 200)
        d = json.loads(r.content)
        self.assertEqual(d["summary"]["total_pending_audited"], 24)
        self.assertEqual(d["summary"]["approved_date_bounded"], 0)
        self.assertEqual(d["summary"]["approved_full_period"], 0)

        # Zero DB mutations across all tables and Neo4j
        self.assertEqual(CShapes2Feature.objects.count(), 710)
        self.assertEqual(CShapesCanonicalCrosswalk.objects.count(), 258)
        self.assertEqual(CShapesCanonicalCrosswalk.objects.filter(review_status="pending_review").count(), 24)
        self.assertEqual(CShapesCrosswalkAdjudicationLog.objects.count(), 24)
        self.assertEqual(HistoricalBoundary.objects.count(), 11171)
        self.assertEqual(CanonicalHistoricalEntity.objects.count(), 47)
        self.assertEqual(HistoricalEntityAlias.objects.count(), 94)
        self.assertEqual(HistoricalSource.objects.filter(verification_status="verified").count(), 3)
        lg = TemporalLineageGraph(); lg.connect(); neo = lg.get_graph_counts(); lg.close()
        self.assertEqual(neo, {"nodes": 47, "relationships": 159})
        self.assertEqual(self.client.get("/api/prediction/evaluation-status/").status_code, 200)
