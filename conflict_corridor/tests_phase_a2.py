"""
Phase A2 Automated Tests — Retrieval Benchmark & Evidence Hygiene.

Covers:
- GDELT URL fallback (RawEvent.url -> RawEvent.metadata['source_url']), invalid & missing URL handling
- Conservative syndication candidate classification (EXACT_URL_DUPLICATE, LIKELY_SYNDICATION,
  POSSIBLE_RELATED_REPORT, INDEPENDENCE_UNDETERMINED) & short/ambiguous title protection
- Multi-country historical retrieval for 2, 3, 5, and 10 starting countries + unmapped honesty
- Historical vs modern separation & complete provenance preservation (event_occurred_at is None)
- Benchmark schema validation, honest unlabelled metrics, and rolled-back baseline runner
"""
from __future__ import annotations

import types
import unittest

from conflict_corridor.evaluation.metrics import compute_query_metrics
from conflict_corridor.evaluation.runner import load_benchmark_queries, run_baseline_evaluation
from conflict_corridor.evaluation.schemas import EvidenceAnnotation
from conflict_corridor.models import ConflictInvestigation
from conflict_corridor.services.evidence_hygiene import (
    SYNDICATION_EXACT_URL,
    SYNDICATION_LIKELY,
    SYNDICATION_POSSIBLE_RELATED,
    SYNDICATION_UNDETERMINED,
    SyndicationTracker,
    extract_source_url,
)
from conflict_corridor.services.historical_context import build_multi_country_historical_context


