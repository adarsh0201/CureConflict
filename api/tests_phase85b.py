import json
from django.test import Client, SimpleTestCase

from entities.cshapes_comparison import (
    DISCREPANCY_CLASSIFICATIONS,
    build_priority_comparison_report,
)
from entities.gis_models import CShapes2Feature, CShapesCanonicalCrosswalk, HistoricalBoundary
from entities.models import CanonicalHistoricalEntity, HistoricalEntityAlias
from linking.lineage_graph import TemporalLineageGraph


class Phase85BComparativeEvidenceTests(SimpleTestCase):
    """Phase 8.5B: Comparative boundary evidence, within-year transitions, crosswalk review, and immutability tests."""

    databases = {"default"}

    def setUp(self):
        self.client = Client(HTTP_HOST="localhost")

    def test_within_year_transitions_and_full_comparison_metrics(self):
        report = build_priority_comparison_report()
        by_label = {c["label"]: c for c in report["priority_comparisons"]}

        # Russian Empire 1914 must expose both within-year transitions
        ru1914 = by_label["Russian Empire 1914"]
        self.assertTrue(ru1914["comparable"])
        self.assertTrue(ru1914["temporal_interval_compatible"])
        self.assertEqual(ru1914["within_year_cshapes_transitions"], 2)
        self.assertEqual(len(ru1914["within_year_transitions_detail"]), 2)
        self.assertEqual(ru1914["cshapes"]["source_feature_id"], "gw:365:1914-04-17:1917-12-05:0")

        # Full geometry metrics present on every comparable case
        for label, item in by_label.items():
            comp = item["comparison"]
            for key in (
                "intersection_km2",
                "union_km2",
                "symmetric_difference_km2",
                "iou",
                "pct_of_cshapes_covered_by_hb",
                "pct_of_hb_covered_by_cshapes",
                "discrepancy_classification",
            ):
                self.assertIn(key, comp, f"Missing {key} in {label}")
            self.assertIn(comp["discrepancy_classification"], DISCREPANCY_CLASSIFICATIONS)
            self.assertIn("canonical_identity_confidence", item)

        # Russia 2000 & Russian Empire 1914 & Turkey 1930 X_TURKEY classified as incomplete_source_geometry
        self.assertEqual(by_label["Russia 2000"]["comparison"]["discrepancy_classification"], "incomplete_source_geometry")
        self.assertEqual(by_label["Russian Empire 1914"]["comparison"]["discrepancy_classification"], "incomplete_source_geometry")
        self.assertEqual(
            by_label["Turkey 1930 (X_TURKEY fragment)"]["comparison"]["discrepancy_classification"],
            "incomplete_source_geometry",
        )
        # Turkey 1930 Republic of Turkey (66.35% coverage, IoU 0.6622) -> genuine_territorial_disagreement
        self.assertEqual(
            by_label["Turkey 1930 (Republic of Turkey)"]["comparison"]["discrepancy_classification"],
            "genuine_territorial_disagreement",
        )

    def test_crosswalk_review_preserves_pending_and_ambiguous_candidates(self):
        report = build_priority_comparison_report()
        cw = report["crosswalk_review"]
        self.assertEqual(cw["total_candidates"], 258)
        self.assertEqual(cw["by_classification"]["exact"], 9)
        self.assertEqual(cw["by_classification"]["plausible"], 5)
        self.assertEqual(cw["by_classification"]["ambiguous"], 10)
        self.assertEqual(cw["unresolved_count"], 234)
        self.assertEqual(cw["by_review_status"].get("approved", 0), 0)
        self.assertEqual(len(cw["prioritized_candidates"]), 24)

    def test_api_endpoint_licensing_provenance_and_immutability(self):
        r = self.client.get("/api/quality/cshapes-comparison/")
        self.assertEqual(r.status_code, 200)
        d = json.loads(r.content)
        lic = d["licensing_and_provenance"]
        self.assertEqual(lic["dataset_version"], "CShapes-2.0")
        self.assertEqual(lic["license"], "CC BY-NC-SA 4.0")
        self.assertEqual(
            lic["sha256_checksum"],
            "384b1ea90b9419f30a858d7ec237c85a22c60d1b35b5f85f215a1204f9989d42",
        )
        self.assertIn("Neither CShapes 2.0 nor historical-basemaps", lic["authority_notice"])

        # Strict immutability checks
        self.assertEqual(CShapes2Feature.objects.count(), 710)
        self.assertEqual(CShapesCanonicalCrosswalk.objects.count(), 258)
        self.assertEqual(HistoricalBoundary.objects.count(), 11171)
        self.assertEqual(CanonicalHistoricalEntity.objects.count(), 47)
        self.assertEqual(HistoricalEntityAlias.objects.count(), 94)
        lg = TemporalLineageGraph(); lg.connect(); neo = lg.get_graph_counts(); lg.close()
        self.assertEqual(neo, {"nodes": 47, "relationships": 159})
