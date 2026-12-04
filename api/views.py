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
        queryset = self.filter_queryset(self.get_queryset())[:10]
        serializer = self.get_serializer(queryset, many=True)
        return Response({
            "count": len(serializer.data),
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


def resolve_snapshot_policy(available_years: list[int], target_year: int, max_age: int | None = None) -> dict:
    """
    Documented Snapshot-Selection Policy:
      1. Prefer an exact historical snapshot (start_year == target_year).
      2. Otherwise, use the closest valid preceding snapshot (start_year <= target_year).
      3. Never substitute a future snapshot for a historical request.
      4. Flag snapshots older than MAX_SNAPSHOT_AGE_YEARS as 'stale_snapshot'.
    """
    from django.conf import settings

    if max_age is None:
        max_age = getattr(settings, "MAX_SNAPSHOT_AGE_YEARS", 150)

    if not available_years:
        return {
            "selected_year": target_year,
            "snapshot_year": None,
            "snapshot_age": None,
            "snapshot_status": "unavailable",
        }

    ordered = sorted(set(available_years))
    if target_year < ordered[0]:
        return {
            "selected_year": target_year,
            "snapshot_year": None,
            "snapshot_age": None,
            "snapshot_status": "unavailable",
        }

    if target_year in ordered:
        return {
            "selected_year": target_year,
            "snapshot_year": target_year,
            "snapshot_age": 0,
            "snapshot_status": "exact",
        }

    preceding = [y for y in ordered if y <= target_year]
    snap = preceding[-1]
    age = target_year - snap
    status_label = "preceding_snapshot" if age <= max_age else "stale_snapshot"
    return {
        "selected_year": target_year,
        "snapshot_year": snap,
        "snapshot_age": age,
        "snapshot_status": status_label,
    }


def mvt_years(request):
    """
    Returns sorted list of distinct historical snapshot years in PostGIS
    and resolves ?year= to (selected_year, snapshot_year, snapshot_age, snapshot_status).
    """
    from django.conf import settings
    from entities.gis_models import HistoricalBoundary

    years = sorted(
        set(HistoricalBoundary.objects.values_list("start_year", flat=True))
    )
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
        return JsonResponse(
            {"type": "FeatureCollection", "features": []},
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

    qs = HistoricalBoundary.objects.filter(
        Q(entity_name__iexact=entity_query) | Q(iso3__iexact=entity_query)
    ).order_by("start_year")

    if not qs.exists():
        return JsonResponse({"error": f"Entity '{entity_query}' not found."}, status=404)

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

    snap_policy = resolve_snapshot_policy(available_years, target_year)
    snapshot_year = snap_policy["snapshot_year"]
    if snapshot_year is None:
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
    if first.iso3 and len(first.iso3) == 3 and not first.iso3.startswith("X_"):
        try:
            from linking.lineage_graph import TemporalLineageGraph

            lg = TemporalLineageGraph()
            lineage = lg.get_state_lineage(first.iso3)
            lg.close()
        except Exception:
            lineage = []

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

    return JsonResponse(
        {
            "entity_name": first.entity_name,
            "iso3": first.iso3,
            "min_year": available_years[0],
            "max_year": available_years[-1],
            "selected_year": target_year,
            "snapshot_year": snapshot_year,
            "snapshot_age": snap_policy["snapshot_age"],
            "snapshot_status": snap_policy["snapshot_status"],
            "historical_territorial_volatility": historical_territorial_volatility,
            "area_swing_pct": round(area_swing * 100, 1),
            "unrest_score": unrest_score,
            "data_quality": data_quality,
            "confidence": confidence,
            "methodology_version": "unrest-v2.1-audited",
            "unrest_signals": unrest_signals,
            "snapshots": snapshots,
            "lineage": lineage,
            "geojson": geojson_obj,
        }
    )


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


def _resolve_canonical_historical_entity(entity_query: str):
    """
    Resolve a historical polity strictly by canonical entity_name or unambiguous ISO3.
    Never fuzzy-merges distinct historical polities with similar names.
    Returns (queryset, canonical_name, match_confidence, error_response).
    """
    from entities.gis_models import HistoricalBoundary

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
        return err_resp

    first = qs.first()
    available_years = sorted(set(qs.values_list("start_year", flat=True)))

    start_policy = resolve_snapshot_policy(available_years, start_year)
    end_policy = resolve_snapshot_policy(available_years, end_year)

    lineage = []
    if first.iso3 and len(first.iso3) == 3 and not first.iso3.startswith("X_"):
        try:
            from linking.lineage_graph import TemporalLineageGraph

            lg = TemporalLineageGraph()
            lineage = lg.get_state_lineage(first.iso3)
            lg.close()
        except Exception:
            lineage = []

    if start_policy["snapshot_year"] is None or end_policy["snapshot_year"] is None:
        return JsonResponse(
            {
                "available": False,
                "reason": "unavailable_snapshot",
                "entity_name": canonical_name,
                "iso3": first.iso3,
                "min_year": available_years[0],
                "max_year": available_years[-1],
                "available_years": available_years,
                "requested_start_year": start_year,
                "requested_end_year": end_year,
                "start_snapshot": start_policy,
                "end_snapshot": end_policy,
                "lineage": lineage,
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
    if peak_recorded_area_km2 > 100000.0 and start_area > 0 and (start_area / peak_recorded_area_km2) < 0.15 and not lineage:
        pct_of_peak = round((start_area / peak_recorded_area_km2) * 100.0, 1)
        completeness_warnings.append(
            f"Start snapshot {snap_start} ({start_area:,.1f} km²) is only {pct_of_peak}% of {canonical_name}'s peak recorded extent ({peak_recorded_area_km2:,.1f} km²), indicating likely incomplete or fragmented source coverage."
        )
    if peak_recorded_area_km2 > 100000.0 and end_area > 0 and (end_area / peak_recorded_area_km2) < 0.15 and not lineage:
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

    # --- Phase 3: Historical Event & Lineage Correlation (No Fabricated Events) ---
    correlated_events = []
    span_lo, span_hi = min(snap_start, snap_end), max(snap_start, snap_end)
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
