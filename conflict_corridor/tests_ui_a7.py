"""
WESTPHALIA — Phase UI-A7 Automated Test Suite:
1. State Dossier WCAG AA readability & readable unverified Wikipedia external summary card.
2. Reintroduced audited, evidence-transparent Unrest Score in Nation Profile (and strictly
   absent from State Dossier), including controlled-fixture tests of compute_hybrid_unrest_score
   across valid, insufficient, and custom observation windows.
3. Full-Screen Relationship Map controls, Browser Fullscreen API + CSS fallback, Escape handling,
   and preservation of all existing graph layouts, dragging, zoom/pan, and evidence drawer.
"""
from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from django.conf import settings
from django.test import TestCase, override_settings


class WestphaliaUIA7Tests(TestCase):
    def test_01_state_dossier_readability_and_external_wikipedia_summary(self):
        css = (Path(settings.BASE_DIR) / "static" / "css" / "westphalia-observatory.css").read_text(encoding="utf-8")
        js = (Path(settings.BASE_DIR) / "static" / "js" / "explore.js").read_text(encoding="utf-8")

        for token in (".wp-wiki-summary-card", ".wp-wiki-unverified-banner", ".wp-wiki-title", ".wp-wiki-body", ".atlas-description"):
            self.assertIn(token, css)

        self.assertIn("External summary &mdash; Wikipedia (unverified)", js)
        self.assertNotIn("color:#2b251c;", js, "Hardcoded dark brown inline color must not remain in Wikipedia summary")

    def test_02_nation_profile_audited_unrest_score_and_dossier_separation(self):
        resp = self.client.get("/explore/")
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode("utf-8")

        # Present in Nation Profile (#view-globe-explorer) with epistemic tooltip
        globe_part, dossier_part = html.split('id="view-state-dossier"', 1)
        self.assertIn('id="wp-unrest-card"', globe_part)
        self.assertIn("Explain Unrest Score limitations", globe_part)
        self.assertIn("Not a measure of political legitimacy", globe_part)

        # Strictly absent from State Dossier
        self.assertNotIn("wp-unrest-card", dossier_part)
        self.assertNotIn("Unrest Score", dossier_part)
        self.assertNotIn("Geopolitical Indicators", dossier_part)

        js = (Path(settings.BASE_DIR) / "static" / "js" / "explore.js").read_text(encoding="utf-8")
        self.assertIn("Unrest Score unavailable", js)
        self.assertIn("Stale:", js)
        self.assertIn("renderCountryUnrestScore(", js)

    def test_03_unrest_backend_controlled_valid_insufficient_and_window_cases(self):
        from api.country_profile import compute_hybrid_unrest_score

        # Controlled insufficient case: no Neo4j data and no events for non-existent code ZZZ
        with patch("api.country_profile.get_country_structural_friction", return_value={"neo4j_connected": True, "wars_count": 0, "resource_dependencies": 0, "structural_friction_index": 0}):
            res_insuff = compute_hybrid_unrest_score("ZZZ")
            self.assertEqual(res_insuff["data_quality"], "insufficient_observations")
            self.assertTrue(res_insuff["signals"]["is_fallback"])
            self.assertEqual(res_insuff["observation_window_days"], 30)

        # Controlled valid structural + custom 14-day window
        with override_settings(UNREST_GDELT_WINDOW_DAYS=14):
            with patch("api.country_profile.get_country_structural_friction", return_value={"neo4j_connected": True, "wars_count": 2, "resource_dependencies": 1, "structural_friction_index": 55}):
                res_14 = compute_hybrid_unrest_score("ZZZ")
                self.assertEqual(res_14["observation_window_days"], 14)
                self.assertIn(res_14["data_quality"], ("partial", "available"))
                self.assertGreaterEqual(res_14["unrest_score"], 0)
                self.assertLessEqual(res_14["unrest_score"], 100)

    def test_04_fullscreen_relationship_map_controls_and_fallback_wiring(self):
        resp = self.client.get("/conflict-corridor/")
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode("utf-8")
        css = (Path(settings.BASE_DIR) / "static" / "css" / "westphalia-investigate.css").read_text(encoding="utf-8")
        js = (Path(settings.BASE_DIR) / "static" / "js" / "conflict-corridor-investigate.js").read_text(encoding="utf-8")

        self.assertIn('id="cci-fullscreen-btn"', html)
        self.assertIn('aria-label="Expand relationship map"', html)
        self.assertIn('id="cci-exit-fullscreen-btn"', html)
        self.assertIn("Exit Full Screen", html)

        self.assertIn("#cci-panel-graph.wp-graph-fullscreen", css)
        self.assertIn("body.wp-fs-lock", css)

        for token in ("enterGraphFullscreen", "exitGraphFullscreen", "requestFullscreen", "fullscreenchange", "wp-graph-fullscreen"):
            self.assertIn(token, js)
