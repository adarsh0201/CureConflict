from django.core.exceptions import ValidationError
from django.db import models
from entities.models import TerritoryPair


class RiskScore(models.Model):
    """
    Rolling conflict-escalation risk forecasts over defined time windows (e.g. 3 months)
    with confidence intervals and full SHAP feature attribution breakdown.
    Adheres strictly to ViEWS methodology: calibrated probabilities, no point dates.
    """

    territory_pair = models.ForeignKey(
        TerritoryPair, on_delete=models.CASCADE, related_name="risk_scores"
    )
    forecast_window_start = models.DateField(db_index=True)
    forecast_window_end = models.DateField(db_index=True)
    risk_probability = models.FloatField(
        help_text="Calibrated escalation probability (0.0 to 1.0)"
    )
    confidence_lower = models.FloatField(
        null=True, blank=True, help_text="Lower bound of 90% confidence interval"
    )
    confidence_upper = models.FloatField(
        null=True, blank=True, help_text="Upper bound of 90% confidence interval"
    )
    brier_score_benchmark = models.FloatField(
        null=True, blank=True, help_text="Historical validation Brier score calibration metric"
    )
    model_version = models.CharField(
        max_length=64, default="xgb-v0.1-walkforward"
    )
    shap_breakdown = models.JSONField(
        default=dict,
        help_text="Dictionary of feature attributions (feature_name: shap_value)",
    )
    computed_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Risk Score"
        verbose_name_plural = "Risk Scores"
        ordering = ["-computed_at"]
        indexes = [
            models.Index(fields=["territory_pair", "forecast_window_end"]),
        ]

    def __str__(self):
        return (
            f"Risk [{self.territory_pair}]: {self.risk_probability:.1%} "
            f"({self.forecast_window_start} to {self.forecast_window_end})"
        )


class ForecastEvaluationRun(models.Model):
    """
    Phase 9.2: Auditable chronological evaluation & baseline run record for Track B.
    Explicitly separates empirical evaluations from synthetic experiments and stores
    insufficient-data outcomes without fabricating metrics.
    """

    ELIGIBILITY_CHOICES = [
        ("eligible", "Eligible"),
        ("insufficient_data", "Insufficient Data"),
        ("unevaluable", "Unevaluable"),
    ]
    BASELINE_CHOICES = [
        ("persistence", "Persistence Baseline"),
        ("base_rate", "Training Base-Rate Baseline"),
        ("logistic_regression", "L2 Logistic Regression Baseline"),
        ("none", "None (Insufficient Data)"),
    ]

    evaluation_id = models.CharField(max_length=64, unique=True, db_index=True)
    scope_type = models.CharField(max_length=24, db_index=True)  # territory | territory_pair | global_stream
    scope_identifier = models.CharField(max_length=64, db_index=True)
    dataset_cutoff_at = models.DateTimeField(db_index=True)
    observation_start = models.DateField(null=True, blank=True)
    observation_end = models.DateField(null=True, blank=True)
    forecast_horizon_days = models.IntegerField(default=7)
    observation_count = models.IntegerField(default=0)
    active_observation_days = models.IntegerField(default=0)
    train_sample_count = models.IntegerField(default=0)
    eval_sample_count = models.IntegerField(default=0)
    baseline_type = models.CharField(max_length=32, choices=BASELINE_CHOICES, default="none")
    metrics = models.JSONField(default=dict, blank=True)
    calibration = models.JSONField(default=dict, blank=True)
    confidence_intervals = models.JSONField(default=dict, blank=True)
    eligibility_status = models.CharField(max_length=24, choices=ELIGIBILITY_CHOICES, default="insufficient_data", db_index=True)
    insufficient_data_reason = models.TextField(blank=True)
    feature_methodology_version = models.CharField(max_length=64, default="trackb-features-v1.0")
    limitations_and_provenance = models.JSONField(default=dict, blank=True)
    is_empirical = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Forecast Evaluation Run"
        verbose_name_plural = "Forecast Evaluation Runs"
        ordering = ["-created_at"]

    def __str__(self):
        return f"Eval {self.evaluation_id} [{self.scope_identifier}] -> {self.eligibility_status}"


