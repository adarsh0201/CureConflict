from django.core.exceptions import ValidationError
from django.db import transaction
from prediction.models import ForecastModelVersion, ModelLifecycleAudit

ALLOWED_TRANSITIONS = {
    "REGISTERED": {"DEVELOPMENT", "EVALUATION_PENDING", "REJECTED", "RETIRED"},
    "DEVELOPMENT": {"EVALUATION_PENDING", "EVALUATED", "REJECTED", "RETIRED"},
    "EVALUATION_PENDING": {"EVALUATED", "REJECTED", "RETIRED"},
    "EVALUATED": {"APPROVED", "REJECTED", "RETIRED"},
    "APPROVED": {"RETIRED"},
    "REJECTED": {"RETIRED"},
    "RETIRED": set(),
}


def register_model_version(
    *,
    model_id: str,
    model_family: str,
    algorithm: str,
    version: str,
    target_type: str,
    target_definition: str,
    feature_schema: list,
    feature_version: str = "trackb-features-v1.0",
    forecast_horizon_days: int = 7,
    training_config: dict | None = None,
    limitations: str = "",
    pipeline_version: str = "phase9.3a-infra-v1.0",
    is_empirical: bool = True,
    initial_status: str = "REGISTERED",
    actor: str = "system",
) -> ForecastModelVersion:
    """
    Register a new immutable ForecastModelVersion and create its initial ModelLifecycleAudit record.
    Empirical registry entries require is_empirical=True; initial status cannot be APPROVED.
    """
    if not is_empirical:
        raise ValidationError("Synthetic models cannot be registered as empirical ForecastModelVersion entries.")
    if initial_status not in ("REGISTERED", "DEVELOPMENT"):
        raise ValidationError("Initial lifecycle status must be REGISTERED or DEVELOPMENT (cannot auto-approve).")
    if not feature_schema:
        raise ValidationError("feature_schema must be non-empty.")

    with transaction.atomic():
        mv = ForecastModelVersion.objects.create(
            model_id=model_id,
            model_family=model_family,
            algorithm=algorithm,
            version=version,
            target_type=target_type,
            target_definition=target_definition,
            feature_schema=feature_schema,
            feature_version=feature_version,
            forecast_horizon_days=forecast_horizon_days,
            training_config=training_config or {},
            limitations=limitations,
            pipeline_version=pipeline_version,
            is_empirical=True,
            lifecycle_status=initial_status,
        )
        ModelLifecycleAudit.objects.create(
            model_version=mv,
            from_status="",
            to_status=initial_status,
            actor=actor,
            reason=f"Registered {model_family}/{algorithm} v{version}.",
            criteria_snapshot={"is_empirical": True, "feature_version": feature_version},
        )
    return mv


def transition_model_lifecycle(
    mv: ForecastModelVersion,
    to_status: str,
    reason: str,
    actor: str = "system",
    criteria_snapshot: dict | None = None,
    manual_approved: bool = False,
) -> ForecastModelVersion:
    """
    Enforce valid lifecycle transitions and record an immutable ModelLifecycleAudit entry.
    Transitioning to APPROVED independently revalidates all promotion criteria server-side
    and requires manual_approved=True (never trusts a boolean flag alone).
    """
    current = mv.lifecycle_status
    if to_status not in ALLOWED_TRANSITIONS.get(current, set()):
        raise ValidationError(f"Invalid lifecycle transition: {current} -> {to_status}.")

    if to_status == "APPROVED":
        if not manual_approved:
            raise ValidationError("Cannot approve model without explicit manual_approved=True.")
        from prediction.promotion import verify_promotion_criteria_server_side

        check = verify_promotion_criteria_server_side(mv)
        if check["insufficient_data_reasons"] or check["failure_reasons"]:
            all_reasons = check["insufficient_data_reasons"] + check["failure_reasons"]
            raise ValidationError(f"Server-side promotion verification failed: {'; '.join(all_reasons)}")

    with transaction.atomic():
        mv._via_registry_transition = True
        try:
            mv.lifecycle_status = to_status
            mv.save(update_fields=["lifecycle_status"])
        finally:
            mv._via_registry_transition = False
        ModelLifecycleAudit.objects.create(
            model_version=mv,
            from_status=current,
            to_status=to_status,
            actor=actor,
            reason=reason,
            criteria_snapshot=criteria_snapshot or {},
        )
    return mv


def get_approved_model(target_type: str | None = None) -> ForecastModelVersion | None:
    """Return the latest APPROVED empirical ForecastModelVersion, or None if none exists."""
    qs = ForecastModelVersion.objects.filter(lifecycle_status="APPROVED", is_empirical=True)
    if target_type:
        qs = qs.filter(target_type=target_type)
    return qs.order_by("-created_at").first()


def serialize_model_version(mv: ForecastModelVersion) -> dict:
    return {
        "model_id": mv.model_id,
        "model_family": mv.model_family,
        "algorithm": mv.algorithm,
        "version": mv.version,
        "target_type": mv.target_type,
        "target_definition": mv.target_definition,
        "feature_version": mv.feature_version,
        "forecast_horizon_days": mv.forecast_horizon_days,
        "lifecycle_status": mv.lifecycle_status,
        "is_empirical": mv.is_empirical,
        "training_sample_count": mv.training_sample_count,
        "positive_sample_count": mv.positive_sample_count,
        "negative_sample_count": mv.negative_sample_count,
        "eligible_identifiers": mv.eligible_identifiers,
        "evaluation_run_id": mv.evaluation_run.evaluation_id if mv.evaluation_run_id else None,
        "evaluation_metrics": mv.evaluation_metrics,
        "baseline_comparison": mv.baseline_comparison,
        "calibration_info": mv.calibration_info,
        "uncertainty_info": mv.uncertainty_info,
        "limitations": mv.limitations,
        "created_at": mv.created_at.isoformat(),
    }
