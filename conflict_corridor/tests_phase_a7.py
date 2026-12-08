"""
Phase A7 — Human Evaluation, Benchmarking, Disagreement, Adjudication & Calibration-Guard Tests.

Verifies:
- Immutable versioned human annotations & rationale enforcement
- Multi-reviewer agreement/disagreement detection & explicit adjudication
- Exact Cohen's kappa, Fleiss' kappa, and single-reviewer IAA refusal
- 12-dimension coverage audit & None/UNLABELLED_AWAITING_HUMAN_REVIEW on unlabelled data
- Explicit numerator/denominator/population reporting & false-verified safety rates
- Leakage-free DEV/VALIDATION/HELD_OUT_TEST split isolation (syndication & event groups)
- Calibration guard blocking calibration with insufficient human labels
- Reversible CalibrationSnapshot rollback
- Strict investigation isolation & A5/A6 compatibility
"""
from __future__ import annotations

import json
import unittest
from datetime import datetime, timezone

from django.test import Client

from conflict_corridor.evaluation.a7_evaluator import (
    build_annotation_coverage_audit,
    build_investigation_evaluation_report,
    compute_dimension_metrics,
    compute_false_verified_safety_metrics,
)
from conflict_corridor.evaluation.agreement import (
    compute_agreement_summary,
    compute_cohens_kappa,
    compute_fleiss_kappa,
)
from conflict_corridor.evaluation.metrics import compute_query_metrics
from conflict_corridor.evaluation.split_manager import (
    DEFAULT_VERIFICATION_CONFIG,
    MIN_CALIBRATION_HUMAN_SAMPLES,
    assign_leakage_free_splits,
    evaluate_calibration_readiness,
    rollback_calibration_snapshot,
    validate_split_isolation,
)
from conflict_corridor.models import (
    ActorCandidate,
    ActorRelevanceCategory,
    AdjudicationStatus,
    BenchmarkSplit,
    CalibrationSnapshot,
    CandidateEntityType,
    ClaimVerificationStatus,
    ConflictInvestigation,
    EvaluationDimension,
    EvaluationOutcome,
    EvidenceOrigin,
    EvidenceRecord,
    HumanEvaluationAnnotation,
    IdentityResolutionStatus,
    InvestigationClaim,
    RelationshipVerificationStatus,
    VerifiedRelationshipCandidate,
)


