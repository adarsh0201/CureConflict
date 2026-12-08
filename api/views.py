import json
import math
from django.db import connection
from django.db.models import Count, Max, Min, Q, Sum
from django.http import HttpResponse, JsonResponse
from django.core.serializers import serialize
from rest_framework import viewsets, filters, status
from rest_framework.views import APIView
from rest_framework.response import Response
from django_filters.rest_framework import DjangoFilterBackend
from .country_profile import get_aggregated_country_profile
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
        "raw_event", "raw_event__source", "primary_territory", "secondary_territory"
    ).exclude(raw_event__title="").order_by("-raw_event__published_at", "-processed_at")
    serializer_class = ProcessedEventSerializer
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ["raw_event__title", "cameo_code"]
    ordering_fields = ["processed_at", "goldstein_score", "sentiment_score", "raw_event__published_at"]

    def get_queryset(self):
        from django.db.models import Q
        qs = super().get_queryset()
        category = self.request.query_params.get("category")
        territory = self.request.query_params.get("territory")
        country = self.request.query_params.get("country")

        if category:
            qs = qs.filter(category__iexact=category)
        if territory:
            qs = qs.filter(models_q_territory(territory))
        if country:
            c = country.strip()
            qs = qs.filter(
                models_q_territory(c)
                | Q(primary_territory__name__iexact=c)
                | Q(secondary_territory__name__iexact=c)
                | Q(raw_event__title__icontains=c)
                | Q(raw_event__raw_content__icontains=c)
            )
        return qs

    def list(self, request, *args, **kwargs):
        from django.db.models import Q
        from api.news_quality import KIND_ARTICLE, KIND_STRUCTURED_EVENT, curate_news_feed

        filtered_qs = self.filter_queryset(self.get_queryset())

        include_insufficient = str(request.query_params.get("include_insufficient", "")).lower() in {"1", "true", "yes"}
        record_kind_param = str(request.query_params.get("record_kind", "")).strip().upper()
        record_kind_filter = (
            record_kind_param if record_kind_param in {KIND_ARTICLE, KIND_STRUCTURED_EVENT} else None
        )
        try:
            limit = max(1, min(int(request.query_params.get("limit", 15)), 50))
        except (TypeError, ValueError):
            limit = 15
        try:
            offset = max(0, int(request.query_params.get("offset", 0)))
        except (TypeError, ValueError):
            offset = 0

        pool_size = max(45, offset + limit + 25)
        # Fetch balanced pools by source type so high-volume GDELT structured events
        # (even with recovered SOURCEURLs) cannot drown out RSS / News API articles,
        # while structured events remain queryable via ?record_kind=STRUCTURED_EVENT.
        article_pool = list(
            filtered_qs.filter(
                raw_event__source__source_type__in=["RSS", "NEWS_API"]
            )[:pool_size]
        )
        structured_pool = list(
            filtered_qs.filter(
                raw_event__source__source_type="GDELT"
            )[:pool_size]
        )

        # Preserve any non-RSS/non-GDELT rows if present
        seen_ids = set()
        candidates = []
        for obj in article_pool + structured_pool:
            if obj.id not in seen_ids:
                seen_ids.add(obj.id)
                candidates.append(obj)
        if not candidates:
            candidates = list(filtered_qs[:pool_size])

        curated = curate_news_feed(
            candidates,
            include_insufficient=include_insufficient,
            record_kind_filter=record_kind_filter,
            limit=limit,
            offset=offset,
        )
        items = [pe for pe, _ in curated["items"]]
        meta_by_id = {pe.id: meta for pe, meta in curated["items"]}

        ctx = self.get_serializer_context()
        ctx["news_meta_by_id"] = meta_by_id
        serializer = self.get_serializer(items, many=True, context=ctx)
        stats = curated["stats"]

        return Response({
            "count": len(serializer.data),
            "total_curated_count": stats["total_curated_count"],
            "limit": stats["limit"],
            "offset": stats["offset"],
            "has_more": stats["has_more"],
            "article_count": stats["article_count"],
            "structured_event_count": stats["structured_event_count"],
            "suppressed_insufficient_count": stats["suppressed_insufficient_count"],
            "collapsed_duplicate_count": stats["collapsed_duplicate_count"],
            "results": serializer.data,
        })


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


class UnrestScoreView(APIView):
    """
    Calculates a normalized 0-100 Unrest Score from GDELT Goldstein,
    NLP Sentiment, FAISS Precedent Similarity, and Nash Escalation Probability.
    """

    @staticmethod
    def normalize_and_score(gdelt_goldstein: float, nlp_sentiment: float, faiss_similarity: float, nash_probability: float):
        goldstein = max(-10.0, min(10.0, float(gdelt_goldstein)))
        sentiment = max(-1.0, min(1.0, float(nlp_sentiment)))
        faiss_sim = max(0.0, min(1.0, float(faiss_similarity)))
        nash_prob = max(0.0, min(1.0, float(nash_probability)))

        # Map [-10, 10] and [-1, 1] onto [0.0, 1.0] unrest scale (negative = higher unrest)
        norm_goldstein = (10.0 - goldstein) / 20.0
        norm_sentiment = (1.0 - sentiment) / 2.0

        # Weighted average: Nash 30%, FAISS 30%, GDELT 25%, NLP 15%
        weighted = (
            (0.30 * nash_prob)
            + (0.30 * faiss_sim)
            + (0.25 * norm_goldstein)
            + (0.15 * norm_sentiment)
        )
        score = int(round(max(0.0, min(1.0, weighted)) * 100))

        return score, {
            "gdelt_goldstein": round(goldstein, 2),
            "nlp_sentiment": round(sentiment, 3),
            "faiss_similarity": round(faiss_sim, 3),
            "nash_probability": round(nash_prob, 3),
        }

    def get(self, request, country_code):
        from api.country_profile import compute_hybrid_unrest_score

        code = (country_code or "").strip().upper()
        hybrid = compute_hybrid_unrest_score(code)

        return Response(
            {
                "country": code,
                "unrest_score": hybrid["unrest_score"],
                "data_quality": hybrid["data_quality"],
                "confidence": hybrid["confidence"],
                "methodology_version": hybrid["methodology_version"],
                "observation_window_days": hybrid["observation_window_days"],
                "last_data_refresh": hybrid["last_data_refresh"],
                "signals": hybrid["signals"],
                "components": hybrid["signals"],
            },
            status=status.HTTP_200_OK,
        )


class MacroImpactView(APIView):
    """
    Projects 6-month Consumer Inflation Spike Risk and Food Supply Chain Disruption Risk
    from the country's live Unrest Score, World Bank CPI/import data, and FAO food prices.
    """

    def get(self, request, country_code):
        from prediction.macro_impact import predict_human_impact

        # Use query param ?unrest_score= if provided, otherwise compute live via UnrestScoreView
        unrest_param = request.query_params.get("unrest_score")
        if unrest_param is not None:
            try:
                unrest_score = float(unrest_param)
            except ValueError:
                unrest_score = 50.0
        else:
            unrest_res = UnrestScoreView().get(request, country_code)
            unrest_score = unrest_res.data.get("unrest_score", 50)

        partner = request.query_params.get("partner")
        impact = predict_human_impact(country_code, unrest_score, partner_code=partner)
        return Response(impact, status=status.HTTP_200_OK)


class CountryProfileView(APIView):
    """
    Aggregates REST Countries metadata, World Bank GDP/Population indicators,
    and Wikipedia Infobox insights (Leadership, Religions, Economic Sectors, Time Zone)
    for a given country ISO code or name.
    """

    def get(self, request, identifier):
        profile = get_aggregated_country_profile(identifier)
        if not profile:
            return Response(
                {"error": f"Country '{identifier}' not found."},
                status=status.HTTP_404_NOT_FOUND,
            )
        return Response(profile, status=status.HTTP_200_OK)


def temporal_borders(request):
    """
    Serves PostGIS HistoricalBoundary polygons for a requested era (?year=1914),
    snapping to the closest available snapshot year (or latest modern snapshot if omitted).
    """
    from entities.gis_models import HistoricalBoundary

    year_param = request.GET.get("year")
    if year_param is not None:
        try:
            target_year = int(year_param)
        except (TypeError, ValueError):
            target_year = 2026

        available_years = list(
            HistoricalBoundary.objects.values_list("start_year", flat=True).distinct()
        )
        if not available_years:
            return HttpResponse(
                '{"type": "FeatureCollection", "features": []}',
                content_type="application/json",
            )
        snapshot_year = min(available_years, key=lambda y: abs(y - target_year))
    else:
        snapshot_year = (
            HistoricalBoundary.objects.filter(start_year__lte=2026)
            .aggregate(latest=Max("start_year"))
            .get("latest")
        )
        if snapshot_year is None:
            return HttpResponse(
                '{"type": "FeatureCollection", "features": []}',
                content_type="application/json",
            )

    boundaries = HistoricalBoundary.objects.filter(start_year=snapshot_year)
    geojson_data = serialize(
        "geojson",
        boundaries,
        geometry_field="geom",
        fields=("entity_name", "iso3", "cow_code", "start_year"),
    )
    return HttpResponse(geojson_data, content_type="application/json")


def resolve_snapshot_policy(
    available_years: list[int],
    target_year: int,
    max_age: int | None = None,
    entity_start_year: int | None = None,
    entity_end_year: int | None = None,
) -> dict:
    """
    Strict Historical Snapshot-Selection Policy:
      1. Never return a boundary for a year after an entity's historical end_year (entity_dissolved).
      2. Prefer an exact historical snapshot (start_year == target_year).
      3. Otherwise, use the closest valid preceding snapshot (start_year <= target_year)
         while also reporting nearest_following_year and temporal_gap_years.
      4. Never substitute a future snapshot for a historical request.
      5. Flag snapshots older than MAX_SNAPSHOT_AGE_YEARS as 'stale_snapshot'.
    """
    from django.conf import settings

    if max_age is None:
        max_age = getattr(settings, "MAX_SNAPSHOT_AGE_YEARS", 150)

    ordered = sorted(set(available_years)) if available_years else []
    validity = [entity_start_year, entity_end_year] if (entity_start_year is not None or entity_end_year is not None) else None

    if not ordered:
        return {
            "selected_year": target_year,
            "requested_year": target_year,
            "snapshot_year": None,
            "actual_snapshot_year": None,
            "latest_available_snapshot_year": None,
            "nearest_preceding_year": None,
            "nearest_following_year": None,
            "snapshot_age": None,
            "snapshot_difference_years": None,
            "temporal_gap_years": None,
            "snapshot_direction": "unavailable",
            "snapshot_available": False,
            "selection_method": "no_snapshots_exist",
            "snapshot_status": "unavailable",
            "entity_validity": validity,
        }

    preceding_raw = [y for y in ordered if y <= target_year]
    following_raw = [y for y in ordered if y >= target_year]
    nearest_raw_prec = preceding_raw[-1] if preceding_raw else None
    nearest_raw_foll = following_raw[0] if following_raw else None

    valid_ordered = [
        y for y in ordered
        if (entity_start_year is None or y >= entity_start_year)
        and (entity_end_year is None or y <= entity_end_year)
    ]
    valid_preceding = [y for y in valid_ordered if y <= target_year]
    valid_following = [y for y in valid_ordered if y >= target_year]
    nearest_valid_prec = valid_preceding[-1] if valid_preceding else None
    nearest_valid_foll = valid_following[0] if valid_following else None

    # Critical historical accuracy guard 1: never project a polity before its canonical start_year
    if entity_start_year is not None and target_year < entity_start_year:
        gap = (nearest_valid_foll - target_year) if nearest_valid_foll is not None else (entity_start_year - target_year)
        return {
            "selected_year": target_year,
            "requested_year": target_year,
            "snapshot_year": None,
            "actual_snapshot_year": None,
            "latest_available_snapshot_year": ordered[-1],
            "nearest_raw_preceding_year": nearest_raw_prec,
            "nearest_raw_following_year": nearest_raw_foll,
            "nearest_preceding_year": nearest_valid_prec,
            "nearest_following_year": nearest_valid_foll,
            "snapshot_age": None,
            "snapshot_difference_years": None,
            "temporal_gap_years": gap,
            "snapshot_direction": "unavailable",
            "snapshot_available": False,
            "selection_method": "unavailable_pre_establishment",
            "snapshot_status": "pre_entity",
            "entity_validity": validity,
            "pre_entity_start_warning": (
                f"Requested year {target_year} precedes canonical establishment ({entity_start_year}). "
                + (f"Raw source record ({nearest_raw_prec}) predates {entity_start_year} and is historically invalid for this entity. " if nearest_raw_prec else "")
                + (f"Nearest historically valid following snapshot: {nearest_valid_foll}." if nearest_valid_foll else "No post-establishment snapshot available.")
            ),
        }

    # Critical historical accuracy guard 2: never project a dissolved polity past its end_year
    if entity_end_year is not None and target_year > entity_end_year:
        gap = target_year - ordered[-1]
        return {
            "selected_year": target_year,
            "requested_year": target_year,
            "snapshot_year": None,
            "actual_snapshot_year": None,
            "latest_available_snapshot_year": ordered[-1],
            "nearest_raw_preceding_year": nearest_raw_prec,
            "nearest_raw_following_year": nearest_raw_foll,
            "nearest_preceding_year": nearest_valid_prec,
            "nearest_following_year": None,
            "snapshot_age": gap,
            "snapshot_difference_years": gap,
            "temporal_gap_years": gap,
            "post_dissolution_years": target_year - entity_end_year,
            "snapshot_direction": "unavailable_post_dissolution",
            "snapshot_available": False,
            "selection_method": "unavailable_post_dissolution",
            "snapshot_status": "entity_dissolved",
            "entity_validity": validity,
        }

    if not valid_preceding:
        return {
            "selected_year": target_year,
            "requested_year": target_year,
            "snapshot_year": None,
            "actual_snapshot_year": None,
            "latest_available_snapshot_year": ordered[-1],
            "nearest_raw_preceding_year": nearest_raw_prec,
            "nearest_raw_following_year": nearest_raw_foll,
            "nearest_preceding_year": nearest_valid_prec,
            "nearest_following_year": nearest_valid_foll,
            "snapshot_age": None,
            "snapshot_difference_years": None,
            "temporal_gap_years": (nearest_valid_foll - target_year) if nearest_valid_foll else (ordered[0] - target_year),
            "snapshot_direction": "unavailable",
            "snapshot_available": False,
            "selection_method": "only_pre_entity_snapshots_precede" if nearest_raw_prec is not None else "none_before_earliest",
            "snapshot_status": "unavailable",
            "entity_validity": validity,
            "pre_entity_start_warning": (
                f"No historically valid snapshot exists between establishment ({entity_start_year}) and {target_year}. "
                f"Raw source record ({nearest_raw_prec}) predates {entity_start_year} and is excluded."
                + (f" Nearest historically valid following snapshot: {nearest_valid_foll}." if nearest_valid_foll else "")
            ) if (entity_start_year is not None and nearest_raw_prec is not None) else None,
        }

    if target_year in valid_ordered:
        return {
            "selected_year": target_year,
            "requested_year": target_year,
            "snapshot_year": target_year,
            "actual_snapshot_year": target_year,
            "latest_available_snapshot_year": ordered[-1],
            "nearest_raw_preceding_year": target_year,
            "nearest_raw_following_year": target_year,
            "nearest_preceding_year": target_year,
            "nearest_following_year": target_year,
            "snapshot_age": 0,
            "snapshot_difference_years": 0,
            "temporal_gap_years": 0,
            "snapshot_direction": "exact",
            "snapshot_available": True,
            "selection_method": "exact_match",
            "snapshot_status": "exact",
            "entity_validity": validity,
        }

    snap = valid_preceding[-1]
    age = target_year - snap
    status_label = "preceding_snapshot" if age <= max_age else "stale_snapshot"

    return {
        "selected_year": target_year,
        "requested_year": target_year,
        "snapshot_year": snap,
        "actual_snapshot_year": snap,
        "latest_available_snapshot_year": ordered[-1],
        "nearest_raw_preceding_year": nearest_raw_prec,
        "nearest_raw_following_year": nearest_raw_foll,
        "nearest_preceding_year": snap,
        "nearest_following_year": nearest_valid_foll,
        "snapshot_age": age,
        "snapshot_difference_years": age,
        "temporal_gap_years": age,
        "following_gap_years": (nearest_valid_foll - target_year) if nearest_valid_foll is not None else None,
        "snapshot_direction": "earlier",
        "snapshot_available": True,
        "selection_method": "closest_preceding_snapshot",
        "snapshot_status": status_label,
        "entity_validity": validity,
        "pre_entity_start_warning": None,
    }


