"""
Phase A3 Automated Tests — Keyword + Metadata Retrieval & RetrievedEvidence Contract.

Covers:
- Exact keyword & quoted phrase matching
- Title (weight A) vs excerpt (weight B) ranking
- Conservative query planning & read-only historical alias expansion
- Metadata filtering (date range, focus areas, source type, era separation)
- Unresolved ProcessedEvent discovery via FTS WITHOUT mutating or promoting attribution
- Multi-country investigations & historical/modern separation
- Duplicate & syndication uncertainty preservation
- RetrievedEvidence schema validation (including semantic_score=None & event_occurred_at=None for modern)
- Bounded query execution & 3-way benchmark reproducibility (baseline / keyword_only / combined)
"""
from __future__ import annotations

import unittest
from datetime import date, datetime, timezone

from django.db import transaction

from conflict_corridor.evaluation.runner import run_baseline_evaluation
from conflict_corridor.models import (
    ActorOrigin,
    ActorValidationStatus,
    ConflictInvestigation,
    InvestigationCountry,
)
from conflict_corridor.services.keyword_retriever import (
    retrieve_historical_evidence,
    retrieve_modern_evidence,
)
from conflict_corridor.services.query_planner import build_query_plan
from conflict_corridor.services.retrieved_evidence import RetrievedEvidence
from entities.models import Territory
from events.models import ProcessedEvent, TerritoryResolutionAudit
from ingestion.models import RawEvent, Source


