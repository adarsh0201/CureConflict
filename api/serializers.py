from rest_framework import serializers
from entities.models import Territory, TerritoryPair
from ingestion.models import Source, RawEvent
from events.models import ProcessedEvent
from linking.models import PrecedentLink
from gametheory.models import PayoffMatrix, EquilibriumResult
from prediction.models import RiskScore


class TerritorySerializer(serializers.ModelSerializer):
    class Meta:
        model = Territory
        fields = ["id", "name", "iso2", "iso3", "region", "created_at"]


class TerritoryPairSerializer(serializers.ModelSerializer):
    territory_a = TerritorySerializer(read_only=True)
    territory_b = TerritorySerializer(read_only=True)

    class Meta:
        model = TerritoryPair
        fields = ["id", "territory_a", "territory_b", "is_active", "description", "created_at"]


class SourceSerializer(serializers.ModelSerializer):
    class Meta:
        model = Source
        fields = ["id", "name", "source_type", "base_url", "is_active", "config", "created_at"]


class RawEventSerializer(serializers.ModelSerializer):
    source_name = serializers.CharField(source="source.name", read_only=True)

    class Meta:
        model = RawEvent
        fields = [
            "id",
            "source",
            "source_name",
            "external_id",
            "url",
            "title",
            "raw_content",
            "published_at",
            "ingested_at",
            "status",
            "metadata",
        ]


class ProcessedEventSerializer(serializers.ModelSerializer):
    title = serializers.CharField(source="raw_event.title", read_only=True)
    source_name = serializers.CharField(source="raw_event.source.name", read_only=True)
    url = serializers.CharField(source="raw_event.url", read_only=True)
    timestamp = serializers.DateTimeField(source="raw_event.published_at", read_only=True)
    raw_event_title = serializers.CharField(source="raw_event.title", read_only=True)
    raw_event_url = serializers.CharField(source="raw_event.url", read_only=True)
    primary_territory_code = serializers.CharField(source="primary_territory.iso3", read_only=True)
    secondary_territory_code = serializers.CharField(source="secondary_territory.iso3", read_only=True)

    class Meta:
        model = ProcessedEvent
        fields = [
            "id",
            "title",
            "source_name",
            "url",
            "timestamp",
            "raw_event",
            "raw_event_title",
            "raw_event_url",
            "primary_territory",
            "primary_territory_code",
            "secondary_territory",
            "secondary_territory_code",
            "category",
            "cameo_code",
            "goldstein_score",
            "sentiment_score",
            "entities_detected",
            "processed_at",
        ]


class EquilibriumResultSerializer(serializers.ModelSerializer):
    class Meta:
        model = EquilibriumResult
        fields = [
            "id",
            "equilibrium_type",
            "profile_a",
            "profile_b",
            "expected_payoff_a",
            "expected_payoff_b",
            "interpretation",
            "created_at",
        ]


class PayoffMatrixSerializer(serializers.ModelSerializer):
    equilibria = EquilibriumResultSerializer(many=True, read_only=True)
    pair_label = serializers.CharField(source="territory_pair.__str__", read_only=True)

    class Meta:
        model = PayoffMatrix
        fields = [
            "id",
            "territory_pair",
            "pair_label",
            "time_window_start",
            "time_window_end",
            "strategies_a",
            "strategies_b",
            "matrix_a",
            "matrix_b",
            "features_used",
            "equilibria",
            "created_at",
        ]


class RiskScoreSerializer(serializers.ModelSerializer):
    pair_label = serializers.CharField(source="territory_pair.__str__", read_only=True)

    class Meta:
        model = RiskScore
        fields = [
            "id",
            "territory_pair",
            "pair_label",
            "forecast_window_start",
            "forecast_window_end",
            "risk_probability",
            "confidence_lower",
            "confidence_upper",
            "brier_score_benchmark",
            "model_version",
            "shap_breakdown",
            "computed_at",
        ]
