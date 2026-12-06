from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from entities.models import CanonicalHistoricalEntity, HistoricalSource, Territory
from ingestion.models import RawEvent

if getattr(settings, "USE_POSTGIS", False):
    from django.contrib.gis.db import models as gis_models
    from entities.gis_models import HistoricalBoundary


class ProcessedEvent(models.Model):
    """
    Structured, NLP-enriched event with extracted entities, sentiment, CAMEO categorization,
    and linked territory references.
    """

    class EventCategory(models.TextChoices):
        POLITICS = "POLITICS", "Politics & Governance"
        MILITARY = "MILITARY", "Military & Security"
        DIPLOMACY = "DIPLOMACY", "Diplomacy & International Relations"
        BUSINESS = "BUSINESS", "Business & Economy"
        CRIME = "CRIME", "Crime & Law Enforcement"
        RELIGION = "RELIGION", "Religion & Social Conflict"
        SPORTS = "SPORTS", "Sports & Culture"
        OTHER = "OTHER", "Other / General"

    raw_event = models.OneToOneField(
        RawEvent, on_delete=models.CASCADE, related_name="processed_event"
    )
    primary_territory = models.ForeignKey(
        Territory,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="primary_events",
        help_text="Main actor or location country",
    )
    secondary_territory = models.ForeignKey(
        Territory,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="secondary_events",
        help_text="Target or second country involved",
    )
    category = models.CharField(
        max_length=20,
        choices=EventCategory.choices,
        default=EventCategory.POLITICS,
        db_index=True,
    )
    cameo_code = models.CharField(
        max_length=16,
        blank=True,
        db_index=True,
        help_text="CAMEO event taxonomy code (e.g. 020, 190)",
    )
    goldstein_score = models.FloatField(
        null=True,
        blank=True,
        help_text="Goldstein scale theoretical score (-10.0 to +10.0)",
    )
    sentiment_score = models.FloatField(
        null=True,
        blank=True,
        help_text="NLP sentiment compound score (-1.0 negative to +1.0 positive)",
    )
    entities_detected = models.JSONField(
        default=list,
        blank=True,
        help_text="List of NER extracted entities (GPE, ORG, PERSON, etc.)",
    )
    processed_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Processed Event"
        verbose_name_plural = "Processed Events"
        ordering = ["-raw_event__published_at"]
        indexes = [
            models.Index(fields=["category", "processed_at"]),
            models.Index(fields=["primary_territory", "secondary_territory"]),
            models.Index(fields=["cameo_code"]),
        ]

    def __str__(self):
        pri = self.primary_territory.iso3 if self.primary_territory else "N/A"
        sec = self.secondary_territory.iso3 if self.secondary_territory else "N/A"
        return f"[{self.category}] {pri} <-> {sec} | {self.raw_event.title[:30]}"


