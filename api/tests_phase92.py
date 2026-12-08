import json
from datetime import datetime, timedelta, timezone as dt_tz
from django.test import Client, SimpleTestCase
from entities.models import Territory, TerritoryPair
from events.models import ProcessedEvent
from ingestion.models import RawEvent, Source
from prediction.evaluation import (
    base_rate_baseline_predict,
    chronological_expanding_splits,
    compute_classification_and_calibration_metrics,
    evaluate_samples_walk_forward,
    logistic_regression_baseline_predict,
    persistence_baseline_predict,
    run_pair_evaluation,
    run_territory_evaluation,
)
from prediction.features import (
    compute_escalation_proxy_label,
    extract_pair_window_features,
    extract_territory_features,
)


class Phase92EvaluationFrameworkTests(SimpleTestCase):
    """Phase 9.2: Feature extraction, chronological splits, purge buffer, baselines, calibration, and zero-eligibility."""

    databases = {"default"}

    def setUp(self):
        self.client = Client(HTTP_HOST="localhost")

    def test_future_data_exclusion_and_missing_vs_zero_and_bilateral_separation(self):
        src = Source.objects.first()
        t_fra = Territory.objects.filter(iso3="FRA").first()
        t_deu = Territory.objects.filter(iso3="DEU").first()
        pair, pair_created = TerritoryPair.objects.get_or_create(territory_a=min(t_fra, t_deu, key=lambda t: t.iso3), territory_b=max(t_fra, t_deu, key=lambda t: t.iso3))

        cutoff = datetime(2026, 12, 10, 0, 0, tzinfo=dt_tz.utc)
        # Past partial event (only FRA, no secondary)
        r_past = RawEvent.objects.create(source=src, external_id="P92_PAST", published_at=cutoff - timedelta(days=2), title="Past FRA")
        pe_past = ProcessedEvent.objects.create(raw_event=r_past, primary_territory=t_fra, secondary_territory=None, category="MILITARY", goldstein_score=-4.0, sentiment_score=-0.5)
        # Future bilateral event (at cutoff -> must be EXCLUDED from features, INCLUDED in target)
        r_fut = RawEvent.objects.create(source=src, external_id="P92_FUT", published_at=cutoff + timedelta(days=1), title="Future FRA-DEU")
        pe_fut = ProcessedEvent.objects.create(raw_event=r_fut, primary_territory=t_fra, secondary_territory=t_deu, category="MILITARY", goldstein_score=-5.0, sentiment_score=-0.6)
        r_fut2 = RawEvent.objects.create(source=src, external_id="P92_FUT2", published_at=cutoff + timedelta(days=2), title="Future FRA-DEU 2")
        pe_fut2 = ProcessedEvent.objects.create(raw_event=r_fut2, primary_territory=t_fra, secondary_territory=t_deu, category="MILITARY", goldstein_score=-4.5, sentiment_score=-0.5)

        try:
            events = [pe_past, pe_fut, pe_fut2]
            # Territory features must see ONLY pe_past (future events excluded)
            tf = extract_territory_features(t_fra, cutoff, preloaded_events=events)
            self.assertEqual(tf["window_7d"]["event_count"], 1)

            # Bilateral pair features must NOT turn partial pe_past into bilateral evidence
            pf = extract_pair_window_features(pair, cutoff, preloaded_events=events)
            self.assertEqual(pf["window_7d"]["event_count"], 0)
            self.assertEqual(pf["window_7d"]["observation_status"], "missing_observations")
            self.assertIsNone(pf["window_7d"]["category_proportions"])

            # Target label uses strictly [cutoff, cutoff + 7d) -> sees pe_fut & pe_fut2
            lbl = compute_escalation_proxy_label(events, cutoff, horizon_days=7)
            self.assertEqual(lbl["label"], 1)
            self.assertEqual(lbl["target_event_count"], 2)

            # Empty target window returns label=None (missing_target_observations, NOT 0)
            lbl_empty = compute_escalation_proxy_label(events, cutoff + timedelta(days=20), horizon_days=7)
            self.assertIsNone(lbl_empty["label"])
            self.assertEqual(lbl_empty["status"], "missing_target_observations")
        finally:
            r_past.delete()
            r_fut.delete()
            r_fut2.delete()
            if pair_created:
                pair.delete()

    def test_chronological_splits_purge_buffer_and_insufficient_class_support(self):
        base = datetime(2026, 1, 1, tzinfo=dt_tz.utc)
        samples = [
            {"cutoff_at": base + timedelta(days=i), "x": [float(i), float(i * 2), 0.1 * (i % 3), 0.2, -1.0 * (i % 4), 1.0, 0.2 * (i % 5), -0.1], "y": 1 if (i % 3 == 0) else 0}
            for i in range(30)
        ]
        folds = chronological_expanding_splits(samples, horizon_days=7, min_train_size=8, min_eval_size=4, step_size=4)
        self.assertGreater(len(folds), 0)
        for f in folds:
            max_tr = datetime.fromisoformat(f["max_train_cutoff"])
            ev_st = datetime.fromisoformat(f["eval_start"])
            self.assertGreaterEqual((ev_st - max_tr).days, 7)

        # Inadequate class support (all zeros) -> evaluable=False
        m_bad = compute_classification_and_calibration_metrics([0, 0, 0, 0, 0], [0.1, 0.2, 0.1, 0.3, 0.2])
        self.assertFalse(m_bad["evaluable"])

    def test_baselines_metrics_calibration_and_confidence_intervals(self):
        base = datetime(2026, 1, 1, tzinfo=dt_tz.utc)
        samples = [
            {
                "cutoff_at": base + timedelta(days=i),
                "x": [float(5 + (i % 4)), float(10 + i), 0.2 if i % 2 == 0 else 0.6, 0.3, -1.0 if i % 2 == 0 else -4.0, 1.2, 0.2 if i % 2 == 0 else 0.75, -0.2],
                "y": 0 if i % 2 == 0 else 1,
            }
            for i in range(30)
        ]
        res = evaluate_samples_walk_forward(samples, horizon_days=7, min_train_size=10, min_eval_size=5)
        self.assertEqual(res["eligibility_status"], "eligible")
        f1 = res["folds"][0]
        for bname in ["persistence", "base_rate", "logistic_regression"]:
            self.assertTrue(f1[bname]["evaluable"], f"{bname} not evaluable: {f1[bname]}")
            for mk in ["precision", "recall", "f1", "pr_auc", "brier_score"]:
                self.assertIn(mk, f1[bname]["metrics"])
            self.assertIn("ece", f1[bname]["calibration"])
            self.assertIn("reliability_curve", f1[bname]["calibration"])
            self.assertEqual(len(f1[bname]["confidence_intervals"]["brier_ci_90"]), 2)

    def test_zero_eligibility_and_no_synthetic_fallback_and_api(self):
        # Deterministic controlled <30d territory & pair fixtures (independent of live DB duration)
        Territory.objects.filter(iso3__in=["ZZ2", "ZZ3"]).delete()
        t_a = Territory.objects.create(iso3="ZZ2", iso2="Z2", name="Testland Eval A", region="Test")
        t_b = Territory.objects.create(iso3="ZZ3", iso2="Z3", name="Testland Eval B", region="Test")
        pair = TerritoryPair.objects.create(territory_a=t_a, territory_b=t_b)
        try:
            ev_t = run_territory_evaluation(t_a, horizon_days=7, persist=False)
            self.assertEqual(ev_t["eligibility_status"], "insufficient_data")
            self.assertEqual(ev_t["baseline_type"], "none")
            self.assertFalse(ev_t["limitations_and_provenance"]["synthetic_used"])

            ev_p = run_pair_evaluation(pair, horizon_days=7, persist=False)
            self.assertEqual(ev_p["eligibility_status"], "insufficient_data")

            r = self.client.get("/api/prediction/evaluation-status/")
            self.assertEqual(r.status_code, 200)
            d = json.loads(r.content)
            self.assertIsInstance(d["experimental_evaluation"]["eligible_territories_count"], int)
            self.assertGreaterEqual(d["experimental_evaluation"]["eligible_territories_count"], 0)
            self.assertIsInstance(d["experimental_evaluation"]["eligible_pairs_count"], int)
            self.assertGreaterEqual(d["experimental_evaluation"]["eligible_pairs_count"], 0)
            self.assertEqual(d["production_forecasts"]["status"], "insufficient_data")
            self.assertFalse(d["production_forecasts"]["synthetic_scoring_enabled"])
        finally:
            pair.delete()
            t_b.delete()
            t_a.delete()
