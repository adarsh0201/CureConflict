from django.db import models
from entities.models import Territory
from ingestion.models import RawEvent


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
