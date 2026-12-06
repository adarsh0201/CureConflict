from prediction.models import ForecastModelVersion
from prediction.registry import transition_model_lifecycle

DEFAULT_PROMOTION_CRITERIA = {
    "require_empirical_data": {
        "value": True,
        "rationale": "Synthetic-data prototypes must never be promoted to production forecasting.",
    },
    "min_active_observation_days": {
        "value": 30,
        "rationale": "Requires >= 30 distinct observation days to avoid single-burst overfitting.",
    },
    "min_resolved_events": {
        "value": 20,
        "rationale": "Requires >= 20 territory/pair-resolved real Track B events.",
    },
    "min_positive_samples": {
        "value": 5,
        "rationale": "Prevents degenerate all-negative classifiers.",
    },
    "min_negative_samples": {
        "value": 5,
        "rationale": "Prevents degenerate all-positive classifiers.",
    },
    "require_valid_evaluation_run": {
        "value": True,
        "rationale": "Must link to an eligible, leakage-free ForecastEvaluationRun.",
    },
    "require_baseline_comparison": {
        "value": True,
        "rationale": "Must record comparison against persistence, base_rate, and logistic_regression baselines.",
    },
    "require_calibration_assessment": {
        "value": True,
        "rationale": "Must include ECE and reliability curve assessment.",
    },
    "require_uncertainty_reporting": {
        "value": True,
        "rationale": "Must include bootstrap 90% confidence intervals.",
    },
    "require_complete_provenance": {
        "value": True,
        "rationale": "Requires dataset cutoff, observation window, feature_version, and limitations.",
    },
    "require_manual_approval": {
        "value": True,
        "rationale": "Models are never auto-approved solely for completing training.",
    },
}


def verify_promotion_criteria_server_side(
    mv: ForecastModelVersion,
    criteria: dict | None = None,
) -> dict:
    """
    Independently verify all promotion criteria server-side, separating
    non-terminal data insufficiency from hard evaluation/provenance failures.
    """
    crit = criteria or DEFAULT_PROMOTION_CRITERIA
    insufficient_data_reasons = []
    failure_reasons = []

    if crit["require_empirical_data"]["value"] and not mv.is_empirical:
        failure_reasons.append("Model is not marked empirical (synthetic models cannot be promoted).")

    if mv.positive_sample_count < crit["min_positive_samples"]["value"]:
        insufficient_data_reasons.append(
            f"Positive sample count ({mv.positive_sample_count}) below minimum ({crit['min_positive_samples']['value']})."
        )
    if mv.negative_sample_count < crit["min_negative_samples"]["value"]:
        insufficient_data_reasons.append(
            f"Negative sample count ({mv.negative_sample_count}) below minimum ({crit['min_negative_samples']['value']})."
        )

    if crit["require_valid_evaluation_run"]["value"]:
        if not mv.evaluation_run_id:
            insufficient_data_reasons.append("No linked ForecastEvaluationRun yet.")
        else:
            ev = mv.evaluation_run
            if not ev.is_empirical:
                failure_reasons.append("Linked ForecastEvaluationRun is not empirical.")
            if ev.eligibility_status == "insufficient_data":
                insufficient_data_reasons.append(
                    f"Linked evaluation run has status 'insufficient_data': {ev.insufficient_data_reason}"
                )
            elif ev.eligibility_status == "unevaluable":
                failure_reasons.append("Linked evaluation run is 'unevaluable' (failed fold/class support).")
            elif ev.eligibility_status != "eligible":
                failure_reasons.append(f"Linked evaluation run has unexpected status '{ev.eligibility_status}'.")

            if ev.active_observation_days < crit["min_active_observation_days"]["value"]:
                insufficient_data_reasons.append(
                    f"Active observation days ({ev.active_observation_days}) below minimum ({crit['min_active_observation_days']['value']})."
                )
            if ev.observation_count < crit["min_resolved_events"]["value"]:
                insufficient_data_reasons.append(
                    f"Resolved event count ({ev.observation_count}) below minimum ({crit['min_resolved_events']['value']})."
                )

    # Hard criteria (only cause REJECTED if data sufficiency gates were otherwise met, or if non-empirical)
    if crit["require_baseline_comparison"]["value"]:
        bc = mv.baseline_comparison or {}
        if not all(k in bc for k in ("persistence", "base_rate")):
            failure_reasons.append("Baseline comparison must include persistence and base_rate benchmarks.")

    if crit["require_calibration_assessment"]["value"]:
        cal = mv.calibration_info or {}
        if "ece" not in cal or "reliability_curve" not in cal:
            failure_reasons.append("Calibration info missing 'ece' or 'reliability_curve'.")

    if crit["require_uncertainty_reporting"]["value"]:
        unc = mv.uncertainty_info or {}
        if not unc:
            failure_reasons.append("Uncertainty info (bootstrap confidence intervals) is missing.")

    if crit["require_complete_provenance"]["value"]:
        if not mv.training_dataset_cutoff or not mv.limitations or not mv.feature_version:
            failure_reasons.append("Incomplete provenance metadata (requires training_dataset_cutoff, feature_version, limitations).")

    return {
        "insufficient_data_reasons": insufficient_data_reasons,
        "failure_reasons": failure_reasons,
    }


