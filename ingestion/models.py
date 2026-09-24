from django.db import models


class Source(models.Model):
    """
    Represents an upstream data feed or ingestion source (e.g. GDELT 2.0, NewsAPI, ACLED).
    """

    class SourceType(models.TextChoices):
        GDELT = "GDELT", "GDELT Event Database"
        NEWSAPI = "NEWSAPI", "NewsAPI Service"
        RSS = "RSS", "RSS Feed"
        ACLED = "ACLED", "ACLED Conflict Data"
        CUSTOM = "CUSTOM", "Custom Pipeline"

    name = models.CharField(max_length=64, unique=True)
    source_type = models.CharField(
        max_length=16, choices=SourceType.choices, default=SourceType.GDELT
    )
    base_url = models.URLField(max_length=512, blank=True)
    is_active = models.BooleanField(default=True, db_index=True)
    config = models.JSONField(
        default=dict, blank=True, help_text="API keys, endpoint params, scraping configs"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Data Source"
        verbose_name_plural = "Data Sources"
        ordering = ["name"]

    def __str__(self):
        return f"{self.name} ({self.get_source_type_display()})"


class RawEvent(models.Model):
    """
    Stores unmodified raw event data ingested from external sources before NLP processing.
    """

    class ProcessingStatus(models.TextChoices):
        PENDING = "PENDING", "Pending Processing"
        PROCESSED = "PROCESSED", "Processed"
        FAILED = "FAILED", "Processing Failed"
        IGNORED = "IGNORED", "Ignored"

    source = models.ForeignKey(
        Source, on_delete=models.CASCADE, related_name="raw_events"
    )
    external_id = models.CharField(
        max_length=256,
        blank=True,
        db_index=True,
        help_text="GlobalEventID or unique external source ID",
    )
    url = models.URLField(max_length=1024, blank=True)
    title = models.CharField(max_length=512, blank=True)
    raw_content = models.TextField(blank=True)
    published_at = models.DateTimeField(
        db_index=True, help_text="Timestamp of event occurrence according to source"
    )
    ingested_at = models.DateTimeField(auto_now_add=True)
    status = models.CharField(
        max_length=16,
        choices=ProcessingStatus.choices,
        default=ProcessingStatus.PENDING,
        db_index=True,
    )
    error_message = models.TextField(blank=True)
    metadata = models.JSONField(
        default=dict,
        blank=True,
        help_text="Raw payload (e.g. CAMEO event code, Goldstein score, Actor mentions)",
    )

    class Meta:
        verbose_name = "Raw Event"
        verbose_name_plural = "Raw Events"
        ordering = ["-published_at"]
        indexes = [
            models.Index(fields=["source", "published_at"]),
            models.Index(fields=["status", "published_at"]),
            models.Index(fields=["external_id"]),
        ]

    def __str__(self):
        title_snippet = self.title[:40] if self.title else f"ID: {self.external_id}"
        return f"[{self.source.name}] {title_snippet} ({self.published_at.strftime('%Y-%m-%d')})"
