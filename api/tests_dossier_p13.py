from pathlib import Path
from django.test import SimpleTestCase


class StateDossierP13SidebarArchitectureTests(SimpleTestCase):
    """
    State Dossier P1-3 Regression Suite:
    Verifies the 5-group sidebar information architecture, preservation of every
    existing control/ID, explicit Track B non-historical separation, lazy-panel
    default collapsed state, responsive CSS, and keyboard tab navigation wiring.
    """

    def test_five_logical_groups_and_accessible_tablist_render(self):
        base_dir = Path(__file__).resolve().parent.parent
        html = (base_dir / "templates" / "explore.html").read_text(encoding="utf-8")

        self.assertIn('id="dossier-group-tabs"', html)
        self.assertIn('role="tablist"', html)

        for grp in ("overview", "territory", "history", "intelligence", "quality"):
            self.assertIn(f'id="dossier-tab-{grp}"', html)
            self.assertIn(f'data-dossier-group="{grp}"', html)
            self.assertIn(f'aria-controls="dossier-group-{grp}"', html)
            self.assertIn(f'id="dossier-group-{grp}"', html)
            self.assertIn(f'aria-labelledby="dossier-tab-{grp}"', html)

        # Header summary strip includes geometry & reliability indicators
        for hdr_id in (
            'id="dossier-entity-search"',
            'id="dossier-meta-year"',
            'id="dossier-meta-iso"',
            'id="dossier-meta-geom"',
            'id="dossier-meta-reliability"',
            'id="dossier-ov-geom"',
            'id="dossier-ov-snap"',
            'id="dossier-ov-rel-summary"',
        ):
            self.assertIn(hdr_id, html, f"Missing header/overview summary element: {hdr_id}")

    def test_all_existing_sections_and_controls_preserved(self):
        base_dir = Path(__file__).resolve().parent.parent
        html = (base_dir / "templates" / "explore.html").read_text(encoding="utf-8")

        required_ids = (
            "dossier-ov-name",
            "dossier-ov-class",
            "dossier-stat-span",
            "dossier-area-chart",
            "dossier-change-section",
            "tc-val-start",
            "tc-val-end",
            "tc-val-gained",
            "tc-val-lost",
            "tc-val-retained",
            "tc-val-net",
            "dossier-changes-list",
            "dossier-lineage-list",
            "dossier-events-section",
            "dossier-events-list",
            "dossier-wiki-content",
            "dossier-intelligence-section",
            "hi-panel-findings",
            "hi-panel-patterns",
            "hi-panel-compare",
            "hi-panel-evidence",
            "dossier-reliability-section",
            "dossier-quality-section",
            "dossier-continuity-section",
            "dossier-trackb-section",
        )
        for dom_id in required_ids:
            self.assertIn(f'id="{dom_id}"', html, f"Missing preserved DOM id: {dom_id}")

    def test_trackb_separation_and_lazy_panels_remain_collapsed_by_default(self):
        base_dir = Path(__file__).resolve().parent.parent
        html = (base_dir / "templates" / "explore.html").read_text(encoding="utf-8")

        self.assertIn('id="dossier-trackb-boundary"', html)
        self.assertIn("Non-Historical", html)
        self.assertIn("independent of Track A historical evidence", html)

        # Lazy-loaded sections must NOT have the `open` attribute by default
        for lazy_id in (
            "dossier-quality-section",
            "dossier-continuity-section",
            "dossier-intelligence-section",
            "dossier-trackb-section",
        ):
            self.assertIn(f'<details class="atlas-section" id="{lazy_id}">', html)
            self.assertNotIn(f'<details class="atlas-section" id="{lazy_id}" open>', html)

    def test_group_tabs_js_and_responsive_css_wiring(self):
        base_dir = Path(__file__).resolve().parent.parent
        js = (base_dir / "static" / "js" / "explore.js").read_text(encoding="utf-8")
        css = (base_dir / "static" / "css" / "natural-theme.css").read_text(encoding="utf-8")

        for token in (
            "function activateDossierGroup(",
            "function initDossierGroupTabs()",
            "dossierGroupTabsBound",
            "ArrowRight",
            "ArrowLeft",
            "dossier-meta-geom",
            "dossier-meta-reliability",
        ):
            self.assertIn(token, js, f"Missing P1-3 JS token: {token}")

        for css_token in (
            ".dossier-group-nav",
            ".dossier-group-tab",
            ".dossier-trackb-boundary",
            ".atlas-pill-geom.is-unavailable",
        ):
            self.assertIn(css_token, css, f"Missing P1-3 CSS token: {css_token}")

    def test_geopolitical_indicators_and_unrest_score_removed_from_dossier_ui(self):
        base_dir = Path(__file__).resolve().parent.parent
        html = (base_dir / "templates" / "explore.html").read_text(encoding="utf-8")
        js = (base_dir / "static" / "js" / "explore.js").read_text(encoding="utf-8")

        for removed_id in (
            "dossier-unrest-score",
            "dossier-unrest-bar",
            "dossier-geo-indicators",
            "dossier-ind-source",
            "dossier-ind-friction",
        ):
            self.assertNotIn(removed_id, html, f"Removed UI element still present in HTML: {removed_id}")
            self.assertNotIn(removed_id, js, f"Obsolete DOM reference still present in JS: {removed_id}")
        self.assertNotIn("Geopolitical Indicators", html)
        self.assertNotIn("Unrest Score (0 &ndash; 100)", html)
