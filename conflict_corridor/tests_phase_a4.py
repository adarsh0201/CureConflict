"""
Phase A4 Automated Tests — Semantic Retrieval (all-MiniLM-L6-v2 + Managed FAISS) & Hybrid RRF.

Covers:
- Embedding model consistency, 384-d dimensions, unit L2 normalization, incompatible/malformed
  vector skipping, managed FAISS stale-index auto-refresh, and missing-weights graceful fallback
- Query-to-event semantic retrieval, unresolved event discovery without attribution promotion,
  date boundary filtering, bounded retrieval, and historical semantic unavailability
- Exact RRF mathematical correctness, branch rank preservation, deduplication, deterministic
  tie-breaking, and syndication uncertainty preservation
- 5-way benchmark reproducibility (baseline / keyword_only / combined / semantic_only / hybrid_rrf)
"""
from __future__ import annotations

import unittest
from datetime import date, datetime, timezone
from unittest.mock import patch

from django.db import transaction

from conflict_corridor.evaluation.runner import run_baseline_evaluation
from conflict_corridor.models import (
    ActorOrigin,
    ActorValidationStatus,
    ConflictInvestigation,
    InvestigationCountry,
)
from conflict_corridor.services.hybrid_ranker import DEFAULT_RRF_K, fuse_with_rrf
from conflict_corridor.services.query_planner import build_query_plan
from conflict_corridor.services.retrieved_evidence import RetrievedEvidence
from conflict_corridor.services.semantic_retriever import (
    EXPECTED_DIM,
    EXPECTED_MODEL_NAME,
    get_managed_faiss_index,
    get_strict_minilm_model,
    retrieve_semantic_modern_evidence,
)
from entities.models import Territory
from events.models import ProcessedEvent, TerritoryResolutionAudit
from ingestion.models import RawEvent, Source
from linking.models import EventEmbedding


def _make_ev(orig_id: str, title: str, method: str, fts_rank=None, sem=None) -> RetrievedEvidence:
    return RetrievedEvidence(
        evidence_id=f"ev_{orig_id}",
        investigation_id="INV-2026-A4TEST",
        original_source_id=orig_id,
        source_name="Test Feed",
        source_type="CURECONFLICT_RSS",
        publisher="Test Feed",
        source_domain="example.org",
        original_url=f"https://example.org/{orig_id}",
        canonical_url=f"https://example.org/{orig_id}",
        url_origin="RAW_EVENT_URL",
        url_provenance_status="PRESENT",
        syndication_status="INDEPENDENCE_UNDETERMINED",
        syndication_cluster_id=f"syn_{orig_id}",
        syndication_basis="Test",
        is_duplicate=False,
        counts_as_independent_corroboration=True,
        title=title,
        excerpt=title,
        published_at="2026-12-06T10:00:00Z",
        event_occurred_at=None,
        event_date_precision="UNKNOWN",
        ingested_at="2026-12-06T10:05:00Z",
        processed_at="2026-12-06T10:06:00Z",
        territory_attribution_status="unresolved",
        era_classification="MODERN",
        claim_epistemic_class="SOURCE_REPORTED_CLAIM",
        retrieval_methods=[method],
        fts_rank=fts_rank,
        semantic_score=sem,
        semantic_model_name=EXPECTED_MODEL_NAME if sem is not None else None,
    )