class ForecastModelVersionQuerySet(models.QuerySet):
    """Enforces immutability and lifecycle safeguards on bulk ORM operations."""

    def update(self, **kwargs):
        forbidden = set(ForecastModelVersion.IMMUTABLE_SPEC_FIELDS) | {"lifecycle_status"}
        hit = forbidden.intersection(kwargs.keys())
        if hit:
            raise ValidationError(
                f"Cannot bulk-update immutable/lifecycle fields on ForecastModelVersion: {sorted(hit)}."
            )
        if self.filter(lifecycle_status="APPROVED").exists():
            raise ValidationError("Cannot bulk-update metadata on APPROVED ForecastModelVersion records.")
        return super().update(**kwargs)


class ForecastModelVersionManager(models.Manager):
    def get_queryset(self):
        return ForecastModelVersionQuerySet(self.model, using=self._db)

    def bulk_update(self, objs, fields, **kwargs):
        forbidden = set(ForecastModelVersion.IMMUTABLE_SPEC_FIELDS) | {"lifecycle_status"}
        hit = forbidden.intersection(fields)
        if hit:
            raise ValidationError(
                f"Cannot bulk_update immutable/lifecycle fields on ForecastModelVersion: {sorted(hit)}."
            )
        for obj in objs:
            if obj.lifecycle_status == "APPROVED":
                raise ValidationError("Cannot bulk_update an APPROVED ForecastModelVersion.")
        return super().bulk_update(objs, fields, **kwargs)

    def bulk_create(self, objs, **kwargs):
        for obj in objs:
            if not obj.is_empirical:
                raise ValidationError("Synthetic models cannot be bulk-created as empirical ForecastModelVersion.")
            if obj.lifecycle_status not in ("REGISTERED", "DEVELOPMENT"):
                raise ValidationError("ForecastModelVersion must be created in REGISTERED or DEVELOPMENT status.")
        return super().bulk_create(objs, **kwargs)