def mvt_years(request):
    """
    Returns sorted list of distinct historical snapshot years in PostGIS
    and resolves ?year= to (selected_year, snapshot_year, snapshot_age, snapshot_status).
    """
    from django.conf import settings
    from api.cache_utils import TTL_TILES_YEARS, make_dossier_cache_key, safe_cache_get, safe_cache_set
    from entities.gis_models import HistoricalBoundary

    years_cache_key = make_dossier_cache_key("tiles_years", {"v": "distinct_start_year"})
    years = safe_cache_get(years_cache_key)
    if years is None:
        years = list(
            HistoricalBoundary.objects.values_list("start_year", flat=True)
            .distinct()
            .order_by("start_year")
        )
        if years:
            safe_cache_set(years_cache_key, years, timeout=TTL_TILES_YEARS)
    if not years:
        return JsonResponse({
            "years": [],
            "min_year": None,
            "max_year": None,
            "selected_year": None,
            "snapshot_year": None,
            "snapshot_age": None,
            "snapshot_status": "unavailable",
            "resolved_year": None,
        })

    policy = {
        "selected_year": None,
        "snapshot_year": None,
        "snapshot_age": None,
        "snapshot_status": "unavailable",
    }
    year_param = request.GET.get("year")
    if year_param is not None:
        try:
            target = int(year_param)
            policy = resolve_snapshot_policy(years, target)
        except (TypeError, ValueError):
            pass

    return JsonResponse(
        {
            "years": years,
            "min_year": years[0],
            "max_year": years[-1],
            "max_snapshot_age_years": getattr(settings, "MAX_SNAPSHOT_AGE_YEARS", 150),
            "resolved_year": policy["snapshot_year"],
            **policy,
        }
    )


def mvt_tiles(request, year, z, x, y):
    """
    PostGIS Mapbox Vector Tile (MVT) endpoint:
    Slices HistoricalBoundary polygons for (z, x, y) using strict temporal validity:
      - Interval records: start_year <= target_year AND end_year >= target_year
      - Open-ended snapshot records (end_year IS NULL): most recent snapshot start_year <= target_year
    Returns 204 if no historical records exist for the requested year/tile.
    """
    from entities.gis_models import HistoricalBoundary

    try:
        target_year = int(year)
    except (TypeError, ValueError):
        return HttpResponse(status=400)

    min_year = HistoricalBoundary.objects.aggregate(m=Min("start_year")).get("m")
    if min_year is None or target_year < min_year:
        return HttpResponse(status=204)

    snapshot_year = (
        HistoricalBoundary.objects.filter(end_year__isnull=True, start_year__lte=target_year)
        .aggregate(latest=Max("start_year"))
        .get("latest")
    )

    query = """
    WITH bounds AS (
        SELECT ST_TileEnvelope(%s, %s, %s) AS geom
    ),
    mvtgeom AS (
        SELECT ST_AsMVTGeom(ST_Transform(t.geom, 3857), bounds.geom) AS geom,
               t.id AS entity_id,
               t.entity_name,
               t.iso3,
               t.start_year,
               COALESCE(t.end_year, t.start_year) AS end_year
        FROM entities_historicalboundary t, bounds
        WHERE (
            (t.end_year IS NOT NULL AND t.start_year <= %s AND t.end_year >= %s)
            OR (t.end_year IS NULL AND t.start_year = %s)
        )
          AND ST_Intersects(ST_Transform(t.geom, 3857), bounds.geom)
    )
    SELECT ST_AsMVT(mvtgeom, 'historical_borders') FROM mvtgeom;
    """

    with connection.cursor() as cursor:
        cursor.execute(query, [z, x, y, target_year, target_year, snapshot_year])
        tile = cursor.fetchone()[0]

    if not tile:
        return HttpResponse(status=204)

    resp = HttpResponse(bytes(tile), content_type="application/vnd.mapbox-vector-tile")
    resp["Cache-Control"] = "public, max-age=3600"
    return resp


def dossier_entities(request):
    """
    State Dossier endpoint: returns searchable list of modern countries and
    historical empires stored in PostGIS HistoricalBoundary.
    """
    from entities.gis_models import HistoricalBoundary

    q = (request.GET.get("q") or "").strip()
    qs = HistoricalBoundary.objects.exclude(entity_name__iexact="Unknown Territory")
    if q:
        qs = qs.filter(Q(entity_name__icontains=q) | Q(iso3__icontains=q))

    rows = (
        qs.values("entity_name")
        .annotate(
            iso3=Max("iso3"),
            min_year=Min("start_year"),
            max_year=Max("start_year"),
            snapshot_count=Count("id"),
        )
        .order_by("entity_name")[:2000]
    )

    entities = [
        {
            "entity_name": r["entity_name"],
            "iso3": r["iso3"],
            "min_year": r["min_year"],
            "max_year": r["max_year"],
            "snapshot_count": r["snapshot_count"],
        }
        for r in rows
    ]
    return JsonResponse(
        {
            "entities": entities,
            "entity_names": [e["entity_name"] for e in entities],
        }
    )


def dossier_entity_history_geojson(request):
    """
    Entity History API (/api/dossier/entity-history/?entity_name=...):
    Returns a chronological GeoJSON FeatureCollection containing every
    temporal snapshot for the selected entity_name.
    """
    from entities.gis_models import HistoricalBoundary

    entity_name = (request.GET.get("entity_name") or request.GET.get("entity") or "").strip()
    if not entity_name:
        return JsonResponse({"error": "Missing 'entity_name' query parameter."}, status=400)

    boundaries = HistoricalBoundary.objects.filter(
        entity_name__iexact=entity_name
    ).order_by("start_year")

    if not boundaries.exists():
        canon_geo, err_geo = _resolve_canonical_registry_record(entity_name)
        if err_geo is not None:
            return err_geo
        if canon_geo is not None:
            try:
                req_year = int(request.GET.get("year")) if request.GET.get("year") else canon_geo.start_year
            except (TypeError, ValueError):
                req_year = canon_geo.start_year
            return JsonResponse(
                {
                    "type": "FeatureCollection",
                    "features": [],
                    "entity_name": canon_geo.primary_name,
                    "canonical_id": canon_geo.canonical_id,
                    "iso3": None,
                    "has_geometry": False,
                    "geometry_availability": "unavailable",
                    "min_year": canon_geo.start_year,
                    "max_year": canon_geo.end_year,
                    "requested_year": req_year,
                    "unrest_score": None,
                },
                status=200,
            )
        return JsonResponse(
            {"type": "FeatureCollection", "features": [], "error": f"Entity '{entity_name}' not found."},
            status=404,
        )

    geojson_obj = json.loads(
        serialize(
            "geojson",
            boundaries,
            geometry_field="geom",
            fields=("entity_name", "iso3", "cow_code", "start_year", "end_year"),
        )
    )
    start_years = [b.start_year for b in boundaries]
    end_years = [b.end_year if b.end_year is not None else b.start_year for b in boundaries]
    first_b = boundaries.first()
    geojson_obj["entity_name"] = first_b.entity_name
    geojson_obj["iso3"] = first_b.iso3
    geojson_obj["min_year"] = min(start_years)
    geojson_obj["max_year"] = max(end_years)
    try:
        geojson_obj["requested_year"] = int(request.GET.get("year")) if request.GET.get("year") else geojson_obj["max_year"]
    except (TypeError, ValueError):
        geojson_obj["requested_year"] = geojson_obj["max_year"]

    # Include GDELT / structural unrest_score directly on the GeoJSON payload
    try:
        from api.country_profile import compute_hybrid_unrest_score

        hybrid = compute_hybrid_unrest_score(first_b.iso3 or first_b.entity_name)
        geojson_obj["unrest_score"] = hybrid.get("unrest_score", 25)
    except Exception:
        geojson_obj["unrest_score"] = 25

    return JsonResponse(geojson_obj)


UNREST_CAMEO_ROOT_CODES = ("14", "17", "18", "19", "20")


def normalize_unrest_score(raw_severity: float) -> int:
    """
    Logarithmically normalize aggregated conflict severity into a 0-100 score
    (0 events -> 0, ~10 events -> ~26-30, 10,000+ -> 100).
    """
    if not raw_severity or raw_severity <= 0:
        return 0
    score = (math.log(1.0 + float(raw_severity)) / math.log(10001.0)) * 100.0
    return max(0, min(100, int(round(score))))


