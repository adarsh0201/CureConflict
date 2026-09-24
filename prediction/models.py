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