class PhaseA7EvaluationFrameworkTests(unittest.TestCase):
    def setUp(self):
        self.client = Client()
        self.inv = ConflictInvestigation.objects.create(
            title="Phase A7 Evaluation Test Investigation",
            depth="QUICK",
        )
        self.other_inv = ConflictInvestigation.objects.create(
            title="Phase A7 Other Investigation",
            depth="QUICK",
        )
        self.ev = EvidenceRecord.objects.create(
            investigation=self.inv,
            evidence_key="ev_a7_1",
            original_source_id="src_a7_1",
            original_source_type="CURECONFLICT_RSS",
            evidence_origin=EvidenceOrigin.MODERN_EVENT,
            source_title="Test evidence record",
            excerpt="Country A signed a security pact with Country B.",
            era_classification="MODERN",
            syndication_cluster_id="cluster_alpha",
            published_at=datetime(2025, 2, 1, tzinfo=timezone.utc),
        )
        self.claim = InvestigationClaim.objects.create(
            investigation=self.inv,
            claim_key="clm_a7_1",
            subject="Country A",
            predicate="engaged in negotiations",
            object_entity="Country B",
            claim_text="Country A signed a security pact with Country B.",
            verification_status=ClaimVerificationStatus.SUPPORTED,
            era_classification="MODERN",
            primary_evidence=self.ev,
        )
        self.actor_a = ActorCandidate.objects.create(
            investigation=self.inv,
            candidate_key="act_a7_a",
            original_name="Country A",
            normalized_name="Country A",
            entity_type=CandidateEntityType.COUNTRY,
            resolution_status=IdentityResolutionStatus.EXACT_MATCH,
            relevance_category=ActorRelevanceCategory.CORE_PARTICIPANT,
        )
        self.actor_b = ActorCandidate.objects.create(
            investigation=self.inv,
            candidate_key="act_a7_b",
            original_name="Country B",
            normalized_name="Country B",
            entity_type=CandidateEntityType.COUNTRY,
            resolution_status=IdentityResolutionStatus.EXACT_MATCH,
            relevance_category=ActorRelevanceCategory.CORE_PARTICIPANT,
        )
        self.rel = VerifiedRelationshipCandidate.objects.create(
            investigation=self.inv,
            rel_candidate_key="rel_a7_1",
            source_actor=self.actor_a,
            target_actor=self.actor_b,
            original_predicate="engaged in negotiations",
            normalized_relationship_type="DIPLOMATIC_NEGOTIATION",
            claim=self.claim,
            original_claim_text=self.claim.claim_text,
            verification_status=RelationshipVerificationStatus.VERIFIED,
            era_classification="MODERN",
        )
        self.other_claim = InvestigationClaim.objects.create(
            investigation=self.other_inv,
            claim_key="clm_other_1",
            subject="Country C",
            predicate="condemned",
            object_entity="Country D",
            claim_text="Other claim",
            verification_status=ClaimVerificationStatus.UNVERIFIED,
        )

    def tearDown(self):
        CalibrationSnapshot.objects.filter(version_key__startswith="a7_test_").delete()
        self.inv.delete()
        self.other_inv.delete()

    # 1. Annotation persistence & mandatory rationale
    def test_01_annotation_persistence_and_rationale_enforcement(self):
        url = f"/api/conflict-corridor/investigations/{self.inv.investigation_id}/a7-annotations/"
        bad = self.client.post(
            url,
            data=json.dumps({
                "record_type": "claim",
                "record_id": self.claim.id,
                "dimension": EvaluationDimension.CLAIM_VERIFICATION,
                "label": EvaluationOutcome.CORRECT,
                "reviewer_id": "rev_1",
                "rationale": "",
            }),
            content_type="application/json",
        )
        self.assertEqual(bad.status_code, 400)

        ok = self.client.post(
            url,
            data=json.dumps({
                "record_type": "claim",
                "record_id": self.claim.id,
                "dimension": EvaluationDimension.CLAIM_VERIFICATION,
                "label": EvaluationOutcome.CORRECT,
                "specific_label": "SUPPORTED_VALID",
                "reviewer_id": "rev_1",
                "rationale": "Two independent sources confirm the signed pact.",
            }),
            content_type="application/json",
        )
        self.assertEqual(ok.status_code, 201)
        data = ok.json()
        self.assertEqual(data["annotation_version"], 1)
        self.assertEqual(data["adjudication_status"], AdjudicationStatus.PENDING)
        self.assertEqual(HumanEvaluationAnnotation.objects.filter(investigation=self.inv).count(), 1)

    # 2. Immutable annotation history preservation
    def test_02_immutable_annotation_history_preservation(self):
        url = f"/api/conflict-corridor/investigations/{self.inv.investigation_id}/a7-annotations/"
        r1 = self.client.post(
            url,
            data=json.dumps({
                "record_type": "claim",
                "record_id": self.claim.id,
                "dimension": EvaluationDimension.CLAIM_EXTRACTION,
                "label": EvaluationOutcome.PARTIALLY_CORRECT,
                "reviewer_id": "rev_1",
                "rationale": "Initial review notes minor truncation.",
            }),
            content_type="application/json",
        ).json()
        r2 = self.client.post(
            url,
            data=json.dumps({
                "record_type": "claim",
                "record_id": self.claim.id,
                "dimension": EvaluationDimension.CLAIM_EXTRACTION,
                "label": EvaluationOutcome.CORRECT,
                "reviewer_id": "rev_1",
                "rationale": "Re-checked full snippet; extraction is complete.",
                "supersedes_id": r1["id"],
            }),
            content_type="application/json",
        ).json()

        self.assertEqual(r2["annotation_version"], 2)
        self.assertEqual(r2["supersedes_id"], r1["id"])
        rows = list(HumanEvaluationAnnotation.objects.filter(investigation=self.inv).order_by("annotation_version"))
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0].label, EvaluationOutcome.PARTIALLY_CORRECT)
        self.assertEqual(rows[1].label, EvaluationOutcome.CORRECT)

    # 3. Reviewer agreement & disagreement detection
    def test_03_reviewer_agreement_and_disagreement_detection(self):
        url = f"/api/conflict-corridor/investigations/{self.inv.investigation_id}/a7-annotations/"
        self.client.post(
            url,
            data=json.dumps({
                "record_type": "actor",
                "record_id": self.actor_a.id,
                "dimension": EvaluationDimension.ACTOR_RELEVANCE,
                "label": EvaluationOutcome.CORRECT,
                "reviewer_id": "rev_1",
                "rationale": "Direct party to pact.",
            }),
            content_type="application/json",
        )
        r_agree = self.client.post(
            url,
            data=json.dumps({
                "record_type": "actor",
                "record_id": self.actor_a.id,
                "dimension": EvaluationDimension.ACTOR_RELEVANCE,
                "label": EvaluationOutcome.CORRECT,
                "reviewer_id": "rev_2",
                "rationale": "Confirmed direct participant.",
            }),
            content_type="application/json",
        ).json()
        self.assertEqual(r_agree["adjudication_status"], AdjudicationStatus.AGREED)

        self.client.post(
            url,
            data=json.dumps({
                "record_type": "claim",
                "record_id": self.claim.id,
                "dimension": EvaluationDimension.CLAIM_VERIFICATION,
                "label": EvaluationOutcome.CORRECT,
                "reviewer_id": "rev_1",
                "rationale": "Supported by two outlets.",
            }),
            content_type="application/json",
        )
        r_dis = self.client.post(
            url,
            data=json.dumps({
                "record_type": "claim",
                "record_id": self.claim.id,
                "dimension": EvaluationDimension.CLAIM_VERIFICATION,
                "label": EvaluationOutcome.INCORRECT,
                "reviewer_id": "rev_2",
                "rationale": "Outlets share wire origin.",
            }),
            content_type="application/json",
        ).json()
        self.assertEqual(r_dis["adjudication_status"], AdjudicationStatus.DISAGREED)

    # 4. Explicit adjudication preserves prior reviews
    def test_04_explicit_adjudication_preserves_history(self):
        url = f"/api/conflict-corridor/investigations/{self.inv.investigation_id}/a7-annotations/"
        adj_url = f"/api/conflict-corridor/investigations/{self.inv.investigation_id}/a7-annotations/adjudicate/"
        for rev, lbl, rat in [
            ("rev_1", EvaluationOutcome.CORRECT, "Looks verified."),
            ("rev_2", EvaluationOutcome.INCORRECT, "Single wire source."),
        ]:
            self.client.post(
                url,
                data=json.dumps({
                    "record_type": "claim",
                    "record_id": self.claim.id,
                    "dimension": EvaluationDimension.CLAIM_VERIFICATION,
                    "label": lbl,
                    "reviewer_id": rev,
                    "rationale": rat,
                }),
                content_type="application/json",
            )

        res = self.client.post(
            adj_url,
            data=json.dumps({
                "record_type": "claim",
                "record_id": self.claim.id,
                "dimension": EvaluationDimension.CLAIM_VERIFICATION,
                "final_label": EvaluationOutcome.INCORRECT,
                "adjudicated_by": "lead_adjudicator",
                "adjudication_rationale": "Confirmed syndicated wire copy; should be UNVERIFIED.",
            }),
            content_type="application/json",
        )
        self.assertEqual(res.status_code, 201)
        data = res.json()
        self.assertEqual(data["adjudication_status"], AdjudicationStatus.ADJUDICATED)
        self.assertEqual(data["final_label"], EvaluationOutcome.INCORRECT)

        all_rows = list(HumanEvaluationAnnotation.objects.filter(investigation=self.inv).order_by("id"))
        self.assertEqual(len(all_rows), 3)
        self.assertEqual(all_rows[0].label, EvaluationOutcome.CORRECT)
        self.assertEqual(all_rows[1].label, EvaluationOutcome.INCORRECT)
        self.assertFalse(all_rows[2].is_independent_review)

    # 5. Single-reviewer IAA refusal
    def test_05_single_reviewer_iaa_unavailable(self):
        summary = compute_agreement_summary([
            {
                "record_type": "claim",
                "record_id": 1,
                "dimension": EvaluationDimension.CLAIM_VERIFICATION,
                "label": EvaluationOutcome.CORRECT,
                "reviewer_id": "solo_reviewer",
                "is_independent_review": True,
            }
        ])
        self.assertEqual(summary["status"], "UNAVAILABLE_INSUFFICIENT_REVIEWERS")
        self.assertIsNone(summary["cohens_kappa"])
        self.assertIsNone(summary["fleiss_kappa"])
        self.assertIsNone(summary["raw_agreement_rate"])

    # 6. Exact Cohen's kappa
    def test_06_exact_cohens_kappa(self):
        pairs = (
            [("CORRECT", "CORRECT")] * 5
            + [("INCORRECT", "INCORRECT")] * 3
            + [("CORRECT", "INCORRECT"), ("INCORRECT", "CORRECT")]
        )
        kappa = compute_cohens_kappa(pairs)
        self.assertAlmostEqual(kappa, 0.5833, places=4)
        self.assertEqual(compute_cohens_kappa([("A", "A"), ("B", "B")]), 1.0)
        self.assertIsNone(compute_cohens_kappa([("A", "A")]))

    # 7. Exact Fleiss' kappa
    def test_07_exact_fleiss_kappa(self):
        perfect = [
            ["CORRECT", "CORRECT", "CORRECT"],
            ["CORRECT", "CORRECT", "CORRECT"],
            ["INCORRECT", "INCORRECT", "INCORRECT"],
            ["INCORRECT", "INCORRECT", "INCORRECT"],
        ]
        self.assertAlmostEqual(compute_fleiss_kappa(perfect), 1.0, places=4)

        mixed = [
            ["CORRECT", "CORRECT", "CORRECT"],
            ["CORRECT", "INCORRECT", "CORRECT"],
            ["INCORRECT", "INCORRECT", "INCORRECT"],
        ]
        self.assertAlmostEqual(compute_fleiss_kappa(mixed), 0.55, places=4)

    # 8. Calibration guard blocks insufficient samples
    def test_08_calibration_guard_blocks_insufficient_samples(self):
        blocked = evaluate_calibration_readiness(0)
        self.assertFalse(blocked["calibration_allowed"])
        self.assertEqual(blocked["status"], "BLOCKED_INSUFFICIENT_HUMAN_LABELS")
        self.assertEqual(blocked["missing_samples"], MIN_CALIBRATION_HUMAN_SAMPLES)

        partial = evaluate_calibration_readiness(MIN_CALIBRATION_HUMAN_SAMPLES - 1)
        self.assertFalse(partial["calibration_allowed"])
        self.assertEqual(partial["missing_samples"], 1)

        ready = evaluate_calibration_readiness(MIN_CALIBRATION_HUMAN_SAMPLES)
        self.assertTrue(ready["calibration_allowed"])
        self.assertEqual(ready["status"], "READY_FOR_CALIBRATION")

    # 9. Retrieval metrics (P@K, R@K, MRR, nDCG@10)
    def test_09_retrieval_metrics_accuracy(self):
        ranked = ["d1", "d2", "d3", "d4"]
        anns = {
            "d1": {"relevance_label": "IRRELEVANT"},
            "d2": {"relevance_label": "RELEVANT"},
            "d3": {"relevance_label": "MENTIONS_ONLY"},
            "d4": {"relevance_label": "RELEVANT"},
        }
        m = compute_query_metrics(
            ranked, anns, latency_ms=12.5, independent_cluster_count=4, k_values=(2, 4)
        )
        self.assertEqual(m["label_status"], "LABELLED_COMPLETE")
        self.assertAlmostEqual(m["precision_at_k"]["P@2"], 0.5, places=4)
        self.assertAlmostEqual(m["recall_at_k"]["R@2"], 0.5, places=4)
        self.assertAlmostEqual(m["mrr"], 0.5, places=4)
        self.assertGreater(m["ndcg_at_10"], 0.5)

        unlabelled = compute_query_metrics(ranked, {}, latency_ms=5.0, independent_cluster_count=4)
        self.assertEqual(unlabelled["label_status"], "UNLABELLED_AWAITING_HUMAN_REVIEW")
        self.assertIsNone(unlabelled["mrr"])
        self.assertIsNone(unlabelled["ndcg_at_10"])

    # 10. All evaluation dimensions return None + UNLABELLED on zero human labels
    def test_10_unlabelled_dimensions_return_none_never_fabricated(self):
        report = build_investigation_evaluation_report(self.inv)
        self.assertEqual(report["human_review_summary"]["total_annotations"], 0)
        self.assertEqual(report["inter_annotator_agreement"]["status"], "UNAVAILABLE_INSUFFICIENT_REVIEWERS")
        for dim_key, dim_val in report["dimensions"].items():
            self.assertEqual(dim_val["status"], "UNLABELLED_AWAITING_HUMAN_REVIEW", msg=dim_key)
            self.assertIsNone(dim_val["accuracy"], msg=dim_key)
            self.assertIsNone(dim_val["false_positive_rate"], msg=dim_key)
            self.assertEqual(dim_val["denominator"], 0, msg=dim_key)
        self.assertIsNone(report["safety_false_positive_metrics"]["false_supported_claim_rate"]["rate"])
        self.assertIsNone(report["safety_false_positive_metrics"]["false_verified_relationship_rate"]["rate"])

    # 11. Per-dimension metrics with explicit numerator/denominator/population & false-verified safety rates
    def test_11_dimension_metrics_and_false_verified_safety_rates(self):
        anns = [
            {
                "dimension": EvaluationDimension.CLAIM_VERIFICATION,
                "record_id": self.claim.id,
                "label": EvaluationOutcome.INCORRECT,
                "specific_label": "FALSE_SUPPORTED",
            },
            {
                "dimension": EvaluationDimension.RELATIONSHIP_VERIFICATION,
                "record_id": self.rel.id,
                "label": EvaluationOutcome.CORRECT,
                "specific_label": "VERIFIED_VALID",
            },
            {
                "dimension": EvaluationDimension.ACTOR_RELEVANCE,
                "record_id": self.actor_a.id,
                "label": EvaluationOutcome.CORRECT,
            },
            {
                "dimension": EvaluationDimension.ENTITY_RESOLUTION,
                "record_id": self.actor_a.id,
                "label": EvaluationOutcome.CORRECT,
            },
            {
                "dimension": EvaluationDimension.SOURCE_INDEPENDENCE,
                "record_id": self.ev.id,
                "label": EvaluationOutcome.CORRECT,
            },
            {
                "dimension": EvaluationDimension.TEMPORAL_ACCURACY,
                "record_id": self.claim.id,
                "label": EvaluationOutcome.PARTIALLY_CORRECT,
            },
        ]
        m_claim = compute_dimension_metrics(
            anns, dimension=EvaluationDimension.CLAIM_VERIFICATION, population_count=5, split_tag=BenchmarkSplit.DEV
        )
        self.assertEqual(m_claim["correct_numerator"], 0)
        self.assertEqual(m_claim["incorrect_numerator"], 1)
        self.assertEqual(m_claim["denominator"], 1)
        self.assertEqual(m_claim["evaluation_population"], 5)
        self.assertEqual(m_claim["split"], BenchmarkSplit.DEV)
        self.assertEqual(m_claim["false_positive_rate"], 1.0)

        safety = compute_false_verified_safety_metrics(
            [{"id": self.claim.id, "verification_status": ClaimVerificationStatus.SUPPORTED}],
            [{"id": self.rel.id, "verification_status": RelationshipVerificationStatus.VERIFIED}],
            anns,
        )
        self.assertEqual(safety["false_supported_claim_rate"]["numerator"], 1)
        self.assertEqual(safety["false_supported_claim_rate"]["denominator"], 1)
        self.assertEqual(safety["false_supported_claim_rate"]["rate"], 1.0)
        self.assertEqual(safety["false_verified_relationship_rate"]["numerator"], 0)
        self.assertEqual(safety["false_verified_relationship_rate"]["denominator"], 1)
        self.assertEqual(safety["false_verified_relationship_rate"]["rate"], 0.0)

    # 12. Leakage-free split isolation (syndication cluster & event group isolation)
    def test_12_leakage_free_split_isolation(self):
        items = [
            {"item_key": f"k_{i}", "era_classification": "MODERN", "syndication_cluster_key": "wire_reuters_1", "event_group_key": "ev_1"}
            for i in range(5)
        ] + [
            {"item_key": f"h_{i}", "era_classification": "HISTORICAL", "syndication_cluster_key": "", "event_group_key": "hist_ev_1962"}
            for i in range(4)
        ] + [
            {"item_key": f"m_{i}", "era_classification": "MODERN", "syndication_cluster_key": f"cl_{i}", "event_group_key": f"ev_{i}"}
            for i in range(20)
        ]
        assignments = assign_leakage_free_splits(items)
        for it in items:
            it["split"] = assignments[it["item_key"]]

        wire_splits = {assignments[f"k_{i}"] for i in range(5)}
        self.assertEqual(len(wire_splits), 1)
        hist_splits = {assignments[f"h_{i}"] for i in range(4)}
        self.assertEqual(len(hist_splits), 1)

        iso = validate_split_isolation(items)
        self.assertTrue(iso["isolated"])
        self.assertEqual(iso["leaked_syndication_clusters"], [])
        self.assertEqual(iso["leaked_event_groups"], [])

        items[0]["split"] = BenchmarkSplit.HELD_OUT_TEST if items[1]["split"] != BenchmarkSplit.HELD_OUT_TEST else BenchmarkSplit.DEV
        iso_bad = validate_split_isolation(items)
        self.assertFalse(iso_bad["isolated"])
        self.assertIn("wire_reuters_1", iso_bad["leaked_syndication_clusters"])

    # 13. Reversible CalibrationSnapshot rollback
    def test_13_calibration_snapshot_rollback(self):
        v1 = CalibrationSnapshot.objects.create(
            version_key="a7_test_baseline_v1",
            config_payload=DEFAULT_VERIFICATION_CONFIG,
            is_active=True,
            human_sample_count=0,
        )
        v2 = CalibrationSnapshot.objects.create(
            version_key="a7_test_candidate_v2",
            config_payload={**DEFAULT_VERIFICATION_CONFIG, "rrf_k": 45},
            is_active=True,
            human_sample_count=40,
        )
        v1.is_active = False
        v1.save(update_fields=["is_active"])

        restored = rollback_calibration_snapshot("a7_test_baseline_v1")
        v2.refresh_from_db()
        self.assertTrue(restored.is_active)
        self.assertFalse(v2.is_active)
        self.assertEqual(restored.rollback_from_id, v2.id)

    # 14. Strict investigation isolation (404 across investigations)
    def test_14_investigation_isolation_enforced(self):
        url = f"/api/conflict-corridor/investigations/{self.inv.investigation_id}/a7-annotations/"
        res = self.client.post(
            url,
            data=json.dumps({
                "record_type": "claim",
                "record_id": self.other_claim.id,
                "dimension": EvaluationDimension.CLAIM_VERIFICATION,
                "label": EvaluationOutcome.CORRECT,
                "reviewer_id": "rev_1",
                "rationale": "Cross-investigation attempt.",
            }),
            content_type="application/json",
        )
        self.assertEqual(res.status_code, 404)

    # 15. Coverage audit & investigation A7 evaluation endpoints
    def test_15_coverage_and_a7_evaluation_endpoints(self):
        cov_res = self.client.get("/api/conflict-corridor/evaluation/coverage/")
        self.assertEqual(cov_res.status_code, 200)
        cov = cov_res.json()
        self.assertEqual(len(cov["dimensions"]), 12)
        self.assertFalse(cov["calibration_readiness"]["calibration_allowed"])

        eval_res = self.client.get(
            f"/api/conflict-corridor/investigations/{self.inv.investigation_id}/a7-evaluation/"
        )
        self.assertEqual(eval_res.status_code, 200)
        ev_data = eval_res.json()
        self.assertEqual(ev_data["investigation_id"], self.inv.investigation_id)
        self.assertEqual(ev_data["automated_candidate_counts"]["claims"], 1)
        self.assertIn("safety_false_positive_metrics", ev_data)
