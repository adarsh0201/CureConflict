import datetime
from django.test import SimpleTestCase

from entities.cshapes_comparison import (
    build_priority_comparison_report,
    compare_cshapes_vs_historical_boundary,
)
from entities.gis_models import CShapes2Feature, CShapesCanonicalCrosswalk, HistoricalBoundary
from entities.models import CanonicalHistoricalEntity, HistoricalEntityAlias, HistoricalSource


class Phase85ACShapesIntegrationTests(SimpleTestCase):
    """Phase 8.5A: Isolated CShapes 2.0 integration, provenance, crosswalk, and comparison tests."""

    databases = {"default"}

    def test_isolated_storage_and_zero_historical_boundary_mutation(self):
        self.assertEqual(CShapes2Feature.objects.count(), 710)
        # HistoricalBoundary untouched (11,171 historical-basemaps rows, 0 cshapes-2.0 rows)
        self.assertEqual(HistoricalBoundary.objects.count(), 11171)
        self.assertEqual(HistoricalBoundary.objects.filter(source_dataset="cshapes-2.0").count(), 0)

    def test_source_provenance_checksum_and_original_identifiers(self):
        sample = CShapes2Feature.objects.first()
        self.assertIsNotNone(sample)
        self.assertEqual(sample.dataset_version, "CShapes-2.0")
        self.assertEqual(sample.coding_system, "gleditsch-ward")
        self.assertEqual(
            sample.source_checksum,
            "384b1ea90b9419f30a858d7ec237c85a22c60d1b35b5f85f215a1204f9989d42",
        )
        self.assertIsNotNone(sample.source)
        self.assertEqual(sample.source.dataset_key, "cshapes-2.0")
        self.assertTrue(sample.source_feature_id.startswith("gw:"))
        self.assertIn("gwcode", sample.raw_properties)
        self.assertIn("cntry_name", sample.raw_properties)

    def test_temporal_interval_preservation_and_no_extrapolation(self):
        min_start = CShapes2Feature.objects.order_by("start_date").first().start_date
        max_end = CShapes2Feature.objects.order_by("-end_date").first().end_date
        self.assertEqual(min_start, datetime.date(1886, 1, 1))
        self.assertEqual(max_end, datetime.date(2019, 12, 31))
        self.assertEqual(CShapes2Feature.active_on(datetime.date(1885, 12, 31)).count(), 0)
        self.assertEqual(CShapes2Feature.active_on(datetime.date(2020, 1, 1)).count(), 0)

        # Out-of-coverage comparison refused
        out_1871 = compare_cshapes_vs_historical_boundary(
            gwcode=220, year=1871, hb_id=6571, expected_canonical_id="ENT_FRANCE"
        )
        self.assertFalse(out_1871["comparable"])
        self.assertEqual(out_1871["reason"], "outside_cshapes_coverage")

        # Temporal mismatch between year and HB start_year refused
        mismatch = compare_cshapes_vs_historical_boundary(
            gwcode=365, year=2000, hb_id=9327, expected_canonical_id="ENT_RUSSIA"
        )
        self.assertFalse(mismatch["comparable"])
        self.assertEqual(mismatch["reason"], "temporal_mismatch")

    def test_geometry_validity_reporting_and_no_automatic_canonical_or_verification_upgrades(self):
        self.assertEqual(CShapes2Feature.objects.filter(area_computed_km2__isnull=True).count(), 0)
        # No canonical entity or alias mutations
        self.assertEqual(CanonicalHistoricalEntity.objects.count(), 47)
        self.assertEqual(HistoricalEntityAlias.objects.count(), 94)
        # No automatic source verification upgrades (still 3/10 verified)
        self.assertEqual(HistoricalSource.objects.filter(verification_status="verified").count(), 3)
        # Crosswalk candidates remain pending_review or unresolved (none auto-approved)
        self.assertEqual(CShapesCanonicalCrosswalk.objects.filter(review_status="approved").count(), 0)
        self.assertGreater(CShapesCanonicalCrosswalk.objects.count(), 200)

    def test_priority_comparisons_russia_russian_empire_turkey(self):
        report = build_priority_comparison_report()
        self.assertEqual(len(report["priority_comparisons"]), 6)
        self.assertEqual(len(report["out_of_coverage"]), 5)
        self.assertTrue(all(not c["comparable"] for c in report["out_of_coverage"]))

        by_label = {c["label"]: c for c in report["priority_comparisons"]}
        # Russia 2000: historical-basemaps is <1% of CShapes 2.0 (Kuril Islands fragment vs ~16.8M km2)
        self.assertTrue(by_label["Russia 2000"]["comparable"])
        self.assertLess(by_label["Russia 2000"]["comparison"]["hb_area_pct_of_cshapes"], 1.0)
        # Russian Empire 1914: historical-basemaps is <2% of CShapes 2.0 (Arctic fragments vs ~22.1M km2)
        self.assertTrue(by_label["Russian Empire 1914"]["comparable"])
        self.assertLess(by_label["Russian Empire 1914"]["comparison"]["hb_area_pct_of_cshapes"], 2.0)
        # Turkey 1930: X_TURKEY fragment (<1%) vs Republic of Turkey (~66%)
        self.assertLess(by_label["Turkey 1930 (X_TURKEY fragment)"]["comparison"]["hb_area_pct_of_cshapes"], 1.0)
        self.assertGreater(by_label["Turkey 1930 (Republic of Turkey)"]["comparison"]["hb_area_pct_of_cshapes"], 50.0)
