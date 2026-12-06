import logging
from pathlib import Path

import joblib
import numpy as np
from django.conf import settings
from sklearn.calibration import CalibratedClassifierCV
from sklearn.metrics import brier_score_loss, roc_auc_score
from sklearn.model_selection import train_test_split
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

try:
    import xgboost as xgb
except ImportError:
    xgb = None
    from sklearn.ensemble import GradientBoostingClassifier

from prediction.macro_impact import (
    HIGH_FOOD_IMPORT_DEPENDENTS,
    MAJOR_GRAIN_EXPORTERS,
    fetch_fao_food_index,
    fetch_world_bank_macro,
)

logger = logging.getLogger(__name__)

ARTIFACT_DIR = Path(settings.BASE_DIR) / "prediction" / "artifacts"
MODEL_PATH = ARTIFACT_DIR / "economic_fallout_xgb.joblib"

_LOADED_BUNDLE = None


def _build_training_panel(n_samples: int = 800, allow_synthetic: bool = False):
    """
    Isolated development-only synthetic panel generator.
    Raises RuntimeError unless allow_synthetic=True is explicitly passed.
    """
    if not allow_synthetic:
        raise RuntimeError(
            "Synthetic economic training panel is disabled for production scoring (Phase 9.1). "
            "Pass allow_synthetic=True only for isolated development experiments."
        )
    rng = np.random.default_rng(42)

    unrest = rng.uniform(5.0, 95.0, size=n_samples)
    cpi = rng.uniform(0.5, 22.0, size=n_samples)
    momentum = rng.uniform(-3.0, 6.0, size=n_samples)
    import_dep = rng.uniform(0.08, 0.90, size=n_samples)
    fao_pressure = rng.uniform(0.15, 0.95, size=n_samples)
    is_exporter = rng.binomial(1, 0.20, size=n_samples).astype(float)

    X = np.column_stack([unrest, cpi, momentum, import_dep, fao_pressure, is_exporter]).astype(np.float32)

    # Target 1: Severe Inflation Spike (CPI surge within 3-6 months)
    u_norm = unrest / 100.0
    inf_logit = (3.1 * u_norm) + (0.14 * cpi) + (0.25 * momentum) + (1.2 * fao_pressure) - 3.1
    inf_prob = 1.0 / (1.0 + np.exp(-inf_logit))
    y_inflation = (rng.random(n_samples) < inf_prob).astype(int)

    # Target 2: Food Supply Chain Disruption / Shortage Shock
    food_logit = (2.8 * u_norm) + (2.1 * import_dep) + (1.5 * fao_pressure) + (1.4 * is_exporter * u_norm) - 3.3
    food_prob = 1.0 / (1.0 + np.exp(-food_logit))
    y_food = (rng.random(n_samples) < food_prob).astype(int)

    return X, y_inflation, y_food


def _create_calibrated_xgb():
    if xgb is not None:
        base = xgb.XGBClassifier(
            n_estimators=80,
            max_depth=3,
            learning_rate=0.07,
            subsample=0.85,
            colsample_bytree=0.9,
            eval_metric="logloss",
            random_state=42,
        )
    else:
        base = GradientBoostingClassifier(n_estimators=80, max_depth=3, random_state=42)

    return Pipeline([
        ("scaler", StandardScaler()),
        ("clf", CalibratedClassifierCV(estimator=base, cv=3, method="sigmoid")),
    ])


def train_economic_fallout_models(allow_synthetic: bool = False) -> dict:
    """
    Train calibrated models for 3-6 month Inflation Spike & Food Shortage Risk.
    Disabled for production unless allow_synthetic=True (labelled as synthetic prototype).
    """
    if not allow_synthetic:
        return {
            "status": "insufficient_data",
            "is_synthetic": False,
            "production_blocked": True,
            "reason": "Synthetic economic panel training is disabled for production (Phase 9.1).",
        }
    global _LOADED_BUNDLE
    ARTIFACT_DIR.mkdir(parents=True, exist_ok=True)

    X, y_inf, y_food = _build_training_panel(n_samples=1000, allow_synthetic=True)

    X_tr, X_val, yi_tr, yi_val, yf_tr, yf_val = train_test_split(
        X, y_inf, y_food, test_size=0.2, random_state=42
    )

    inf_model = _create_calibrated_xgb()
    inf_model.fit(X_tr, yi_tr)
    inf_probs = inf_model.predict_proba(X_val)[:, 1]

    food_model = _create_calibrated_xgb()
    food_model.fit(X_tr, yf_tr)
    food_probs = food_model.predict_proba(X_val)[:, 1]

    metrics = {
        "inflation_brier": round(float(brier_score_loss(yi_val, inf_probs)), 4),
        "inflation_auc": round(float(roc_auc_score(yi_val, inf_probs)), 4),
        "food_brier": round(float(brier_score_loss(yf_val, food_probs)), 4),
        "food_auc": round(float(roc_auc_score(yf_val, food_probs)), 4),
        "model_version": "SYNTHETIC-DEV-xgb-economic-v1.0" if xgb is not None else "SYNTHETIC-DEV-gb-economic-v1.0",
        "is_synthetic": True,
        "production_eligible": False,
    }

    bundle = {
        "inflation_model": inf_model,
        "food_model": food_model,
        "metrics": metrics,
    }
    joblib.dump(bundle, MODEL_PATH)
    _LOADED_BUNDLE = bundle

    return metrics


def _get_model_bundle():
    global _LOADED_BUNDLE
    if _LOADED_BUNDLE is not None:
        return _LOADED_BUNDLE
    if MODEL_PATH.exists():
        _LOADED_BUNDLE = joblib.load(MODEL_PATH)
        return _LOADED_BUNDLE
    return None


def predict_economic_risk_xgb(iso3: str, unrest_score: float) -> dict:
    """
    Run inference only if a non-synthetic empirical bundle exists; otherwise return insufficient_data
    with explicit synthetic disclosure.
    """
    code = (iso3 or "").strip().upper()
    bundle = _get_model_bundle()
    if bundle is None or bundle.get("metrics", {}).get("is_synthetic", True):
        return {
            "status": "insufficient_data",
            "inflation_spike_risk": None,
            "food_shortage_risk": None,
            "horizon": "3-6 Months",
            "is_synthetic_disabled": True,
            "model_version": bundle["metrics"]["model_version"] if bundle else "none",
            "disclosure": "Synthetic economic prototype disabled from production scoring (Phase 9.1).",
        }

    wb = fetch_world_bank_macro(code)
    fao = fetch_fao_food_index()

    import_dep = HIGH_FOOD_IMPORT_DEPENDENTS.get(
        code, min(0.85, wb["food_imports_pct_merchandise"] / 40.0)
    )
    is_exporter = 1.0 if code in MAJOR_GRAIN_EXPORTERS else 0.0

    features = np.array([[
        max(0.0, min(100.0, float(unrest_score))),
        float(wb["cpi_annual_pct"]),
        float(wb["cpi_momentum"]),
        float(import_dep),
        float(fao["global_food_pressure"]),
        is_exporter,
    ]], dtype=np.float32)

    inf_prob = float(bundle["inflation_model"].predict_proba(features)[0, 1])
    food_prob = float(bundle["food_model"].predict_proba(features)[0, 1])

    return {
        "inflation_spike_risk": round(inf_prob * 100.0, 1),
        "food_shortage_risk": round(food_prob * 100.0, 1),
        "horizon": "3-6 Months",
        "model_version": bundle["metrics"]["model_version"],
    }