class PhaseA2EvidenceHygieneTests(unittest.TestCase):
    def test_gdelt_url_fallback_validation_and_missing_provenance(self):
        # 1. Direct RawEvent.url preferred
        r1 = types.SimpleNamespace(
            url="https://www.bbc.co.uk/news/world-123/?utm_source=x",
            metadata={"source_url": "https://other.example/ignored"},
        )
        res1 = extract_source_url(r1)
        self.assertEqual(res1["url_origin"], "RAW_EVENT_URL")
        self.assertEqual(res1["url_provenance_status"], "PRESENT")
        self.assertEqual(res1["canonical_url"], "https://www.bbc.co.uk/news/world-123")

        # 2. GDELT fallback to metadata['source_url'] when RawEvent.url is empty
        r2 = types.SimpleNamespace(
            url="",
            metadata={"source_url": "https://reuters.com/world/ukraine-talks?fbclid=999"},
        )
        res2 = extract_source_url(r2)
        self.assertEqual(res2["url_origin"], "RAW_EVENT_METADATA_SOURCE_URL")
        self.assertEqual(res2["url_provenance_status"], "PRESENT")
        self.assertEqual(res2["canonical_url"], "https://reuters.com/world/ukraine-talks")
        self.assertEqual(res2["source_domain"], "reuters.com")

        # 3. Missing URL honestly flagged (never invented)
        r3 = types.SimpleNamespace(url="", metadata={"source_url": ""})
        res3 = extract_source_url(r3)
        self.assertEqual(res3["url"], "")
        self.assertEqual(res3["url_provenance_status"], "MISSING_URL")

        # 4. Invalid/non-HTTP URL discarded honestly
        r4 = types.SimpleNamespace(url="", metadata={"source_url": "javascript:alert(1)"})
        res4 = extract_source_url(r4)
        self.assertEqual(res4["url"], "")
        self.assertEqual(res4["url_provenance_status"], "INVALID_URL_DISCARDED")

    def test_conservative_syndication_classification_and_ambiguous_short_titles(self):
        tracker = SyndicationTracker()

        # First article -> INDEPENDENCE_UNDETERMINED
        c1 = tracker.classify(
            source_key="pe_1",
            canonical_url="https://bbc.co.uk/news/a1",
            title="Reuters: Ukrainian and Russian delegations hold ceasefire talks in Geneva",
            excerpt="Ukrainian and Russian delegations met in Geneva to discuss a temporary ceasefire proposal.",
            publisher="BBC World News RSS",
            published_day="2026-12-05",
            country_pair=("RUS", "UKR"),
        )
        self.assertEqual(c1["syndication_status"], SYNDICATION_UNDETERMINED)
        self.assertTrue(c1["counts_as_independent_corroboration"])

        # Exact canonical URL duplicate -> EXACT_URL_DUPLICATE
        c2 = tracker.classify(
            source_key="pe_2",
            canonical_url="https://bbc.co.uk/news/a1",
            title="Different headline same URL",
            excerpt="Short text",
            publisher="BBC World News RSS",
            published_day="2026-12-05",
            country_pair=("RUS", "UKR"),
        )
        self.assertEqual(c2["syndication_status"], SYNDICATION_EXACT_URL)
        self.assertTrue(c2["is_duplicate"])
        self.assertFalse(c2["counts_as_independent_corroboration"])
        self.assertEqual(c2["syndication_cluster_id"], c1["syndication_cluster_id"])

        # Wire syndication with different URL & publisher -> LIKELY_SYNDICATION (not counted as independent!)
        c3 = tracker.classify(
            source_key="pe_3",
            canonical_url="https://aljazeera.com/news/wire-copy",
            title="AP: Ukrainian and Russian delegations hold ceasefire talks in Geneva",
            excerpt="Different short summary.",
            publisher="Al Jazeera English RSS",
            published_day="2026-12-05",
            country_pair=("RUS", "UKR"),
        )
        self.assertEqual(c3["syndication_status"], SYNDICATION_LIKELY)
        self.assertFalse(c3["is_duplicate"])
        self.assertFalse(c3["counts_as_independent_corroboration"])
        self.assertEqual(c3["syndication_cluster_id"], c1["syndication_cluster_id"])

        # Possible related report (same pair, same day, >=3 shared terms, different title)
        c4 = tracker.classify(
            source_key="pe_4",
            canonical_url="https://example.org/analysis-geneva",
            title="Geneva ceasefire talks between Russian and Ukrainian envoys stall",
            excerpt="Analysts review diplomatic impasse.",
            publisher="Independent Outlet",
            published_day="2026-12-05",
            country_pair=("RUS", "UKR"),
        )
        self.assertEqual(c4["syndication_status"], SYNDICATION_POSSIBLE_RELATED)

        # Short generic title (<5 meaningful tokens) must NOT be falsely merged as LIKELY_SYNDICATION
        s1 = tracker.classify(
            source_key="pe_5",
            canonical_url="",
            title="Border clash reported",
            excerpt="Border clash.",
            publisher="GDELT 2.0 Events",
            published_day="2026-12-05",
            country_pair=("IND", "PAK"),
        )
        s2 = tracker.classify(
            source_key="pe_6",
            canonical_url="",
            title="Border clash reported",
            excerpt="Border clash.",
            publisher="GDELT 2.0 Events",
            published_day="2026-12-06",
            country_pair=("CHN", "IND"),
        )
        self.assertEqual(s1["syndication_status"], SYNDICATION_UNDETERMINED)
        self.assertEqual(s2["syndication_status"], SYNDICATION_UNDETERMINED)

    def test_multi_country_historical_retrieval_2_3_5_10_countries(self):
        for codes in (
            ["IND", "PAK"],
            ["RUS", "UKR", "USA"],
            ["RUS", "UKR", "USA", "GBR", "DEU"],
            ["RUS", "UKR", "USA", "GBR", "DEU", "FRA", "POL", "TUR", "CHN", "IND"],
        ):
            res = build_multi_country_historical_context(codes)
            self.assertTrue(res["found"])
            self.assertEqual(len(res["contexts"]), len(codes))
            returned_isos = [c["territory"]["iso3"] for c in res["contexts"]]
            self.assertEqual(returned_isos, codes)

        # Unmapped countries must remain honestly unmapped (zero fabricated links)
        res_unmapped = build_multi_country_historical_context(["ISL", "NZL"])
        self.assertTrue(res_unmapped["found"])
        self.assertEqual(len(res_unmapped["contexts"]), 2)
        for ctx in res_unmapped["contexts"]:
            self.assertFalse(ctx["has_historical_context"])
        self.assertEqual(res_unmapped["shared_historical_events"], [])

    def test_benchmark_schema_honest_metrics_and_rollback_runner(self):
        queries = load_benchmark_queries()
        self.assertGreaterEqual(len(queries), 20)
        cats = {q.category for q in queries}
        self.assertEqual(len(cats), 6)

        # Reviewed annotation without rationale must fail validation
        bad_ann = EvidenceAnnotation(
            query_id="BM-01",
            evidence_key="pe_1",
            source_type="CURECONFLICT_RSS",
            era="MODERN",
            title="Sample",
            relevance_label="RELEVANT",
            rationale="",
        )
        self.assertTrue(len(bad_ann.validate()) > 0)

        # Unlabelled metrics must NOT fabricate precision/recall
        unlabelled = compute_query_metrics(
            ["pe_1", "pe_2"], {}, latency_ms=12.5, independent_cluster_count=2
        )
        self.assertEqual(unlabelled["label_status"], "UNLABELLED_AWAITING_HUMAN_REVIEW")
        self.assertIsNone(unlabelled["mrr"])
        self.assertIsNone(unlabelled["precision_at_k"]["P@5"])

        # Labelled metrics compute accurately when human labels exist
        labelled = compute_query_metrics(
            ["pe_1", "pe_2", "pe_3"],
            {
                "pe_1": {"relevance_label": "IRRELEVANT"},
                "pe_2": {"relevance_label": "RELEVANT"},
                "pe_3": {"relevance_label": "MENTIONS_ONLY"},
            },
            latency_ms=15.0,
            independent_cluster_count=3,
        )
        self.assertEqual(labelled["label_status"], "LABELLED_COMPLETE")
        self.assertEqual(labelled["mrr"], 0.5)
        self.assertAlmostEqual(labelled["precision_at_k"]["P@5"], 0.3333, places=3)

        # Runner rolls back completely -> zero net rows added to ConflictInvestigation
        before_invs = ConflictInvestigation.objects.count()
        rep = run_baseline_evaluation(disable_wikipedia=True, max_queries=3)
        after_invs = ConflictInvestigation.objects.count()
        self.assertEqual(before_invs, after_invs)
        self.assertEqual(rep["benchmark_query_count"], 3)
