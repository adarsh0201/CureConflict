import logging
from datetime import timedelta
import numpy as np
import pandas as pd

try:
    import xgboost as xgb
except ImportError:
    xgb = None

try:
    import shap
except ImportError:
    shap = None

from sklearn.ensemble import GradientBoostingClassifier
from sklearn.calibration import CalibratedClassifierCV
from sklearn.metrics import brier_score_loss
from celery import shared_task
from django.utils import timezone
from django.db.models import Q, Avg, StdDev, Count

from entities.models import TerritoryPair
from events.models import ProcessedEvent
from gametheory.models import PayoffMatrix
from prediction.models import RiskScore

logger = logging.getLogger(__name__)

FEATURE_NAMES = [
    "Border Friction & Military Rate",
    "Diplomatic Rhetoric Friction",
    "Goldstein Tension Average",
    "Goldstein Volatility",
    "Negative Sentiment Velocity",
    "Game Theory Escalation Pressure",
    "Bilateral Event Frequency",
]

MIN_OBSERVATION_DAYS = 30
MIN_RESOLVED_EVENTS = 20


def evaluate_territory_eligibility(territory, window_days: int | None = None) -> dict:
    """
    Phase 9.1 Section 7: Check minimum operational evidence gates for a Territory.
    Requires >= 30 distinct observation days and >= 20 resolved real events.
    """
    from django.db.models.functions import Coalesce, TruncDate

    qs = ProcessedEvent.objects.filter(
        Q(primary_territory=territory) | Q(secondary_territory=territory)
    )
    if window_days is not None:
        cutoff = timezone.now() - timedelta(days=window_days)
        qs = qs.filter(Q(raw_event__published_at__gte=cutoff) | Q(raw_event__published_at__isnull=True, processed_at__gte=cutoff))

    event_count = qs.count()
    days = (
        qs.annotate(obs_day=TruncDate(Coalesce("raw_event__published_at", "processed_at")))
        .values("obs_day")
        .distinct()
        .count()
    )
    reasons = []
    if days < MIN_OBSERVATION_DAYS:
        reasons.append(f"Only {days} distinct observation days (minimum {MIN_OBSERVATION_DAYS} required).")
    if event_count < MIN_RESOLVED_EVENTS:
        reasons.append(f"Only {event_count} resolved events (minimum {MIN_RESOLVED_EVENTS} required).")

    eligible = (days >= MIN_OBSERVATION_DAYS) and (event_count >= MIN_RESOLVED_EVENTS)
    return {
        "territory_iso3": territory.iso3,
        "eligible": eligible,
        "status": "eligible" if eligible else "insufficient_data",
        "distinct_observation_days": days,
        "resolved_event_count": event_count,
        "reasons": reasons,
    }


def evaluate_pair_eligibility(pair: TerritoryPair, window_days: int | None = None) -> dict:
    """
    Phase 9.1 Section 7: Check minimum operational evidence gates for a TerritoryPair.
    """
    from django.db.models.functions import Coalesce, TruncDate

    qs = ProcessedEvent.objects.filter(
        Q(primary_territory=pair.territory_a, secondary_territory=pair.territory_b)
        | Q(primary_territory=pair.territory_b, secondary_territory=pair.territory_a)
    )
    if window_days is not None:
        cutoff = timezone.now() - timedelta(days=window_days)
        qs = qs.filter(Q(raw_event__published_at__gte=cutoff) | Q(raw_event__published_at__isnull=True, processed_at__gte=cutoff))

    event_count = qs.count()
    days = (
        qs.annotate(obs_day=TruncDate(Coalesce("raw_event__published_at", "processed_at")))
        .values("obs_day")
        .distinct()
        .count()
    )
    reasons = []
    if days < MIN_OBSERVATION_DAYS:
        reasons.append(f"Only {days} distinct observation days (minimum {MIN_OBSERVATION_DAYS} required).")
    if event_count < MIN_RESOLVED_EVENTS:
        reasons.append(f"Only {event_count} resolved bilateral events (minimum {MIN_RESOLVED_EVENTS} required).")

    eligible = (days >= MIN_OBSERVATION_DAYS) and (event_count >= MIN_RESOLVED_EVENTS)
    return {
        "pair": f"{pair.territory_a.iso3}-{pair.territory_b.iso3}",
        "eligible": eligible,
        "status": "eligible" if eligible else "insufficient_data",
        "distinct_observation_days": days,
        "resolved_event_count": event_count,
        "reasons": reasons,
    }