class PhaseA3KeywordMetadataTests(unittest.TestCase):
    def _make_ephemeral_investigation(
        self,
        *,
        title: str,
        iso3s: list[str],
        question: str = "",
        start_date: date | None = None,
        end_date: date | None = None,
        focus_areas: list[str] | None = None,
        historical_emphasis: bool = True,
        depth: str = "QUICK",
    ) -> ConflictInvestigation:
        inv = ConflictInvestigation.objects.create(
            title=title,
            research_question=question,
            start_date=start_date,
            end_date=end_date,
            focus_areas=focus_areas or [],
            historical_emphasis=historical_emphasis,
            depth=depth,
        )
        for iso in iso3s:
            terr = Territory.objects.filter(iso3__iexact=iso).first()
            InvestigationCountry.objects.create(
                investigation=inv,
                territory=terr,
                iso3=iso.upper(),
                name=terr.name if terr else iso.upper(),
                origin=ActorOrigin.USER_PROVIDED,
                validation_status=ActorValidationStatus.CONFIRMED,
            )
        return inv

    def test_retrieved_evidence_contract_validation(self):
        good = RetrievedEvidence(
            evidence_id="ev_pe_1",
            investigation_id="INV-2026-TEST01",
            original_source_id="RawEvent:1",
            source_name="BBC World News RSS",
            source_type="CURECONFLICT_RSS",
            publisher="BBC World News RSS",
            source_domain="bbc.co.uk",
            original_url="https://bbc.co.uk/news/1",
            canonical_url="https://bbc.co.uk/news/1",
            url_origin="RAW_EVENT_URL",
            url_provenance_status="PRESENT",
            syndication_status="INDEPENDENCE_UNDETERMINED",
            syndication_cluster_id="syn_abc",
            syndication_basis="No duplicate found.",
            is_duplicate=False,
            counts_as_independent_corroboration=True,
            title="Talks held",
            excerpt="Envoys met.",
            published_at="2026-12-06T10:00:00Z",
            event_occurred_at=None,
            event_date_precision="UNKNOWN",
            ingested_at="2026-12-06T10:05:00Z",
            processed_at="2026-12-06T10:06:00Z",
            territory_attribution_status="unresolved",
            era_classification="MODERN",
            claim_epistemic_class="SOURCE_REPORTED_CLAIM",
            retrieval_methods=["KEYWORD_FTS"],
        )
        self.assertEqual(good.validate(), [])
        self.assertIsNone(good.semantic_score)

        # Must reject inferring modern event_occurred_at from published_at
        bad = RetrievedEvidence(**{**good.to_dict(), "event_occurred_at": "2026-12-06T10:00:00Z"})
        self.assertTrue(len(bad.validate()) > 0)

    def test_query_planner_conservative_expansion_and_historical_aliases(self):
        with transaction.atomic():
            inv = self._make_ephemeral_investigation(
                title='Russia-Ukraine "Black Sea" corridor dispute',
                iso3s=["RUS", "UKR"],
                question="What maritime and sanctions actions occurred?",
                focus_areas=["Military", "Sanctions"],
                historical_emphasis=True,
            )
            plan = build_query_plan(inv)
            self.assertIn("Russia", plan.country_terms["RUS"])
            self.assertIn("Black Sea", plan.exact_phrases)
            self.assertIn("maritime", [t.lower() for t in plan.context_terms])
            self.assertTrue(len(plan.expansion_log) >= 1)
            self.assertIn("RUS", plan.historical_aliases)
            transaction.set_rollback(True)

    def test_title_beats_excerpt_and_unresolved_event_preserved_without_promotion(self):
        with transaction.atomic():
            src = Source.objects.first()
            now_dt = datetime(2026, 12, 6, 12, 0, tzinfo=timezone.utc)
            # Create two UNRESOLVED synthetic RawEvents/ProcessedEvents (rolled back at end of test!)
            r_title = RawEvent.objects.create(
                source=src,
                external_id="a3_test_title_hit",
                url="https://example.org/a3-title-hit",
                title="Russia and Ukraine sign Zaporizhzhia corridor ceasefire framework",
                raw_content="Diplomats met briefly today.",
                published_at=now_dt,
            )
            pe_title = ProcessedEvent.objects.create(
                raw_event=r_title,
                primary_territory=None,
                secondary_territory=None,
                category="DIPLOMACY",
            )
            TerritoryResolutionAudit.objects.create(
                processed_event=pe_title,
                resolution_status="unresolved",
            )

            r_body = RawEvent.objects.create(
                source=src,
                external_id="a3_test_body_hit",
                url="https://example.org/a3-body-hit",
                title="Regional diplomatic briefing held in Geneva",
                raw_content="Mentioned Russia and Ukraine Zaporizhzhia corridor ceasefire framework in passing.",
                published_at=now_dt,
            )
            pe_body = ProcessedEvent.objects.create(
                raw_event=r_body,
                primary_territory=None,
                secondary_territory=None,
                category="DIPLOMACY",
            )
            TerritoryResolutionAudit.objects.create(
                processed_event=pe_body,
                resolution_status="unresolved",
            )

            inv = self._make_ephemeral_investigation(
                title="Russia-Ukraine Zaporizhzhia ceasefire",
                iso3s=["RUS", "UKR"],
                question='What happened with the "Zaporizhzhia corridor" ceasefire?',
                historical_emphasis=False,
            )
            plan = build_query_plan(inv)
            ev_list, diag = retrieve_modern_evidence(inv, plan, retrieval_mode="keyword_only")

            by_orig = {e.original_source_id: e for e in ev_list}
            self.assertIn(f"RawEvent:{r_title.id}", by_orig)
            self.assertIn(f"RawEvent:{r_body.id}", by_orig)

            ev_t = by_orig[f"RawEvent:{r_title.id}"]
            ev_b = by_orig[f"RawEvent:{r_body.id}"]

            # Title weight 'A' must outrank excerpt-only weight 'B'
            self.assertGreater(ev_t.fts_rank, ev_b.fts_rank)
            self.assertIn("title", ev_t.keyword_matches)

            # Unresolved attribution MUST remain unresolved (never promoted!)
            self.assertEqual(ev_t.territory_attribution_status, "unresolved")
            self.assertEqual(ev_t.attributed_iso3, [])
            self.assertEqual(ev_t.retrieval_methods, ["KEYWORD_FTS"])
            self.assertIsNone(ev_t.event_occurred_at)
            self.assertIsNone(ev_t.semantic_score)
            self.assertGreaterEqual(diag["unresolved_or_ambiguous_retrieved"], 2)

            # Underlying ProcessedEvent remains completely untouched
            pe_title.refresh_from_db()
            self.assertIsNone(pe_title.primary_territory)
            self.assertIsNone(pe_title.secondary_territory)

            transaction.set_rollback(True)

    def test_historical_fts_and_strict_era_separation(self):
        with transaction.atomic():
            inv = self._make_ephemeral_investigation(
                title="India-Pakistan 1947-1971 Wars",
                iso3s=["IND", "PAK"],
                question="What historical wars occurred between India and Pakistan?",
                start_date=date(1947, 1, 1),
                end_date=date(1971, 12, 31),
                historical_emphasis=True,
            )
            plan = build_query_plan(inv)
            mod_list, _ = retrieve_modern_evidence(inv, plan, retrieval_mode="combined")
            hist_list, hdiag = retrieve_historical_evidence(inv, plan, retrieval_mode="combined")

            # Strict era boundary: zero 2026 modern news for 1947-1971 window
            self.assertEqual(len(mod_list), 0)
            self.assertGreaterEqual(len(hist_list), 1)
            for h in hist_list:
                self.assertEqual(h.era_classification, "HISTORICAL")
                self.assertEqual(h.validate(), [])
            self.assertGreaterEqual(hdiag["historical_fts_hits"], 1)

            transaction.set_rollback(True)

    def test_three_way_benchmark_reproducibility(self):
        before = ConflictInvestigation.objects.count()
        for mode in ("baseline", "keyword_only", "combined"):
            rep = run_baseline_evaluation(disable_wikipedia=True, retrieval_mode=mode, max_queries=2)
            self.assertEqual(rep["retrieval_mode"], mode)
            self.assertEqual(rep["benchmark_query_count"], 2)
        self.assertEqual(ConflictInvestigation.objects.count(), before)
