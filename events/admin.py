from django.contrib import admin
from .models import ProcessedEvent


@admin.register(ProcessedEvent)
class ProcessedEventAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "category",
        "primary_territory",
        "secondary_territory",
        "goldstein_score",
        "sentiment_score",
        "cameo_code",
        "processed_at",
    )
    list_filter = ("category", "primary_territory", "secondary_territory")
    search_fields = (
        "cameo_code",
        "raw_event__title",
        "raw_event__url",
    )
