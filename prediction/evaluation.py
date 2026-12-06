from datetime import timedelta
import uuid
import numpy as np
from django.db.models import Q
from django.db.models.functions import Coalesce
from django.utils import timezone
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score, brier_score_loss, f1_score, precision_score, recall_score
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from entities.models import Territory, TerritoryPair
from events.models import ProcessedEvent
from prediction.features import (
    FEATURE_METHODOLOGY_VERSION,
    TARGET_PROXY_DISCLOSURE,
    UNRESOLVED_HANDLING_NOTE,
    compute_escalation_proxy_label,
    extract_pair_window_features,
    extract_territory_features,
    feature_dict_to_vector,
)
from prediction.models import ForecastEvaluationRun
from prediction.tasks import evaluate_pair_eligibility, evaluate_territory_eligibility


def chronological_expanding_splits(
    samples: list[dict],
    horizon_days: int = 7,
    min_train_size: int = 8,
    min_eval_size: int = 4,
    step_size: int = 4,
) -> list[dict]:
    """
    Create expanding-window chronological splits with a mandatory purge/gap buffer
    equal to `horizon_days` between the last training cutoff and first evaluation cutoff.
    Each sample must contain 'cutoff_at' (datetime), 'x' (list[float]), 'y' (0|1).
    """
    ordered = sorted(samples, key=lambda s: s["cutoff_at"])
    n = len(ordered)
    if n < min_train_size + min_eval_size:
        return []

    purge_delta = timedelta(days=horizon_days)
    folds = []
    train_end_idx = min_train_size

    while train_end_idx < n:
        train_slice = ordered[:train_end_idx]
        max_train_cutoff = train_slice[-1]["cutoff_at"]
        purge_cutoff = max_train_cutoff + purge_delta

        eval_slice = [s for s in ordered[train_end_idx:] if s["cutoff_at"] >= purge_cutoff]
        if len(eval_slice) < min_eval_size:
            break

        # Leakage assertion: training target window [max_train_cutoff, purge_cutoff) must not overlap eval cutoffs
        assert eval_slice[0]["cutoff_at"] >= purge_cutoff, "Purge buffer violated."
        folds.append({
            "fold_index": len(folds) + 1,
            "train": train_slice,
            "eval": eval_slice[:step_size] if len(eval_slice) >= step_size + min_eval_size else eval_slice,
            "max_train_cutoff": max_train_cutoff.isoformat(),
            "purge_until": purge_cutoff.isoformat(),
            "eval_start": eval_slice[0]["cutoff_at"].isoformat(),
        })
        train_end_idx += step_size

    return folds


def compute_classification_and_calibration_metrics(
    y_true: list[int],
    y_prob: list[float],
    n_bins: int = 5,
    n_bootstrap: int = 200,
) -> dict:
    """
    Compute Precision, Recall, F1, PR-AUC, Brier Score, Expected Calibration Error (ECE),
    reliability curve, and bootstrap 90% confidence intervals.
    Returns evaluable=False if class support is inadequate.
    """
    yt = np.asarray(y_true, dtype=int)
    yp = np.clip(np.asarray(y_prob, dtype=float), 0.0, 1.0)

    if len(yt) < 4 or len(np.unique(yt)) < 2:
        return {
            "evaluable": False,
            "reason": f"Inadequate class support (n={len(yt)}, classes={sorted(set(yt.tolist()))}).",
        }

    y_pred = (yp >= 0.5).astype(int)
    prec = float(precision_score(yt, y_pred, zero_division=0))
    rec = float(recall_score(yt, y_pred, zero_division=0))
    f1 = float(f1_score(yt, y_pred, zero_division=0))
    pr_auc = float(average_precision_score(yt, yp))
    brier = float(brier_score_loss(yt, yp))

    # Expected Calibration Error & reliability curve
    bins = np.linspace(0.0, 1.0, n_bins + 1)
    ece = 0.0
    curve = []
    for i in range(n_bins):
        lo, hi = bins[i], bins[i + 1]
        mask = (yp >= lo) & (yp <= hi if i == n_bins - 1 else yp < hi)
        cnt = int(np.sum(mask))
        if cnt > 0:
            mean_p = float(np.mean(yp[mask]))
            emp_f = float(np.mean(yt[mask]))
            ece += (cnt / len(yt)) * abs(mean_p - emp_f)
            curve.append({"bin": f"{lo:.1f}-{hi:.1f}", "count": cnt, "mean_prob": round(mean_p, 4), "empirical_freq": round(emp_f, 4)})

    # Bootstrap 90% CIs
    rng = np.random.default_rng(42)
    brier_boots = []
    prauc_boots = []
    for _ in range(n_bootstrap):
        idx = rng.integers(0, len(yt), size=len(yt))
        yb = yt[idx]
        pb = yp[idx]
        brier_boots.append(float(brier_score_loss(yb, pb)))
        if len(np.unique(yb)) == 2:
            prauc_boots.append(float(average_precision_score(yb, pb)))

    brier_ci = [round(float(np.percentile(brier_boots, 5)), 4), round(float(np.percentile(brier_boots, 95)), 4)]
    prauc_ci = (
        [round(float(np.percentile(prauc_boots, 5)), 4), round(float(np.percentile(prauc_boots, 95)), 4)]
        if prauc_boots
        else [None, None]
    )

    return {
        "evaluable": True,
        "metrics": {
            "precision": round(prec, 4),
            "recall": round(rec, 4),
            "f1": round(f1, 4),
            "pr_auc": round(pr_auc, 4),
            "brier_score": round(brier, 4),
        },
        "calibration": {
            "ece": round(float(ece), 4),
            "reliability_curve": curve,
        },
        "confidence_intervals": {
            "brier_ci_90": brier_ci,
            "pr_auc_ci_90": prauc_ci,
        },
    }


