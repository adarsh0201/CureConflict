"""
WESTPHALIA — Phase UI-A3 Automated Test Suite:
- Editorial two-column cinematic hero & CTA route verification.
- Video player attributes (autoplay, muted, loop, playsinline, poster, fallback, accessible controls).
- Five editorial feature sections (01-05) linking strictly to real routes, with zero removed metrics
  (no Unrest Score, Unrest Meter, or Geopolitical Indicators).
- Preservation of UI-A2.1 full-width navbar and theme assets.
- Local media asset existence and strict video_assets_manifest.json schema & licensing validation.
"""
from __future__ import annotations

import json
from pathlib import Path

from django.conf import settings
from django.test import TestCase

REQUIRED_MANIFEST_FIELDS = {
    "asset_id",
    "local_filename",
    "original_title",
    "original_creator",
    "original_source_url",
    "original_download_url",
    "source_provider",
    "licence_name",
    "licence_url",
    "permission_basis",
    "attribution_required",
    "attribution_text",
    "commercial_use_allowed",
    "modification_allowed",
    "date_downloaded",
    "content_description",
    "relevant_restrictions",
}


class WestphaliaUIA3LandingTests(TestCase):
    def test_01_homepage_hero_video_player_and_navbar_preservation(self):
        resp = self.client.get("/")
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode("utf-8")

        # UI-A2.1 global navbar & theme shell preserved untouched
        self.assertIn('/static/css/westphalia-shell.css?v=2', html)
        self.assertIn('/static/js/westphalia-shell.js?v=1', html)
        self.assertIn('class="wp-nav-right"', html)

        # UI-A3.1 landing stylesheet & JS controller
        self.assertIn('/static/css/westphalia-landing.css?v=2', html)
        self.assertIn('/static/js/westphalia-landing.js?v=2', html)

        # UI-A3.1: No visible "Archival Reel", "Muted", or hero video caption over/below the video
        self.assertNotIn("Archival Reel", html)
        self.assertNotIn("wp-video-caption", html)
        self.assertNotIn("wp-video-frame", html)
        self.assertIn('id="media-credits"', html)

        # Hero editorial copy & CTAs
        self.assertIn("WESTPHALIA", html)
        self.assertIn("Understand Power.", html)
        self.assertIn("Explain Conflict.", html)
        self.assertIn("An intelligence platform for understanding the forces shaping our world.", html)
        self.assertIn('href="/explore/"', html)
        self.assertIn("Explore Westphalia", html)
        self.assertIn('href="#platform-overview"', html)
        self.assertIn("Discover the Platform", html)

        # Documentary video element, muted autoplay, poster, fallback, accessible controls
        self.assertIn('id="wp-hero-video"', html)
        self.assertIn("autoplay", html)
        self.assertIn("muted", html)
        self.assertIn("loop", html)
        self.assertIn("playsinline", html)
        self.assertIn('/static/media/landing/westphalia-hero.mp4?v=1', html)
        self.assertIn('/static/media/landing/westphalia-hero-poster.webp?v=1', html)
        self.assertIn('id="wp-hero-poster-fallback"', html)
        self.assertIn('id="wp-video-toggle"', html)

    def test_02_five_editorial_feature_sections_and_no_removed_metrics(self):
        resp = self.client.get("/")
        html = resp.content.decode("utf-8")

        for heading in (
            "Understand the World",
            "Investigate Conflicts",
            "Trace Historical Change",
            "Examine the Evidence",
            "Explore Relationships",
        ):
            self.assertIn(heading, html)

        # Links point strictly to real existing routes
        self.assertIn('href="/explore/"', html)
        self.assertIn('href="/explore/?view=dossier"', html)
        self.assertIn('href="/conflict-corridor/"', html)

        # Removed metrics must NOT be reintroduced
        for forbidden in ("Unrest Score", "Unrest Meter", "Geopolitical Indicators", "CureConflict"):
            self.assertNotIn(forbidden, html, f"Forbidden string appeared on landing page: {forbidden}")

    def test_03_media_files_and_verified_licensing_manifest(self):
        media_dir = Path(settings.BASE_DIR) / "static" / "media" / "landing"
        mp4 = media_dir / "westphalia-hero.mp4"
        poster = media_dir / "westphalia-hero-poster.webp"
        manifest_file = media_dir / "video_assets_manifest.json"

        self.assertTrue(mp4.exists() and mp4.stat().st_size > 100_000, "westphalia-hero.mp4 missing or empty")
        self.assertTrue(poster.exists() and poster.stat().st_size > 2_000, "westphalia-hero-poster.webp missing or empty")
        self.assertTrue(manifest_file.exists(), "video_assets_manifest.json missing")

        manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
        assets = manifest.get("assets") or []
        self.assertGreaterEqual(len(assets), 6, "Montage must combine multiple verified clips")

        for item in assets:
            missing = REQUIRED_MANIFEST_FIELDS - set(item.keys())
            self.assertEqual(missing, set(), f"Missing manifest fields for {item.get('asset_id')}: {missing}")
            lic = (item.get("licence_name") or "").lower()
            self.assertNotIn("unverified", lic)
            self.assertNotIn("nc", lic)
            self.assertNotIn("nd", lic)
            self.assertNotIn("sa", lic)
            self.assertTrue(item.get("commercial_use_allowed"))
            self.assertTrue(item.get("modification_allowed"))
            self.assertTrue(str(item.get("original_source_url", "")).startswith("https://"))