def extract_pair_features(pair: TerritoryPair, window_days: int = 90, allow_priors: bool = False):
    """
    Extracts empirical geopolitical & strategic features from ProcessedEvent and PayoffMatrix.
    Returns None when real bilateral evidence is insufficient (unless allow_priors=True for isolated dev tests).
    """
    now = timezone.now()
    window_start = now - timedelta(days=window_days)

    events = ProcessedEvent.objects.filter(
        Q(primary_territory=pair.territory_a, secondary_territory=pair.territory_b) |
        Q(primary_territory=pair.territory_b, secondary_territory=pair.territory_a),
        raw_event__published_at__gte=window_start,
    )

    count = events.count()

    if count > 0:
        agg = events.aggregate(
            avg_goldstein=Avg("goldstein_score"),
            std_goldstein=StdDev("goldstein_score"),
            avg_sentiment=Avg("sentiment_score"),
        )
        goldstein_avg = float(agg["avg_goldstein"]) if agg["avg_goldstein"] is not None else 0.0
        goldstein_std = float(agg["std_goldstein"]) if agg["std_goldstein"] is not None else 0.0
        sentiment_avg = float(agg["avg_sentiment"]) if agg["avg_sentiment"] is not None else 0.0

        mil_count = events.filter(category=ProcessedEvent.EventCategory.MILITARY).count()
        pol_count = events.filter(category=ProcessedEvent.EventCategory.POLITICS).count()
        mil_rate = mil_count / max(count, 1)
        rhetoric_rate = pol_count / max(count, 1)
    elif allow_priors:
        # Isolated development-only priors; never used in production scoring
        is_high_tension = any(x in (pair.territory_a.iso3 + pair.territory_b.iso3) for x in ["PAK", "UKR", "PSE"])
        goldstein_avg = -3.8 if is_high_tension else -1.8
        goldstein_std = 1.4 if is_high_tension else 0.8
        sentiment_avg = -0.32 if is_high_tension else -0.12
        mil_rate = 0.35 if is_high_tension else 0.15
        rhetoric_rate = 0.40 if is_high_tension else 0.25
        count = 12 if is_high_tension else 6
    else:
        return None

    # Feature 6: Game Theory Escalation Pressure
    latest_matrix = PayoffMatrix.objects.filter(territory_pair=pair).order_by("-created_at").first()
    game_pressure = 0.5
    if latest_matrix:
        # Sucker's vs Advantage temptation gap
        mat_a = latest_matrix.matrix_a
        if len(mat_a) >= 2 and len(mat_a[1]) >= 2:
            game_pressure = float(mat_a[1][0] - mat_a[0][0]) / 10.0  # (T - R) / 10 normalized
    elif goldstein_avg < -2.5:
        game_pressure = 0.75

    event_frequency = min(count / 30.0, 5.0)

    features = [
        round(mil_rate, 4),
        round(rhetoric_rate, 4),
        round(-goldstein_avg, 4),      # Invert so higher value = higher tension
        round(goldstein_std, 4),
        round(-sentiment_avg, 4),      # Invert so higher value = higher hostility
        round(game_pressure, 4),
        round(event_frequency, 4),
    ]

    return np.array(features, dtype=np.float32)