def dossier_entity_history(request):
    """
    State Dossier endpoint: returns temporal snapshots, spatial area stats,
    and ONLY the selected entity's GeoJSON polygon for the requested year.
    """
    from entities.gis_models import HistoricalBoundary

    entity_query = (request.GET.get("entity") or "").strip()
    if not entity_query:
        return JsonResponse({"error": "Missing 'entity' query parameter."}, status=400)

    from api.cache_utils import TTL_DOSSIER_HISTORY, make_dossier_cache_key, safe_cache_get, safe_cache_set

    raw_year_param = (request.GET.get("year") or "").strip()
    hist_cache_key = make_dossier_cache_key(
        "dossier_history",
        {"entity": entity_query, "year": raw_year_param or "latest"},
    )
    cached_hist = safe_cache_get(hist_cache_key)
    if cached_hist is not None:
        return JsonResponse(cached_hist, status=200)

    from entities.continuity_audit import (
        CODE_COLLISION_GUARDED_ENTITIES,
        match_canonical_entity_boundaries,
    )

    canon_pre, canon_err = _resolve_canonical_registry_record(entity_query)
    if canon_err is not None and not HistoricalBoundary.objects.filter(entity_name__iexact=entity_query).exists():
        return canon_err

    if canon_pre and canon_pre.canonical_id in CODE_COLLISION_GUARDED_ENTITIES:
        qs = match_canonical_entity_boundaries(
            canon_pre, list(canon_pre.aliases.all())
        ).order_by("start_year")
    else:
        qs = HistoricalBoundary.objects.filter(
            Q(entity_name__iexact=entity_query) | Q(iso3__iexact=entity_query)
        ).order_by("start_year")

    if not qs.exists() and canon_pre:
        qs = match_canonical_entity_boundaries(
            canon_pre, list(canon_pre.aliases.all())
        ).order_by("start_year")

    if not qs.exists():
        if canon_pre is None:
            return JsonResponse({"error": f"Entity '{entity_query}' not found."}, status=404)

        canonical_meta = _build_canonical_meta(canon_pre)
        ent_start = canon_pre.start_year
        ent_end = canon_pre.end_year
        default_yr = ent_start if ent_start is not None else ent_end
        try:
            target_year = int(request.GET.get("year")) if request.GET.get("year") not in (None, "") else default_yr
        except (TypeError, ValueError):
            target_year = default_yr

        lineage_graph = {"node": None, "predecessors": [], "successors": [], "timeline": []}
        lineage = []
        try:
            from linking.lineage_graph import TemporalLineageGraph

            lg = TemporalLineageGraph()
            lineage_graph = lg.get_entity_lineage(canon_pre.canonical_id)
            lineage = lineage_graph.get("timeline") or []
            lg.close()
        except Exception:
            lineage = []
        lineage_graph = _enrich_lineage_graph_targets(lineage_graph)

        pre_entity_warning = None
        post_dissolution_warning = None
        suggested_successors = []
        snapshot_status = "no_geometry"
        if target_year is not None and ent_start is not None and target_year < ent_start:
            snapshot_status = "pre_entity"
            pre_entity_warning = (
                f"{canon_pre.primary_name} was not yet established in {target_year} "
                f"(canonical lifespan: {ent_start}–{ent_end if ent_end is not None else 'Present'})."
            )
        elif target_year is not None and ent_end is not None and target_year > ent_end:
            snapshot_status = "entity_dissolved"
            post_dissolution_warning = (
                f"{canon_pre.primary_name} ceased to exist in {ent_end}. "
                f"No historical geometry exists for {canon_pre.primary_name} in PostGIS."
            )
            suggested_successors = lineage_graph.get("successors") or []

        snap_policy = {
            "requested_year": target_year,
            "snapshot_year": None,
            "actual_snapshot_year": None,
            "snapshot_age": None,
            "snapshot_difference_years": None,
            "snapshot_direction": "unavailable",
            "snapshot_available": False,
            "selection_method": "no_geometry",
            "snapshot_status": snapshot_status,
            "nearest_raw_preceding_year": None,
            "nearest_raw_following_year": None,
            "nearest_preceding_year": None,
            "nearest_following_year": None,
            "latest_available_snapshot_year": None,
            "temporal_gap_years": None,
            "pre_entity_start_warning": pre_entity_warning,
        }

        alias_codes = [
            a["dataset_code"]
            for a in canonical_meta["aliases"]
            if a.get("dataset_code") and not a["dataset_code"].startswith("X_")
        ]
        resolved_iso3 = alias_codes[0] if alias_codes else None
        span_end_lbl = str(ent_end) if ent_end is not None else "Present"
        span_start_lbl = str(ent_start) if ent_start is not None else "?"
        geometry_notice = (
            f"{canon_pre.primary_name} is a registered canonical historical entity ({span_start_lbl}–{span_end_lbl}), "
            f"but no HistoricalBoundary geometry records exist for it in PostGIS. "
            f"Map boundaries, territorial area, and spatial change comparisons are unavailable."
        )

        payload_no_geom = {
                "entity_name": canon_pre.primary_name,
                "canonical_id": canon_pre.canonical_id,
                "iso3": resolved_iso3,
                "has_geometry": False,
                "geometry_availability": "unavailable",
                "geometry_notice": geometry_notice,
                "min_year": ent_start,
                "max_year": ent_end,
                "selected_year": target_year,
                "requested_year": target_year,
                "snapshot_year": None,
                "actual_snapshot_year": None,
                "snapshot_age": None,
                "snapshot_difference_years": None,
                "snapshot_direction": "unavailable",
                "snapshot_available": False,
                "selection_method": "no_geometry",
                "snapshot_status": snapshot_status,
                "nearest_raw_preceding_year": None,
                "nearest_raw_following_year": None,
                "nearest_preceding_year": None,
                "nearest_following_year": None,
                "latest_available_snapshot_year": None,
                "temporal_gap_years": None,
                "entity_validity": [ent_start, ent_end],
                "pre_entity_start_warning": pre_entity_warning,
                "post_dissolution_warning": post_dissolution_warning,
                "suggested_successors": suggested_successors,
                "reliability_assessment": _build_dossier_reliability(
                    canon_pre.primary_name, target_year, snap_policy, canonical_meta, lineage_graph
                ),
                "historical_territorial_volatility": None,
                "area_swing_pct": None,
                "unrest_score": None,
                "data_quality": "insufficient_observations",
                "confidence": "low",
                "methodology_version": "unrest-v2.1-audited",
                "unrest_signals": {
                    "source": "none",
                    "cameo_root_codes": list(UNREST_CAMEO_ROOT_CODES),
                    "unrest_event_count": 0,
                    "note": "No boundary geometry or GDELT event observations recorded for this historical entity.",
                },
                "snapshots": [],
                "lineage": lineage,
                "lineage_graph": lineage_graph,
                "canonical_entity": canonical_meta,
                "historical_events": _get_entity_historical_events(canon_pre.canonical_id),
                "geojson": {"type": "FeatureCollection", "features": []},
            }
        safe_cache_set(hist_cache_key, payload_no_geom, timeout=TTL_DOSSIER_HISTORY)
        return JsonResponse(payload_no_geom, status=200)

    # Prefer exact entity_name match if multiple share an ISO code
    exact_name_qs = qs.filter(entity_name__iexact=entity_query)
    if exact_name_qs.exists():
        qs = exact_name_qs

    snapshots = []
    available_years = []
    first = qs.first()

    for b in qs:
        available_years.append(b.start_year)
        area_sq_km = None
        centroid = None
        try:
            # Equal-area projection (EPSG:6933) for accurate territorial area in sq km
            projected = b.geom.transform(6933, clone=True)
            area_sq_km = round(projected.area / 1_000_000.0, 2)
            c = b.geom.centroid
            centroid = [round(c.x, 3), round(c.y, 3)]
        except Exception:
            pass

        snapshots.append(
            {
                "id": b.id,
                "start_year": b.start_year,
                "end_year": b.end_year,
                "source_dataset": b.source_dataset,
                "area_sq_km": area_sq_km,
                "centroid": centroid,
            }
        )

    try:
        target_year = int(request.GET.get("year", available_years[-1]))
    except (TypeError, ValueError):
        target_year = available_years[-1]

    canon_rec, _ = _resolve_canonical_registry_record(entity_query)
    ent_start = canon_rec.start_year if canon_rec else None
    ent_end = canon_rec.end_year if canon_rec else None
    snap_policy = resolve_snapshot_policy(
        available_years,
        target_year,
        entity_start_year=ent_start,
        entity_end_year=ent_end,
    )
    snapshot_year = snap_policy["snapshot_year"]
    post_dissolution_warning = None
    suggested_successors = []
    if snapshot_year is None:
        if snap_policy.get("snapshot_status") == "entity_dissolved":
            latest_yr = snap_policy.get("latest_available_snapshot_year")
            gap_yrs = snap_policy.get("temporal_gap_years")
            post_dissolution_warning = (
                f"{first.entity_name} ceased to exist in {ent_end}. Requested year {target_year} is "
                f"{gap_yrs} years after the latest available snapshot ({latest_yr}); "
                f"old colonial/historical geometry is not displayed as {target_year} territory."
            )
            try:
                from linking.lineage_graph import TemporalLineageGraph

                lg = TemporalLineageGraph()
                gd = lg.get_entity_lineage(canon_rec.canonical_id if canon_rec else first.entity_name)
                suggested_successors = gd.get("successors") or []
                lg.close()
            except Exception:
                suggested_successors = []
        elif snap_policy.get("snapshot_status") not in ("pre_entity", "unavailable"):
            snap_policy["snapshot_status"] = "not_yet_formed"
        geojson_obj = {"type": "FeatureCollection", "features": []}
    else:
        selected_qs = qs.filter(start_year=snapshot_year)[:1]
        geojson_obj = json.loads(
            serialize(
                "geojson",
                selected_qs,
                geometry_field="geom",
                fields=("entity_name", "iso3", "cow_code", "start_year", "end_year"),
            )
        )

    lineage = []
    lineage_graph = {"node": None, "predecessors": [], "successors": [], "timeline": []}
    canonical_meta = None
    try:
        from entities.models import CanonicalHistoricalEntity

        canon = CanonicalHistoricalEntity.objects.filter(primary_name__iexact=first.entity_name).first() or canon_pre
        if canon:
            canonical_meta = _build_canonical_meta(canon)
    except Exception:
        canonical_meta = None

    try:
        from linking.lineage_graph import TemporalLineageGraph

        lg = TemporalLineageGraph()
        lineage_graph = lg.get_entity_lineage(
            canonical_meta["canonical_id"] if canonical_meta else first.entity_name
        )
        lineage = lineage_graph.get("timeline") or []
        if not lineage and first.iso3 and len(first.iso3) == 3 and not first.iso3.startswith("X_"):
            lineage = lg.get_state_lineage(first.iso3)
        lg.close()
    except Exception:
        lineage = []
    lineage_graph = _enrich_lineage_graph_targets(lineage_graph)

    # Separate Historical Territorial Volatility from Current Unrest Score
    areas = [
        s["area_sq_km"]
        for s in snapshots
        if isinstance(s.get("area_sq_km"), (int, float)) and s["area_sq_km"] > 0
    ]
    area_swing = ((max(areas) - min(areas)) / max(areas)) if len(areas) >= 2 else 0.0
    border_churn = min(1.0, len(snapshots) / 12.0)
    lineage_friction = min(1.0, len(lineage) / 4.0)
    historical_territorial_volatility = int(
        round(max(0.0, min(100.0, (area_swing * 50.0) + (border_churn * 30.0) + (lineage_friction * 20.0))))
    )

    # Current / Event-Based Unrest Score (never conflated with historical volatility)
    from entities.models import Territory
    from ingestion.models import GdeltEvent

    CAMEO_SEVERITY_WEIGHTS = {
        "14": 0.6,  # Protest
        "17": 0.8,  # Coerce
        "18": 1.0,  # Assault
        "19": 1.2,  # Fight
        "20": 1.5,  # Mass Violence
    }

    iso_candidates = {c.upper() for c in [first.iso3] if c and not c.startswith("X_")}
    matched_territory = Territory.objects.filter(
        Q(name__iexact=first.entity_name) | Q(iso3__iexact=first.iso3)
    ).first()
    if matched_territory and matched_territory.iso3:
        iso_candidates.add(matched_territory.iso3.upper())

    cameo_filter = Q()
    for code in UNREST_CAMEO_ROOT_CODES:
        cameo_filter |= Q(cameo_code__startswith=code)

    location_filter = Q(actor1_name__icontains=first.entity_name) | Q(
        actor2_name__icontains=first.entity_name
    )
    if iso_candidates:
        location_filter |= Q(actor1_country__in=list(iso_candidates)) | Q(
            actor2_country__in=list(iso_candidates)
        )

    event_count = 0
    weighted_severity = 0.0
    neg_goldstein_sum = 0.0
    if snapshot_year is not None:
        year_gdelt_qs = (
            GdeltEvent.objects.filter(location_filter)
            .filter(cameo_filter)
            .filter(event_date__year=snapshot_year)
            .values("global_event_id", "cameo_code", "goldstein_score")
        )
        seen_ids = set()
        for ev in year_gdelt_qs:
            gid = ev.get("global_event_id")
            if gid and gid in seen_ids:
                continue
            if gid:
                seen_ids.add(gid)
            event_count += 1
            root = (ev.get("cameo_code") or "")[:2]
            c_weight = CAMEO_SEVERITY_WEIGHTS.get(root, 1.0)
            gs = ev.get("goldstein_score")
            gs_factor = (abs(float(gs)) / 5.0) if (gs is not None and float(gs) < 0) else 1.0
            weighted_severity += c_weight * max(0.5, gs_factor)
            if gs is not None and float(gs) < 0:
                neg_goldstein_sum += abs(float(gs))

    if event_count > 0:
        unrest_score = normalize_unrest_score(weighted_severity)
        data_quality = "available" if event_count >= 10 else "partial"
        confidence = "high" if event_count >= 25 else "medium"
        unrest_signals = {
            "source": "gdelt_cameo_weighted",
            "cameo_root_codes": list(UNREST_CAMEO_ROOT_CODES),
            "unrest_event_count": event_count,
            "negative_goldstein_sum": round(neg_goldstein_sum, 2),
            "weighted_severity": round(weighted_severity, 2),
        }
    else:
        # For modern states in modern years, expose current audited unrest if available;
        # for historical eras with 0 GDELT records, report insufficient_observations (None)
        unrest_score = None
        data_quality = "insufficient_observations"
        confidence = "low"
        if target_year >= 2000 and matched_territory:
            from .country_profile import compute_hybrid_unrest_score

            hybrid = compute_hybrid_unrest_score(matched_territory.iso3)
            unrest_score = hybrid.get("unrest_score")
            data_quality = hybrid.get("data_quality", "insufficient_observations")
            confidence = hybrid.get("confidence", "low")
            unrest_signals = hybrid.get("signals", {})
        else:
            unrest_signals = {
                "source": "none",
                "cameo_root_codes": list(UNREST_CAMEO_ROOT_CODES),
                "unrest_event_count": 0,
                "note": "No GDELT event observations recorded for this historical era.",
            }

    payload_geom = {
            "entity_name": first.entity_name,
            "iso3": first.iso3,
            "has_geometry": True,
            "geometry_availability": "available",
            "min_year": available_years[0],
            "max_year": available_years[-1],
            "selected_year": target_year,
            "requested_year": snap_policy.get("requested_year", target_year),
            "snapshot_year": snapshot_year,
            "actual_snapshot_year": snap_policy.get("actual_snapshot_year", snapshot_year),
            "snapshot_age": snap_policy["snapshot_age"],
            "snapshot_difference_years": snap_policy.get("snapshot_difference_years"),
            "snapshot_direction": snap_policy.get("snapshot_direction"),
            "snapshot_available": snap_policy.get("snapshot_available"),
            "selection_method": snap_policy.get("selection_method"),
            "snapshot_status": snap_policy["snapshot_status"],
            "nearest_raw_preceding_year": snap_policy.get("nearest_raw_preceding_year"),
            "nearest_raw_following_year": snap_policy.get("nearest_raw_following_year"),
            "nearest_preceding_year": snap_policy.get("nearest_preceding_year"),
            "nearest_following_year": snap_policy.get("nearest_following_year"),
            "latest_available_snapshot_year": snap_policy.get("latest_available_snapshot_year"),
            "temporal_gap_years": snap_policy.get("temporal_gap_years"),
            "entity_validity": [ent_start, ent_end] if canon_rec else None,
            "pre_entity_start_warning": snap_policy.get("pre_entity_start_warning"),
            "post_dissolution_warning": post_dissolution_warning,
            "suggested_successors": suggested_successors,
            "reliability_assessment": _build_dossier_reliability(
                first.entity_name, target_year, snap_policy, canonical_meta, lineage_graph
            ),
            "historical_territorial_volatility": historical_territorial_volatility,
            "area_swing_pct": round(area_swing * 100, 1),
            "unrest_score": unrest_score,
            "data_quality": data_quality,
            "confidence": confidence,
            "methodology_version": "unrest-v2.1-audited",
            "unrest_signals": unrest_signals,
            "snapshots": snapshots,
            "lineage": lineage,
            "lineage_graph": lineage_graph,
            "canonical_entity": canonical_meta,
            "historical_events": _get_entity_historical_events(
                canonical_meta["canonical_id"] if canonical_meta else first.entity_name
            ),
            "geojson": geojson_obj,
        }
    safe_cache_set(hist_cache_key, payload_geom, timeout=TTL_DOSSIER_HISTORY)
    return JsonResponse(payload_geom)