def persistence_baseline_predict(train_samples: list[dict], eval_samples: list[dict]) -> list[float]:
    """Predict trailing observed negative-Goldstein proportion (index 6 in vector) or last training label."""
    fallback = float(train_samples[-1]["y"]) if train_samples else 0.5
    preds = []
    for s in eval_samples:
        p = s.get("persistence_prob")
        if p is None and len(s["x"]) > 6:
            p = float(s["x"][6])
        preds.append(float(np.clip(p if p is not None else fallback, 0.01, 0.99)))
    return preds


def base_rate_baseline_predict(train_samples: list[dict], eval_samples: list[dict]) -> list[float]:
    """Predict constant empirical positive rate from the training window."""
    rate = sum(int(s["y"]) for s in train_samples) / max(1, len(train_samples))
    return [round(float(rate), 4)] * len(eval_samples)


def logistic_regression_baseline_predict(train_samples: list[dict], eval_samples: list[dict]) -> list[float] | None:
    """Fit L2-regularized LogisticRegression on training fold; returns None if class support is inadequate."""
    y_tr = np.asarray([s["y"] for s in train_samples], dtype=int)
    if len(np.unique(y_tr)) < 2 or min(int(np.sum(y_tr == 0)), int(np.sum(y_tr == 1))) < 2:
        return None
    X_tr = np.asarray([s["x"] for s in train_samples], dtype=float)
    X_ev = np.asarray([s["x"] for s in eval_samples], dtype=float)
    pipe = Pipeline([
        ("scaler", StandardScaler()),
        ("clf", LogisticRegression(C=1.0, max_iter=500, random_state=42)),
    ])
    pipe.fit(X_tr, y_tr)
    return [float(p) for p in pipe.predict_proba(X_ev)[:, 1]]


def evaluate_samples_walk_forward(samples: list[dict], horizon_days: int = 7, min_train_size: int = 8, min_eval_size: int = 4) -> dict:
    """Run chronological expanding-window evaluation across persistence, base_rate, and logistic_regression."""
    folds = chronological_expanding_splits(
        samples, horizon_days=horizon_days, min_train_size=min_train_size, min_eval_size=min_eval_size
    )
    if not folds:
        return {
            "eligibility_status": "unevaluable",
            "reason": "Insufficient chronological samples to form a valid expanding-window split with purge buffer.",
            "folds": [],
        }

    fold_reports = []
    for f in folds:
        tr, ev = f["train"], f["eval"]
        y_ev = [int(s["y"]) for s in ev]
        p_pers = persistence_baseline_predict(tr, ev)
        p_base = base_rate_baseline_predict(tr, ev)
        p_log = logistic_regression_baseline_predict(tr, ev)

        m_pers = compute_classification_and_calibration_metrics(y_ev, p_pers)
        m_base = compute_classification_and_calibration_metrics(y_ev, p_base)
        m_log = compute_classification_and_calibration_metrics(y_ev, p_log) if p_log is not None else {
            "evaluable": False,
            "reason": "Training fold lacks >= 2 positive and >= 2 negative examples for logistic regression.",
        }

        fold_reports.append({
            "fold_index": f["fold_index"],
            "train_count": len(tr),
            "eval_count": len(ev),
            "max_train_cutoff": f["max_train_cutoff"],
            "purge_until": f["purge_until"],
            "eval_start": f["eval_start"],
            "persistence": m_pers,
            "base_rate": m_base,
            "logistic_regression": m_log,
        })

    return {
        "eligibility_status": "eligible",
        "fold_count": len(fold_reports),
        "folds": fold_reports,
    }


