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

    # Phase N1: Structured quality, attribution, CAMEO description & independence metadata
    record_kind = serializers.SerializerMethodField()
    quality_tier = serializers.SerializerMethodField()
    display_headline = serializers.SerializerMethodField()
    summary = serializers.SerializerMethodField()
    summary_source = serializers.SerializerMethodField()
    publisher_name = serializers.SerializerMethodField()
    source_type = serializers.SerializerMethodField()
    article_url = serializers.SerializerMethodField()
    source_domain = serializers.SerializerMethodField()
    attribution_note = serializers.SerializerMethodField()
    cameo_description = serializers.SerializerMethodField()
    cameo_match_level = serializers.SerializerMethodField()
    actors = serializers.SerializerMethodField()
    territories = serializers.SerializerMethodField()
    published_at = serializers.SerializerMethodField()
    event_occurred_at = serializers.SerializerMethodField()
    ingested_at = serializers.SerializerMethodField()
    independence_status = serializers.SerializerMethodField()
    independence_note = serializers.SerializerMethodField()
    duplicate_count = serializers.SerializerMethodField()

    def _get_news_meta(self, obj):
        cache = self.context.get("news_meta_by_id")
        if isinstance(cache, dict) and obj.id in cache:
            return cache[obj.id]
        if not hasattr(self, "_local_news_meta"):
            self._local_news_meta = {}
        if obj.id not in self._local_news_meta:
            from api.news_quality import classify_news_record
            self._local_news_meta[obj.id] = classify_news_record(obj)
        return self._local_news_meta[obj.id]

    def _iso_or_none(self, dt):
        return dt.isoformat() if dt is not None else None

    def get_record_kind(self, obj):
        return self._get_news_meta(obj)["record_kind"]

    def get_quality_tier(self, obj):
        return self._get_news_meta(obj)["quality_tier"]

    def get_display_headline(self, obj):
        return self._get_news_meta(obj)["display_headline"]

    def get_summary(self, obj):
        return self._get_news_meta(obj)["summary"]

    def get_summary_source(self, obj):
        return self._get_news_meta(obj)["summary_source"]

    def get_publisher_name(self, obj):
        return self._get_news_meta(obj)["publisher_name"]

    def get_source_type(self, obj):
        return self._get_news_meta(obj)["source_type"]

    def get_article_url(self, obj):
        return self._get_news_meta(obj)["article_url"]

    def get_source_domain(self, obj):
        return self._get_news_meta(obj)["source_domain"]

    def get_attribution_note(self, obj):
        return self._get_news_meta(obj)["attribution_note"]

    def get_cameo_description(self, obj):
        return self._get_news_meta(obj)["cameo_description"]

    def get_cameo_match_level(self, obj):
        return self._get_news_meta(obj)["cameo_match_level"]

    def get_actors(self, obj):
        return self._get_news_meta(obj)["actors"]

    def get_territories(self, obj):
        return self._get_news_meta(obj)["territories"]

    def get_published_at(self, obj):
        return self._iso_or_none(self._get_news_meta(obj)["published_at"])

    def get_event_occurred_at(self, obj):
        return self._iso_or_none(self._get_news_meta(obj)["event_occurred_at"])

    def get_ingested_at(self, obj):
        return self._iso_or_none(self._get_news_meta(obj)["ingested_at"])

    def get_independence_status(self, obj):
        return self._get_news_meta(obj)["independence_status"]

    def get_independence_note(self, obj):
        return self._get_news_meta(obj)["independence_note"]

    def get_duplicate_count(self, obj):
        return self._get_news_meta(obj)["duplicate_count"]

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
            # Phase N1 enriched fields
            "record_kind",
            "quality_tier",
            "display_headline",
            "summary",
            "summary_source",
            "publisher_name",
            "source_type",
            "article_url",
            "source_domain",
            "attribution_note",
            "cameo_description",
            "cameo_match_level",
            "actors",
            "territories",
            "published_at",
            "event_occurred_at",
            "ingested_at",
            "independence_status",
            "independence_note",
            "duplicate_count",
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