def _geom_json_to_fc(geojson_str: str | None, category: str, entity_name: str, extra_props: dict | None = None) -> dict:
    """Wrap a PostGIS ST_AsGeoJSON geometry string into a GeoJSON FeatureCollection."""
    if not geojson_str:
        return {"type": "FeatureCollection", "features": []}
    try:
        geom = json.loads(geojson_str)
    except Exception:
        return {"type": "FeatureCollection", "features": []}
    if not geom or not geom.get("coordinates"):
        return {"type": "FeatureCollection", "features": []}
    props = {"category": category, "entity_name": entity_name}
    if extra_props:
        props.update(extra_props)
    return {
        "type": "FeatureCollection",
        "features": [{"type": "Feature", "geometry": geom, "properties": props}],
    }


def _build_canonical_meta(canon) -> dict:
    return {
        "canonical_id": canon.canonical_id,
        "primary_name": canon.primary_name,
        "classification": canon.classification,
        "start_year": canon.start_year,
        "end_year": canon.end_year,
        "identity_confidence": canon.identity_confidence,
        "verification_status": canon.verification_status,
        "source_reference": canon.source_reference,
        "aliases": list(
            canon.aliases.values("alias_name", "dataset_code", "source_dataset", "alias_type")
        ),
    }


def _enrich_lineage_graph_targets(lineage_graph: dict | None) -> dict:
    """
    State Dossier P1-2: Read-only enrichment attaching canonical lifespan and
    historically valid snapshot years to predecessor, successor, and timeline
    targets so lineage navigation uses the exact same year-selection policy as
    entity search without extra round-trip requests.
    """
    if not isinstance(lineage_graph, dict):
        return {"node": None, "predecessors": [], "successors": [], "timeline": []}

    from entities.continuity_audit import match_canonical_entity_boundaries
    from entities.models import CanonicalHistoricalEntity

    refs = set()
    for it in lineage_graph.get("predecessors") or []:
        if it.get("from_id"):
            refs.add(it["from_id"])
        if it.get("from_name"):
            refs.add(it["from_name"])
    for it in lineage_graph.get("successors") or []:
        if it.get("to_id"):
            refs.add(it["to_id"])
        if it.get("to_name"):
            refs.add(it["to_name"])
    for it in lineage_graph.get("timeline") or []:
        for k in ("from_id", "from_name", "to_id", "to_name"):
            if it.get(k):
                refs.add(it[k])

    if not refs:
        return lineage_graph

    canon_q = Q()
    for r in refs:
        canon_q |= Q(canonical_id__iexact=r) | Q(primary_name__iexact=r)

    meta_by_key = {}
    for c in CanonicalHistoricalEntity.objects.prefetch_related("aliases").filter(canon_q).distinct():
        aliases_list = list(c.aliases.all())
        raw_years = sorted(
            set(match_canonical_entity_boundaries(c, aliases_list).values_list("start_year", flat=True))
        )
        valid_years = [
            y
            for y in raw_years
            if (c.start_year is None or y >= c.start_year)
            and (c.end_year is None or y <= c.end_year)
        ]
        has_geom = len(raw_years) > 0
        meta = {
            "canonical_id": c.canonical_id,
            "primary_name": c.primary_name,
            "classification": c.classification,
            "start_year": c.start_year,
            "end_year": c.end_year,
            "has_geometry": has_geom,
            "earliest_snapshot_year": valid_years[0] if valid_years else (raw_years[0] if raw_years else None),
            "latest_snapshot_year": valid_years[-1] if valid_years else (raw_years[-1] if raw_years else None),
            "snapshot_years": valid_years,
        }
        meta_by_key[c.canonical_id.lower()] = meta
        meta_by_key[c.primary_name.lower()] = meta

    def _lookup(eid, ename):
        if eid and eid.lower() in meta_by_key:
            return meta_by_key[eid.lower()]
        if ename and ename.lower() in meta_by_key:
            return meta_by_key[ename.lower()]
        return None

    for it in lineage_graph.get("predecessors") or []:
        m = _lookup(it.get("from_id"), it.get("from_name"))
        if m:
            it["target_meta"] = m
    for it in lineage_graph.get("successors") or []:
        m = _lookup(it.get("to_id"), it.get("to_name"))
        if m:
            it["target_meta"] = m
    for it in lineage_graph.get("timeline") or []:
        fm = _lookup(it.get("from_id"), it.get("from_name"))
        tm = _lookup(it.get("to_id"), it.get("to_name"))
        if fm:
            it["from_meta"] = fm
        if tm:
            it["to_meta"] = tm

    return lineage_graph


def _resolve_canonical_registry_record(identifier: str):
    """
    Resolve a CanonicalHistoricalEntity strictly by canonical_id, primary_name,
    or unambiguous HistoricalEntityAlias (alias_name / dataset_code).
    Returns (CanonicalHistoricalEntity | None, error_response | None).
    """
    from entities.models import CanonicalHistoricalEntity, HistoricalEntityAlias

    q = (identifier or "").strip()
    if not q:
        return None, JsonResponse({"error": "Missing entity identifier."}, status=400)

    exact = CanonicalHistoricalEntity.objects.filter(
        Q(canonical_id__iexact=q) | Q(primary_name__iexact=q)
    ).first()
    if exact:
        return exact, None

    alias_qs = HistoricalEntityAlias.objects.select_related("entity").filter(
        Q(alias_name__iexact=q) | Q(dataset_code__iexact=q)
    )
    if alias_qs.exists():
        entities = {a.entity_id: a.entity for a in alias_qs}
        if len(entities) > 1:
            return None, JsonResponse(
                {
                    "error": f"Identifier '{q}' is ambiguous across multiple canonical entities.",
                    "candidates": [
                        {"canonical_id": e.canonical_id, "primary_name": e.primary_name}
                        for e in entities.values()
                    ],
                },
                status=409,
            )
        return next(iter(entities.values())), None

    return None, None


def _resolve_canonical_historical_entity(entity_query: str):
    """
    Resolve a historical polity strictly by CanonicalHistoricalEntity registry,
    exact entity_name, or unambiguous ISO3. Never fuzzy-merges distinct polities.
    Returns (queryset, canonical_name, match_confidence, error_response).
    """
    from entities.gis_models import HistoricalBoundary

    canon, err_resp = _resolve_canonical_registry_record(entity_query)
    if err_resp is not None:
        return None, None, "Ambiguous", err_resp
    if canon is not None:
        qs = HistoricalBoundary.objects.filter(entity_name__iexact=canon.primary_name).order_by("start_year")
        if not qs.exists():
            alias_names = list(
                canon.aliases.filter(
                    is_ambiguous=False,
                    alias_type__in=("canonical", "historical_variant", "truncated_code"),
                ).values_list("alias_name", flat=True)
            )
            if alias_names:
                name_q = Q()
                for an in alias_names:
                    name_q |= Q(entity_name__iexact=an)
                qs = HistoricalBoundary.objects.filter(name_q).order_by("start_year")
        if qs.exists():
            conf = "Verified" if canon.identity_confidence == "high" else "Moderate"
            return qs, canon.primary_name, conf, None

    qs = HistoricalBoundary.objects.filter(entity_name__iexact=entity_query).order_by("start_year")
    if qs.exists():
        first = qs.first()
        distinct_iso3 = {x for x in qs.values_list("iso3", flat=True) if x}
        confidence = "Verified" if len(distinct_iso3) <= 1 else "Moderate"
        return qs, first.entity_name, confidence, None

    iso_qs = HistoricalBoundary.objects.filter(iso3__iexact=entity_query).order_by("start_year")
    if not iso_qs.exists():
        return None, None, "Ambiguous", JsonResponse({"error": f"Historical entity '{entity_query}' not found."}, status=404)

    distinct_names = list(iso_qs.values_list("entity_name", flat=True).distinct())
    if len(distinct_names) > 1:
        return (
            None,
            None,
            "Ambiguous",
            JsonResponse(
                {
                    "error": f"Identifier '{entity_query}' matches multiple distinct historical polities. Specify exact entity_name.",
                    "candidates": distinct_names,
                },
                status=409,
            ),
        )
    return iso_qs, distinct_names[0], "Verified", None