class TerritoryResolutionAudit(models.Model):
    """
    Phase 9.1: Auditable, reversible territory attribution record for ProcessedEvent.
    Preserves provenance, matched aliases, confidence, ambiguity flags, and prior state.
    """

    STATUS_CHOICES = [
        ("resolved", "Resolved"),
        ("partially_resolved", "Partially Resolved"),
        ("ambiguous", "Ambiguous"),
        ("unresolved", "Unresolved"),
        ("not_applicable", "Not Applicable (Non-Territorial)"),
    ]
    CONFIDENCE_CHOICES = [
        ("high", "High"),
        ("moderate", "Moderate"),
        ("low", "Low"),
        ("none", "None"),
    ]

    processed_event = models.OneToOneField(
        ProcessedEvent, on_delete=models.CASCADE, related_name="resolution_audit"
    )
    resolution_status = models.CharField(max_length=24, choices=STATUS_CHOICES, db_index=True)
    resolution_method = models.CharField(max_length=64, default="none")
    resolution_confidence = models.CharField(max_length=16, choices=CONFIDENCE_CHOICES, default="none")
    matched_primary_alias = models.CharField(max_length=160, blank=True)
    matched_secondary_alias = models.CharField(max_length=160, blank=True)
    requires_human_review = models.BooleanField(default=False, db_index=True)
    provenance = models.JSONField(default=dict, blank=True)
    candidate_matches = models.JSONField(default=list, blank=True)
    previous_primary_territory = models.ForeignKey(
        Territory,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    previous_secondary_territory = models.ForeignKey(
        Territory,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    resolved_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Territory Resolution Audit"
        verbose_name_plural = "Territory Resolution Audits"
        ordering = ["-resolved_at"]

    def __str__(self):
        return f"Audit PE#{self.processed_event_id} [{self.resolution_status}/{self.resolution_confidence}]"


if getattr(settings, "USE_POSTGIS", False):

    class HistoricalEvent(models.Model):
        """
        Phase 7: Structured historical event registry supporting wars, battles,
        treaties, revolutions, annexations, independence, political transitions,
        economic crises, and diplomatic events with PostGIS spatial context.
        """

        class Category(models.TextChoices):
            WAR = "WAR", "War"
            BATTLE = "BATTLE", "Battle"
            TREATY = "TREATY", "Treaty"
            REVOLUTION = "REVOLUTION", "Revolution"
            ANNEXATION = "ANNEXATION", "Annexation"
            INDEPENDENCE = "INDEPENDENCE", "Independence"
            POLITICAL_TRANSITION = "POLITICAL_TRANSITION", "Political Transition"
            ECONOMIC_CRISIS = "ECONOMIC_CRISIS", "Economic Crisis"
            DIPLOMATIC = "DIPLOMATIC", "Diplomatic Event"

        VERIFICATION_CHOICES = [
            ("verified", "Verified"),
            ("partially_verified", "Partially Verified"),
            ("unverified", "Unverified"),
        ]

        EVIDENCE_VERIFICATION_CHOICES = [
            ("source_recorded", "Source-Recorded"),
            ("partially_corroborated", "Partially Corroborated"),
            ("independently_corroborated", "Independently Corroborated"),
            ("conflicting_evidence", "Conflicting Evidence"),
            ("unverified", "Unverified"),
        ]

        DATE_PRECISION_CHOICES = [
            ("exact", "Exact Date"),
            ("year", "Year"),
            ("decade", "Decade"),
            ("century", "Century"),
            ("approximate", "Approximate"),
            ("unknown", "Unknown"),
        ]

        event_code = models.CharField(max_length=64, unique=True, db_index=True)
        name = models.CharField(max_length=200, db_index=True)
        category = models.CharField(max_length=32, choices=Category.choices, db_index=True)
        start_year = models.IntegerField(db_index=True)
        start_date = models.DateField(null=True, blank=True)
        end_year = models.IntegerField(null=True, blank=True, db_index=True)
        end_date = models.DateField(null=True, blank=True)
        date_precision = models.CharField(max_length=16, choices=DATE_PRECISION_CHOICES, default="year")
        historical_period = models.CharField(max_length=64, blank=True, default="")
        actors = models.JSONField(default=list, blank=True)
        description = models.TextField()
        primary_source = models.ForeignKey(
            HistoricalSource,
            null=True,
            blank=True,
            on_delete=models.SET_NULL,
            related_name="primary_historical_events",
        )
        secondary_source_ref = models.CharField(max_length=255, blank=True)
        source_url = models.URLField(blank=True)
        publication_details = models.CharField(max_length=255, blank=True)
        location_name = models.CharField(max_length=160, blank=True)
        location_geom = gis_models.PointField(srid=4326, null=True, blank=True, spatial_index=True)
        associated_snapshot = models.ForeignKey(
            HistoricalBoundary,
            null=True,
            blank=True,
            on_delete=models.SET_NULL,
            related_name="correlated_events",
        )
        verification_status = models.CharField(max_length=24, choices=VERIFICATION_CHOICES, default="verified")
        evidence_verification_status = models.CharField(
            max_length=32,
            choices=EVIDENCE_VERIFICATION_CHOICES,
            default="source_recorded",
            db_index=True,
        )
        evidence_notes = models.TextField(blank=True)
        confidence_score = models.FloatField(default=0.9)
        wikidata_qid = models.CharField(max_length=32, blank=True, db_index=True)
        created_at = models.DateTimeField(auto_now_add=True)
        updated_at = models.DateTimeField(auto_now=True)

        class Meta:
            verbose_name = "Historical Event"
            verbose_name_plural = "Historical Events"
            ordering = ["start_year", "name"]
            indexes = [
                models.Index(fields=["category", "start_year"]),
            ]

        def clean(self):
            if self.end_year is not None and self.end_year < self.start_year:
                raise ValidationError("end_year cannot precede start_year.")
            if self.start_date and self.end_date and self.end_date < self.start_date:
                raise ValidationError("end_date cannot precede start_date.")

        def save(self, *args, **kwargs):
            self.clean()
            super().save(*args, **kwargs)

        def __str__(self):
            return f"{self.name} ({self.start_year}) [{self.category}]"

    class HistoricalEventEntityLink(models.Model):
        """
        Explicitly typed association between a HistoricalEvent and a CanonicalHistoricalEntity,
        distinguishing directly documented links from geographic/inferred/unknown correlations.
        """

        ASSOCIATION_CHOICES = [
            ("directly_documented", "Directly Documented"),
            ("geographically_correlated", "Geographically Correlated"),
            ("inferred", "Inferred"),
            ("unknown", "Unknown"),
        ]
        RELATIONSHIP_CHOICES = [
            ("PARTICIPATED_IN", "Participated In"),
            ("INITIATED", "Initiated"),
            ("CONQUERED", "Conquered"),
            ("ANNEXED", "Annexed"),
            ("SIGNED", "Signed"),
            ("ESTABLISHED", "Established"),
            ("DISSOLVED", "Dissolved"),
            ("SUCCEEDED", "Succeeded"),
            ("INVOLVED_IN", "Involved In"),
        ]

        event = models.ForeignKey(HistoricalEvent, on_delete=models.CASCADE, related_name="entity_links")
        entity = models.ForeignKey(CanonicalHistoricalEntity, on_delete=models.CASCADE, related_name="event_links")
        association_type = models.CharField(max_length=32, choices=ASSOCIATION_CHOICES, default="directly_documented")
        relationship_type = models.CharField(max_length=32, choices=RELATIONSHIP_CHOICES, default="INVOLVED_IN")
        role = models.CharField(max_length=64, blank=True)
        notes = models.TextField(blank=True)
        created_at = models.DateTimeField(auto_now_add=True)

        class Meta:
            verbose_name = "Historical Event Entity Link"
            verbose_name_plural = "Historical Event Entity Links"
            constraints = [
                models.UniqueConstraint(
                    fields=["event", "entity", "association_type"],
                    name="uniq_hist_event_entity_link",
                )
            ]

        def __str__(self):
            return f"{self.event.event_code} -> {self.entity.canonical_id} ({self.association_type})"
