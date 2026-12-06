from django.contrib.gis.db import models
from django.db.models import Q


class HistoricalBoundary(models.Model):
    """
    PostGIS spatial model storing time-bounded geopolitical borders
    ingested from CShapes, historical-basemaps, or custom GeoJSON archives.
    """

    iso3 = models.CharField(
        max_length=16,
        db_index=True,
        help_text="Modern ISO3 code (e.g. IND) or historical entity code (e.g. SUN, YUG).",
    )
    entity_name = models.CharField(
        max_length=160,
        db_index=True,
        help_text="Historical polity or country name at the time of this border.",
    )
    cow_code = models.IntegerField(
        null=True,
        blank=True,
        db_index=True,
        help_text="Optional Correlates of War (COW) / CShapes numeric state code.",
    )
    start_year = models.IntegerField(
        db_index=True,
        help_text="First year (inclusive) this border geometry was active (e.g. 1816+).",
    )
    end_year = models.IntegerField(
        null=True,
        blank=True,
        db_index=True,
        help_text="Last year (inclusive) this border was active; NULL indicates ongoing.",
    )
    source_dataset = models.CharField(
        max_length=64,
        default="cshapes-2.0",
        help_text="Origin dataset identifier (e.g. cshapes-2.0, historical-basemaps).",
    )
    geom = models.MultiPolygonField(
        srid=4326,
        spatial_index=True,
        help_text="WGS84 (EPSG:4326) MultiPolygon geometry of the historical territory.",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Historical Boundary"
        verbose_name_plural = "Historical Boundaries"
        ordering = ["start_year", "entity_name"]
        indexes = [
            models.Index(
                fields=["iso3", "start_year", "end_year"],
                name="idx_hist_iso_years",
            ),
            models.Index(
                fields=["start_year", "end_year"],
                name="idx_hist_year_span",
            ),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["entity_name", "start_year", "source_dataset"],
                name="uniq_hist_boundary_snapshot",
            )
        ]

    @classmethod
    def for_year(cls, year: int):
        """Return all historical borders active during a given calendar year."""
        return cls.objects.filter(start_year__lte=year).filter(
            Q(end_year__gte=year) | Q(end_year__isnull=True)
        )

    def __str__(self):
        end = self.end_year if self.end_year is not None else "Present"
        return f"{self.entity_name} [{self.iso3}] ({self.start_year}-{end})"