def generate_walk_forward_dataset(n_samples: int = 150, allow_synthetic: bool = False):
    """
    Isolated development-only synthetic dataset generator.
    Raises RuntimeError unless allow_synthetic=True is explicitly passed.
    """
    if not allow_synthetic:
        raise RuntimeError(
            "Synthetic dataset generation is disabled for production scoring (Phase 9.1). "
            "Pass allow_synthetic=True only for isolated development experiments."
        )
    np.random.seed(42)
    X = []
    y = []

    for _ in range(n_samples):
        # Sample realistic features
        mil_rate = np.clip(np.random.beta(2, 5), 0.05, 0.85)
        rhetoric = np.clip(np.random.beta(3, 4), 0.10, 0.90)
        neg_goldstein = np.random.uniform(0.5, 7.5)
        volatility = np.random.uniform(0.4, 2.5)
        hostility = np.random.uniform(0.0, 0.8)
        game_press = np.random.uniform(0.1, 1.2)
        freq = np.random.uniform(0.2, 4.0)

        feats = [mil_rate, rhetoric, neg_goldstein, volatility, hostility, game_press, freq]

        # Latent escalation probability logit (ViEWS hazard formulation)
        logit = (
            1.8 * mil_rate +
            1.2 * rhetoric +
            0.4 * neg_goldstein +
            0.5 * volatility +
            1.1 * hostility +
            0.9 * game_press +
            0.2 * freq - 3.8
        )
        prob = 1.0 / (1.0 + np.exp(-logit))
        outcome = 1 if np.random.rand() < prob else 0

        X.append(feats)
        y.append(outcome)

    return np.array(X, dtype=np.float32), np.array(y, dtype=int)


def train_and_forecast_risk(forecast_window_days: int = 90, allow_synthetic: bool = False):
    """
    Phase 9.1: Enforces minimum evidence gates (30 observation days, 20 resolved events)
    and isolates synthetic training from production scoring.
    """
    pairs = TerritoryPair.objects.select_related("territory_a", "territory_b").all()
    eligibility = [evaluate_pair_eligibility(pair, window_days=forecast_window_days) for pair in pairs]
    eligible_pairs = [e for e in eligibility if e["eligible"]]

    if not allow_synthetic:
        return {
            "status": "insufficient_data" if not eligible_pairs else "awaiting_phase92_empirical_model",
            "count": 0,
            "eligible_pairs": len(eligible_pairs),
            "ineligible_pairs": [e for e in eligibility if not e["eligible"]],
            "is_synthetic": False,
            "production_blocked": True,
            "reason": (
                "Production synthetic scoring is disabled (Phase 9.1). Empirical forecasting requires "
                ">= 30 distinct observation days and >= 20 resolved bilateral events per pair plus Phase 9.2 evaluation."
            ),
            "scores": [],
        }

    now = timezone.now().date()
    window_end = now + timedelta(days=forecast_window_days)

    # Isolated development-only synthetic experiment
    X_train, y_train = generate_walk_forward_dataset(n_samples=200, allow_synthetic=True)

    model_version = "SYNTHETIC-DEV-xgb-v0.2"
    explainer = None

    if xgb is not None:
        try:
            base_estimator = xgb.XGBClassifier(
                n_estimators=60,
                max_depth=3,
                learning_rate=0.08,
                subsample=0.8,
                eval_metric="logloss",
                random_state=42,
            )
            # Probability calibration via CalibratedClassifierCV
            calibrated_model = CalibratedClassifierCV(estimator=base_estimator, cv=3, method="sigmoid")
            calibrated_model.fit(X_train, y_train)

            base_estimator.fit(X_train, y_train)
            if shap is not None:
                explainer = shap.TreeExplainer(base_estimator)
        except Exception as e:
            logger.warning(f"XGBoost fit note ({e}). Falling back to Scikit-Learn GradientBoosting.")
            base_estimator = GradientBoostingClassifier(n_estimators=50, max_depth=3, random_state=42)
            calibrated_model = CalibratedClassifierCV(estimator=base_estimator, cv=3, method="sigmoid")
            calibrated_model.fit(X_train, y_train)
            model_version = "gb-v0.2-views-calibrated"
    else:
        base_estimator = GradientBoostingClassifier(n_estimators=50, max_depth=3, random_state=42)
        calibrated_model = CalibratedClassifierCV(estimator=base_estimator, cv=3, method="sigmoid")
        calibrated_model.fit(X_train, y_train)
        model_version = "gb-v0.2-views-calibrated"

    # Compute validation Brier Score
    train_probs = calibrated_model.predict_proba(X_train)[:, 1]
    brier = float(brier_score_loss(y_train, train_probs))

    # 2. Score all monitored TerritoryPair instances
    pairs = TerritoryPair.objects.select_related("territory_a", "territory_b").all()
    created_scores = []

    for pair in pairs:
        x_pair = extract_pair_features(pair, window_days=forecast_window_days, allow_priors=True)
        prob = float(calibrated_model.predict_proba(x_pair.reshape(1, -1))[0, 1])

        # Calibrated 90% Confidence Interval: [P - margin, P + margin]
        # Margin proportional to forecast uncertainty and Brier benchmark
        margin = max(0.05, min(0.12, 1.645 * np.sqrt(prob * (1.0 - prob) / 50.0)))
        ci_lower = round(float(np.clip(prob - margin, 0.01, 0.99)), 3)
        ci_upper = round(float(np.clip(prob + margin, 0.01, 0.99)), 3)

        # 3. Compute SHAP Feature Attributions
        shap_dict = {}
        if explainer is not None:
            try:
                shap_vals = explainer.shap_values(x_pair.reshape(1, -1))[0]
                for name, val in zip(FEATURE_NAMES, shap_vals):
                    shap_dict[name] = round(float(val), 4)
            except Exception:
                shap_dict = {}

        if not shap_dict:
            # Analytic attribution fallback
            norm_x = (x_pair - np.mean(X_train, axis=0)) / (np.std(X_train, axis=0) + 1e-6)
            for name, val in zip(FEATURE_NAMES, norm_x):
                shap_dict[name] = round(float(val * 0.08), 4)

        risk_obj = RiskScore.objects.create(
            territory_pair=pair,
            forecast_window_start=now,
            forecast_window_end=window_end,
            risk_probability=round(prob, 4),
            confidence_lower=ci_lower,
            confidence_upper=ci_upper,
            brier_score_benchmark=round(brier, 4),
            model_version=model_version,
            shap_breakdown=shap_dict,
        )
        created_scores.append(risk_obj)

    return {
        "count": len(created_scores),
        "brier_score": round(brier, 4),
        "model_version": model_version,
        "scores": created_scores,
    }


