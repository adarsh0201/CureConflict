from django.conf import settings
from django.db import models
from django.core.exceptions import ValidationError

if getattr(settings, "USE_POSTGIS", False):
    from .gis_models import HistoricalBoundary  # noqa: F401

class Territory(models.Model):
    """
    Represents a sovereign country, region, or geopolitical entity.
    """

    name = models.CharField(max_length=128, unique=True, db_index=True)
    iso2 = models.CharField(max_length=2, unique=True, db_index=True)
    iso3 = models.CharField(max_length=3, unique=True, db_index=True)
    region = models.CharField(max_length=64, blank=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Territory"
        verbose_name_plural = "Territories"
        ordering = ["name"]

    def __str__(self):
        return f"{self.name} ({self.iso3})"


class TerritoryPair(models.Model):
    """
    Represents a bilateral relationship between two geopolitical entities for conflict
    and tension tracking (e.g. India-Pakistan, China-India, Russia-Ukraine).
    """

    territory_a = models.ForeignKey(
        Territory, on_delete=models.CASCADE, related_name="pairs_as_a"
    )
    territory_b = models.ForeignKey(
        Territory, on_delete=models.CASCADE, related_name="pairs_as_b"
    )
    is_active = models.BooleanField(default=True, db_index=True)
    description = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Territory Pair"
        verbose_name_plural = "Territory Pairs"
        constraints = [
            models.UniqueConstraint(
                fields=["territory_a", "territory_b"],
                name="unique_territory_pair_relationship",
            )
        ]
        ordering = ["territory_a__iso3", "territory_b__iso3"]

    def clean(self):
        if self.territory_a_id and self.territory_b_id:
            if self.territory_a_id == self.territory_b_id:
                raise ValidationError("A territory pair cannot pair a country with itself.")
            # Enforce canonical ordering (alphabetical by ISO3)
            if self.territory_a.iso3 > self.territory_b.iso3:
                self.territory_a, self.territory_b = self.territory_b, self.territory_a

    def save(self, *args, **kwargs):
        self.clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.territory_a.iso3} <-> {self.territory_b.iso3}"
