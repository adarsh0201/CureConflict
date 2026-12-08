"""
Conflict Corridor — Event Intelligence & Overview Services (Read-Only).

Design commitments:
- Strictly read-only queries over RawEvent, ProcessedEvent, TerritoryResolutionAudit, Territory, TerritoryPair.
- Country & territory actors only (no raw unnormalized ORG/PERSON actor claims).
- Always reports raw record counts AND URL-deduplicated record counts separately.
- Never conflates publication timestamp (published_at) with ingestion timestamp (ingested_at)
  or NLP processing timestamp (processed_at).
- Never modifies Track B, Game Theory, or historical data.
"""
from __future__ import annotations

from datetime import date, datetime
from typing import Any

from django.db.models import Count, F, Max, Min, Q
from django.db.models.functions import TruncDate

from entities.models import Territory, TerritoryPair
from events.models import ProcessedEvent, TerritoryResolutionAudit
from ingestion.models import RawEvent, Source


def _parse_iso_date(raw: str | None) -> date | None:
    if not raw:
        return None
    s = raw.strip()[:10]
    try:
        return datetime.strptime(s, "%Y-%m-%d").date()
    except ValueError:
        return None


def _count_url_deduplicated(qs) -> int:
    """
    Compute URL-deduplicated count for a ProcessedEvent queryset:
    - Events with a non-empty raw_event.url are deduplicated by distinct URL.
    - Events with an empty raw_event.url are counted individually (cannot be URL-deduplicated).
    """
    distinct_non_empty_urls = (
        qs.exclude(raw_event__url="")
        .values("raw_event__url")
        .distinct()
        .count()
    )
    empty_url_count = qs.filter(raw_event__url="").count()
    return distinct_non_empty_urls + empty_url_count


def apply_event_filters(qs, params: dict[str, Any]):
    """Apply validated read-only query filters to a ProcessedEvent queryset."""
    q = (params.get("q") or "").strip()[:120]
    category = (params.get("category") or "").strip().upper()
    source_type = (params.get("source") or "").strip().upper()
    territory = (params.get("territory") or "").strip()
    pair_param = (params.get("pair") or "").strip().upper()
    res_status = (params.get("resolution_status") or "").strip().lower()
    date_field = (params.get("date_field") or "published").strip().lower()
    start_d = _parse_iso_date(params.get("start_date"))
    end_d = _parse_iso_date(params.get("end_date"))

    if q:
        qs = qs.filter(
            Q(raw_event__title__icontains=q)
            | Q(cameo_code__icontains=q)
            | Q(primary_territory__name__icontains=q)
            | Q(primary_territory__iso3__iexact=q)
            | Q(secondary_territory__name__icontains=q)
            | Q(secondary_territory__iso3__iexact=q)
        )

    if category and category in {c[0] for c in ProcessedEvent.EventCategory.choices}:
        qs = qs.filter(category=category)

    if source_type and source_type in {s[0] for s in Source.SourceType.choices}:
        qs = qs.filter(raw_event__source__source_type=source_type)

    if territory:
        t_up = territory.upper()
        qs = qs.filter(
            Q(primary_territory__iso3=t_up)
            | Q(primary_territory__iso2=t_up)
            | Q(secondary_territory__iso3=t_up)
            | Q(secondary_territory__iso2=t_up)
            | Q(primary_territory__name__iexact=territory)
            | Q(secondary_territory__name__iexact=territory)
        )

    if pair_param and "-" in pair_param:
        parts = [p.strip() for p in pair_param.split("-", 1)]
        if len(parts) == 2 and parts[0] and parts[1]:
            a_iso, b_iso = parts[0], parts[1]
            qs = qs.filter(
                Q(primary_territory__iso3=a_iso, secondary_territory__iso3=b_iso)
                | Q(primary_territory__iso3=b_iso, secondary_territory__iso3=a_iso)
            )

    if res_status in {s[0] for s in TerritoryResolutionAudit.STATUS_CHOICES}:
        qs = qs.filter(resolution_audit__resolution_status=res_status)

    date_lookup = "raw_event__ingested_at__date" if date_field == "ingested" else "raw_event__published_at__date"
    if start_d:
        qs = qs.filter(**{f"{date_lookup}__gte": start_d})
    if end_d:
        qs = qs.filter(**{f"{date_lookup}__lte": end_d})

    return qs