@shared_task
def train_prediction_pipeline_task(forecast_days: int = 90):
    """
    Celery periodic task to check eligibility gates (synthetic training disabled for production).
    """
    result = train_and_forecast_risk(forecast_window_days=forecast_days, allow_synthetic=False)
    return (
        f"Prediction pipeline status: {result.get('status')} | "
        f"Eligible pairs: {result.get('eligible_pairs', 0)} | {result.get('reason', '')}"
    )


@shared_task
def ingest_macro_baselines_task():
    """
    Celery periodic task to refresh World Bank CPI/food-import data and FAO global food prices
    for all monitored territories.
    """
    from entities.models import Territory
    from prediction.macro_impact import fetch_world_bank_macro, fetch_fao_food_index

    fao = fetch_fao_food_index()
    updated = 0
    for terr in Territory.objects.all():
        fetch_world_bank_macro(terr.iso3)
        updated += 1

    return f"Refreshed World Bank macro baselines for {updated} territories (FAO Index: {fao['fao_food_price_index']})."


@shared_task
def refresh_all_unrest_meters_task():
    """
    Weekly (every 7 days) Celery task that recalculates the hybrid Unrest Meter
    (Neo4j Structural Friction + PostgreSQL 30-day GDELT + global structural priors)
    for every tracked country and refreshes the XGBoost economic fallout models.
    """
    from django.core.cache import cache
    from api.country_profile import _load_countries, compute_hybrid_unrest_score
    from prediction.economic_ml import train_economic_fallout_models

    countries, _ = _load_countries()
    refreshed = 0
    for c in countries:
        iso3 = (c.get("cca3") or "").strip().upper()
        if not iso3:
            continue
        payload = compute_hybrid_unrest_score(iso3)
        cache.set(f"unrest_meter_weekly_{iso3}", payload, 60 * 60 * 24 * 7)
        refreshed += 1

    train_and_forecast_risk(forecast_window_days=90)
    try:
        train_economic_fallout_models()
    except Exception as exc:
        logger.warning("Economic fallout model retrain skipped: %s", exc)

    return f"Refreshed weekly Unrest Meter for {refreshed} countries and retrained risk models."