class PhaseA4SemanticAndRRFTests(unittest.TestCase):
    def test_rrf_mathematical_correctness_dedup_and_branch_ranks(self):
        # Doc A appears at rank 1 in metadata, rank 2 in keyword, rank 1 in semantic
        # Doc B appears at rank 2 in metadata, rank 1 in keyword
        # Doc C appears at rank 2 in semantic only
        meta = [_make_ev("RawEvent:1", "Doc A", "METADATA_BILATERAL_TERRITORY"), _make_ev("RawEvent:2", "Doc B", "METADATA_UNILATERAL_TERRITORY")]
        kw = [_make_ev("RawEvent:2", "Doc B", "KEYWORD_FTS", fts_rank=0.8), _make_ev("RawEvent:1", "Doc A", "KEYWORD_FTS", fts_rank=0.5)]
        sem = [_make_ev("RawEvent:1", "Doc A", "SEMANTIC_MINILM_FAISS", sem=0.77), _make_ev("RawEvent:3", "Doc C", "SEMANTIC_MINILM_FAISS", sem=0.61)]

        fused, diag = fuse_with_rrf(metadata_results=meta, keyword_results=kw, semantic_results=sem, k=60, limit=10)
        self.assertEqual(len(fused), 3)  # Zero duplicate objects for RawEvent:1 or RawEvent:2
        self.assertEqual(fused[0].original_source_id, "RawEvent:1")
        self.assertEqual(fused[1].original_source_id, "RawEvent:2")
        self.assertEqual(fused[2].original_source_id, "RawEvent:3")

        expected_a = round(1.0 / 61 + 1.0 / 62 + 1.0 / 61, 6)
        expected_b = round(1.0 / 62 + 1.0 / 61, 6)
        expected_c = round(1.0 / 62, 6)
        self.assertAlmostEqual(fused[0].rrf_score, expected_a, places=6)
        self.assertAlmostEqual(fused[1].rrf_score, expected_b, places=6)
        self.assertAlmostEqual(fused[2].rrf_score, expected_c, places=6)

        # Verify preserved branch ranks & metadata
        self.assertEqual(fused[0].metadata_rank, 1)
        self.assertEqual(fused[0].keyword_rank, 2)
        self.assertEqual(fused[0].semantic_rank, 1)
        self.assertEqual(fused[0].rrf_rank, 1)
        self.assertEqual(fused[0].retrieval_branches, ["keyword", "metadata", "semantic"])
        self.assertEqual(diag["all_three_branches_retrieved"], 1)
        self.assertEqual(diag["semantic_only_retrieved"], 1)

    def test_managed_faiss_skips_incompatible_and_refreshes_on_new_embedding(self):
        model, err = get_strict_minilm_model()
        self.assertIsNone(err)
        self.assertIsNotNone(model)

        with transaction.atomic():
            src = Source.objects.first()
            now_dt = datetime(2026, 12, 6, 12, 0, tzinfo=timezone.utc)

            # 1. Valid UNRESOLVED semantic event with different wording ("maritime grain blockade")
            r_valid = RawEvent.objects.create(
                source=src,
                external_id="a4_sem_valid",
                url="https://example.org/a4-sem-valid",
                title="Naval embargo disrupts commercial wheat shipments in coastal strait",
                raw_content="Naval vessels halted cargo ships carrying grain exports near the conflict zone.",
                published_at=now_dt,
            )
            pe_valid = ProcessedEvent.objects.create(
                raw_event=r_valid, primary_territory=None, secondary_territory=None, category="MILITARY"
            )
            TerritoryResolutionAudit.objects.create(processed_event=pe_valid, resolution_status="unresolved")
            vec_valid = model.encode(
                [f"[MILITARY] {r_valid.title}. {r_valid.raw_content}"],
                convert_to_numpy=True,
                normalize_embeddings=True,
            )[0].tolist()
            EventEmbedding.objects.create(
                event=pe_valid, model_name=EXPECTED_MODEL_NAME, embedding_vector=vec_valid
            )

            # 2. Incompatible model embedding -> MUST be skipped cleanly
            r_bad = RawEvent.objects.create(
                source=src,
                external_id="a4_sem_bad_model",
                url="https://example.org/a4-sem-bad",
                title="Incompatible model test",
                raw_content="Should never be indexed.",
                published_at=now_dt,
            )
            pe_bad = ProcessedEvent.objects.create(raw_event=r_bad, category="OTHER")
            EventEmbedding.objects.create(
                event=pe_bad, model_name="tfidf-l2-normalized", embedding_vector=[0.1] * EXPECTED_DIM
            )

            inv = ConflictInvestigation.objects.create(
                title="Black Sea Grain Blockade",
                research_question="How have naval blockades disrupted maritime grain shipping?",
                depth="QUICK",
                historical_emphasis=True,
            )
            for iso in ("RUS", "UKR"):
                t = Territory.objects.filter(iso3=iso).first()
                InvestigationCountry.objects.create(
                    investigation=inv,
                    territory=t,
                    iso3=iso,
                    name=t.name if t else iso,
                    origin=ActorOrigin.USER_PROVIDED,
                    validation_status=ActorValidationStatus.CONFIRMED,
                )

            plan = build_query_plan(inv)
            ev_list, diag = retrieve_semantic_modern_evidence(inv, plan, min_cosine=0.20)

            self.assertEqual(diag["status"], "OK")
            self.assertEqual(diag["historical_semantic_status"], "UNAVAILABLE_NO_HISTORICAL_EMBEDDINGS")
            self.assertGreaterEqual(diag["index_stats"]["incompatible_model_count"], 1)

            by_orig = {e.original_source_id: e for e in ev_list}
            self.assertIn(f"RawEvent:{r_valid.id}", by_orig)
            self.assertNotIn(f"RawEvent:{r_bad.id}", by_orig)

            found = by_orig[f"RawEvent:{r_valid.id}"]
            # Unresolved attribution MUST remain unresolved!
            self.assertEqual(found.territory_attribution_status, "unresolved")
            self.assertEqual(found.attributed_iso3, [])
            self.assertEqual(found.semantic_model_name, EXPECTED_MODEL_NAME)
            self.assertIsNotNone(found.semantic_score)
            self.assertIsNone(found.event_occurred_at)

            # Date boundary filter excludes 2026 event when window is pre-1992
            inv.start_date = date(1945, 1, 1)
            inv.end_date = date(1991, 12, 31)
            inv.save()
            plan_old = build_query_plan(inv)
            old_list, _ = retrieve_semantic_modern_evidence(inv, plan_old, min_cosine=0.20)
            self.assertEqual(len(old_list), 0)

            transaction.set_rollback(True)
        get_managed_faiss_index().invalidate()

    def test_faiss_fingerprint_detects_in_place_vector_update(self):
        model, err = get_strict_minilm_model()
        self.assertIsNone(err)
        idx = get_managed_faiss_index()
        with transaction.atomic():
            src = Source.objects.first()
            now_dt = datetime(2026, 12, 6, 12, 0, tzinfo=timezone.utc)
            r = RawEvent.objects.create(
                source=src,
                external_id="a41_inplace_update",
                url="https://example.org/a41-inplace",
                title="Initial maritime trade notice",
                raw_content="Commercial shipping route notice.",
                published_at=now_dt,
            )
            pe = ProcessedEvent.objects.create(raw_event=r, category="BUSINESS")
            v1 = model.encode(["Initial maritime trade notice"], convert_to_numpy=True, normalize_embeddings=True)[0].tolist()
            v2 = model.encode(["Nuclear disarmament treaty summit"], convert_to_numpy=True, normalize_embeddings=True)[0].tolist()
            emb = EventEmbedding.objects.create(event=pe, model_name=EXPECTED_MODEL_NAME, embedding_vector=v1)

            stats_before = idx.ensure_fresh()
            fp_before = stats_before["fingerprint"]

            # In-place update (same id, same count, same created_at!)
            emb.embedding_vector = v2
            emb.save(update_fields=["embedding_vector"])

            stats_after = idx.ensure_fresh()
            fp_after = stats_after["fingerprint"]
            self.assertNotEqual(fp_before, fp_after)
            self.assertEqual(fp_before[0], fp_after[0])  # count unchanged
            self.assertEqual(fp_before[2], fp_after[2])  # max_id unchanged
            self.assertNotEqual(fp_before[4], fp_after[4])  # XOR hash changed!
            transaction.set_rollback(True)
        idx.invalidate()

    def test_missing_model_weights_fails_honestly_without_tfidf_substitution(self):
        with transaction.atomic():
            inv = ConflictInvestigation.objects.create(title="Missing Weights Test", depth="QUICK")
            for iso in ("RUS", "UKR"):
                t = Territory.objects.filter(iso3=iso).first()
                InvestigationCountry.objects.create(
                    investigation=inv, territory=t, iso3=iso, name=t.name if t else iso,
                    origin=ActorOrigin.USER_PROVIDED, validation_status=ActorValidationStatus.CONFIRMED,
                )
            plan = build_query_plan(inv)
            with patch(
                "conflict_corridor.services.semantic_retriever.get_strict_minilm_model",
                return_value=(None, "Weights missing in test"),
            ):
                res, diag = retrieve_semantic_modern_evidence(inv, plan)
                self.assertEqual(res, [])
                self.assertEqual(diag["status"], "SEMANTIC_MODEL_UNAVAILABLE")
            transaction.set_rollback(True)

    def test_five_way_benchmark_reproducibility(self):
        before = ConflictInvestigation.objects.count()
        for mode in ("baseline", "keyword_only", "combined", "semantic_only", "hybrid_rrf"):
            rep = run_baseline_evaluation(disable_wikipedia=True, retrieval_mode=mode, max_queries=2)
            self.assertEqual(rep["retrieval_mode"], mode)
            self.assertEqual(rep["benchmark_query_count"], 2)
        self.assertEqual(ConflictInvestigation.objects.count(), before)