def _record_insufficient_run(scope_type: str, scope_id: str, elig: dict, horizon_days: int, persist: bool) -> dict:
    now = timezone.now()
    reason = "; ".join(elig.get("reasons", [])) or "Minimum eligibility gates not met."
    payload = {
        "evaluation_id": f"eval-{scope_type}-{scope_id}-{uuid.uuid4().hex[:8]}",
        "scope_type": scope_type,
        "scope_identifier": scope_id,
        "dataset_cutoff_at": now.isoformat(),
        "forecast_horizon_days": horizon_days,
        "observation_count": elig.get("resolved_event_count", 0),
        "active_observation_days": elig.get("distinct_observation_days", 0),
        "train_sample_count": 0,
        "eval_sample_count": 0,
        "baseline_type": "none",
        "eligibility_status": "insufficient_data",
        "insufficient_data_reason": reason,
        "feature_methodology_version": FEATURE_METHODOLOGY_VERSION,
        "is_empirical": True,
        "limitations_and_provenance": {
            "unresolved_handling": UNRESOLVED_HANDLING_NOTE,
            "target_disclosure": TARGET_PROXY_DISCLOSURE,
            "synthetic_used": False,
        },
    }
    if persist:
        ForecastEvaluationRun.objects.create(
            evaluation_id=payload["evaluation_id"],
            scope_type=scope_type,
            scope_identifier=scope_id,
            dataset_cutoff_at=now,
            forecast_horizon_days=horizon_days,
            observation_count=payload["observation_count"],
            active_observation_days=payload["active_observation_days"],
            eligibility_status="insufficient_data",
            insufficient_data_reason=reason,
            feature_methodology_version=FEATURE_METHODOLOGY_VERSION,
            limitations_and_provenance=payload["limitations_and_provenance"],
            is_empirical=True,
        )
    return payload


def run_territory_evaluation(territory: Territory, horizon_days: int = 7, persist: bool = True) -> dict:
    """
    Evaluate Track B baseline models for a Territory.
    Enforces >= 30 active observation days and >= 20 resolved events before training/splitting.
    """
    elig = evaluate_territory_eligibility(territory)
    if not elig["eligible"]:
        return _record_insufficient_run("territory", territory.iso3, elig, horizon_days, persist)

    events = list(
        ProcessedEvent.objects.select_related("raw_event", "raw_event__source")
        .annotate(obs_ts=Coalesce("raw_event__published_at", "processed_at"))
        .filter(Q(primary_territory=territory) | Q(secondary_territory=territory))
        .order_by("obs_ts")
    )
    dates = sorted({(pe.raw_event.published_at or pe.processed_at).replace(hour=0, minute=0, second=0, microsecond=0) for pe in events})
    samples = []
    for dt in dates:
        feat = extract_territory_features(territory, dt, preloaded_events=events)
        vec = feature_dict_to_vector(feat)
        lbl = compute_escalation_proxy_label(events, dt, horizon_days=horizon_days)
        if vec is not None and lbl["label"] is not None:
            samples.append({"cutoff_at": dt, "x": vec, "y": lbl["label"]})

    res = evaluate_samples_walk_forward(samples, horizon_days=horizon_days)
    res["scope_type"] = "territory"
    res["scope_identifier"] = territory.iso3
    res["active_observation_days"] = elig["distinct_observation_days"]
    res["observation_count"] = elig["resolved_event_count"]
    return res


def run_pair_evaluation(pair: TerritoryPair, horizon_days: int = 7, persist: bool = True) -> dict:
    """
    Evaluate Track B baseline models for a TerritoryPair.
    Enforces >= 30 active observation days and >= 20 bilateral resolved events.
    """
    elig = evaluate_pair_eligibility(pair)
    pair_id = f"{pair.territory_a.iso3}-{pair.territory_b.iso3}"
    if not elig["eligible"]:
        return _record_insufficient_run("territory_pair", pair_id, elig, horizon_days, persist)

    events = list(
        ProcessedEvent.objects.select_related("raw_event", "raw_event__source")
        .annotate(obs_ts=Coalesce("raw_event__published_at", "processed_at"))
        .filter(
            Q(primary_territory=pair.territory_a, secondary_territory=pair.territory_b)
            | Q(primary_territory=pair.territory_b, secondary_territory=pair.territory_a)
        )
        .order_by("obs_ts")
    )
    dates = sorted({(pe.raw_event.published_at or pe.processed_at).replace(hour=0, minute=0, second=0, microsecond=0) for pe in events})
    samples = []
    for dt in dates:
        feat = extract_pair_window_features(pair, dt, preloaded_events=events)
        vec = feature_dict_to_vector(feat)
        lbl = compute_escalation_proxy_label(events, dt, horizon_days=horizon_days)
        if vec is not None and lbl["label"] is not None:
            samples.append({"cutoff_at": dt, "x": vec, "y": lbl["label"]})

    res = evaluate_samples_walk_forward(samples, horizon_days=horizon_days)
    res["scope_type"] = "territory_pair"
    res["scope_identifier"] = pair_id
    res["active_observation_days"] = elig["distinct_observation_days"]
    res["observation_count"] = elig["resolved_event_count"]
    return res