def dossier_territorial_change(request):
    """
    Phase 2-4: Historical Territorial Change Intelligence & Validation API.
    Computes gained, lost, retained, and net territorial area change (km^2)
    for a single historical entity between two years using PostGIS
    (ST_Intersection, ST_Difference, ST_Union, ST_MakeValid, EPSG:6933),
    and enforces mathematical consistency identities.
    """
    from django.db import connection

    entity_query = (request.GET.get("entity") or request.GET.get("entity_name") or "").strip()
    if not entity_query:
        return JsonResponse({"error": "Missing 'entity' query parameter."}, status=400)

    try:
        start_year = int(request.GET.get("start_year"))
        end_year = int(request.GET.get("end_year"))
    except (TypeError, ValueError):
        return JsonResponse({"error": "Valid integer 'start_year' and 'end_year' parameters are required."}, status=400)

    include_geojson = (request.GET.get("include_geojson", "1") != "0")

    qs, canonical_name, match_confidence, err_resp = _resolve_canonical_historical_entity(entity_query)
    if err_resp is not None:
        if err_resp.status_code == 404:
            canon_no_geom, canon_err = _resolve_canonical_registry_record(entity_query)
            if canon_err is not None:
                return canon_err
            if canon_no_geom is not None:
                lineage = []
                suggested_successors = []
                try:
                    from linking.lineage_graph import TemporalLineageGraph

                    lg = TemporalLineageGraph()
                    graph_data = lg.get_entity_lineage(canon_no_geom.canonical_id)
                    lineage = graph_data.get("timeline") or []
                    suggested_successors = graph_data.get("successors") or []
                    lg.close()
                except Exception:
                    lineage = []
                return JsonResponse(
                    {
                        "available": False,
                        "has_geometry": False,
                        "reason": "no_historical_geometry",
                        "warning": (
                            f"Territorial change comparison is unavailable for {canon_no_geom.primary_name} "
                            f"because no HistoricalBoundary geometry records exist in PostGIS."
                        ),
                        "entity_name": canon_no_geom.primary_name,
                        "canonical_id": canon_no_geom.canonical_id,
                        "iso3": None,
                        "entity_validity": [canon_no_geom.start_year, canon_no_geom.end_year],
                        "min_year": canon_no_geom.start_year,
                        "max_year": canon_no_geom.end_year,
                        "latest_available_snapshot_year": None,
                        "temporal_gap_years": None,
                        "available_years": [],
                        "requested_start_year": start_year,
                        "requested_end_year": end_year,
                        "start_snapshot": None,
                        "end_snapshot": None,
                        "lineage": lineage,
                        "suggested_successors": suggested_successors,
                    },
                    status=200,
                )
        return err_resp

    first = qs.first()
    available_years = sorted(set(qs.values_list("start_year", flat=True)))

    canon_rec, _ = _resolve_canonical_registry_record(canonical_name)
    ent_start = canon_rec.start_year if canon_rec else None
    ent_end = canon_rec.end_year if canon_rec else None

    start_policy = resolve_snapshot_policy(
        available_years, start_year, entity_start_year=ent_start, entity_end_year=ent_end
    )
    end_policy = resolve_snapshot_policy(
        available_years, end_year, entity_start_year=ent_start, entity_end_year=ent_end
    )

    lineage = []
    suggested_successors = []
    try:
        from linking.lineage_graph import TemporalLineageGraph

        lg = TemporalLineageGraph()
        graph_data = lg.get_entity_lineage(canon_rec.canonical_id if canon_rec else canonical_name)
        lineage = graph_data.get("timeline") or []
        suggested_successors = graph_data.get("successors") or []
        if not lineage and first.iso3 and len(first.iso3) == 3 and not first.iso3.startswith("X_"):
            lineage = lg.get_state_lineage(first.iso3)
        lg.close()
    except Exception:
        lineage = []

    if start_policy["snapshot_year"] is None or end_policy["snapshot_year"] is None:
        is_dissolved = (
            start_policy.get("snapshot_status") == "entity_dissolved"
            or end_policy.get("snapshot_status") == "entity_dissolved"
        )
        reason_code = "entity_dissolved" if is_dissolved else "unavailable_snapshot"
        warning_msg = (
            f"{canonical_name} ceased to exist in {ent_end}. Requested year {end_year} is not represented "
            f"(latest available snapshot: {available_years[-1]}, {end_year - available_years[-1]}-year gap)."
            if is_dissolved
            else f"No valid snapshot available for requested period {start_year}–{end_year}."
        )
        return JsonResponse(
            {
                "available": False,
                "reason": reason_code,
                "warning": warning_msg,
                "entity_name": canonical_name,
                "iso3": first.iso3,
                "entity_validity": [ent_start, ent_end] if canon_rec else None,
                "min_year": available_years[0],
                "max_year": available_years[-1],
                "latest_available_snapshot_year": available_years[-1],
                "temporal_gap_years": end_policy.get("temporal_gap_years"),
                "available_years": available_years,
                "requested_start_year": start_year,
                "requested_end_year": end_year,
                "start_snapshot": start_policy,
                "end_snapshot": end_policy,
                "lineage": lineage,
                "suggested_successors": suggested_successors,
            }
        )

    snap_start = int(start_policy["snapshot_year"])
    snap_end = int(end_policy["snapshot_year"])

    geojson_cols = """
        CASE WHEN start_6933 IS NOT NULL AND NOT ST_IsEmpty(start_6933)
            THEN ST_AsGeoJSON(ST_Transform(start_6933, 4326), 6)
            ELSE NULL END AS start_geojson,
        CASE WHEN end_6933 IS NOT NULL AND NOT ST_IsEmpty(end_6933)
            THEN ST_AsGeoJSON(ST_Transform(end_6933, 4326), 6)
            ELSE NULL END AS end_geojson,
        CASE WHEN gained_6933 IS NOT NULL AND NOT ST_IsEmpty(gained_6933)
            THEN ST_AsGeoJSON(ST_Transform(gained_6933, 4326), 6)
            ELSE NULL END AS gained_geojson,
        CASE WHEN lost_6933 IS NOT NULL AND NOT ST_IsEmpty(lost_6933)
            THEN ST_AsGeoJSON(ST_Transform(lost_6933, 4326), 6)
            ELSE NULL END AS lost_geojson,
        CASE WHEN retained_6933 IS NOT NULL AND NOT ST_IsEmpty(retained_6933)
            THEN ST_AsGeoJSON(ST_Transform(retained_6933, 4326), 6)
            ELSE NULL END AS retained_geojson
    """ if include_geojson else """
        NULL::text AS start_geojson,
        NULL::text AS end_geojson,
        NULL::text AS gained_geojson,
        NULL::text AS lost_geojson,
        NULL::text AS retained_geojson
    """

    sql = f"""
        WITH env AS (
            SELECT ST_MakeEnvelope(-179.999, -85.0, 179.999, 85.0, 4326) AS box
        ),
        start_agg AS (
            SELECT
                COUNT(*) AS start_record_count,
                BOOL_OR(NOT ST_IsValid(geom)) AS start_had_invalid,
                ST_Union(
                    CASE WHEN ST_IsValid(geom) THEN geom
                         ELSE ST_CollectionExtract(ST_MakeValid(geom), 3)
                    END
                ) AS geom_4326
            FROM entities_historicalboundary
            WHERE entity_name = %s AND start_year = %s
        ),
        end_agg AS (
            SELECT
                COUNT(*) AS end_record_count,
                BOOL_OR(NOT ST_IsValid(geom)) AS end_had_invalid,
                ST_Union(
                    CASE WHEN ST_IsValid(geom) THEN geom
                         ELSE ST_CollectionExtract(ST_MakeValid(geom), 3)
                    END
                ) AS geom_4326
            FROM entities_historicalboundary
            WHERE entity_name = %s AND start_year = %s
        ),
        proj AS (
            SELECT
                s.start_record_count,
                s.start_had_invalid,
                e.end_record_count,
                e.end_had_invalid,
                ST_CollectionExtract(
                    ST_MakeValid(
                        ST_Transform(
                            ST_CollectionExtract(ST_MakeValid(ST_Intersection(s.geom_4326, env.box)), 3),
                            6933
                        )
                    ),
                    3
                ) AS start_6933,
                ST_CollectionExtract(
                    ST_MakeValid(
                        ST_Transform(
                            ST_CollectionExtract(ST_MakeValid(ST_Intersection(e.geom_4326, env.box)), 3),
                            6933
                        )
                    ),
                    3
                ) AS end_6933
            FROM start_agg s, end_agg e, env
        ),
        diff AS (
            SELECT
                start_record_count,
                start_had_invalid,
                end_record_count,
                end_had_invalid,
                start_6933,
                end_6933,
                ST_CollectionExtract(ST_MakeValid(ST_Difference(end_6933, start_6933)), 3) AS gained_6933,
                ST_CollectionExtract(ST_MakeValid(ST_Difference(start_6933, end_6933)), 3) AS lost_6933,
                ST_CollectionExtract(ST_MakeValid(ST_Intersection(start_6933, end_6933)), 3) AS retained_6933
            FROM proj
        )
        SELECT
            start_record_count,
            start_had_invalid,
            end_record_count,
            end_had_invalid,
            COALESCE(ST_Area(start_6933) / 1000000.0, 0.0) AS start_area_km2,
            COALESCE(ST_Area(end_6933) / 1000000.0, 0.0) AS end_area_km2,
            COALESCE(ST_Area(gained_6933) / 1000000.0, 0.0) AS gained_area_km2,
            COALESCE(ST_Area(lost_6933) / 1000000.0, 0.0) AS lost_area_km2,
            COALESCE(ST_Area(retained_6933) / 1000000.0, 0.0) AS retained_area_km2,
            {geojson_cols}
        FROM diff;
    """

    with connection.cursor() as cur:
        cur.execute(sql, [canonical_name, snap_start, canonical_name, snap_end])
        row = cur.fetchone()

    (
        start_rec_cnt,
        start_had_invalid,
        end_rec_cnt,
        end_had_invalid,
        start_area,
        end_area,
        gained_area,
        lost_area,
        retained_area,
        start_gj,
        end_gj,
        gained_gj,
        lost_gj,
        retained_gj,
    ) = row

    start_area = round(float(start_area or 0.0), 2)
    end_area = round(float(end_area or 0.0), 2)
    gained_area = round(float(gained_area or 0.0), 2)
    lost_area = round(float(lost_area or 0.0), 2)
    retained_area = round(float(retained_area or 0.0), 2)
    net_change = round(end_area - start_area, 2)
    pct_change = round((net_change / start_area) * 100.0, 2) if start_area > 0 else None

    # --- Phase 3: Historical Data Validation & Reliability Audit ---
    distinct_iso3 = sorted({x for x in qs.values_list("iso3", flat=True) if x})
    distinct_datasets = sorted({x for x in qs.values_list("source_dataset", flat=True) if x})
    distinct_cow = sorted({x for x in qs.values_list("cow_code", flat=True) if x is not None})
    classification = "Sovereign Nation / Modern State" if available_years[-1] >= 2000 else "Historical Polity / Empire"
    snapshot_span_years = abs(snap_end - snap_start)
    retention_ratio_pct = round((retained_area / start_area) * 100.0, 1) if start_area > 0 else 0.0

    warnings_list = []
    if snapshot_span_years > 150:
        warnings_list.append(
            {
                "code": "large_snapshot_gap",
                "severity": "moderate" if snapshot_span_years <= 300 else "caution",
                "message": f"Comparison spans {snapshot_span_years} years ({snap_start} to {snap_end}); intermediate regime or border changes may not be represented.",
            }
        )
    if start_policy["snapshot_age"] and start_policy["snapshot_age"] > 0:
        warnings_list.append(
            {
                "code": "start_snapshot_offset",
                "severity": "moderate",
                "message": f"Requested start year {start_year} resolved to {snap_start} ({start_policy['snapshot_age']} years prior).",
            }
        )
    if end_policy["snapshot_age"] and end_policy["snapshot_age"] > 0:
        warnings_list.append(
            {
                "code": "end_snapshot_offset",
                "severity": "moderate",
                "message": f"Requested end year {end_year} resolved to {snap_end} ({end_policy['snapshot_age']} years prior).",
            }
        )
    if int(start_rec_cnt or 0) > 1 or int(end_rec_cnt or 0) > 1:
        warnings_list.append(
            {
                "code": "multi_record_snapshot",
                "severity": "moderate",
                "message": f"Snapshot contains multiple boundary records (start: {start_rec_cnt}, end: {end_rec_cnt}) merged via ST_Union.",
            }
        )
    if start_had_invalid or end_had_invalid:
        warnings_list.append(
            {
                "code": "repaired_invalid_geometry",
                "severity": "caution",
                "message": "Invalid source geometry detected (ST_IsValid=false) and repaired via ST_MakeValid before area calculation.",
            }
        )
    if len(distinct_iso3) > 1:
        warnings_list.append(
            {
                "code": "multi_iso3_identifier",
                "severity": "moderate",
                "message": f"Multiple dataset codes recorded for '{canonical_name}': {', '.join(distinct_iso3)}.",
            }
        )
    if not lineage:
        warnings_list.append(
            {
                "code": "unpopulated_neo4j_lineage",
                "severity": "info",
                "message": "No Neo4j lineage transitions recorded; continuity across snapshots relies on dataset naming.",
            }
        )

    # --- Phase 4: Mathematical Consistency & Reliability Audit ---
    tolerance_km2 = round(max(0.1, 0.0001 * max(start_area, end_area, 1.0)), 4)
    start_residual_km2 = round(abs(start_area - (retained_area + lost_area)), 4)
    end_residual_km2 = round(abs(end_area - (retained_area + gained_area)), 4)
    net_residual_km2 = round(abs(net_change - (gained_area - lost_area)), 4)
    start_identity_ok = start_residual_km2 <= tolerance_km2
    end_identity_ok = end_residual_km2 <= tolerance_km2
    net_identity_ok = net_residual_km2 <= tolerance_km2
    geometries_non_empty = (start_area > 0.0 and end_area > 0.0)
    is_consistent = bool(start_identity_ok and end_identity_ok and net_identity_ok and geometries_non_empty)

    if not is_consistent:
        warnings_list.append(
            {
                "code": "calculation_consistency_failed",
                "severity": "invalid",
                "message": (
                    f"Mathematical or geometric consistency check failed "
                    f"(residuals: start={start_residual_km2} km², end={end_residual_km2} km², net={net_residual_km2} km²)."
                ),
            }
        )

    # --- Phase 4.1: Dataset Completeness Audit ---
    with connection.cursor() as cur:
        cur.execute(
            """
            SELECT COALESCE(MAX(ST_Area(ST_Transform(
                ST_CollectionExtract(ST_MakeValid(ST_Intersection(geom, ST_MakeEnvelope(-179.999, -85.0, 179.999, 85.0, 4326))), 3),
                6933
            )) / 1000000.0), 0.0)
            FROM entities_historicalboundary
            WHERE entity_name = %s
            """,
            [canonical_name],
        )
        peak_recorded_area_km2 = round(float(cur.fetchone()[0] or 0.0), 2)

    all_codes_list = [x for x in qs.values_list("iso3", flat=True) if x]
    code_counts = {}
    for code in all_codes_list:
        code_counts[code] = code_counts.get(code, 0) + 1
    primary_code = max(code_counts, key=code_counts.get) if code_counts else first.iso3
    matched_entity_codes = [c for c in distinct_iso3 if not c.startswith("X_") and c == primary_code] or ([primary_code] if primary_code else [])
    unmatched_or_suspect_codes = [c for c in distinct_iso3 if c not in matched_entity_codes]

    completeness_warnings = []
    if peak_recorded_area_km2 > 100000.0 and start_area > 0 and (start_area / peak_recorded_area_km2) < 0.15:
        pct_of_peak = round((start_area / peak_recorded_area_km2) * 100.0, 1)
        completeness_warnings.append(
            f"Start snapshot {snap_start} ({start_area:,.1f} km²) is only {pct_of_peak}% of {canonical_name}'s peak recorded extent ({peak_recorded_area_km2:,.1f} km²), indicating likely incomplete or fragmented source coverage."
        )
    if peak_recorded_area_km2 > 100000.0 and end_area > 0 and (end_area / peak_recorded_area_km2) < 0.15:
        pct_of_peak = round((end_area / peak_recorded_area_km2) * 100.0, 1)
        completeness_warnings.append(
            f"End snapshot {snap_end} ({end_area:,.1f} km²) is only {pct_of_peak}% of {canonical_name}'s peak recorded extent ({peak_recorded_area_km2:,.1f} km²), indicating likely incomplete or fragmented source coverage."
        )
    if unmatched_or_suspect_codes:
        completeness_warnings.append(
            f"Suspect or inconsistent entity codes in source dataset: {', '.join(unmatched_or_suspect_codes)} (primary: {', '.join(matched_entity_codes)})."
        )
    if start_had_invalid or end_had_invalid:
        completeness_warnings.append("Source snapshot required ST_MakeValid topology repair.")

    if completeness_warnings and any("peak recorded extent" in w for w in completeness_warnings):
        geometry_coverage_status = "incomplete_or_fragmented"
        warnings_list.append(
            {
                "code": "incomplete_source_coverage",
                "severity": "caution",
                "message": completeness_warnings[0],
            }
        )
    elif start_had_invalid or end_had_invalid:
        geometry_coverage_status = "repaired_source_geometry"
    elif unmatched_or_suspect_codes:
        geometry_coverage_status = "code_inconsistency"
    else:
        geometry_coverage_status = "complete"

    snapshot_feature_count = {
        "start": int(start_rec_cnt or 0),
        "end": int(end_rec_cnt or 0),
        "entity_total_snapshots": len(available_years),
    }

    severities = {w["severity"] for w in warnings_list}
    if "invalid" in severities or not is_consistent:
        reliability_level = "invalid"
    elif "caution" in severities or (snapshot_span_years > 300 and not lineage):
        reliability_level = "caution"
    elif "moderate" in severities:
        reliability_level = "moderate"
    else:
        reliability_level = "high"

    geometry_validity = (
        "Invalid / Empty"
        if not geometries_non_empty
        else ("Repaired via ST_MakeValid" if (start_had_invalid or end_had_invalid) else "Valid (EPSG:4326 → EPSG:6933)")
    )
    has_snap_offset = bool((start_policy["snapshot_age"] or 0) > 0 or (end_policy["snapshot_age"] or 0) > 0)
    snapshot_accuracy = "Preceding Snapshot Offset" if has_snap_offset else "Exact Snapshot Match"
    calculation_audit = {
        "tolerance_km2": tolerance_km2,
        "start_residual_km2": start_residual_km2,
        "end_residual_km2": end_residual_km2,
        "net_residual_km2": net_residual_km2,
        "start_identity_ok": start_identity_ok,
        "end_identity_ok": end_identity_ok,
        "net_identity_ok": net_identity_ok,
        "geometries_non_empty": geometries_non_empty,
        "is_consistent": is_consistent,
        "geometry_validity": geometry_validity,
        "snapshot_accuracy": snapshot_accuracy,
        "entity_matching_confidence": match_confidence,
    }

    # --- Phase 3: Verified Geometric Intelligence Summary ---
    if abs(net_change) < 0.05 and gained_area < 0.05 and lost_area < 0.05:
        regime = "No Geometric Change"
        summary_text = (
            f"{canonical_name} shows no geometric change between the {snap_start} and {snap_end} snapshots "
            f"({start_area:,.1f} km² retained)."
        )
    else:
        if net_change > 0 and lost_area > 0:
            regime = "Net Expansion (with Localized Contraction)"
        elif net_change > 0:
            regime = "Territorial Expansion"
        elif net_change < 0 and gained_area > 0:
            regime = "Net Contraction (with Localized Expansion)"
        else:
            regime = "Territorial Contraction"

        dir_word = "expanded" if net_change >= 0 else "contracted"
        pct_str = f"{'+' if (pct_change or 0) > 0 else ''}{pct_change}%" if pct_change is not None else "N/A"
        summary_text = (
            f"Between the {snap_start} and {snap_end} snapshots, {canonical_name} {dir_word} by "
            f"{abs(net_change):,.1f} km² ({pct_str}), changing from {start_area:,.1f} km² to {end_area:,.1f} km². "
            f"PostGIS overlay analysis measures +{gained_area:,.1f} km² gained, -{lost_area:,.1f} km² lost, and "
            f"{retained_area:,.1f} km² retained ({retention_ratio_pct}% of starting extent)."
        )

    # --- Phase 3 & 7: Historical Event & Lineage Correlation (No Fabricated Events) ---
    correlated_events = []
    span_lo, span_hi = min(snap_start, snap_end), max(snap_start, snap_end)

    try:
        from events.models import HistoricalEventEntityLink

        he_links = (
            HistoricalEventEntityLink.objects.select_related("event", "event__primary_source")
            .filter(
                entity__primary_name__iexact=canonical_name,
                event__start_year__gte=span_lo - 10,
                event__start_year__lte=span_hi + 10,
            )
            .order_by("event__start_year")
        )
        for lk in he_links:
            ev = lk.event
            correlated_events.append(
                {
                    "event_code": ev.event_code,
                    "event_name": ev.name,
                    "year": ev.start_year,
                    "end_year": ev.end_year,
                    "category": ev.category,
                    "associated_entities": [
                        l.entity.primary_name for l in ev.entity_links.select_related("entity").all()
                    ],
                    "source": ev.secondary_source_ref or (ev.primary_source.title if ev.primary_source else "Wikidata"),
                    "source_url": ev.source_url,
                    "verification_status": ev.verification_status,
                    "correlation_type": lk.association_type,
                    "relationship_note": (
                        "Directly documented historical event."
                        if lk.association_type == "directly_documented"
                        else "Geographically correlated via PostGIS containment; spatial overlap does not imply causation."
                    ),
                }
            )
    except Exception:
        pass

    for edge in lineage:
        ey = edge.get("year")
        if ey is None or (span_lo - 10 <= ey <= span_hi + 10):
            correlated_events.append(
                {
                    "event_name": edge.get("event_name") or f"{edge.get('relationship')} transition",
                    "year": ey,
                    "category": edge.get("relationship") or "LINEAGE_TRANSITION",
                    "associated_entities": [
                        x for x in [edge.get("from_name") or edge.get("from_id"), edge.get("to_name") or edge.get("to_id")] if x
                    ],
                    "source": "Neo4j TemporalLineageGraph",
                    "correlation_type": "verified_lineage",
                    "relationship_note": "Recorded political transition edge in Neo4j lineage graph.",
                }
            )

    if max(span_hi, end_year) >= 2016:
        try:
            from entities.models import Territory
            from events.models import ProcessedEvent

            matched_terr = Territory.objects.filter(
                Q(name__iexact=canonical_name) | Q(iso3__iexact=first.iso3)
            ).first()
            if matched_terr:
                pe_qs = (
                    ProcessedEvent.objects.select_related("raw_event", "primary_territory", "secondary_territory")
                    .filter(
                        Q(primary_territory=matched_terr) | Q(secondary_territory=matched_terr),
                        raw_event__published_at__year__gte=max(2016, span_lo),
                        raw_event__published_at__year__lte=max(span_hi, end_year),
                    )
                    .order_by("-raw_event__published_at")[:5]
                )
                for pe in pe_qs:
                    ents = [
                        t.name
                        for t in [pe.primary_territory, pe.secondary_territory]
                        if t is not None
                    ]
                    correlated_events.append(
                        {
                            "event_name": pe.raw_event.title or f"CAMEO {pe.cameo_code} ({pe.category})",
                            "year": pe.raw_event.published_at.year if pe.raw_event.published_at else None,
                            "category": pe.category,
                            "associated_entities": ents,
                            "source": "GDELT / ProcessedEvent",
                            "correlation_type": "approximate_temporal_gdelt",
                            "relationship_note": "Approximate temporal correlation from modern event stream (post-2016); not a causal territorial boundary record.",
                        }
                    )
        except Exception:
            pass

    event_correlation_note = (
        None
        if correlated_events
        else "No verified historical event or Neo4j lineage records exist in the database for this comparison period."
    )

    payload = {
        "available": True,
        "entity_name": canonical_name,
        "iso3": first.iso3,
        "projection": "EPSG:6933",
        "min_year": available_years[0],
        "max_year": available_years[-1],
        "available_years": available_years,
        "requested_start_year": start_year,
        "requested_end_year": end_year,
        "start_snapshot": {
            **start_policy,
            "record_count": int(start_rec_cnt or 0),
            "repaired_invalid_geometry": bool(start_had_invalid),
            "area_km2": start_area,
        },
        "end_snapshot": {
            **end_policy,
            "record_count": int(end_rec_cnt or 0),
            "repaired_invalid_geometry": bool(end_had_invalid),
            "area_km2": end_area,
        },
        "metrics": {
            "start_area_km2": start_area,
            "end_area_km2": end_area,
            "gained_area_km2": gained_area,
            "lost_area_km2": lost_area,
            "retained_area_km2": retained_area,
            "net_change_km2": net_change,
            "pct_change": pct_change,
        },
        "validation": {
            "reliability_level": reliability_level,
            "classification": classification,
            "iso3_values": distinct_iso3,
            "cow_codes": distinct_cow,
            "source_datasets": distinct_datasets,
            "source_dataset": ", ".join(distinct_datasets),
            "source_provenance": _get_source_provenance_list(distinct_datasets),
            "snapshot_span_years": snapshot_span_years,
            "snapshot_feature_count": snapshot_feature_count,
            "matched_entity_codes": matched_entity_codes,
            "unmatched_or_suspect_codes": unmatched_or_suspect_codes,
            "geometry_coverage_status": geometry_coverage_status,
            "completeness_warnings": completeness_warnings,
            "calculation_audit": calculation_audit,
            "warnings": warnings_list,
        },
        "intelligence": {
            "regime": regime,
            "summary_text": summary_text,
            "expansion_km2": gained_area,
            "contraction_km2": lost_area,
            "net_growth_km2": net_change,
            "pct_change": pct_change,
            "retention_ratio_pct": retention_ratio_pct,
            "start_snapshot_year": snap_start,
            "end_snapshot_year": snap_end,
        },
        "correlated_events": correlated_events,
        "event_correlation_note": event_correlation_note,
        "lineage": lineage,
    }

    if include_geojson:
        payload["geojson"] = {
            "start": _geom_json_to_fc(start_gj, "start", canonical_name, {"snapshot_year": snap_start}),
            "end": _geom_json_to_fc(end_gj, "end", canonical_name, {"snapshot_year": snap_end}),
            "gained": _geom_json_to_fc(gained_gj, "gained", canonical_name, {"area_km2": gained_area}),
            "lost": _geom_json_to_fc(lost_gj, "lost", canonical_name, {"area_km2": lost_area}),
            "retained": _geom_json_to_fc(retained_gj, "retained", canonical_name, {"area_km2": retained_area}),
        }

    return JsonResponse(payload)


