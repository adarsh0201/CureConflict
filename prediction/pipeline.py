from datetime import timedelta
from django.db.models import Q
from django.db.models.functions import Coalesce
from django.utils import timezone

from entities.models import Territory, TerritoryPair
from events.models import ProcessedEvent
from prediction.evaluation import chronological_expanding_splits
from prediction.features import (
    FEATURE_METHODOLOGY_VERSION,
    compute_escalation_proxy_label,
    extract_pair_window_features,
    extract_territory_features,
    feature_dict_to_vector,
)
from prediction.tasks import evaluate_pair_eligibility, evaluate_territory_eligibility

EXPECTED_FEATURE_SCHEMA = [
    {"name": "event_count_7d", "type": "float"},
    {"name": "event_count_14d", "type": "float"},
    {"name": "military_prop_7d", "type": "float"},
    {"name": "military_prop_14d", "type": "float"},
    {"name": "goldstein_mean_14d", "type": "float"},
    {"name": "goldstein_std_14d", "type": "float"},
    {"name": "negative_goldstein_prop_14d", "type": "float"},
    {"name": "sentiment_mean_14d", "type": "float"},
]


def validate_and_prepare_training_run(
    *,
    target_type: str,
    identifier: str,
    dataset_cutoff_at=None,
    forecast_horizon_days: int = 7,
    feature_version: str = FEATURE_METHODOLOGY_VERSION,
    feature_schema: list | None = None,
    use_synthetic: bool = False,
) -> dict:
    """
    Phase 9.3A: Controlled training pipeline validation & readiness gate.
    Validates real Track B data only, feature schema, cutoff, 7-day purge, and class support.
    Does NOT train an empirical model in Phase 9.3A.
    """
    if use_synthetic:
        raise RuntimeError(
            "Synthetic training is prohibited in the controlled Track B training pipeline."
        )

    if target_type not in ("territory", "territory_pair"):
        return {
            "status": "INVALID_REQUEST",
            "ready": False,
            "reasons": [f"Unsupported target_type '{target_type}'. Use 'territory' or 'territory_pair'."],
        }

    if forecast_horizon_days < 1:
        return {
            "status": "INVALID_REQUEST",
            "ready": False,
            "reasons": ["forecast_horizon_days must be >= 1."],
        }

    now = timezone.now()
    cutoff = dataset_cutoff_at or now
    if cutoff > now + timedelta(minutes=1):
        return {
            "status": "TEMPORAL_LEAKAGE_REJECTED",
            "ready": False,
            "reasons": ["dataset_cutoff_at cannot be in the future."],
        }

    if feature_version != FEATURE_METHODOLOGY_VERSION:
        return {
            "status": "SCHEMA_MISMATCH",
            "ready": False,
            "reasons": [f"Feature version '{feature_version}' does not match '{FEATURE_METHODOLOGY_VERSION}'."],
        }

    schema_to_check = feature_schema if feature_schema is not None else EXPECTED_FEATURE_SCHEMA
    if [f.get("name") for f in schema_to_check] != [f["name"] for f in EXPECTED_FEATURE_SCHEMA]:
        return {
            "status": "SCHEMA_MISMATCH",
            "ready": False,
            "reasons": ["Provided feature_schema does not match EXPECTED_FEATURE_SCHEMA."],
        }

    reasons = []
    if target_type == "territory":
        terr = Territory.objects.filter(iso3__iexact=identifier).first()
        if not terr:
            return {"status": "NOT_FOUND", "ready": False, "reasons": [f"Territory '{identifier}' not found."]}
        elig = evaluate_territory_eligibility(terr)
        if not elig["eligible"]:
            reasons.extend(elig["reasons"])
        events = list(
            ProcessedEvent.objects.select_related("raw_event", "raw_event__source")
            .annotate(obs_ts=Coalesce("raw_event__published_at", "processed_at"))
            .filter(Q(primary_territory=terr) | Q(secondary_territory=terr))
            .filter(obs_ts__lt=cutoff)
            .order_by("obs_ts")
        )
    else:
        parts = [p.strip().upper() for p in identifier.split("-") if p.strip()]
        if len(parts) != 2:
            return {"status": "INVALID_REQUEST", "ready": False, "reasons": ["Pair identifier must be 'ISOA-ISOB'."]}
        pair = TerritoryPair.objects.select_related("territory_a", "territory_b").filter(
            Q(territory_a__iso3=parts[0], territory_b__iso3=parts[1])
            | Q(territory_a__iso3=parts[1], territory_b__iso3=parts[0])
        ).first()
        if not pair:
            return {"status": "NOT_FOUND", "ready": False, "reasons": [f"TerritoryPair '{identifier}' not found."]}
        elig = evaluate_pair_eligibility(pair)
        if not elig["eligible"]:
            reasons.extend(elig["reasons"])
        # Strictly bilateral only; partially resolved records excluded
        events = list(
            ProcessedEvent.objects.select_related("raw_event", "raw_event__source")
            .annotate(obs_ts=Coalesce("raw_event__published_at", "processed_at"))
            .filter(
                Q(primary_territory=pair.territory_a, secondary_territory=pair.territory_b)
                | Q(primary_territory=pair.territory_b, secondary_territory=pair.territory_a)
            )
            .filter(obs_ts__lt=cutoff)
            .order_by("obs_ts")
        )

    dates = sorted({(pe.raw_event.published_at or pe.processed_at).replace(hour=0, minute=0, second=0, microsecond=0) for pe in events})
    samples = []
    for dt in dates:
        feat = (
            extract_territory_features(terr, dt, preloaded_events=events)
            if target_type == "territory"
            else extract_pair_window_features(pair, dt, preloaded_events=events)
        )
        vec = feature_dict_to_vector(feat)
        lbl = compute_escalation_proxy_label(events, dt, horizon_days=forecast_horizon_days)
        if vec is not None and lbl["label"] is not None:
            samples.append({"cutoff_at": dt, "x": vec, "y": lbl["label"]})

    pos_cnt = sum(1 for s in samples if s["y"] == 1)
    neg_cnt = sum(1 for s in samples if s["y"] == 0)
    if pos_cnt < 2 or neg_cnt < 2:
        reasons.append(f"Insufficient class support (positive={pos_cnt}, negative={neg_cnt}; need >= 2 each).")

    folds = chronological_expanding_splits(samples, horizon_days=forecast_horizon_days)
    if not folds:
        reasons.append(
            f"No valid chronological folds with {forecast_horizon_days}-day purge buffer "
            f"(samples={len(samples)})."
        )

    if reasons:
        return {
            "status": "INSUFFICIENT_DATA",
            "ready": False,
            "target_type": target_type,
            "identifier": identifier,
            "dataset_cutoff_at": cutoff.isoformat(),
            "forecast_horizon_days": forecast_horizon_days,
            "feature_version": feature_version,
            "distinct_observation_days": elig["distinct_observation_days"],
            "resolved_event_count": elig["resolved_event_count"],
            "sample_count": len(samples),
            "positive_count": pos_cnt,
            "negative_count": neg_cnt,
            "reasons": reasons,
            "pipeline_version": "phase9.3a-infra-v1.0",
        }

    return {
        "status": "READY_FOR_PHASE93B",
        "ready": True,
        "target_type": target_type,
        "identifier": identifier,
        "dataset_cutoff_at": cutoff.isoformat(),
        "forecast_horizon_days": forecast_horizon_days,
        "feature_version": feature_version,
        "distinct_observation_days": elig["distinct_observation_days"],
        "resolved_event_count": elig["resolved_event_count"],
        "sample_count": len(samples),
        "positive_count": pos_cnt,
        "negative_count": neg_cnt,
        "fold_count": len(folds),
        "reasons": [],
        "pipeline_version": "phase9.3a-infra-v1.0",
    }
