from rest_framework import viewsets, filters
from django_filters.rest_framework import DjangoFilterBackend
from entities.models import Territory, TerritoryPair
from ingestion.models import Source, RawEvent
from events.models import ProcessedEvent
from gametheory.models import PayoffMatrix, EquilibriumResult
from prediction.models import RiskScore
from .serializers import (
    TerritorySerializer,
    TerritoryPairSerializer,
    SourceSerializer,
    RawEventSerializer,
    ProcessedEventSerializer,
    PayoffMatrixSerializer,
    EquilibriumResultSerializer,
    RiskScoreSerializer,
)


class TerritoryViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = Territory.objects.all()
    serializer_class = TerritorySerializer
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ["name", "iso2", "iso3", "region"]
    ordering_fields = ["name", "iso3"]


class TerritoryPairViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = TerritoryPair.objects.select_related("territory_a", "territory_b").all()
    serializer_class = TerritoryPairSerializer
    filter_backends = [filters.SearchFilter]
    search_fields = ["territory_a__name", "territory_a__iso3", "territory_b__name", "territory_b__iso3"]


class SourceViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = Source.objects.all()
    serializer_class = SourceSerializer


class RawEventViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = RawEvent.objects.select_related("source").all()
    serializer_class = RawEventSerializer
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ["title", "external_id"]
    ordering_fields = ["published_at", "ingested_at"]


class ProcessedEventViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = ProcessedEvent.objects.select_related(
        "raw_event", "primary_territory", "secondary_territory"
    ).all()
    serializer_class = ProcessedEventSerializer
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ["raw_event__title", "cameo_code"]
    ordering_fields = ["processed_at", "goldstein_score", "sentiment_score"]

    def get_queryset(self):
        qs = super().get_queryset()
        category = self.request.query_params.get("category")
        territory = self.request.query_params.get("territory")
        if category:
            qs = qs.filter(category__iexact=category)
        if territory:
            qs = qs.filter(
                models_q_territory(territory)
            )
        return qs


def models_q_territory(code: str):
    from django.db.models import Q
    code = code.upper()
    return Q(primary_territory__iso3=code) | Q(primary_territory__iso2=code) | \
           Q(secondary_territory__iso3=code) | Q(secondary_territory__iso2=code)


class PayoffMatrixViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = PayoffMatrix.objects.select_related("territory_pair").prefetch_related("equilibria").all()
    serializer_class = PayoffMatrixSerializer


class RiskScoreViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = RiskScore.objects.select_related("territory_pair").all()
    serializer_class = RiskScoreSerializer
    ordering_fields = ["forecast_window_end", "risk_probability", "computed_at"]
