import json
from datetime import timedelta
from django.core.exceptions import ValidationError
from django.db import IntegrityError
from django.test import Client, SimpleTestCase
from django.utils import timezone

from entities.models import Territory, TerritoryPair
from prediction.models import ForecastEvaluationRun, ForecastModelVersion, ModelLifecycleAudit
from prediction.pipeline import EXPECTED_FEATURE_SCHEMA, validate_and_prepare_training_run
from prediction.promotion import evaluate_promotion_readiness
from prediction.registry import get_approved_model, register_model_version, transition_model_lifecycle


class Phase93AForecastingInfrastructureTests(SimpleTestCase):
    """Phase 9.3A: Model registry, controlled training gates, promotion criteria, and API safeguards."""

    databases = {"default"}

    def setUp(self):
        self.client = Client(HTTP_HOST="localhost")

    def test_registry_immutability_uniqueness_and_lifecycle_audit(self):
        mv = register_model_version(
            model_id="TEST_REG_001",
            model_family="escalation",
            algorithm="logistic_regression",
            version="0.0.1-test",
            target_type="territory",
            target_definition="7d negative-Goldstein proxy",
            feature_schema=EXPECTED_FEATURE_SCHEMA,
            limitations="Test registry entry only.",
            actor="test_suite",
        )
        try:
            self.assertEqual(mv.lifecycle_status, "REGISTERED")
            self.assertEqual(mv.lifecycle_audits.count(), 1)

            # Version uniqueness enforced
            with self.assertRaises(IntegrityError):
                ForecastModelVersion.objects.create(
                    model_id="TEST_REG_002",
                    model_family="escalation",
                    algorithm="logistic_regression",
                    version="0.0.1-test",
                    target_type="territory",
                    target_definition="duplicate",
                    feature_schema=EXPECTED_FEATURE_SCHEMA,
                )

            # Immutable specification fields cannot be changed after registration
            mv.algorithm = "xgboost"
            with self.assertRaises(ValidationError):
                mv.save()
            mv.refresh_from_db()

            # Synthetic models cannot be registered as empirical
            with self.assertRaises(ValidationError):
                register_model_version(
                    model_id="TEST_SYNTH_001",
                    model_family="escalation",
                    algorithm="xgboost",
                    version="0.0.1-synth",
                    target_type="territory",
                    target_definition="synthetic",
                    feature_schema=EXPECTED_FEATURE_SCHEMA,
                    is_empirical=False,
                )

            # Cannot auto-approve without server-side verification & manual_approved=True
            transition_model_lifecycle(mv, "DEVELOPMENT", "Dev transition", actor="test")
            transition_model_lifecycle(mv, "EVALUATED", "Evaluated transition", actor="test")
            with self.assertRaises(ValidationError):
                transition_model_lifecycle(mv, "APPROVED", "Direct bypass", actor="test", manual_approved=False)

            self.assertEqual(mv.lifecycle_audits.count(), 3)
        finally:
            mv.delete()

    def test_controlled_training_pipeline_gates(self):
        # 1. Synthetic data rejected
        with self.assertRaises(RuntimeError):
            validate_and_prepare_training_run(
                target_type="territory",
                identifier="USA",
                use_synthetic=True,
            )

        # 2. Temporal leakage (future cutoff) rejected
        res_fut = validate_and_prepare_training_run(
            target_type="territory",
            identifier="USA",
            dataset_cutoff_at=timezone.now() + timedelta(days=5),
        )
        self.assertEqual(res_fut["status"], "TEMPORAL_LEAKAGE_REJECTED")
        self.assertFalse(res_fut["ready"])

        # 3. Feature schema mismatch rejected
        res_sch = validate_and_prepare_training_run(
            target_type="territory",
            identifier="USA",
            feature_schema=[{"name": "wrong_col", "type": "float"}],
        )
        self.assertEqual(res_sch["status"], "SCHEMA_MISMATCH")
        self.assertFalse(res_sch["ready"])

        # 4. Controlled <30d territory & pair fail eligibility gate -> INSUFFICIENT_DATA
        Territory.objects.filter(iso3__in=["ZZ4", "ZZ5"]).delete()
        t_a = Territory.objects.create(iso3="ZZ4", iso2="Z4", name="Testland Gate A", region="Test")
        t_b = Territory.objects.create(iso3="ZZ5", iso2="Z5", name="Testland Gate B", region="Test")
        pair = TerritoryPair.objects.create(territory_a=t_a, territory_b=t_b)
        try:
            res_t = validate_and_prepare_training_run(target_type="territory", identifier="ZZ4")
            self.assertEqual(res_t["status"], "INSUFFICIENT_DATA")
            self.assertFalse(res_t["ready"])
            self.assertGreater(len(res_t["reasons"]), 0)

            res_pair = validate_and_prepare_training_run(target_type="territory_pair", identifier="ZZ4-ZZ5")
            self.assertEqual(res_pair["status"], "INSUFFICIENT_DATA")
            self.assertFalse(res_pair["ready"])
        finally:
            pair.delete()
            t_b.delete()
            t_a.delete()

    def test_promotion_rejection_and_manual_approval_requirement(self):
        mv = register_model_version(
            model_id="TEST_PROMO_001",
            model_family="escalation",
            algorithm="logistic_regression",
            version="0.0.2-test",
            target_type="territory_pair",
            target_definition="7d negative-Goldstein proxy",
            feature_schema=EXPECTED_FEATURE_SCHEMA,
            limitations="Incomplete provenance test.",
        )
        ev = ForecastEvaluationRun.objects.create(
            evaluation_id="TEST_EVAL_PROMO_001",
            scope_type="territory_pair",
            scope_identifier="ISR-PSE",
            dataset_cutoff_at=timezone.now(),
            observation_count=16,
            active_observation_days=5,
            eligibility_status="insufficient_data",
            insufficient_data_reason="Below 30d/20ev gate.",
        )
        try:
            mv.evaluation_run = ev
            mv.save(update_fields=["evaluation_run"])

            # Insufficient-data candidate stays non-terminal EVALUATION_PENDING (not permanently REJECTED)
            promo = evaluate_promotion_readiness(mv, manual_approved=True, actor="test")
            self.assertFalse(promo["approved"])
            self.assertEqual(promo["outcome"], "INSUFFICIENT_DATA")
            self.assertEqual(promo["lifecycle_status"], "EVALUATION_PENDING")
            self.assertGreater(len(promo["reasons"]), 0)
            self.assertIsNone(get_approved_model())
        finally:
            mv.delete()
            ev.delete()

    def test_forecast_safeguard_and_evaluation_status_apis(self):
        r = self.client.get("/api/prediction/forecast/?target_type=territory_pair&identifier=ISR-PSE")
        self.assertEqual(r.status_code, 200)
        d = json.loads(r.content)
        self.assertEqual(d["forecast_status"], "INSUFFICIENT_DATA")
        self.assertIsNone(d["model_id"])
        self.assertNotIn("risk_probability", d)
        self.assertGreater(len(d["insufficient_data_reasons"]), 0)

        r_st = self.client.get("/api/prediction/evaluation-status/")
        self.assertEqual(r_st.status_code, 200)
        ds = json.loads(r_st.content)
        self.assertEqual(ds["model_registry"]["approved_count"], 0)
        self.assertEqual(ds["production_forecasts"]["status"].upper(), "INSUFFICIENT_DATA")
        self.assertFalse(ds["production_forecasts"]["synthetic_scoring_enabled"])