def lineage_entities_search(request):
    """
    Phase 5.4 + State Dossier P0-2: Canonical Entity Registry & Dossier search endpoint.
    Supports query ?q= across canonical_id, primary_name, alias_name, and dataset_code,
    with deterministic ranking, safe limit clamping, geometry/snapshot metadata,
    duplicate prevention, and optional ?include_boundaries=1 fallback for non-canonical
    HistoricalBoundary polities.
    """
    from entities.continuity_audit import match_canonical_entity_boundaries
    from entities.gis_models import HistoricalBoundary
    from entities.models import CanonicalHistoricalEntity

    raw_q = request.GET.get("q") or ""
    q = " ".join(raw_q.strip().split())[:120]
    q_lower = q.lower()

    default_limit = 20 if q else 50
    try:
        raw_limit = request.GET.get("limit")
        limit = int(raw_limit) if raw_limit not in (None, "") else default_limit
    except (TypeError, ValueError):
        limit = default_limit
    limit = max(1, min(50, limit))

    include_boundaries = (request.GET.get("include_boundaries") or "").strip().lower() in ("1", "true", "yes")

    from api.cache_utils import TTL_ENTITY_SEARCH, make_dossier_cache_key, safe_cache_get, safe_cache_set

    search_cache_key = make_dossier_cache_key(
        "entity_search",
        {"q": q, "limit": limit, "include_boundaries": include_boundaries},
    )
    cached_search = safe_cache_get(search_cache_key)
    if cached_search is not None:
        return JsonResponse(cached_search)

    qs = CanonicalHistoricalEntity.objects.prefetch_related("aliases").all()
    if q:
        qs = qs.filter(
            Q(canonical_id__icontains=q)
            | Q(primary_name__icontains=q)
            | Q(aliases__alias_name__icontains=q)
            | Q(aliases__dataset_code__icontains=q)
        ).distinct()

    matched_canon = list(qs)

    def _canon_rank(c):
        pname = (c.primary_name or "").lower()
        cid = (c.canonical_id or "").lower()
        aliases = list(c.aliases.all())
        alias_names = [(a.alias_name or "").lower() for a in aliases]
        alias_codes = [(a.dataset_code or "").lower() for a in aliases if a.dataset_code]

        if not q_lower:
            return (0, pname, cid)
        if pname == q_lower:
            prio = 0
        elif pname.startswith(q_lower):
            prio = 1
        elif cid == q_lower or q_lower in alias_names or q_lower in alias_codes:
            prio = 2
        elif q_lower in pname:
            prio = 3
        elif any(an.startswith(q_lower) for an in alias_names) or any(ac.startswith(q_lower) for ac in alias_codes) or cid.startswith(q_lower):
            prio = 4
        else:
            prio = 5
        return (prio, pname, cid)

    matched_canon.sort(key=_canon_rank)

    results = []
    seen_canon_ids = set()
    covered_boundary_names = set()

    for c in matched_canon:
        if c.canonical_id in seen_canon_ids:
            continue
        seen_canon_ids.add(c.canonical_id)
        if len(results) >= limit:
            break

        aliases_list = list(c.aliases.all())
        covered_boundary_names.add((c.primary_name or "").lower())
        for a in aliases_list:
            if a.alias_name:
                covered_boundary_names.add(a.alias_name.lower())

        b_years = sorted(
            set(match_canonical_entity_boundaries(c, aliases_list).values_list("start_year", flat=True))
        )
        valid_years = [
            y
            for y in b_years
            if (c.start_year is None or y >= c.start_year)
            and (c.end_year is None or y <= c.end_year)
        ]
        snap_count = len(b_years)
        has_geom = snap_count > 0
        b_min_y = valid_years[0] if valid_years else (b_years[0] if b_years else None)
        b_max_y = valid_years[-1] if valid_years else (b_years[-1] if b_years else None)

        matched_via = None
        matched_alias = None
        if q_lower:
            if q_lower in (c.primary_name or "").lower():
                matched_via = "primary_name"
            elif q_lower in (c.canonical_id or "").lower():
                matched_via = "canonical_id"
            else:
                for a in aliases_list:
                    if q_lower in (a.alias_name or "").lower():
                        matched_via = "alias"
                        matched_alias = a.alias_name
                        break
                    if a.dataset_code and q_lower in a.dataset_code.lower():
                        matched_via = "dataset_code"
                        matched_alias = a.dataset_code
                        break

        results.append(
            {
                "canonical_id": c.canonical_id,
                "primary_name": c.primary_name,
                "entity_name": c.primary_name,
                "is_canonical": True,
                "classification": c.classification,
                "start_year": c.start_year,
                "end_year": c.end_year,
                "historical_status": "historical" if c.end_year is not None else "active",
                "has_geometry": has_geom,
                "geometry_availability": "available" if has_geom else "unavailable",
                "snapshot_count": snap_count,
                "earliest_snapshot_year": b_min_y if has_geom else None,
                "latest_snapshot_year": b_max_y if has_geom else None,
                "snapshot_years": valid_years if has_geom else [],
                "identity_confidence": c.identity_confidence,
                "verification_status": c.verification_status,
                "source_reference": c.source_reference,
                "matched_via": matched_via,
                "matched_alias": matched_alias,
                "aliases": [
                    {
                        "alias_name": a.alias_name,
                        "dataset_code": a.dataset_code,
                        "source_dataset": a.source_dataset,
                        "alias_type": a.alias_type,
                    }
                    for a in aliases_list
                ],
            }
        )

    if include_boundaries and q and len(results) < limit:
        remaining = limit - len(results)
        b_rows = list(
            HistoricalBoundary.objects.exclude(entity_name__iexact="Unknown Territory")
            .filter(Q(entity_name__icontains=q) | Q(iso3__icontains=q))
            .values("entity_name")
            .annotate(
                iso3=Max("iso3"),
                min_year=Min("start_year"),
                max_year=Max("start_year"),
                snapshot_count=Count("id"),
            )
            .order_by("entity_name")[: remaining + len(covered_boundary_names) + 10]
        )

        def _boundary_rank(row):
            name_l = (row["entity_name"] or "").lower()
            if name_l == q_lower:
                prio = 0
            elif name_l.startswith(q_lower):
                prio = 1
            elif q_lower in name_l:
                prio = 2
            else:
                prio = 3
            return (prio, name_l)

        b_rows.sort(key=_boundary_rank)
        seen_boundary_names = set(covered_boundary_names)
        for row in b_rows:
            if len(results) >= limit:
                break
            b_name = row["entity_name"]
            if not b_name or b_name.lower() in seen_boundary_names:
                continue
            seen_boundary_names.add(b_name.lower())
            results.append(
                {
                    "canonical_id": None,
                    "primary_name": b_name,
                    "entity_name": b_name,
                    "is_canonical": False,
                    "classification": None,
                    "start_year": None,
                    "end_year": None,
                    "historical_status": None,
                    "has_geometry": True,
                    "geometry_availability": "available",
                    "snapshot_count": int(row["snapshot_count"] or 0),
                    "earliest_snapshot_year": row["min_year"],
                    "latest_snapshot_year": row["max_year"],
                    "identity_confidence": None,
                    "verification_status": None,
                    "source_reference": "historical-basemaps",
                    "matched_via": "boundary_name" if q_lower in b_name.lower() else "iso3",
                    "matched_alias": row["iso3"] if q_lower not in b_name.lower() else None,
                    "aliases": [],
                }
            )

    search_payload = {"query": q, "limit": limit, "count": len(results), "results": results}
    safe_cache_set(search_cache_key, search_payload, timeout=TTL_ENTITY_SEARCH)
    return JsonResponse(search_payload)


