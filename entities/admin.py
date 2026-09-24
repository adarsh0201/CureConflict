from django.contrib import admin
from .models import Territory, TerritoryPair


@admin.register(Territory)
class TerritoryAdmin(admin.ModelAdmin):
    list_display = ("name", "iso3", "iso2", "region", "created_at")
    search_fields = ("name", "iso3", "iso2", "region")
    list_filter = ("region",)


@admin.register(TerritoryPair)
class TerritoryPairAdmin(admin.ModelAdmin):
    list_display = ("__str__", "territory_a", "territory_b", "is_active", "created_at")
    list_filter = ("is_active",)
    search_fields = (
        "territory_a__name",
        "territory_a__iso3",
        "territory_b__name",
        "territory_b__iso3",
    )
