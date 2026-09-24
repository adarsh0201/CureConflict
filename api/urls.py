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
    path("", include(router.urls)),
]