def _build_lineage_detail_payload(identifier: str):
    """Resolve canonical entity + Neo4j lineage + PostGIS boundary snapshots."""
    from entities.gis_models import HistoricalBoundary
    from linking.lineage_graph import TemporalLineageGraph

    canon, err_resp = _resolve_canonical_registry_record(identifier)
    if err_resp is not None:
        return None, err_resp
    if canon is None:
        return None, JsonResponse({"error": f"Canonical entity '{identifier}' not found."}, status=404)

    snapshots = list(
        HistoricalBoundary.objects.filter(entity_name__iexact=canon.primary_name)
        .order_by("start_year")
        .values("id", "iso3", "start_year", "end_year", "source_dataset")
    )

    lg = TemporalLineageGraph()
    graph_data = lg.get_entity_lineage(canon.canonical_id)
    lg.close()

    return {
        "canonical_entity": {
            "canonical_id": canon.canonical_id,
            "primary_name": canon.primary_name,
            "classification": canon.classification,
            "start_year": canon.start_year,
            "end_year": canon.end_year,
            "identity_confidence": canon.identity_confidence,
            "verification_status": canon.verification_status,
            "source_reference": canon.source_reference,
            "notes": canon.notes,
        },
        "aliases": list(
            canon.aliases.values("alias_name", "dataset_code", "source_dataset", "alias_type", "is_ambiguous")
        ),
        "boundary_snapshots": snapshots,
        "predecessors": graph_data.get("predecessors", []),
        "successors": graph_data.get("successors", []),
        "evolution_timeline": graph_data.get("timeline", []),
    }, None


def lineage_entity_detail(request, identifier: str):
    """Phase 5.4: Full canonical entity evolution, aliases, lifespan, and lineage."""
    payload, err = _build_lineage_detail_payload(identifier)
    if err is not None:
        return err
    return JsonResponse(payload)


def lineage_entity_predecessors(request, identifier: str):
    """Phase 5.4: Predecessor entities lookup."""
    payload, err = _build_lineage_detail_payload(identifier)
    if err is not None:
        return err
    return JsonResponse(
        {
            "canonical_entity": payload["canonical_entity"],
            "predecessors": payload["predecessors"],
        }
    )


def _get_source_provenance_list(dataset_keys: list[str]) -> list[dict]:
    """Attach structured HistoricalSource provenance records without fabricating missing ones."""
    try:
        from entities.data_quality import get_source_provenance_map

        pmap = get_source_provenance_map()
        return [pmap[k] for k in dataset_keys if k in pmap]
    except Exception:
        return []


def lineage_entity_successors(request, identifier: str):
    """Phase 5.4: Successor entities lookup."""
    payload, err = _build_lineage_detail_payload(identifier)
    if err is not None:
        return err
    return JsonResponse(
        {
            "canonical_entity": payload["canonical_entity"],
            "successors": payload["successors"],
        }
    )


def quality_overview(request):
    """Phase 6: Historical Data Quality dashboard overview endpoint."""
    from api.cache_utils import TTL_QUALITY_OVERVIEW, make_dossier_cache_key, safe_cache_get, safe_cache_set
    from entities.data_quality import build_quality_overview

    ck = make_dossier_cache_key("quality_overview", {})
    cached = safe_cache_get(ck)
    if cached is not None:
        return JsonResponse(cached)
    payload = build_quality_overview()
    safe_cache_set(ck, payload, timeout=TTL_QUALITY_OVERVIEW)
    return JsonResponse(payload)


def quality_entity_coverage(request):
    """Phase 6: Per-entity snapshot coverage audit or uncovered candidate list."""
    from entities.data_quality import (
        audit_entity_snapshot_coverage,
        discover_canonical_expansion_candidates,
    )

    entity_name = (request.GET.get("entity") or "").strip()
    if not entity_name:
        limit = min(50, max(1, int(request.GET.get("limit", 15))))
        return JsonResponse(
            {"expansion_candidates": discover_canonical_expansion_candidates(limit=limit)}
        )

    report = audit_entity_snapshot_coverage(entity_name)
    if report is None:
        return JsonResponse({"error": f"No HistoricalBoundary records found for '{entity_name}'."}, status=404)
    return JsonResponse(report)


def quality_lineage_audit(request):
    """Phase 6: Lineage verification & chronology conflict audit endpoint."""
    from entities.data_quality import audit_lineage_verification

    return JsonResponse(audit_lineage_verification())


def _serialize_historical_event(ev) -> dict:
    """Serialize a HistoricalEvent with source provenance, spatial coordinates, and entity links."""
    coords = [round(ev.location_geom.x, 4), round(ev.location_geom.y, 4)] if ev.location_geom else None
    return {
        "event_code": ev.event_code,
        "name": ev.name,
        "category": ev.category,
        "start_year": ev.start_year,
        "end_year": ev.end_year,
        "date_precision": ev.date_precision,
        "historical_period": ev.historical_period,
        "actors": ev.actors or [],
        "description": ev.description,
        "location_name": ev.location_name,
        "coordinates": coords,
        "verification_status": ev.verification_status,
        "technical_validation_status": ev.verification_status,
        "evidence_verification_status": getattr(ev, "evidence_verification_status", "source_recorded"),
        "evidence_notes": getattr(ev, "evidence_notes", ""),
        "confidence_score": ev.confidence_score,
        "wikidata_qid": ev.wikidata_qid,
        "source": {
            "primary_dataset": ev.primary_source.dataset_key if ev.primary_source else None,
            "primary_title": ev.primary_source.title if ev.primary_source else None,
            "secondary_ref": ev.secondary_source_ref,
            "source_url": ev.source_url,
            "publication_details": ev.publication_details,
        },
        "associated_snapshot": (
            {
                "id": ev.associated_snapshot.id,
                "entity_name": ev.associated_snapshot.entity_name,
                "start_year": ev.associated_snapshot.start_year,
            }
            if ev.associated_snapshot
            else None
        ),
        "entities": [
            {
                "canonical_id": l.entity.canonical_id,
                "primary_name": l.entity.primary_name,
                "association_type": l.association_type,
                "relationship_type": l.relationship_type,
                "role": l.role,
                "notes": l.notes,
            }
            for l in ev.entity_links.select_related("entity").all()
        ],
    }


def _get_entity_historical_events(identifier: str) -> list[dict]:
    """Return chronological HistoricalEvents linked to a canonical entity ID or name."""
    try:
        from events.models import HistoricalEvent

        qs = (
            HistoricalEvent.objects.select_related("primary_source", "associated_snapshot")
            .prefetch_related("entity_links__entity")
            .filter(
                Q(entity_links__entity__canonical_id__iexact=identifier)
                | Q(entity_links__entity__primary_name__iexact=identifier)
            )
            .distinct()
            .order_by("start_year", "name")
        )
        out = []
        for ev in qs:
            d = _serialize_historical_event(ev)
            matching = [e for e in d["entities"] if e["canonical_id"].lower() == identifier.lower() or e["primary_name"].lower() == identifier.lower()]
            d["entity_association_type"] = matching[0]["association_type"] if matching else "unknown"
            out.append(d)
        return out
    except Exception:
        return []


def historical_events_list(request):
    """
    Phase 7: Search & filter HistoricalEvents by ?q=, ?entity=, ?category=,
    ?start_year=, ?end_year=, or geographic ?bbox=minLon,minLat,maxLon,maxLat.
    """
    from django.contrib.gis.geos import Polygon
    from events.models import HistoricalEvent

    qs = (
        HistoricalEvent.objects.select_related("primary_source", "associated_snapshot")
        .prefetch_related("entity_links__entity")
        .all()
    )

    q = (request.GET.get("q") or "").strip()
    if q:
        qs = qs.filter(
            Q(name__icontains=q) | Q(description__icontains=q) | Q(location_name__icontains=q)
        )

    entity = (request.GET.get("entity") or "").strip()
    if entity:
        canon, err_resp = _resolve_canonical_registry_record(entity)
        if err_resp is not None:
            return err_resp
        target = canon.canonical_id if canon else entity
        qs = qs.filter(
            Q(entity_links__entity__canonical_id__iexact=target)
            | Q(entity_links__entity__primary_name__iexact=target)
        ).distinct()

    category = (request.GET.get("category") or "").strip()
    if category:
        qs = qs.filter(category__iexact=category)

    for param, op in [("start_year", "start_year__gte"), ("end_year", "start_year__lte")]:
        val = request.GET.get(param)
        if val not in (None, ""):
            try:
                qs = qs.filter(**{op: int(val)})
            except ValueError:
                return JsonResponse({"error": f"Invalid integer '{param}'."}, status=400)

    bbox = (request.GET.get("bbox") or "").strip()
    if bbox:
        try:
            min_x, min_y, max_x, max_y = [float(x) for x in bbox.split(",")]
            poly = Polygon.from_bbox((min_x, min_y, max_x, max_y))
            poly.srid = 4326
            qs = qs.filter(location_geom__within=poly)
        except Exception:
            return JsonResponse({"error": "Invalid bbox format. Use minLon,minLat,maxLon,maxLat."}, status=400)

    try:
        page = max(1, int(request.GET.get("page", 1)))
        page_size = min(100, max(1, int(request.GET.get("page_size", 50))))
    except ValueError:
        return JsonResponse({"error": "Invalid pagination parameters."}, status=400)

    total = qs.count()
    offset = (page - 1) * page_size
    results = [_serialize_historical_event(ev) for ev in qs[offset : offset + page_size]]
    return JsonResponse({"count": len(results), "total": total, "page": page, "page_size": page_size, "results": results})


def historical_event_correlation(request, event_code: str):
    """Phase 7E: PostGIS territorial correlation report for a specific HistoricalEvent."""
    from events.correlation import correlate_event_with_boundaries
    from events.models import HistoricalEvent

    ev = HistoricalEvent.objects.filter(Q(event_code__iexact=event_code) | Q(wikidata_qid__iexact=event_code)).first()
    if not ev:
        return JsonResponse({"error": f"Historical event '{event_code}' not found."}, status=404)
    return JsonResponse(correlate_event_with_boundaries(ev))


def _build_dossier_reliability(entity_name, target_year, snap_policy, canonical_meta, lineage_graph):
    try:
        from entities.data_quality import assess_entity_reliability

        return assess_entity_reliability(
            entity_name,
            requested_year=target_year,
            snap_policy=snap_policy,
            canonical_meta=canonical_meta,
            lineage_graph=lineage_graph,
        )
    except Exception:
        return None


def historical_event_detail(request, event_code: str):
    """Phase 7: Detailed HistoricalEvent record with provenance, spatial context, and entity links."""
    from events.models import HistoricalEvent

    ev = (
        HistoricalEvent.objects.select_related("primary_source", "associated_snapshot")
        .prefetch_related("entity_links__entity")
        .filter(Q(event_code__iexact=event_code) | Q(wikidata_qid__iexact=event_code))
        .first()
    )
    if not ev:
        return JsonResponse({"error": f"Historical event '{event_code}' not found."}, status=404)
    return JsonResponse(_serialize_historical_event(ev))


def quality_entity_reliability(request):
    """Phase 6.1B/C: Entity-specific 5-dimension reliability assessment."""
    from entities.data_quality import assess_entity_reliability

    entity_query = (request.GET.get("entity") or "").strip()
    if not entity_query:
        return JsonResponse({"error": "Missing 'entity' query parameter."}, status=400)

    from api.cache_utils import TTL_ENTITY_RELIABILITY, make_dossier_cache_key, safe_cache_get, safe_cache_set

    req_year_raw = (request.GET.get("year") or "").strip()
    rel_ck = make_dossier_cache_key(
        "entity_reliability",
        {"entity": entity_query, "year": req_year_raw or "latest"},
    )
    cached_rel = safe_cache_get(rel_ck)
    if cached_rel is not None:
        return JsonResponse(cached_rel)

    qs, canonical_name, _, err_resp = _resolve_canonical_historical_entity(entity_query)
    canon_fallback = None
    if err_resp is not None:
        if err_resp.status_code == 404:
            canon_fallback, canon_err = _resolve_canonical_registry_record(entity_query)
            if canon_err is not None:
                return canon_err
            if canon_fallback is None:
                return err_resp
            canonical_name = canon_fallback.primary_name
        else:
            return err_resp

    req_year = None
    if request.GET.get("year") not in (None, ""):
        try:
            req_year = int(request.GET.get("year"))
        except ValueError:
            return JsonResponse({"error": "Invalid integer 'year' parameter."}, status=400)

    if canon_fallback is not None:
        rel_payload = assess_entity_reliability(
            canon_fallback.primary_name,
            requested_year=req_year,
            canonical_meta=_build_canonical_meta(canon_fallback),
        )
    else:
        rel_payload = assess_entity_reliability(canonical_name, requested_year=req_year)
    safe_cache_set(rel_ck, rel_payload, timeout=TTL_ENTITY_RELIABILITY)
    return JsonResponse(rel_payload)


def quality_drilldown_records(request):
    """Phase 6.1D: Paginated drill-down records for Historical Data Quality metrics."""
    from entities.data_quality import get_quality_drilldown_records

    metric = (request.GET.get("metric") or "").strip()
    if not metric:
        return JsonResponse({"error": "Missing 'metric' query parameter."}, status=400)

    try:
        page = int(request.GET.get("page", 1))
        page_size = int(request.GET.get("page_size", 15))
    except ValueError:
        return JsonResponse({"error": "Invalid pagination parameters."}, status=400)

    q = (request.GET.get("q") or "").strip()
    res = get_quality_drilldown_records(metric, page=page, page_size=page_size, query=q)
    if "error" in res:
        return JsonResponse(res, status=400)
    return JsonResponse(res)


def intelligence_readiness(request):
    """Phase 8A: Global & per-entity analytical data readiness audit."""
    from entities.intelligence import build_data_readiness_report

    return JsonResponse(build_data_readiness_report())


