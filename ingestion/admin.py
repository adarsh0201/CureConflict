from django.contrib import admin
from .models import Source, RawEvent


@admin.register(Source)
class SourceAdmin(admin.ModelAdmin):
    list_display = ("name", "source_type", "is_active", "base_url", "created_at")
    list_filter = ("source_type", "is_active")
    search_fields = ("name", "base_url")


@admin.register(RawEvent)
class RawEventAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "external_id",
        "source",
        "title",
        "published_at",
        "status",
        "ingested_at",
    )
    list_filter = ("status", "source", "published_at")
    search_fields = ("title", "external_id", "url")
    readonly_fields = ("ingested_at",)
