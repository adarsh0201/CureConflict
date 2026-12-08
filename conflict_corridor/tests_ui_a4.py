"""
WESTPHALIA — Phase UI-A4 Automated Test Suite:
- World Observatory & State Dossier Westphalia theme stylesheet (`westphalia-observatory.css?v=1`)
  and updated `explore.js?v=69`.
- Theme-aware 3D Globe materials (`earth-blue-marble.jpg` / `earth-night.jpg`) and Esri
  Light/Dark Gray Leaflet basemap switching preserving attribution.
- Plain-language accessible tooltips for Track A, Track B, Multi-Code Entities,
  Insufficient Snapshots, Crosswalk, Canonical Entity, and Historical Lineage.
- Strict State Dossier preservation: zero Geopolitical Indicators, Unrest Score, or Unrest Meter.
"""
from __future__ import annotations

from pathlib import Path

from django.conf import settings
from django.test import TestCase


class WestphaliaUIA4ObservatoryDossierTests(TestCase):
    def test_01_explore_loads_westphalia_observatory_assets_and_tooltips(self):
        resp = self.client.get("/explore/")
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode("utf-8")

        self.assertIn('/static/css/westphalia-observatory.css?v=5', html)
        self.assertIn('/static/js/explore.js?v=72', html)
        self.assertIn('id="wp-term-tooltip"', html)

        # Plain-language tooltips for all required technical concepts
        for label in (
            "Explain Historical Lineage",
            "Explain Track A",
            "Explain Canonical Entity and Crosswalk",
            "Explain Multi-Code Entities",
            "Explain Insufficient Snapshots",
            "Explain Track B",
        ):
            self.assertIn(label, html, f"Missing accessible tooltip trigger: {label}")

        # State Dossier restriction: no Geopolitical Indicators or Unrest Score in State Dossier
        dossier_section = html.split('id="view-state-dossier"', 1)[1]
        self.assertNotIn("Geopolitical Indicators", dossier_section)
        self.assertNotIn("Unrest Score", dossier_section)
        self.assertNotIn("Unrest Meter", dossier_section)

    def test_02_globe_and_leaflet_theme_switching_wiring(self):
        js = (Path(settings.BASE_DIR) / "static" / "js" / "explore.js").read_text(encoding="utf-8")
        css = (Path(settings.BASE_DIR) / "static" / "css" / "westphalia-observatory.css").read_text(encoding="utf-8")

        # 3D Globe Light/Dark materials & themechange listener
        self.assertIn("applyGlobeTheme(", js)
        self.assertIn("earth-blue-marble.jpg", js)
        self.assertIn("earth-night.jpg", js)
        self.assertIn("westphalia:themechange", js)

        # Leaflet Esri Light/Dark Gray basemap switching with attribution preserved
        self.assertIn("World_Light_Gray_Base", js)
        self.assertIn("World_Dark_Gray_Base", js)
        self.assertIn("World_Dark_Gray_Reference", js)
        self.assertIn("Tiles &copy; Esri", js)
        self.assertIn("initWestphaliaTermTooltips()", js)

        # Uses shared --wp-* tokens, no duplicate theme system
        self.assertIn("var(--wp-bg-surface)", css)
        self.assertIn("var(--wp-text-primary)", css)
        self.assertIn("var(--wp-accent-primary)", css)