def intelligence_entity_profile(request, identifier: str):
    """Phase 8B/C/G: Explainable territorial evolution, transitions, and findings for an entity."""
    from api.cache_utils import TTL_INTELLIGENCE_ENTITY, make_dossier_cache_key, safe_cache_get, safe_cache_set
    from entities.intelligence import analyze_entity_intelligence

    int_ck = make_dossier_cache_key("intelligence_entity", {"identifier": identifier})
    cached_int = safe_cache_get(int_ck)
    if cached_int is not None:
        return JsonResponse(cached_int)

    qs, canonical_name, _, err_resp = _resolve_canonical_historical_entity(identifier)
    canon_fallback = None
    if err_resp is not None:
        if err_resp.status_code == 404:
            canon_fallback, canon_err = _resolve_canonical_registry_record(identifier)
            if canon_err is not None:
                return canon_err
            if canon_fallback is None:
                return err_resp
            canonical_name = canon_fallback.primary_name
        else:
            return err_resp

    canon = canon_fallback
    if canon is None:
        canon, _ = _resolve_canonical_registry_record(canonical_name)
    canon_meta = (
        {
            "canonical_id": canon.canonical_id,
            "primary_name": canon.primary_name,
            "classification": canon.classification,
            "identity_confidence": canon.identity_confidence,
            "verification_status": canon.verification_status,
            "aliases": list(canon.aliases.values("alias_name", "dataset_code")),
        }
        if canon
        else None
    )
    profile = analyze_entity_intelligence(canonical_name, canonical_meta=canon_meta)
    profile["has_geometry"] = len(profile.get("territorial_evolution") or []) > 0
    if not profile["has_geometry"]:
        profile["geometry_availability"] = "unavailable"
        profile["geometry_notice"] = (
            f"No HistoricalBoundary geometry records exist in PostGIS for {canonical_name}. "
            f"Territorial evolution metrics are unavailable; lineage and event records are shown where documented."
        )
    safe_cache_set(int_ck, profile, timeout=TTL_INTELLIGENCE_ENTITY)
    return JsonResponse(profile)


def intelligence_event_patterns(request):
    """Phase 8D/E: Historical event frequency, category, period, and spatial pattern explorer."""
    from entities.intelligence import analyze_event_patterns

    sy = ey = None
    for param in ("start_year", "end_year"):
        raw = request.GET.get(param)
        if raw not in (None, ""):
            try:
                val = int(raw)
                if param == "start_year":
                    sy = val
                else:
                    ey = val
            except ValueError:
                return JsonResponse({"error": f"Invalid integer '{param}'."}, status=400)

    if sy is not None and ey is not None and sy > ey:
        return JsonResponse({"error": "start_year cannot exceed end_year."}, status=400)

    category = (request.GET.get("category") or "").strip() or None
    group_by = (request.GET.get("group_by") or "era").strip().lower()
    if group_by not in {"era", "century"}:
        group_by = "era"

    return JsonResponse(analyze_event_patterns(start_year=sy, end_year=ey, category=category, group_by=group_by))


def intelligence_compare_entities(request):
    """Phase 8F: Side-by-side comparative historical intelligence for two polities."""
    from entities.intelligence import compare_historical_entities

    ent_a = (request.GET.get("entity_a") or "").strip()
    ent_b = (request.GET.get("entity_b") or "").strip()
    if not ent_a or not ent_b:
        return JsonResponse({"error": "Both 'entity_a' and 'entity_b' query parameters are required."}, status=400)

    _, name_a, _, err_a = _resolve_canonical_historical_entity(ent_a)
    if err_a is not None:
        return err_a
    _, name_b, _, err_b = _resolve_canonical_historical_entity(ent_b)
    if err_b is not None:
        return err_b

    return JsonResponse(compare_historical_entities(name_a, name_b))


def prediction_evaluation_status(request):
    """
    Phase 9.2: Track B empirical evaluation status & eligibility gate summary.
    Explicitly separates Track A (Historical Intelligence), Track B (Modern Observed Events),
    Experimental Evaluation, and Production Forecasts (never returns fabricated risk scores).
    """
    from django.db.models import F, Q
    from django.db.models.functions import Coalesce, TruncDate
    from entities.models import Territory, TerritoryPair
    from events.models import ProcessedEvent
    from prediction.models import ForecastEvaluationRun, ForecastModelVersion
    from prediction.registry import get_approved_model, serialize_model_version
    from prediction.tasks import (
        MIN_OBSERVATION_DAYS,
        MIN_RESOLVED_EVENTS,
        evaluate_pair_eligibility,
        evaluate_territory_eligibility,
    )

    total_pe = ProcessedEvent.objects.count()
    attributed_pe = ProcessedEvent.objects.exclude(
        primary_territory__isnull=True, secondary_territory__isnull=True
    ).count()
    bilateral_pe = (
        ProcessedEvent.objects.filter(
            primary_territory__isnull=False,
            secondary_territory__isnull=False,
            resolution_audit__resolution_status="resolved",
            resolution_audit__requires_human_review=False,
        )
        .exclude(primary_territory=F("secondary_territory"))
        .count()
    )
    active_days = (
        ProcessedEvent.objects.annotate(obs_day=TruncDate(Coalesce("raw_event__published_at", "processed_at")))
        .values("obs_day")
        .distinct()
        .count()
    )

    # Efficient aggregate check for territory eligibility (zero N+1)
    pair_eligs = [
        evaluate_pair_eligibility(p)
        for p in TerritoryPair.objects.select_related("territory_a", "territory_b").all()
    ]
    eligible_pairs = [e for e in pair_eligs if e["eligible"]]

    # Fast check: only territories with >= MIN_RESOLVED_EVENTS can possibly pass
    cand_terrs = list(
        Territory.objects.filter(
            Q(primary_events__isnull=False) | Q(secondary_events__isnull=False)
        ).distinct()[:50]
    )
    eligible_terrs = [t.iso3 for t in cand_terrs if evaluate_territory_eligibility(t)["eligible"]]

    runs = [
        {
            "evaluation_id": r.evaluation_id,
            "scope_type": r.scope_type,
            "scope_identifier": r.scope_identifier,
            "eligibility_status": r.eligibility_status,
            "active_observation_days": r.active_observation_days,
            "observation_count": r.observation_count,
            "baseline_type": r.baseline_type,
            "insufficient_data_reason": r.insufficient_data_reason,
            "is_empirical": r.is_empirical,
        }
        for r in ForecastEvaluationRun.objects.all()[:10]
    ]

    reg_models = [serialize_model_version(mv) for mv in ForecastModelVersion.objects.all()[:20]]
    approved_model = get_approved_model()

    return JsonResponse({
        "track_a_historical_intelligence": {
            "scope": "Descriptive historical territorial evolution, lineage, and curated events (non-predictive).",
        },
        "track_b_modern_observed": {
            "processed_event_count": total_pe,
            "territory_attributed_count": attributed_pe,
            "bilateral_resolved_count": bilateral_pe,
            "pair_tracked_bilateral_count": sum(e["resolved_event_count"] for e in pair_eligs),
            "distinct_active_observation_days": active_days,
            "minimum_gate_days": MIN_OBSERVATION_DAYS,
            "minimum_gate_events": MIN_RESOLVED_EVENTS,
        },
        "experimental_evaluation": {
            "framework_version": "trackb-features-v1.0",
            "eligible_territories_count": len(eligible_terrs),
            "total_territories_count": Territory.objects.count(),
            "eligible_pairs_count": len(eligible_pairs),
            "total_pairs_count": len(pair_eligs),
            "pair_eligibility": pair_eligs,
            "recent_runs": runs,
        },
        "model_registry": {
            "registered_count": ForecastModelVersion.objects.count(),
            "approved_count": ForecastModelVersion.objects.filter(lifecycle_status="APPROVED", is_empirical=True).count(),
            "models": reg_models,
        },
        "production_forecasts": {
            "status": "insufficient_data" if approved_model is None else "APPROVED_MODEL_AVAILABLE",
            "approved_model_id": approved_model.model_id if approved_model else None,
            "synthetic_scoring_enabled": False,
            "disclosure": (
                "No territory or territory pair currently meets the minimum 30-day / 20-event empirical gate, "
                "and no empirical model is APPROVED. Production forecasts are withheld rather than displaying fabricated or synthetic risk scores."
            ),
        },
    })


def prediction_forecast_safeguard(request):
    """
    Phase 9.3A: Production forecast endpoint with strict approval & provenance safeguards.
    Returns INSUFFICIENT_DATA whenever no genuinely evaluated & APPROVED empirical model exists.
    Never returns fabricated probabilities, random scores, priors, or synthetic outputs.
    """
    from django.db.models import Q
    from django.utils import timezone
    from entities.models import Territory, TerritoryPair
    from prediction.registry import get_approved_model
    from prediction.tasks import evaluate_pair_eligibility, evaluate_territory_eligibility

    target_type = (request.GET.get("target_type") or "territory_pair").strip()
    identifier = (request.GET.get("identifier") or "").strip()

    elig_info = None
    if identifier:
        if target_type == "territory":
            terr = Territory.objects.filter(iso3__iexact=identifier).first()
            if terr:
                elig_info = evaluate_territory_eligibility(terr)
        elif target_type == "territory_pair":
            parts = [p.strip().upper() for p in identifier.split("-") if p.strip()]
            if len(parts) == 2:
                pair = TerritoryPair.objects.select_related("territory_a", "territory_b").filter(
                    Q(territory_a__iso3=parts[0], territory_b__iso3=parts[1])
                    | Q(territory_a__iso3=parts[1], territory_b__iso3=parts[0])
                ).first()
                if pair:
                    elig_info = evaluate_pair_eligibility(pair)

    approved = get_approved_model(target_type=target_type if target_type in ("territory", "territory_pair") else None)
    reasons = list(elig_info["reasons"]) if elig_info and not elig_info["eligible"] else []
    if approved is None:
        reasons.append("No APPROVED empirical ForecastModelVersion exists in the model registry.")

    return JsonResponse({
        "forecast_status": "INSUFFICIENT_DATA",
        "target_type": target_type,
        "target_identifier": identifier or None,
        "model_id": None,
        "model_version": None,
        "lifecycle_status": None,
        "dataset_cutoff_timestamp": timezone.now().isoformat(),
        "feature_observation_window": None,
        "forecast_horizon_days": 7,
        "resolved_events_count": elig_info["resolved_event_count"] if elig_info else 0,
        "distinct_active_observation_days": elig_info["distinct_observation_days"] if elig_info else 0,
        "evaluation_run_reference": None,
        "baseline_comparison": None,
        "calibration_info": None,
        "uncertainty_info": None,
        "data_coverage": elig_info,
        "limitations": (
            "Observed GDELT/RSS event indicators are descriptive counts only and are never presented as forecast probabilities. "
            "Production forecasting is disabled until longitudinal data meets eligibility gates and a candidate model passes promotion."
        ),
        "insufficient_data_reasons": reasons,
    })


def ingestion_health_and_coverage(request):
    """
    Phase 9.3A.2: Track B ingestion health, recent IngestionRun history,
    UTC publication-day temporal coverage, and Celery Beat schedule metadata.
    """
    from django.conf import settings
    from ingestion.monitoring import build_ingestion_health_report, build_temporal_coverage_report

    try:
        lookback = min(90, max(7, int(request.GET.get("days", 30))))
    except ValueError:
        lookback = 30

    sched = getattr(settings, "CELERY_BEAT_SCHEDULE", {})
    schedules = {
        k: {"task": v.get("task"), "schedule": str(v.get("schedule"))}
        for k, v in sched.items()
        if "ingest" in k or "coverage" in k
    }

    return JsonResponse({
        "ingestion_health": build_ingestion_health_report(lookback_days=lookback),
        "temporal_coverage": build_temporal_coverage_report(lookback_days=lookback),
        "celery_timezone": getattr(settings, "CELERY_TIMEZONE", "UTC"),
        "schedules": schedules,
    })


def quality_continuity_audit(request):
    """
    Phase 8.2: Global Historical Entity & Territorial Continuity Audit endpoint.
    Supports optional ?entity=, ?classification=, and ?severity= filters.
    """
    from api.cache_utils import TTL_CONTINUITY_AUDIT, make_dossier_cache_key, safe_cache_get, safe_cache_set
    from entities.continuity_audit import build_global_continuity_audit

    base_ck = make_dossier_cache_key("continuity_audit_base", {})
    base_audit = safe_cache_get(base_ck)
    if base_audit is None:
        base_audit = build_global_continuity_audit()
        safe_cache_set(base_ck, base_audit, timeout=TTL_CONTINUITY_AUDIT)

    audit = dict(base_audit)
    entity_q = (request.GET.get("entity") or "").strip().lower()
    class_q = (request.GET.get("classification") or "").strip().upper()
    sev_q = (request.GET.get("severity") or "").strip().lower()

    findings = list(audit["findings"])
    if entity_q:
        findings = [
            f for f in findings
            if entity_q in f["entity_id"].lower() or entity_q in f["entity_name"].lower()
        ]
    if class_q:
        findings = [f for f in findings if f["classification"] == class_q]
    if sev_q:
        findings = [f for f in findings if f["severity"] == sev_q]

    audit["filtered_findings_count"] = len(findings)
    audit["findings"] = findings
    return JsonResponse(audit)


def quality_cshapes_comparison(request):
    """
    Phase 8.5B: Read-only comparative boundary evidence and CShapes 2.0 crosswalk review API.
    Strictly separate from Track B risk/prediction outputs; treats neither source as authoritative.
    """
    from entities.cshapes_comparison import build_priority_comparison_report

    return JsonResponse(build_priority_comparison_report())


def quality_cshapes_adjudication(request):
    """
    Phase 8.5C: Read-only CShapes crosswalk adjudication review API.
    Clearly separates proposed mappings from approved mappings and exposes citations,
    contradictions, and immutable audit-log counts without auto-approving any candidate.
    """
    from entities.cshapes_comparison import (
        CSHAPES_LICENSING_AND_PROVENANCE,
        build_crosswalk_review_summary,
    )

    return JsonResponse({
        "licensing_and_provenance": CSHAPES_LICENSING_AND_PROVENANCE,
        "adjudication_review": build_crosswalk_review_summary(),
    })


def quality_cshapes_evidence_audit(request):
    """
    Phase 8.5C.1: Strictly read-only documentary evidence audit of all 24 pending CShapes
    crosswalk proposals. Clearly separates evidence assessment from human adjudication.
    """
    from entities.cshapes_evidence_audit import build_cshapes_evidence_audit

    return JsonResponse(build_cshapes_evidence_audit())