class CShapes2Feature(models.Model):
    """
    Phase 8.5A: Isolated staging table for CShapes 2.0 historical boundary features
    (Schvitz et al. 2022, ETH Zurich ICR, CC BY-NC-SA 4.0).
    Kept strictly separate from HistoricalBoundary to preserve independent provenance.
    """

    source_feature_id = models.CharField(
        max_length=128,
        unique=True,
        db_index=True,
        help_text="Stable source-derived identifier (e.g. gw:<gwcode>:<start_date>:<end_date>:<seq>).",
    )
    dataset_version = models.CharField(max_length=64, default="CShapes-2.0")
    coding_system = models.CharField(
        max_length=32,
        default="gleditsch-ward",
        help_text="Explicitly selected state coding system (gleditsch-ward).",
    )
    gwcode = models.IntegerField(db_index=True, help_text="Original Gleditsch-Ward numeric state code.")
    cowcode = models.IntegerField(null=True, blank=True, db_index=True)
    cntry_name = models.CharField(max_length=160, db_index=True, help_text="Original CShapes cntry_name.")
    start_date = models.DateField(db_index=True, help_text="Exact CShapes valid-from date (gwsyear/month/day).")
    end_date = models.DateField(db_index=True, help_text="Exact CShapes valid-to date (gweyear/month/day).")
    political_status = models.CharField(
        max_length=64,
        default="independent_gw_state",
        db_index=True,
        help_text="Source political status (independent, colony, protectorate, leased, occupied, or independent_gw_state when omitted in GW GeoJSON).",
    )
    owner = models.IntegerField(
        null=True,
        blank=True,
        help_text="Ruling/sovereign state GW code where provided for dependent/occupied territories.",
    )
    capname = models.CharField(max_length=160, blank=True)
    caplong = models.FloatField(null=True, blank=True)
    caplat = models.FloatField(null=True, blank=True)
    area_source = models.FloatField(null=True, blank=True, help_text="Original CShapes area attribute.")
    area_computed_km2 = models.FloatField(
        null=True, blank=True, help_text="Reproducible equal-area (EPSG:6933) area in sq km."
    )
    btype = models.IntegerField(null=True, blank=True, help_text="Border-definition indicator where provided.")
    source_crs = models.CharField(max_length=32, default="EPSG:4326")
    storage_crs = models.CharField(max_length=32, default="EPSG:4326")
    geom = models.MultiPolygonField(
        srid=4326,
        spatial_index=True,
        help_text="Original source geometry preserved without simplification or repair.",
    )
    geom_is_valid = models.BooleanField(default=True, db_index=True)
    geom_valid_reason = models.CharField(max_length=255, blank=True)
    geom_is_empty = models.BooleanField(default=False, db_index=True)
    geom_is_zero_area = models.BooleanField(default=False, db_index=True)
    raw_properties = models.JSONField(default=dict, blank=True)
    source = models.ForeignKey(
        "entities.HistoricalSource",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="cshapes2_features",
    )
    source_checksum = models.CharField(max_length=64, blank=True)
    retrieved_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "CShapes 2.0 Feature"
        verbose_name_plural = "CShapes 2.0 Features"
        ordering = ["gwcode", "start_date"]
        indexes = [
            models.Index(fields=["gwcode", "start_date", "end_date"], name="idx_cshapes2_gw_dates"),
            models.Index(fields=["start_date", "end_date"], name="idx_cshapes2_dates"),
        ]

    @classmethod
    def active_on(cls, ref_date):
        """Return CShapes 2.0 features strictly valid on ref_date (never extrapolates outside 1886-2019)."""
        return cls.objects.filter(start_date__lte=ref_date, end_date__gte=ref_date)

    def __str__(self):
        return f"{self.cntry_name} [GW:{self.gwcode}] ({self.start_date}..{self.end_date})"


