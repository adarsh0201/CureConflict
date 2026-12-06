from django.db import models
from django.db.models import Q


class Source(models.Model):
    """
    Represents an upstream data feed or ingestion source
    (e.g. GDELT 2.0, NewsAPI, ACLED).
    """

    class SourceType(models.TextChoices):
        GDELT = "GDELT", "GDELT Event Database"
        NEWSAPI = "NEWSAPI", "NewsAPI Service"
        RSS = "RSS", "RSS Feed"
        ACLED = "ACLED", "ACLED Conflict Data"
        CUSTOM = "CUSTOM", "Custom Pipeline"

    name = models.CharField(max_length=64, unique=True)

    source_type = models.CharField(
        max_length=16,
        choices=SourceType.choices,
        default=SourceType.GDELT,
    )

    base_url = models.URLField(max_length=512, blank=True)

    is_active = models.BooleanField(
        default=True,
        db_index=True,
    )

    config = models.JSONField(
        default=dict,
        blank=True,
        help_text="API keys, endpoint params, scraping configs",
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
    Stores unmodified raw event data ingested from external sources
    before NLP processing.
    """

    class ProcessingStatus(models.TextChoices):
        PENDING = "PENDING", "Pending Processing"
        PROCESSED = "PROCESSED", "Processed"
        FAILED = "FAILED", "Processing Failed"
        IGNORED = "IGNORED", "Ignored"

    source = models.ForeignKey(
        Source,
        on_delete=models.CASCADE,
        related_name="raw_events",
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
        db_index=True,
        help_text="Timestamp of event occurrence according to source",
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
        help_text=(
            "Raw payload (e.g. CAMEO event code, "
            "Goldstein score, Actor mentions)"
        ),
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

        constraints = [
            models.UniqueConstraint(
                fields=["source", "external_id"],
                condition=~Q(external_id=""),
                name="unique_source_external_id",
            )
        ]

    def __str__(self):
        title_snippet = (
            self.title[:40]
            if self.title
            else f"ID: {self.external_id}"
        )

        return (
            f"[{self.source.name}] "
            f"{title_snippet} "
            f"({self.published_at.strftime('%Y-%m-%d')})"
        )


class GdeltEvent(models.Model):
    """
    High-volume time-series GDELT 2.0 event table backed by PostgreSQL
    native monthly range partitioning (PARTITION BY RANGE (event_date))
    for 40M+ row scalability and fast partition-pruned queries.
    """

    id = models.BigIntegerField(primary_key=True)
    global_event_id = models.CharField(max_length=64)
    event_date = models.DateField(db_index=True)
    actor1_code = models.CharField(max_length=16, blank=True)
    actor1_name = models.CharField(max_length=128, blank=True)
    actor1_country = models.CharField(max_length=8, blank=True, db_index=True)
    actor2_code = models.CharField(max_length=16, blank=True)
    actor2_name = models.CharField(max_length=128, blank=True)
    actor2_country = models.CharField(max_length=8, blank=True, db_index=True)
    cameo_code = models.CharField(max_length=16, blank=True, db_index=True)
    quad_class = models.SmallIntegerField(null=True, blank=True)
    goldstein_score = models.FloatField(null=True, blank=True)
    avg_tone = models.FloatField(null=True, blank=True)
    source_url = models.TextField(blank=True)

    class Meta:
        managed = False
        db_table = "ingestion_gdelt_partitioned"
        verbose_name = "GDELT Partitioned Event"
        verbose_name_plural = "GDELT Partitioned Events"


class IngestionRun(models.Model):
    """
    Phase 9.3A.2: Auditable execution record for scheduled and manual ingestion runs.
    Tracks source-level health, duplicates, failures, and latest observed publication timestamp.
    """

    class RunStatus(models.TextChoices):
        RUNNING = "RUNNING", "Running"
        SUCCESS = "SUCCESS", "Success"
        PARTIAL = "PARTIAL", "Partial Success"
        FAILED = "FAILED", "Failed"

    run_id = models.CharField(max_length=64, unique=True, db_index=True)
    source = models.ForeignKey(
        Source,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="ingestion_runs",
    )
    source_label = models.CharField(max_length=64, db_index=True)
    status = models.CharField(max_length=16, choices=RunStatus.choices, default=RunStatus.RUNNING, db_index=True)
    started_at = models.DateTimeField(db_index=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    records_fetched = models.IntegerField(default=0)
    records_created = models.IntegerField(default=0)
    duplicates_detected = models.IntegerField(default=0)
    records_processed = models.IntegerField(default=0)
    failures = models.IntegerField(default=0)
    error_details = models.TextField(blank=True)
    latest_published_at = models.DateTimeField(null=True, blank=True)
    retry_count = models.IntegerField(default=0)

    class Meta:
        verbose_name = "Ingestion Run"
        verbose_name_plural = "Ingestion Runs"
        ordering = ["-started_at"]

    def __str__(self):
        return f"IngestionRun {self.run_id} [{self.source_label}: {self.status}]"
