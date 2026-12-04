from django.urls import path, include
from rest_framework.routers import DefaultRouter
from .views import (
    TerritoryViewSet,
    TerritoryPairViewSet,
    SourceViewSet,
    RawEventViewSet,
    ProcessedEventViewSet,
    PayoffMatrixViewSet,
    RiskScoreViewSet,
    CountryProfileView,
    UnrestScoreView,
    MacroImpactView,
    temporal_borders,
    dossier_entities,
    dossier_entity_history,
    dossier_entity_history_geojson,
    dossier_territorial_change,
    mvt_tiles,
    mvt_years,
)

router = DefaultRouter()
router.register(r"territories", TerritoryViewSet, basename="territory")
router.register(r"pairs", TerritoryPairViewSet, basename="territory-pair")
router.register(r"sources", SourceViewSet, basename="source")
router.register(r"raw-events", RawEventViewSet, basename="raw-event")
router.register(r"events", ProcessedEventViewSet, basename="event")
router.register(r"payoff-matrices", PayoffMatrixViewSet, basename="payoff-matrix")
router.register(r"risk-scores", RiskScoreViewSet, basename="risk-score")

urlpatterns = [
    path("country-profile/<str:identifier>/", CountryProfileView.as_view(), name="country-profile"),
    path("unrest-score/<str:country_code>/", UnrestScoreView.as_view(), name="unrest-score"),
    path("macro-impact/<str:country_code>/", MacroImpactView.as_view(), name="macro-impact"),
    path("temporal-borders/", temporal_borders, name="temporal-borders"),
    path("globe/borders/", temporal_borders, name="api-globe-borders"),
    path("tiles/years/", mvt_years, name="mvt_years"),
    path("tiles/<str:year>/<int:z>/<int:x>/<int:y>/", mvt_tiles, name="mvt_tiles"),
    path("dossier/entities/", dossier_entities, name="dossier-entities"),
    path("dossier/entity-history/", dossier_entity_history_geojson, name="dossier-entity-history-geojson"),
    path("dossier/history/", dossier_entity_history, name="dossier-entity-history"),
    path("dossier/territorial-change/", dossier_territorial_change, name="dossier-territorial-change"),
    path("", include(router.urls)),
]
