import json
from pathlib import Path
from unittest.mock import patch

from django.test import Client, SimpleTestCase

from api.cache_utils import (
    bump_dossier_cache_epoch,
    make_dossier_cache_key,
    safe_cache_get,
    safe_cache_set,
)


class StateDossierP11CachingAndLazyLoadingTests(SimpleTestCase):
    """
    State Dossier P1-1 Regression Suite:
    Verifies collision-proof cache keys, Redis-backed read-only caching,
    epoch invalidation, graceful Redis-unavailable fallback, no error caching,
    geometry-less & search preservation, and frontend lazy-loading wiring.
    """

    databases = {"default"}

    def setUp(self):
        self.client = Client(HTTP_HOST="localhost")

    def test_cache_keys_distinguish_entity_and_year(self):
        k_ind_60 = make_dossier_cache_key("dossier_history", {"entity": "India", "year": "1960"})
        k_ind_70 = make_dossier_cache_key("dossier_history", {"entity": "India", "year": "1970"})
        k_raj_60 = make_dossier_cache_key("dossier_history", {"entity": "British Raj", "year": "1960"})
        k_ind_60_case = make_dossier_cache_key("dossier_history", {"entity": "  india ", "year": "1960"})

        self.assertNotEqual(k_ind_60, k_ind_70)
        self.assertNotEqual(k_ind_60, k_raj_60)
        self.assertNotEqual(k_ind_70, k_raj_60)
        self.assertEqual(k_ind_60, k_ind_60_case)

    def test_cache_epoch_invalidation_changes_keys(self):
        k_before = make_dossier_cache_key("tiles_years", {"v": "distinct_start_year"})
        safe_cache_set(k_before, [1900, 1960], timeout=60)
        self.assertEqual(safe_cache_get(k_before), [1900, 1960])

        bump_dossier_cache_epoch()
        k_after = make_dossier_cache_key("tiles_years", {"v": "distinct_start_year"})
        self.assertNotEqual(k_before, k_after)
        self.assertIsNone(safe_cache_get(k_after))

    def test_cached_endpoints_return_consistent_payloads_and_never_cache_404(self):
        # Warm cache for geometry-backed entity, geometry-less entity, and tiles/years
        r1 = self.client.get("/api/tiles/years/")
        r2 = self.client.get("/api/tiles/years/")
        self.assertEqual(r1.status_code, 200)
        self.assertEqual(r2.status_code, 200)
        self.assertEqual(json.loads(r1.content), json.loads(r2.content))

        h1 = self.client.get("/api/dossier/history/?entity=India&year=1960")
        h2 = self.client.get("/api/dossier/history/?entity=India&year=1960")
        self.assertEqual(h1.status_code, 200)
        self.assertEqual(json.loads(h1.content), json.loads(h2.content))

        d1 = self.client.get("/api/dossier/history/?entity=Dominion%20of%20India&year=1948")
        d2 = self.client.get("/api/dossier/history/?entity=Dominion%20of%20India&year=1948")
        self.assertEqual(d1.status_code, 200)
        self.assertIs(json.loads(d1.content)["has_geometry"], False)
        self.assertEqual(json.loads(d1.content), json.loads(d2.content))

        # Errors (404) must NEVER be cached
        bad_key = make_dossier_cache_key("dossier_history", {"entity": "NonExistentPolityXYZ999", "year": "1950"})
        r404 = self.client.get("/api/dossier/history/?entity=NonExistentPolityXYZ999&year=1950")
        self.assertEqual(r404.status_code, 404)
        self.assertIsNone(safe_cache_get(bad_key))

    def test_redis_unavailable_fallback_preserves_200_responses(self):
        with (
            patch("api.cache_utils.cache.get", side_effect=ConnectionError("Redis unavailable")),
            patch("api.cache_utils.cache.set", side_effect=ConnectionError("Redis unavailable")),
        ):
            r_yrs = self.client.get("/api/tiles/years/")
            self.assertEqual(r_yrs.status_code, 200)
            self.assertGreater(len(json.loads(r_yrs.content)["years"]), 0)

            r_hist = self.client.get("/api/dossier/history/?entity=India&year=1960")
            self.assertEqual(r_hist.status_code, 200)
            self.assertEqual(json.loads(r_hist.content)["entity_name"], "India")

            r_dom = self.client.get("/api/dossier/history/?entity=Dominion%20of%20India&year=1948")
            self.assertEqual(r_dom.status_code, 200)
            self.assertIs(json.loads(r_dom.content)["has_geometry"], False)

            r_search = self.client.get("/api/lineage/entities/?q=British%20Raj&limit=10&include_boundaries=1")
            self.assertEqual(r_search.status_code, 200)
            self.assertGreaterEqual(json.loads(r_search.content)["count"], 1)

    def test_frontend_lazy_loading_and_dedupe_wiring(self):
        base_dir = Path(__file__).resolve().parent.parent
        js = (base_dir / "static" / "js" / "explore.js").read_text(encoding="utf-8")

        # Lazy panel listeners bound once
        for token in (
            "function bindDossierLazyPanelListeners()",
            "dossierHistoryClientCache",
            "dossierIntelligenceCache",
            "qualityOverviewLoading",
            "continuityAuditLoading",
            "trackbEvalLoading",
            'id="dq-retry-btn"',
            'id="ca-retry-btn"',
            'id="hi-retry-btn"',
            'id="tb-retry-btn"',
        ):
            self.assertIn(token, js, f"Missing expected P1-1 wiring token: {token}")

        # openStateDossierWorkspace must NOT eagerly call Quality or Continuity Audit
        open_idx = js.index("async function openStateDossierWorkspace()")
        open_body = js[open_idx : open_idx + 400]
        self.assertNotIn("loadHistoricalDataQuality()", open_body)
        self.assertNotIn("loadContinuityAudit()", open_body)

        # selectAtlasEntity must NOT unconditionally fetch /api/dossier/entity-history/
        sel_idx = js.index("async function selectAtlasEntity(")
        sel_body = js[sel_idx : sel_idx + 2200]
        self.assertNotIn("/api/dossier/entity-history/", sel_body)
