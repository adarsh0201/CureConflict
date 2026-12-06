import json
from django.test import Client, SimpleTestCase

from entities.cshapes_evidence_audit import (
    build_cshapes_evidence_audit,
    is_generic_homepage_url,
)
from entities.gis_models import (
    CShapes2Feature,
    CShapesCanonicalCrosswalk,
    CShapesCrosswalkAdjudicationLog,
    HistoricalBoundary,
)
from entities.models import CanonicalHistoricalEntity, HistoricalEntityAlias, HistoricalSource
from linking.lineage_graph import TemporalLineageGraph


class Phase85C2CitationAndConsistencyTests(SimpleTestCase):
    """Phase 8.5C.2: Exact documentary citation completion, homepage rejection, and consistency audit tests."""

    databases = {"default"}

    def setUp(self):
        self.client = Client(HTTP_HOST="localhost")

    def test_generic_homepage_urls_rejected_and_exact_urls_verified(self):
        # Generic institutional homepages must be detected and rejected
        for hp in (
            "https://alex.onb.ac.at/",
            "https://www.bundesarchiv.de/",
            "https://www.psp.cz/",
            "https://treaties.un.org/",
            "https://www.legislation.gov.uk/",
        ):
            self.assertTrue(is_generic_homepage_url(hp), f"Expected homepage: {hp}")

        # Direct document URLs must be accepted
        for doc_url in (
            "https://www.legislation.gov.uk/aep/Ann/6/11",
            "https://www.legislation.gov.uk/ukpga/Geo6/10-11/30",
            "https://www.gesetze-im-internet.de/gg/art_145.html",
            "https://www.documentarchiv.de/ddr/verfddr49_ges.html",
            "https://www.india.gov.in/explore-india/facts-of-india/republic-day",
        ):
            self.assertFalse(is_generic_homepage_url(doc_url), f"Expected direct doc URL: {doc_url}")

        audit = build_cshapes_evidence_audit()
        for p in audit["proposals"]:
            url = p["exact_url_or_doc_id"]
            self.assertFalse(is_generic_homepage_url(url), f"Homepage leaked into {p['proposal_id']}: {url}")
            if url == "evidence_unavailable":
                self.assertNotEqual(p["audited_evidence_category"], "primary_statutory")
            self.assertEqual(p["approval_status"], "pending_review")
            self.assertIsNone(p["human_adjudication_decision"])

    def test_consistency_audit_exposes_overlaps_gaps_offsets_and_regime_crossings(self):
        audit = build_cshapes_evidence_audit()
        ca = audit["consistency_audit"]
        # GW:640 Ottoman Empire / Ottoman Sultanate overlap detected
        self.assertTrue(any(o["gwcode"] == 640 for o in ca["overlapping_mappings"]))
        # GW:365 Russian Empire -> USSR (1917-1922) & GW:640 Ottoman -> Turkey (1922-1923) gaps detected
        gap_gws = {g["gwcode"] for g in ca["succession_gaps"]}
        self.assertIn(365, gap_gws)
        self.assertIn(640, gap_gws)
        # CShapes boundary offsets & regime crossings exposed
        self.assertGreaterEqual(len(ca["cshapes_boundary_offsets"]), 5)
        self.assertGreaterEqual(len(ca["regime_crossings"]), 6)

    def test_api_response_and_strict_immutability(self):
        r = self.client.get("/api/quality/cshapes-evidence-audit/")
        self.assertEqual(r.status_code, 200)
        d = json.loads(r.content)
        self.assertIn("consistency_audit", d)
        self.assertEqual(d["summary"]["total_pending_audited"], 24)
        self.assertEqual(d["summary"]["approved_date_bounded"], 0)
        self.assertEqual(d["summary"]["approved_full_period"], 0)

        # Strict immutability across PG, Neo4j, and Track B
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