def build_conflict_overview(params: dict[str, Any] | None = None) -> dict[str, Any]:
    """
    Build Overview KPIs, category & source distributions, top resolved countries,
    daily series (published_at vs ingested_at), and explicit data-sufficiency banner.
    """
    params = params or {}
    base_qs = ProcessedEvent.objects.select_related(
        "raw_event", "raw_event__source", "primary_territory", "secondary_territory", "resolution_audit"
    )
    qs = apply_event_filters(base_qs, params)

    raw_count = qs.count()
    dedup_count = _count_url_deduplicated(qs)
    dup_url_excess = max(0, raw_count - dedup_count)

    attributed_qs = qs.filter(Q(primary_territory__isnull=False) | Q(secondary_territory__isnull=False))
    attributed_count = attributed_qs.count()
    attribution_pct = round((attributed_count / raw_count) * 100.0, 1) if raw_count else 0.0

    strict_bilateral_qs = qs.filter(
        primary_territory__isnull=False,
        secondary_territory__isnull=False,
    ).exclude(primary_territory_id=F("secondary_territory_id"))
    strict_bilateral_raw = strict_bilateral_qs.count()
    strict_bilateral_dedup = _count_url_deduplicated(strict_bilateral_qs)

    distinct_pub_days = (
        qs.exclude(raw_event__published_at__isnull=True)
        .annotate(d=TruncDate("raw_event__published_at"))
        .values("d")
        .distinct()
        .count()
    )
    distinct_ing_days = (
        qs.exclude(raw_event__ingested_at__isnull=True)
        .annotate(d=TruncDate("raw_event__ingested_at"))
        .values("d")
        .distinct()
        .count()
    )

    date_bounds = qs.aggregate(
        min_pub=Min("raw_event__published_at"),
        max_pub=Max("raw_event__published_at"),
        min_ing=Min("raw_event__ingested_at"),
        max_ing=Max("raw_event__ingested_at"),
    )

    by_category = [
        {"category": r["category"], "raw_count": r["cnt"]}
        for r in qs.values("category").annotate(cnt=Count("id")).order_by("-cnt", "category")
    ]
    by_source = [
        {
            "source_name": r["raw_event__source__name"],
            "source_type": r["raw_event__source__source_type"],
            "raw_count": r["cnt"],
        }
        for r in qs.values("raw_event__source__name", "raw_event__source__source_type")
        .annotate(cnt=Count("id"))
        .order_by("-cnt")
    ]

    top_territories = [
        {
            "iso3": r["primary_territory__iso3"],
            "name": r["primary_territory__name"],
            "raw_count": r["cnt"],
        }
        for r in qs.exclude(primary_territory__isnull=True)
        .values("primary_territory__iso3", "primary_territory__name")
        .annotate(cnt=Count("id"))
        .order_by("-cnt", "primary_territory__iso3")[:12]
    ]

    # Separate daily series by published_at (last 14 active dates) and ingested_at
    pub_series = [
        {"date": str(r["d"]), "raw_count": r["cnt"]}
        for r in qs.exclude(raw_event__published_at__isnull=True)
        .annotate(d=TruncDate("raw_event__published_at"))
        .values("d")
        .annotate(cnt=Count("id"))
        .order_by("-d")[:14]
    ]
    pub_series.reverse()

    ing_series = [
        {"date": str(r["d"]), "raw_count": r["cnt"]}
        for r in qs.exclude(raw_event__ingested_at__isnull=True)
        .annotate(d=TruncDate("raw_event__ingested_at"))
        .values("d")
        .annotate(cnt=Count("id"))
        .order_by("-d")[:14]
    ]
    ing_series.reverse()

    # Available filter metadata (lightweight)
    tracked_pairs = [
        {
            "pair_code": f"{p.territory_a.iso3}-{p.territory_b.iso3}",
            "label": f"{p.territory_a.name} – {p.territory_b.name}",
            "iso3_a": p.territory_a.iso3,
            "iso3_b": p.territory_b.iso3,
            "is_active": p.is_active,
        }
        for p in TerritoryPair.objects.select_related("territory_a", "territory_b").order_by(
            "territory_a__iso3", "territory_b__iso3"
        )
    ]

    sufficiency_status = "sufficient" if distinct_ing_days >= 30 else "limited_window"
    sufficiency_notice = (
        f"Observed modern event corpus spans {distinct_ing_days} ingestion day(s) and "
        f"{distinct_pub_days} distinct publication day(s) ({attribution_pct}% territory-attributed; "
        f"{strict_bilateral_dedup} URL-deduplicated strict bilateral country events). "
        f"Counts reflect observed ingested reports only — not calibrated conflict risk or forecasts."
    )

    return {
        "scope": "country_territory_actors_only",
        "counts": {
            "raw_processed_events": raw_count,
            "url_deduplicated_events": dedup_count,
            "duplicate_url_records": dup_url_excess,
            "territory_attributed_events": attributed_count,
            "attribution_pct": attribution_pct,
            "strict_bilateral_raw": strict_bilateral_raw,
            "strict_bilateral_url_deduplicated": strict_bilateral_dedup,
            "distinct_publication_days": distinct_pub_days,
            "distinct_ingestion_days": distinct_ing_days,
            "active_sources_count": Source.objects.filter(is_active=True).count(),
            "registered_territories_count": Territory.objects.count(),
            "tracked_pairs_count": len(tracked_pairs),
        },
        "timestamps": {
            "min_published_at": date_bounds["min_pub"].isoformat() if date_bounds["min_pub"] else None,
            "max_published_at": date_bounds["max_pub"].isoformat() if date_bounds["max_pub"] else None,
            "min_ingested_at": date_bounds["min_ing"].isoformat() if date_bounds["min_ing"] else None,
            "max_ingested_at": date_bounds["max_ing"].isoformat() if date_bounds["max_ing"] else None,
        },
        "data_sufficiency": {
            "status": sufficiency_status,
            "minimum_forecast_gate_days": 30,
            "notice": sufficiency_notice,
        },
        "by_category": by_category,
        "by_source": by_source,
        "top_primary_territories": top_territories,
        "daily_series_published": pub_series,
        "daily_series_ingested": ing_series,
        "tracked_pairs": tracked_pairs,
    }


