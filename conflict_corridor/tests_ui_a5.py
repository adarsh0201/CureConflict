"""
WESTPHALIA — Phase UI-A5 Automated Test Suite:
- Complete removal of Unrest Meter and Unrest Score from World Observatory & Globe tooltips.
- Editorial readability-first Live News panel (clean surfaces, source/time/headline/excerpt).
- Deterministic 12-colour cartographic Globe palette with neighbour separation across 7 regions.
- Conflict Investigation Westphalia theme unification (`westphalia-investigate.css?v=1`, 7 tabs,
  structured Human Evaluation evidence cards + collapsible raw JSON inspection, A11.1 preservation).
"""
from __future__ import annotations

from pathlib import Path

from django.conf import settings
from django.test import TestCase


class WestphaliaUIA5WorkspaceTests(TestCase):
    def test_01_world_observatory_unrest_completely_removed(self):
        resp = self.client.get("/explore/")
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode("utf-8")
        js = (Path(settings.BASE_DIR) / "static" / "js" / "explore.js").read_text(encoding="utf-8")

        for forbidden in (
            "Unrest Meter",
            'id="tab-unrest"',
            'data-tab="unrest"',
            'id="unrest-percent"',
            'id="unrest-badge"',
            "Geopolitical Indicators",
        ):
            self.assertNotIn(forbidden, html, f"Forbidden legacy Unrest Meter element remained in explore.html: {forbidden}")

        for forbidden_js in (
            "loadUnrestMeter",
            "renderUnrestMeter",
            "Unrest:",
            "interpolateYlOrRd",
        ):
            self.assertNotIn(forbidden_js, js, f"Legacy Unrest Meter or YlOrRd reference remained in explore.js: {forbidden_js}")

    def test_02_world_observatory_editorial_news_and_distinct_globe_palette(self):
        js = (Path(settings.BASE_DIR) / "static" / "js" / "explore.js").read_text(encoding="utf-8")
        css = (Path(settings.BASE_DIR) / "static" / "css" / "westphalia-observatory.css").read_text(encoding="utf-8")

        # Editorial readable news cards
        for cls in (".wp-news-card", ".wp-news-source", ".wp-news-time", ".wp-news-headline", ".wp-news-excerpt"):
            self.assertIn(cls, css)
        self.assertIn("wp-news-card", js)
        self.assertIn("Published ", js)
        self.assertIn("Ingested ", js)

        # Deterministic neighbour-separated Globe palette across 7 regions
        for token in (
            "GLOBE_PALETTE_LIGHT",
            "GLOBE_PALETTE_DARK",
            "COUNTRY_COLOR_INDEX",
            "getCountryColorSlot",
            "getCountryFillColor",
        ):
            self.assertIn(token, js)

    def test_03_conflict_investigation_redesign_and_structured_human_review(self):
        resp = self.client.get("/conflict-corridor/")
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode("utf-8")
        js = (Path(settings.BASE_DIR) / "static" / "js" / "conflict-corridor-investigate.js").read_text(encoding="utf-8")
        css = (Path(settings.BASE_DIR) / "static" / "css" / "westphalia-investigate.css").read_text(encoding="utf-8")

        self.assertIn('/static/css/westphalia-investigate.css?v=3', html)
        self.assertIn('/static/js/conflict-corridor-investigate.js?v=12', html)

        # All 7 investigation tabs preserved
        for tab_id in (
            'id="cci-tab-graph"',
            'id="cci-tab-report"',
            'id="cci-tab-timeline"',
            'id="cci-tab-evidence"',
            'id="cci-tab-activity"',
            'id="cci-tab-review"',
            'id="cci-tab-followup"',
        ):
            self.assertIn(tab_id, html)

        # Structured Human Review cards + optional collapsed raw JSON
        self.assertIn("renderStructuredObject", js)
        self.assertIn("wp-review-card", js)
        self.assertIn("wp-review-grid", js)
        self.assertIn("wp-review-raw", js)
        self.assertIn("Blind Review Active:", js)

        # Shared --wp-* design tokens used in westphalia-investigate.css
        self.assertIn("var(--wp-bg-canvas)", css)
        self.assertIn("var(--wp-card-bg)", css)
        self.assertIn("var(--wp-accent-primary)", css)
        self.assertIn(".wp-review-card", css)
