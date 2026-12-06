import json
from datetime import timedelta
from django.core.exceptions import ValidationError
from django.db import DatabaseError, connection
from django.test import Client, SimpleTestCase
from django.utils import timezone

from prediction.models import ForecastEvaluationRun, ForecastModelVersion
from prediction.pipeline import EXPECTED_FEATURE_SCHEMA
from prediction.promotion import evaluate_promotion_readiness
from prediction.registry import register_model_version, transition_model_lifecycle


class Phase93A1RegistryHardeningTests(SimpleTestCase):
    """Phase 9.3A.1: ORM & DB immutability, forged approval defense, rejection semantics, strict bilateral counts."""

    databases = {"default"}

    def setUp(self):
        self.client = Client(HTTP_HOST="localhost")

    def test_orm_and_db_trigger_immutability_and_direct_lifecycle_block(self):
        mv = register_model_version(
            model_id="TEST_HARD_001",
            model_family="escalation",
            algorithm="logistic_regression",
            version="0.0.1-hard",
            target_type="territory",
            target_definition="7d negative-Goldstein proxy",
            feature_schema=EXPECTED_FEATURE_SCHEMA,
            limitations="Hardening test.",
        )
        try:
            # 1. QuerySet.update() blocked for immutable fields & lifecycle_status
            with self.assertRaises(ValidationError):
                ForecastModelVersion.objects.filter(pk=mv.pk).update(algorithm="xgboost")
            with self.assertRaises(ValidationError):
                ForecastModelVersion.objects.filter(pk=mv.pk).update(lifecycle_status="APPROVED")

            # 2. bulk_update() blocked
            mv.algorithm = "xgboost"
            with self.assertRaises(ValidationError):
                ForecastModelVersion.objects.bulk_update([mv], ["algorithm"])
            mv.refresh_from_db()

            # 3. bulk_create() blocked for APPROVED or synthetic
            with self.assertRaises(ValidationError):
                ForecastModelVersion.objects.bulk_create([
                    ForecastModelVersion(
                        model_id="TEST_BULK_APP",
                        model_family="escalation",
                        algorithm="logistic_regression",
                        version="0.0.1-bulk",
                        target_type="territory",
                        target_definition="bulk",
                        feature_schema=EXPECTED_FEATURE_SCHEMA,
                        lifecycle_status="APPROVED",
                    )
                ])

            # 4. Direct lifecycle_status modification via save() blocked
            mv.lifecycle_status = "APPROVED"
            with self.assertRaises(ValidationError):
                mv.save()
            mv.refresh_from_db()

            # 5. Raw SQL UPDATE bypassing ORM is ALSO blocked by PostgreSQL trigger
            with self.assertRaises(DatabaseError):
                with connection.cursor() as cur:
                    cur.execute(
                        "UPDATE prediction_forecastmodelversion SET algorithm = 'hacked' WHERE id = %s",
                        [mv.pk],
                    )
        finally:
            mv.delete()

    def test_forged_approval_rejected_and_approved_model_locked(self):
        mv = register_model_version(
            model_id="TEST_HARD_002",
            model_family="escalation",
            algorithm="logistic_regression",
            version="0.0.2-hard",
            target_type="territory",
            target_definition="7d negative-Goldstein proxy",
            feature_schema=EXPECTED_FEATURE_SCHEMA,
            limitations="Forged approval test.",
        )
        ev_elig = ForecastEvaluationRun.objects.create(
            evaluation_id="TEST_EVAL_HARD_ELIG",
            scope_type="territory",
            scope_identifier="USA",
            dataset_cutoff_at=timezone.now(),
            observation_count=25,
            active_observation_days=35,
            eligibility_status="eligible",
            is_empirical=True,
        )
        try:
            transition_model_lifecycle(mv, "DEVELOPMENT", "Dev", actor="test")
            transition_model_lifecycle(mv, "EVALUATED", "Eval", actor="test")

            # Forged approval attempt with manual_approved=True MUST fail server-side check when provenance/baselines missing
            with self.assertRaises(ValidationError):
                transition_model_lifecycle(mv, "APPROVED", "Forged", actor="test", manual_approved=True)

            # Populate complete valid empirical metadata & evaluation
            mv.evaluation_run = ev_elig
            mv.training_dataset_cutoff = timezone.now()
            mv.positive_sample_count = 10
            mv.negative_sample_count = 10
            mv.baseline_comparison = {"persistence": {"brier_score": 0.25}, "base_rate": {"brier_score": 0.24}}
            mv.calibration_info = {"ece": 0.04, "reliability_curve": [{"bin": "0.0-0.2", "count": 5}]}
            mv.uncertainty_info = {"brier_ci_90": [0.15, 0.30]}
            mv.save()

            # Without manual_approved=True -> AWAITING_MANUAL_APPROVAL
            res_wait = evaluate_promotion_readiness(mv, manual_approved=False, actor="test")
            self.assertFalse(res_wait["approved"])
            self.assertEqual(res_wait["outcome"], "AWAITING_MANUAL_APPROVAL")

            # With manual_approved=True & full server-side verification -> APPROVED
            res_ok = evaluate_promotion_readiness(mv, manual_approved=True, actor="test")
            self.assertTrue(res_ok["approved"])
            self.assertEqual(mv.lifecycle_status, "APPROVED")

            # Approved model metadata cannot be modified via ORM or raw SQL
            mv.limitations = "Tampered"
            with self.assertRaises(ValidationError):
                mv.save()
            mv.refresh_from_db()
            with self.assertRaises(ValidationError):
                ForecastModelVersion.objects.filter(pk=mv.pk).update(limitations="Tampered")

            # Retirement IS permitted
            transition_model_lifecycle(mv, "RETIRED", "Test cleanup retirement", actor="test")
            self.assertEqual(mv.lifecycle_status, "RETIRED")
        finally:
            mv.delete()
            ev_elig.delete()

    def test_insufficient_data_vs_failed_evaluation_and_strict_bilateral_count(self):
        # Failed (unevaluable) evaluation -> REJECTED
        mv = register_model_version(
            model_id="TEST_HARD_003",
            model_family="escalation",
            algorithm="logistic_regression",
            version="0.0.3-hard",
            target_type="territory",
            target_definition="7d negative-Goldstein proxy",
            feature_schema=EXPECTED_FEATURE_SCHEMA,
            limitations="Unevaluable test.",
        )
        ev_bad = ForecastEvaluationRun.objects.create(
            evaluation_id="TEST_EVAL_HARD_UNEVAL",
            scope_type="territory",
            scope_identifier="USA",
            dataset_cutoff_at=timezone.now(),
            observation_count=25,
            active_observation_days=35,
            eligibility_status="unevaluable",
            insufficient_data_reason="All folds single-class.",
            is_empirical=True,
        )
        try:
            mv.evaluation_run = ev_bad
            mv.positive_sample_count = 10
            mv.negative_sample_count = 10
            mv.save()
            res = evaluate_promotion_readiness(mv, manual_approved=True, actor="test")
            self.assertFalse(res["approved"])
            self.assertEqual(res["outcome"], "REJECTED")
            self.assertEqual(mv.lifecycle_status, "REJECTED")
        finally:
            mv.delete()
            ev_bad.delete()

        # Strict bilateral count excludes self-loops (at least 207 strict bilateral, >= 30 in 4 pairs)
        r = self.client.get("/api/prediction/evaluation-status/")
        self.assertEqual(r.status_code, 200)
        d = json.loads(r.content)
        self.assertGreaterEqual(d["track_b_modern_observed"]["bilateral_resolved_count"], 207)
        self.assertGreaterEqual(d["track_b_modern_observed"]["pair_tracked_bilateral_count"], 30)