def list_conflict_events(params: dict[str, Any]) -> dict[str, Any]:
    """
    Paginated, filterable Event Intelligence query with provenance, audit trail,
    and explicit raw vs URL-deduplicated counts.
    """
    try:
        page = max(1, int(params.get("page") or 1))
    except (TypeError, ValueError):
        page = 1
    try:
        page_size = int(params.get("page_size") or 20)
    except (TypeError, ValueError):
        page_size = 20
    page_size = max(1, min(100, page_size))

    dedupe_urls = str(params.get("dedupe_urls") or "").strip().lower() in ("1", "true", "yes")
    date_field = (params.get("date_field") or "published").strip().lower()

    base_qs = ProcessedEvent.objects.select_related(
        "raw_event",
        "raw_event__source",
        "primary_territory",
        "secondary_territory",
        "resolution_audit",
    ).exclude(raw_event__title="")

    qs = apply_event_filters(base_qs, params)
    if date_field == "ingested":
        qs = qs.order_by("-raw_event__ingested_at", "-id")
    else:
        qs = qs.order_by("-raw_event__published_at", "-id")

    raw_total = qs.count()
    dedup_total = _count_url_deduplicated(qs)

    if dedupe_urls:
        # Deterministic read-only URL deduplication preserving latest row per non-empty URL
        seen_urls = set()
        dedup_ids = []
        for row_id, url in qs.values_list("id", "raw_event__url"):
            if url:
                if url in seen_urls:
                    continue
                seen_urls.add(url)
            dedup_ids.append(row_id)
        total_for_paging = len(dedup_ids)
        start_idx = (page - 1) * page_size
        page_ids = dedup_ids[start_idx : start_idx + page_size]
        by_id = {
            ev.id: ev
            for ev in ProcessedEvent.objects.select_related(
                "raw_event",
                "raw_event__source",
                "primary_territory",
                "secondary_territory",
                "resolution_audit",
            ).filter(id__in=page_ids)
        }
        page_items = [by_id[i] for i in page_ids if i in by_id]
    else:
        total_for_paging = raw_total
        start_idx = (page - 1) * page_size
        page_items = list(qs[start_idx : start_idx + page_size])

    results = []
    for ev in page_items:
        raw = ev.raw_event
        audit = getattr(ev, "resolution_audit", None)
        pri = ev.primary_territory
        sec = ev.secondary_territory
        results.append(
            {
                "id": ev.id,
                "raw_event_id": raw.id,
                "external_id": raw.external_id,
                "title": raw.title,
                "url": raw.url,
                "source_name": raw.source.name if raw.source else None,
                "source_type": raw.source.source_type if raw.source else None,
                "published_at": raw.published_at.isoformat() if raw.published_at else None,
                "ingested_at": raw.ingested_at.isoformat() if raw.ingested_at else None,
                "processed_at": ev.processed_at.isoformat() if ev.processed_at else None,
                "category": ev.category,
                "cameo_code": ev.cameo_code or None,
                "goldstein_score": ev.goldstein_score,
                "sentiment_score": ev.sentiment_score,
                "primary_territory": (
                    {"iso3": pri.iso3, "name": pri.name, "region": pri.region} if pri else None
                ),
                "secondary_territory": (
                    {"iso3": sec.iso3, "name": sec.name, "region": sec.region} if sec else None
                ),
                "is_strict_bilateral": bool(pri and sec and pri.id != sec.id),
                "resolution_audit": (
                    {
                        "status": audit.resolution_status,
                        "confidence": audit.resolution_confidence,
                        "method": audit.resolution_method,
                        "matched_primary_alias": audit.matched_primary_alias or None,
                        "matched_secondary_alias": audit.matched_secondary_alias or None,
                        "requires_human_review": audit.requires_human_review,
                    }
                    if audit
                    else None
                ),
            }
        )

    total_pages = max(1, (total_for_paging + page_size - 1) // page_size)
    return {
        "page": page,
        "page_size": page_size,
        "total_pages": total_pages,
        "dedupe_urls_applied": dedupe_urls,
        "raw_total": raw_total,
        "url_deduplicated_total": dedup_total,
        "count": len(results),
        "results": results,
    }
