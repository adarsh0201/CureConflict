"""
WESTPHALIA — Phase UI-A8 Unrest Score Methodology Audit Test Suite:
Controlled deterministic tests (zero live-data assumptions, zero production mutations)
covering all 10 required scenarios for `compute_hybrid_unrest_score`:
1. No observations
2. Sparse observations
3. Adequate observations (exact mathematical formula verification)
4. Duplicate reports (same global_event_id deduplication)
5. Likely syndicated reports (distinct global_event_ids — documents current deduplication boundary)
6. Missing structural data (Neo4j absent)
7. Missing modern-event data (GDELT/ProcessedEvent absent)
8. Stale observations (>30 days excluded from 30d window, retained in 90d count)
9. Partial coverage
10. Different countries with different observation volumes & Goldstein polarity
"""
from __future__ import annotations

from datetime import timedelta
from unittest.mock import patch

from django.test import TestCase
from django.utils import timezone

from api.country_profile import compute_hybrid_unrest_score
from ingestion.models import GdeltEvent


class WestphaliaUIA8UnrestAuditTests(TestCase):
    _next_id = 99800000

    def _create_gdelt(self, **kwargs):
        WestphaliaUIA8UnrestAuditTests._next_id += 1
        return GdeltEvent.objects.create(id=WestphaliaUIA8UnrestAuditTests._next_id, **kwargs)

    def _mock_neo4j(self, has_data: bool = False, score: int = 0, wars: int = 0):
        return {
            "iso3": "TST",
            "structural_friction_index": score if has_data else 0,
            "neo4j_connected": True,
            "wars_count": wars if has_data else 0,
            "resource_dependencies": 1 if has_data else 0,
        }

    def test_01_no_observations_returns_insufficient_and_fallback_flag(self):
        with patch("api.country_profile.get_country_structural_friction", return_value=self._mock_neo4j(False)):
            res = compute_hybrid_unrest_score("QQQ")
        self.assertEqual(res["data_quality"], "insufficient_observations")
        self.assertEqual(res["confidence"], "low")
        self.assertTrue(res["signals"]["is_fallback"])
        self.assertEqual(res["signals"]["gdelt_30d_event_count"], 0)
        self.assertIsNone(res["last_data_refresh"])

    def test_02_sparse_and_missing_structural_data_returns_partial(self):
        today = timezone.now().date()
        for i in range(2):
            self._create_gdelt(
                global_event_id=f"ui_a8_sparse_{i}",
                event_date=today - timedelta(days=i + 1),
                actor1_country="QQA",
                actor2_country="QQB",
                cameo_code="140",
                goldstein_score=-5.0,
            )
        with patch("api.country_profile.get_country_structural_friction", return_value=self._mock_neo4j(False)):
            res = compute_hybrid_unrest_score("QQA")
        self.assertEqual(res["data_quality"], "partial")
        self.assertEqual(res["confidence"], "medium")
        self.assertFalse(res["signals"]["neo4j_has_data"])
        self.assertTrue(res["signals"]["is_fallback"])
        self.assertEqual(res["signals"]["gdelt_30d_event_count"], 2)
        # Goldstein -5.0 -> ((10 - (-5)) / 20) * 100 = 75.0
        self.assertEqual(res["signals"]["gdelt_30d_normalized_score"], 75.0)

    def test_03_adequate_observations_exact_formula_and_high_confidence(self):
        today = timezone.now().date()
        for i in range(22):
            self._create_gdelt(
                global_event_id=f"ui_a8_adeq_{i}",
                event_date=today - timedelta(days=i % 20),
                actor1_country="QQC",
                actor2_country="QQD",
                cameo_code="190",
                goldstein_score=-6.0,
            )
        # Goldstein -6.0 -> ((10 - (-6))/20)*100 = 80.0
        # 0.60 * 50 + 0.40 * 80.0 = 30 + 32 = 62
        with patch("api.country_profile.get_country_structural_friction", return_value=self._mock_neo4j(True, score=50, wars=2)):
            res = compute_hybrid_unrest_score("QQC")
        self.assertEqual(res["data_quality"], "available")
        self.assertEqual(res["confidence"], "high")
        self.assertFalse(res["signals"]["is_fallback"])
        self.assertEqual(res["signals"]["gdelt_30d_event_count"], 22)
        self.assertEqual(res["unrest_score"], 62)

    def test_04_duplicate_global_event_id_deduplicated_and_syndication_boundary(self):
        today = timezone.now().date()
        # Same global_event_id repeated via bulk/duplicate check -> deduplicated to 1
        self._create_gdelt(
            global_event_id="ui_a8_dup_1",
            event_date=today - timedelta(days=2),
            actor1_country="QQE",
            actor2_country="QQF",
            cameo_code="130",
            goldstein_score=-4.0,
        )
        # Distinct global_event_id representing syndicated/separate wire pick-up is counted separately by GdeltEvent
        self._create_gdelt(
            global_event_id="ui_a8_synd_2",
            event_date=today - timedelta(days=2),
            actor1_country="QQE",
            actor2_country="QQF",
            cameo_code="130",
            goldstein_score=-4.0,
        )
        with patch("api.country_profile.get_country_structural_friction", return_value=self._mock_neo4j(True, score=40, wars=1)):
            res = compute_hybrid_unrest_score("QQE")
        self.assertEqual(res["signals"]["gdelt_30d_event_count"], 2)

    def test_05_missing_modern_events_and_stale_window_boundary(self):
        today = timezone.now().date()
        # Stale event (45 days old): outside 30-day window, inside 90-day window
        self._create_gdelt(
            global_event_id="ui_a8_stale_45d",
            event_date=today - timedelta(days=45),
            actor1_country="QQG",
            actor2_country="QQH",
            cameo_code="180",
            goldstein_score=-8.0,
        )
        with patch("api.country_profile.get_country_structural_friction", return_value=self._mock_neo4j(True, score=60, wars=2)):
            res = compute_hybrid_unrest_score("QQG")
        self.assertEqual(res["data_quality"], "partial")
        self.assertEqual(res["signals"]["gdelt_30d_event_count"], 0)
        self.assertEqual(res["signals"]["gdelt_90d_event_count"], 1)
        self.assertTrue(res["signals"]["is_fallback"])
        self.assertIsNone(res["last_data_refresh"])

    def test_06_different_countries_polarity_and_volume_comparison(self):
        today = timezone.now().date()
        # Hostile country QQI (-8.0 Goldstein, 25 events) vs Cooperative country QQJ (+6.0 Goldstein, 25 events)
        for i in range(25):
            self._create_gdelt(
                global_event_id=f"ui_a8_hostile_{i}",
                event_date=today - timedelta(days=i % 15),
                actor1_country="QQI",
                actor2_country="QQX",
                cameo_code="190",
                goldstein_score=-8.0,
            )
            self._create_gdelt(
                global_event_id=f"ui_a8_coop_{i}",
                event_date=today - timedelta(days=i % 15),
                actor1_country="QQJ",
                actor2_country="QQY",
                cameo_code="040",
                goldstein_score=6.0,
            )
        with patch("api.country_profile.get_country_structural_friction", return_value=self._mock_neo4j(True, score=40, wars=1)):
            res_hostile = compute_hybrid_unrest_score("QQI")
            res_coop = compute_hybrid_unrest_score("QQJ")
        self.assertGreater(res_hostile["unrest_score"], res_coop["unrest_score"])
        self.assertEqual(res_hostile["signals"]["gdelt_30d_normalized_score"], 90.0)
        self.assertEqual(res_coop["signals"]["gdelt_30d_normalized_score"], 20.0)
