from django.db import models
from entities.models import TerritoryPair


class PayoffMatrix(models.Model):
    """
    Represents a strategic 2-player normal-form game matrix constructed from territory-pair
    event aggregates, sentiment trends, and geopolitical metrics.
    """

    territory_pair = models.ForeignKey(
        TerritoryPair, on_delete=models.CASCADE, related_name="payoff_matrices"
    )
    time_window_start = models.DateField(db_index=True)
    time_window_end = models.DateField(db_index=True)
    strategies_a = models.JSONField(
        default=list, help_text="Strategy action labels for player A (e.g. ['De-escalate', 'Escalate'])"
    )
    strategies_b = models.JSONField(
        default=list, help_text="Strategy action labels for player B (e.g. ['De-escalate', 'Escalate'])"
    )
    matrix_a = models.JSONField(
        help_text="2D nested list of payoffs for player A corresponding to strategy profile grid"
    )
    matrix_b = models.JSONField(
        help_text="2D nested list of payoffs for player B corresponding to strategy profile grid"
    )
    features_used = models.JSONField(
        default=dict,
        blank=True,
        help_text="Underlying feature inputs and weights used to derive payoff values (for transparency)",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Payoff Matrix"
        verbose_name_plural = "Payoff Matrices"
        ordering = ["-time_window_end"]

    def __str__(self):
        return f"Game [{self.territory_pair}] ({self.time_window_start} to {self.time_window_end})"


class EquilibriumResult(models.Model):
    """
    Stores computed Nash equilibria (Pure or Mixed) derived via nashpy for a given PayoffMatrix.
    """

    class EquilibriumType(models.TextChoices):
        PURE = "PURE", "Pure Strategy Nash Equilibrium"
        MIXED = "MIXED", "Mixed Strategy Nash Equilibrium"
        NO_STABLE = "NO_STABLE", "No Stable Equilibrium Found"

    payoff_matrix = models.ForeignKey(
        PayoffMatrix, on_delete=models.CASCADE, related_name="equilibria"
    )
    equilibrium_type = models.CharField(
        max_length=16,
        choices=EquilibriumType.choices,
        default=EquilibriumType.PURE,
    )
    profile_a = models.JSONField(
        help_text="Strategy probability distribution for player A (e.g. [0.75, 0.25])"
    )
    profile_b = models.JSONField(
        help_text="Strategy probability distribution for player B (e.g. [0.50, 0.50])"
    )
    expected_payoff_a = models.FloatField(null=True, blank=True)
    expected_payoff_b = models.FloatField(null=True, blank=True)
    interpretation = models.TextField(
        blank=True, help_text="Human-readable strategic interpretation and stability summary"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Equilibrium Result"
        verbose_name_plural = "Equilibrium Results"

    def __str__(self):
        return f"{self.get_equilibrium_type_display()} for Matrix #{self.payoff_matrix_id}"
