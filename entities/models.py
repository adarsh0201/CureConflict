from django.conf import settings
from django.db import models
from django.core.exceptions import ValidationError

if getattr(settings, "USE_POSTGIS", False):
    from .gis_models import (  # noqa: F401
        CShapes2Feature,
        CShapesCanonicalCrosswalk,
        CShapesCrosswalkAdjudicationLog,
        HistoricalBoundary,
    )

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


class CanonicalHistoricalEntity(models.Model):
    """
    Canonical registry for historical polities and sovereign states.
    Prevents silent merging of distinct polities that share similar names
    while unifying fragmented dataset codes (e.g. OTTOMAN EMP / OTTOMAN EMPIRE).
    """

    CONFIDENCE_CHOICES = [
        ("high", "High"),
        ("moderate", "Moderate"),
        ("caution", "Caution"),
    ]
    VERIFICATION_CHOICES = [
        ("verified", "Verified"),
        ("provisional", "Provisional"),
        ("disputed", "Disputed"),
    ]

    canonical_id = models.CharField(max_length=64, unique=True, db_index=True)
    primary_name = models.CharField(max_length=160, unique=True, db_index=True)
    classification = models.CharField(max_length=64, default="Historical Polity")
    start_year = models.IntegerField(null=True, blank=True, db_index=True)
    end_year = models.IntegerField(null=True, blank=True, db_index=True)
    identity_confidence = models.CharField(max_length=16, choices=CONFIDENCE_CHOICES, default="moderate")
    verification_status = models.CharField(max_length=24, choices=VERIFICATION_CHOICES, default="provisional")
    source_reference = models.CharField(max_length=255, default="historical-basemaps")
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Canonical Historical Entity"
        verbose_name_plural = "Canonical Historical Entities"
        ordering = ["primary_name"]

    def __str__(self):
        return f"{self.primary_name} [{self.canonical_id}]"


class HistoricalEntityAlias(models.Model):
    """
    Maps historical name variants and truncated dataset codes to a single
    CanonicalHistoricalEntity while preserving original dataset identifiers.
    """

    ALIAS_TYPE_CHOICES = [
        ("canonical", "Canonical Name"),
        ("truncated_code", "Truncated Dataset Code"),
        ("historical_variant", "Historical Name Variant"),
        ("iso3", "ISO3 / Dataset Code"),
    ]

    entity = models.ForeignKey(
        CanonicalHistoricalEntity,
        on_delete=models.CASCADE,
        related_name="aliases",
    )
    alias_name = models.CharField(max_length=160, db_index=True)
    dataset_code = models.CharField(max_length=64, blank=True, db_index=True)
    source_dataset = models.CharField(max_length=64, default="historical-basemaps")
    alias_type = models.CharField(max_length=32, choices=ALIAS_TYPE_CHOICES, default="iso3")
    is_ambiguous = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Historical Entity Alias"
        verbose_name_plural = "Historical Entity Aliases"
        constraints = [
            models.UniqueConstraint(
                fields=["entity", "alias_name", "dataset_code", "source_dataset"],
                name="uniq_hist_entity_alias",
            )
        ]
        ordering = ["entity__primary_name", "alias_name", "dataset_code"]

    def __str__(self):
        return f"{self.alias_name} ({self.dataset_code}) -> {self.entity.canonical_id}"


class HistoricalSource(models.Model):
    """
    Structured provenance registry for historical boundary and lineage datasets.
    Links to HistoricalBoundary.source_dataset via `dataset_key`.
    """

    VERIFICATION_CHOICES = [
        ("verified", "Verified"),
        ("partially_verified", "Partially Verified"),
        ("unverified", "Unverified"),
    ]

    dataset_key = models.CharField(max_length=64, unique=True, db_index=True)
    title = models.CharField(max_length=200)
    publisher = models.CharField(max_length=160)
    source_url = models.URLField(blank=True)
    reference_citation = models.CharField(max_length=255, blank=True)
    publication_date = models.DateField(null=True, blank=True)
    coverage_start_year = models.IntegerField(null=True, blank=True)
    coverage_end_year = models.IntegerField(null=True, blank=True)
    verification_status = models.CharField(max_length=24, choices=VERIFICATION_CHOICES, default="partially_verified")
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Historical Source"
        verbose_name_plural = "Historical Sources"
        ordering = ["dataset_key"]

    def __str__(self):
        return f"{self.title} [{self.dataset_key}]"


class LineageVerificationRecord(models.Model):
    """
    Audited verification record for historical lineage transitions.
    Distinguishes verified, partially_verified, unverified, and conflicting claims.
    """

    STATUS_CHOICES = [
        ("verified", "Verified"),
        ("partially_verified", "Partially Verified"),
        ("unverified", "Unverified"),
        ("conflicting", "Conflicting"),
    ]

    source_entity_id = models.CharField(max_length=64, db_index=True)
    target_entity_id = models.CharField(max_length=64, db_index=True)
    relationship_type = models.CharField(max_length=32)
    transition_year = models.IntegerField(db_index=True)
    verification_status = models.CharField(max_length=24, choices=STATUS_CHOICES, default="unverified")
    chronology_valid = models.BooleanField(default=True)
    has_evidence = models.BooleanField(default=False)
    evidence_summary = models.TextField(blank=True)
    source = models.ForeignKey(HistoricalSource, null=True, blank=True, on_delete=models.SET_NULL)
    conflict_notes = models.TextField(blank=True)
    checked_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Lineage Verification Record"
        verbose_name_plural = "Lineage Verification Records"
        constraints = [
            models.UniqueConstraint(
                fields=["source_entity_id", "target_entity_id", "relationship_type", "transition_year"],
                name="uniq_lineage_verification_edge",
            )
        ]
        ordering = ["transition_year", "source_entity_id"]

    def __str__(self):
        return f"{self.source_entity_id} -[{self.relationship_type}@{self.transition_year}]-> {self.target_entity_id} ({self.verification_status})"