def evaluate_promotion_readiness(
    mv: ForecastModelVersion,
    *,
    criteria: dict | None = None,
    manual_approved: bool = False,
    actor: str = "system",
) -> dict:
    """
    Phase 9.3A.1: Evaluate a ForecastModelVersion against promotion criteria.
    - Non-terminal EVALUATION_PENDING ('INSUFFICIENT_DATA') when dataset/sample gates are not yet met.
    - REJECTED when empirical evaluation fails or provenance/calibration/baselines are invalid.
    - APPROVED only when all criteria pass server-side AND manual_approved=True.
    """
    crit = criteria or DEFAULT_PROMOTION_CRITERIA
    check = verify_promotion_criteria_server_side(mv, criteria=crit)
    insuff = check["insufficient_data_reasons"]
    fails = check["failure_reasons"]

    # If the candidate simply lacks sufficient observations/samples, keep non-terminal
    if insuff and mv.is_empirical and (not mv.evaluation_run_id or mv.evaluation_run.eligibility_status == "insufficient_data"):
        if mv.lifecycle_status in ("REGISTERED", "DEVELOPMENT"):
            transition_model_lifecycle(
                mv,
                "EVALUATION_PENDING",
                reason="; ".join(insuff),
                actor=actor,
                criteria_snapshot=crit,
            )
        return {
            "approved": False,
            "outcome": "INSUFFICIENT_DATA",
            "lifecycle_status": mv.lifecycle_status,
            "reasons": insuff + fails,
        }

    if fails or insuff:
        all_reasons = fails + insuff
        if mv.lifecycle_status in ("REGISTERED", "DEVELOPMENT", "EVALUATION_PENDING", "EVALUATED"):
            transition_model_lifecycle(
                mv,
                "REJECTED",
                reason="; ".join(all_reasons),
                actor=actor,
                criteria_snapshot=crit,
            )
        return {
            "approved": False,
            "outcome": "REJECTED",
            "lifecycle_status": mv.lifecycle_status,
            "reasons": all_reasons,
        }

    if crit["require_manual_approval"]["value"] and not manual_approved:
        return {
            "approved": False,
            "outcome": "AWAITING_MANUAL_APPROVAL",
            "lifecycle_status": mv.lifecycle_status,
            "reasons": ["Technical criteria satisfied; awaiting explicit manual reviewer approval."],
        }

    transition_model_lifecycle(
        mv,
        "APPROVED",
        reason="Passed all promotion criteria with explicit manual approval.",
        actor=actor,
        criteria_snapshot=crit,
        manual_approved=True,
    )
    return {
        "approved": True,
        "outcome": "APPROVED",
        "lifecycle_status": mv.lifecycle_status,
        "reasons": [],
    }