class CShapesCanonicalCrosswalk(models.Model):
    """
    Phase 8.5A / 8.5C: Separate candidate crosswalk adjudication layer between CShapes 2.0
    polities and CureConflict CanonicalHistoricalEntity records.
    Never automatically approves candidates or creates canonical entities/aliases.
    """

    MATCH_CHOICES = [
        ("exact", "Exact Identity"),
        ("plausible", "Plausible Identity"),
        ("ambiguous", "Ambiguous Identity"),
        ("unresolved", "Unresolved Identity"),
    ]
    REVIEW_CHOICES = [
        ("approved_date_bounded", "Approved (Date-Bounded)"),
        ("approved_full_period", "Approved (Full Period)"),
        ("pending_review", "Pending Review"),
        ("rejected", "Rejected"),
        ("unresolved", "Unresolved"),
        ("superseded", "Superseded"),
    ]
    EVIDENCE_QUALITY_CHOICES = [
        ("primary_statutory", "Primary / Statutory Evidence"),
        ("secondary_scholarly", "Secondary Scholarly Evidence"),
        ("dataset_derived", "Dataset-Derived Evidence"),
        ("conflicting", "Conflicting Evidence"),
        ("insufficient", "Insufficient Evidence"),
    ]

    cshapes_gwcode = models.IntegerField(db_index=True)
    cshapes_name = models.CharField(max_length=160, db_index=True)
    cshapes_status = models.CharField(max_length=64, default="independent_gw_state")
    cshapes_start_date = models.DateField()
    cshapes_end_date = models.DateField()
    candidate_entity = models.ForeignKey(
        "entities.CanonicalHistoricalEntity",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="cshapes_crosswalk_candidates",
    )
    match_classification = models.CharField(max_length=24, choices=MATCH_CHOICES, default="unresolved", db_index=True)
    temporal_compatible = models.BooleanField(default=False)
    political_status_compatible = models.BooleanField(default=True)
    proposed_valid_from = models.DateField(null=True, blank=True, help_text="Proposed date-bounded mapping start date (not approved until review_status is approved_*).")
    proposed_valid_to = models.DateField(null=True, blank=True, help_text="Proposed date-bounded mapping end date (not approved until review_status is approved_*).")
    political_identity_interpretation = models.TextField(blank=True)
    territorial_continuity_note = models.TextField(blank=True, help_text="Distinguishes territorial continuity from political identity.")
    evidence_references = models.JSONField(default=list, blank=True)
    evidence_quality = models.CharField(max_length=32, choices=EVIDENCE_QUALITY_CHOICES, default="dataset_derived")
    contradictory_evidence = models.TextField(blank=True)
    matching_rationale = models.TextField()
    evidence_source = models.CharField(max_length=255, default="CShapes-2.0 (Schvitz et al. 2022)")
    review_status = models.CharField(max_length=32, choices=REVIEW_CHOICES, default="pending_review", db_index=True)
    review_rationale = models.TextField(blank=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)
    reviewer_identity = models.CharField(max_length=128, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "CShapes Canonical Crosswalk Candidate"
        verbose_name_plural = "CShapes Canonical Crosswalk Candidates"
        constraints = [
            models.UniqueConstraint(
                fields=["cshapes_gwcode", "cshapes_name", "candidate_entity"],
                name="uniq_cshapes_crosswalk_candidate",
            )
        ]
        ordering = ["cshapes_gwcode", "cshapes_name"]

    def is_approved_for_date(self, ref_date) -> bool:
        """
        Return True ONLY if explicitly approved and ref_date falls strictly inside the
        approved interval. Pending, rejected, unresolved, or superseded mappings always return False.
        """
        if self.review_status == "approved_date_bounded":
            if self.proposed_valid_from is None or self.proposed_valid_to is None:
                return False
            return self.proposed_valid_from <= ref_date <= self.proposed_valid_to
        if self.review_status == "approved_full_period":
            return self.cshapes_start_date <= ref_date <= self.cshapes_end_date
        return False

    def __str__(self):
        target = self.candidate_entity.canonical_id if self.candidate_entity else "UNRESOLVED"
        return f"GW:{self.cshapes_gwcode} {self.cshapes_name} -> {target} ({self.match_classification})"


class CShapesCrosswalkAdjudicationLog(models.Model):
    """
    Phase 8.5C: Append-only immutable audit log of CShapes crosswalk review proposals
    and adjudication decisions.
    """

    crosswalk = models.ForeignKey(
        CShapesCanonicalCrosswalk,
        on_delete=models.CASCADE,
        related_name="adjudication_logs",
    )
    previous_status = models.CharField(max_length=32)
    new_status = models.CharField(max_length=32)
    proposed_valid_from = models.DateField(null=True, blank=True)
    proposed_valid_to = models.DateField(null=True, blank=True)
    evidence_quality = models.CharField(max_length=32, default="dataset_derived")
    evidence_references = models.JSONField(default=list, blank=True)
    rationale = models.TextField()
    reviewer_identity = models.CharField(max_length=128, default="system:phase85c-proposal")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "CShapes Crosswalk Adjudication Log"
        verbose_name_plural = "CShapes Crosswalk Adjudication Logs"
        ordering = ["-created_at", "-id"]

    def save(self, *args, **kwargs):
        if self.pk is not None:
            raise ValueError("CShapesCrosswalkAdjudicationLog entries are append-only and immutable.")
        super().save(*args, **kwargs)

    def __str__(self):
        return f"Log#{self.pk} CW#{self.crosswalk_id}: {self.previous_status} -> {self.new_status}"
