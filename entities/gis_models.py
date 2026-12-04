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