class ForecastModelVersion(models.Model):
    """
    Phase 9.3A: Immutable model registry entry for Track B geopolitical forecasting.
    Changes to features, labels, config, or algorithm require a new version.
    """

    LIFECYCLE_CHOICES = [
        ("REGISTERED", "Registered"),
        ("DEVELOPMENT", "Development"),
        ("EVALUATION_PENDING", "Evaluation Pending"),
        ("EVALUATED", "Evaluated"),
        ("APPROVED", "Approved"),
        ("REJECTED", "Rejected"),
        ("RETIRED", "Retired"),
    ]
    TARGET_TYPE_CHOICES = [
        ("territory", "Territory"),
        ("territory_pair", "Territory Pair"),
    ]

    IMMUTABLE_SPEC_FIELDS = (
        "model_id",
        "model_family",
        "algorithm",
        "version",
        "target_type",
        "target_definition",
        "feature_schema",
        "feature_version",
        "forecast_horizon_days",
        "training_config",
        "pipeline_version",
        "is_empirical",
    )

    model_id = models.CharField(max_length=64, unique=True, db_index=True)
    model_family = models.CharField(max_length=64, db_index=True)
    algorithm = models.CharField(max_length=64)
    version = models.CharField(max_length=32)
    target_type = models.CharField(max_length=24, choices=TARGET_TYPE_CHOICES, db_index=True)
    target_definition = models.TextField()
    feature_schema = models.JSONField(default=list)
    feature_version = models.CharField(max_length=64, default="trackb-features-v1.0")
    forecast_horizon_days = models.IntegerField(default=7)
    training_dataset_cutoff = models.DateTimeField(null=True, blank=True)
    training_window_start = models.DateField(null=True, blank=True)
    training_window_end = models.DateField(null=True, blank=True)
    training_sample_count = models.IntegerField(default=0)
    positive_sample_count = models.IntegerField(default=0)
    negative_sample_count = models.IntegerField(default=0)
    eligible_identifiers = models.JSONField(default=list, blank=True)
    evaluation_run = models.ForeignKey(
        ForecastEvaluationRun,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="model_versions",
    )
    baseline_comparison = models.JSONField(default=dict, blank=True)
    evaluation_metrics = models.JSONField(default=dict, blank=True)
    calibration_info = models.JSONField(default=dict, blank=True)
    uncertainty_info = models.JSONField(default=dict, blank=True)
    limitations = models.TextField(blank=True)
    training_config = models.JSONField(default=dict, blank=True)
    pipeline_version = models.CharField(max_length=64, default="phase9.3a-infra-v1.0")
    is_empirical = models.BooleanField(default=True)
    lifecycle_status = models.CharField(max_length=24, choices=LIFECYCLE_CHOICES, default="REGISTERED", db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)

    objects = ForecastModelVersionManager()

    class Meta:
        verbose_name = "Forecast Model Version"
        verbose_name_plural = "Forecast Model Versions"
        constraints = [
            models.UniqueConstraint(
                fields=["model_family", "algorithm", "version"],
                name="uniq_model_family_algo_version",
            )
        ]
        ordering = ["-created_at"]

    def save(self, *args, **kwargs):
        if self.pk is None:
            if not self.is_empirical:
                raise ValidationError("Synthetic models cannot be registered as empirical ForecastModelVersion.")
            if self.lifecycle_status not in ("REGISTERED", "DEVELOPMENT"):
                raise ValidationError("New ForecastModelVersion must start in REGISTERED or DEVELOPMENT status.")
        else:
            orig = ForecastModelVersion.objects.filter(pk=self.pk).first()
            if orig is not None:
                for fld in self.IMMUTABLE_SPEC_FIELDS:
                    if getattr(orig, fld) != getattr(self, fld):
                        raise ValidationError(
                            f"ForecastModelVersion field '{fld}' is immutable after registration; create a new version instead."
                        )
                if orig.lifecycle_status != self.lifecycle_status and not getattr(self, "_via_registry_transition", False):
                    raise ValidationError(
                        "Direct lifecycle_status modification is prohibited; use transition_model_lifecycle()."
                    )
                if orig.lifecycle_status == "APPROVED":
                    # Approved model metadata cannot be altered; only retirement is permitted
                    for fld in (
                        "training_dataset_cutoff",
                        "training_window_start",
                        "training_window_end",
                        "training_sample_count",
                        "positive_sample_count",
                        "negative_sample_count",
                        "eligible_identifiers",
                        "evaluation_run_id",
                        "baseline_comparison",
                        "evaluation_metrics",
                        "calibration_info",
                        "uncertainty_info",
                        "limitations",
                    ):
                        if getattr(orig, fld) != getattr(self, fld):
                            raise ValidationError(
                                f"Cannot modify '{fld}' on an APPROVED ForecastModelVersion."
                            )
                    if self.lifecycle_status not in ("APPROVED", "RETIRED"):
                        raise ValidationError("APPROVED model can only transition to RETIRED.")
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.model_id} ({self.algorithm} v{self.version}) [{self.lifecycle_status}]"


class ModelLifecycleAudit(models.Model):
    """Immutable audit trail of ForecastModelVersion lifecycle transitions."""

    model_version = models.ForeignKey(
        ForecastModelVersion,
        on_delete=models.CASCADE,
        related_name="lifecycle_audits",
    )
    from_status = models.CharField(max_length=24, blank=True)
    to_status = models.CharField(max_length=24)
    actor = models.CharField(max_length=64, default="system")
    reason = models.TextField()
    criteria_snapshot = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Model Lifecycle Audit"
        verbose_name_plural = "Model Lifecycle Audits"
        ordering = ["created_at"]

    def __str__(self):
        return f"{self.model_version.model_id}: {self.from_status or 'INIT'} -> {self.to_status}"
