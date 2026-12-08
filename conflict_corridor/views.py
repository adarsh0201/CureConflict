"""
Conflict Corridor — Read-Only Analytical API Views (GET only).

Endpoints under /api/conflict-corridor/:
- GET overview/
- GET events/
- GET relationships/
- GET historical-context/
- GET data-quality/
"""
from __future__ import annotations

from django.http import JsonResponse
from django.views.decorators.http import require_GET

from api.cache_utils import make_dossier_cache_key, safe_cache_get, safe_cache_set
from conflict_corridor.services.data_quality import build_conflict_data_quality
from conflict_corridor.services.event_intelligence import (
    build_conflict_overview,
    list_conflict_events,
)
from conflict_corridor.services.historical_context import build_historical_context
from conflict_corridor.services.relationships import build_country_relationships

TTL_CORRIDOR_OVERVIEW = 90
TTL_CORRIDOR_RELATIONSHIPS = 90
TTL_CORRIDOR_HISTORICAL_CONTEXT = 300


def _extract_filter_params(request) -> dict:
    return {
        "q": request.GET.get("q", ""),
        "category": request.GET.get("category", ""),
        "source": request.GET.get("source", ""),
        "territory": request.GET.get("territory", ""),
        "pair": request.GET.get("pair", ""),
        "resolution_status": request.GET.get("resolution_status", ""),
        "date_field": request.GET.get("date_field", "published"),
        "start_date": request.GET.get("start_date", ""),
        "end_date": request.GET.get("end_date", ""),
    }


@require_GET
def corridor_overview(request):
    params = _extract_filter_params(request)
    ck = make_dossier_cache_key("cc_overview", params)
    cached = safe_cache_get(ck)
    if cached is not None:
        return JsonResponse(cached)
    payload = build_conflict_overview(params)
    safe_cache_set(ck, payload, timeout=TTL_CORRIDOR_OVERVIEW)
    return JsonResponse(payload)


@require_GET
def corridor_events(request):
    params = _extract_filter_params(request)
    params["page"] = request.GET.get("page", "1")
    params["page_size"] = request.GET.get("page_size", "20")
    params["dedupe_urls"] = request.GET.get("dedupe_urls", "0")
    return JsonResponse(list_conflict_events(params))


@require_GET
def corridor_relationships(request):
    params = _extract_filter_params(request)
    params["limit"] = request.GET.get("limit", "30")
    ck = make_dossier_cache_key("cc_relationships", params)
    cached = safe_cache_get(ck)
    if cached is not None:
        return JsonResponse(cached)
    payload = build_country_relationships(params)
    safe_cache_set(ck, payload, timeout=TTL_CORRIDOR_RELATIONSHIPS)
    return JsonResponse(payload)


@require_GET
def corridor_historical_context(request):
    territory = (request.GET.get("territory") or "").strip()
    pair = (request.GET.get("pair") or "").strip()
    if not territory and not pair:
        return JsonResponse(
            {
                "found": False,
                "error": "Provide ?territory=<ISO3 or name> or ?pair=<ISO3-ISO3>.",
                "contexts": [],
                "shared_historical_events": [],
            },
            status=400,
        )

    ck = make_dossier_cache_key("cc_hist_ctx", {"territory": territory, "pair": pair})
    cached = safe_cache_get(ck)
    if cached is not None:
        return JsonResponse(cached)

    payload = build_historical_context(territory_query=territory, pair_query=pair)
    if not payload.get("found"):
        return JsonResponse(payload, status=404)

    safe_cache_set(ck, payload, timeout=TTL_CORRIDOR_HISTORICAL_CONTEXT)
    return JsonResponse(payload)


@require_GET
def corridor_data_quality(request):
    try:
        days = int(request.GET.get("days", 30))
    except (TypeError, ValueError):
        days = 30
    return JsonResponse(build_conflict_data_quality(days=days))
