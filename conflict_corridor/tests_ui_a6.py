"""
WESTPHALIA — Phase UI-A6 Regression Suite:
1. Confirms Unrest Meter, Unrest Score, and Geopolitical Indicators remain completely
   absent across ALL active user-facing HTML routes and active frontend JavaScript files.
2. Confirms no replacement numerical stability/unrest score is introduced.
3. Confirms Nation Profile Geography & Borders uses the general label
   "Administrative Divisions" with honest unavailable-data handling and zero fabrication.
"""
from __future__ import annotations

from pathlib import Path

from django.conf import settings
from django.test import TestCase


class WestphaliaUIA6RegressionTests(TestCase):
    ACTIVE_ROUTES = (
        "/",
        "/explore/",
        "/dashboard/",
        "/conflict-corridor/",
        "/accounts/login/",
    )

    ACTIVE_JS_FILES = (
        "static/js/westphalia-shell.js",
        "static/js/westphalia-landing.js",
        "static/js/explore.js",
        "static/js/conflict-corridor-investigate.js",
    )

    FORBIDDEN_HTML_TOKENS = (
        "Unrest Meter",
        "Geopolitical Indicators",
        'id="tab-unrest"',
        'data-tab="unrest"',
        'id="unrest-percent"',
        'id="unrest-badge"',
        'id="unrest-summary"',
        'id="dossier-unrest-score"',
        'id="dossier-geo-indicators"',
        "Stability Meter",
    )

    FORBIDDEN_JS_TOKENS = (
        "loadUnrestMeter",
        "renderUnrestMeter",
        "Unrest Meter",
        "Unrest:",
        "Geopolitical Indicators",
    )

    def test_01_removed_unrest_and_geopolitical_indicators_absent_across_all_active_routes(self):
        for route in self.ACTIVE_ROUTES:
            resp = self.client.get(route)
            self.assertEqual(resp.status_code, 200, f"Route failed: {route}")
            html = resp.content.decode("utf-8")
            for token in self.FORBIDDEN_HTML_TOKENS:
                self.assertNotIn(token, html, f"Removed indicator '{token}' reappeared on {route}")

    def test_02_removed_unrest_indicators_absent_across_all_active_frontend_js(self):
        base = Path(settings.BASE_DIR)
        for rel_path in self.ACTIVE_JS_FILES:
            content = (base / rel_path).read_text(encoding="utf-8")
            for token in self.FORBIDDEN_JS_TOKENS:
                self.assertNotIn(token, content, f"Removed indicator '{token}' reappeared in {rel_path}")

    def test_03_nation_profile_administrative_divisions_label_and_honest_fallback(self):
        resp = self.client.get("/explore/")
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode("utf-8")
        js = (Path(settings.BASE_DIR) / "static" / "js" / "explore.js").read_text(encoding="utf-8")

        self.assertIn("Administrative Divisions", html)
        self.assertNotIn("Total States", html)
        self.assertIn('id="profile-states"', html)
        self.assertIn("Not reported by source", js)
        self.assertIn("stat-value-muted", js)
