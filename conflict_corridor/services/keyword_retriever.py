"""
Phase A3 — PostgreSQL Full-Text Keyword & Metadata Retrieval Service.

Implements:
1. Modern Branch:
   - PostgreSQL FTS (SearchVector title='A' + raw_content='B', SearchRank cover_density=True)
     across ALL ProcessedEvents (including unresolved & ambiguous attribution records,
     strictly preserving original TerritoryResolutionAudit status without promoting attribution).
   - Metadata Branch (starting-country ISO3 bilateral & unilateral attribution, date range,
     source type, focus-area category filtering).
   - Transparent deterministic tiered combination (NO RRF, NO arbitrary weights, NO semantic scores).
2. Historical Branch (strictly separated from modern news):
   - Multi-country Track A canonical entity resolution (from Phase A2) +
   - PostgreSQL FTS over HistoricalEvent (name='A', description='B', actors JSON cast to text 'B')
     using read-only curated HistoricalEntityAlias expansion + historical year boundaries.
3. Emits standardized RetrievedEvidence objects.
"""
from __future__ import annotations

import functools
import operator
import re
from typing import Any

from django.contrib.postgres.search import SearchQuery, SearchRank, SearchVector
from django.db.models import Q, TextField
from django.db.models.functions import Cast

from conflict_corridor.models import ConflictInvestigation, InvestigationSource
from conflict_corridor.services.ai_provider import canonicalize_url, make_stable_key
from conflict_corridor.services.evidence_hygiene import (
    SYNDICATION_UNDETERMINED,
    SyndicationTracker,
    extract_source_url,
)
from conflict_corridor.services.historical_context import build_multi_country_historical_context
from conflict_corridor.services.query_planner import QueryPlan
from conflict_corridor.services.retrieved_evidence import RetrievedEvidence
from events.models import ProcessedEvent

try:
    from events.models import HistoricalEvent
except ImportError:
    HistoricalEvent = None

_ALLEGATION_RE = re.compile(
    r"\b(alleged|alleges|accused|claimed|claims|denied|denies|unverified|disputed)\b",
    re.IGNORECASE,
)

_DEPTH_LIMITS = {
    "QUICK": 40,
    "STANDARD": 90,
    "DEEP": 160,
}

_FOCUS_TO_CATEGORY = {
    "military": "MILITARY",
    "security": "MILITARY",
    "diplomacy": "DIPLOMACY",
    "diplomatic": "DIPLOMACY",
    "politics": "POLITICS",
    "political": "POLITICS",
    "economic": "BUSINESS",
    "trade": "BUSINESS",
    "sanctions": "BUSINESS",
}


def _or_queries(queries: list[SearchQuery]) -> SearchQuery | None:
    if not queries:
        return None
    return functools.reduce(operator.or_, queries)


def _phrase_or_plain(term: str) -> SearchQuery:
    t = (term or "").strip()
    stype = "phrase" if " " in t else "plain"
    return SearchQuery(t, config="english", search_type=stype)


def _build_modern_fts_query(plan: QueryPlan) -> SearchQuery | None:
    """
    Build a precision-guarded PostgreSQL SearchQuery for modern news:
    - Exact bilateral country mentions: (country_i AND country_j) for starting pairs
    - Country + conflict/question context: (any starting country) AND (any context_term or exact_phrase)
    Avoids overly broad single-country queries when context terms are available.
    """
    per_country_queries: list[SearchQuery] = []
    for iso in plan.starting_iso3:
        forms = plan.country_terms.get(iso) or []
        q_iso = _or_queries([_phrase_or_plain(f) for f in forms if f])
        if q_iso is not None:
            per_country_queries.append(q_iso)

    if not per_country_queries:
        return None

    branches: list[SearchQuery] = []

    # 1. Exact user-quoted phrases (if any) combined with any starting country
    any_country_q = _or_queries(per_country_queries)
    if plan.exact_phrases and any_country_q is not None:
        phrase_q = _or_queries([SearchQuery(p, config="english", search_type="phrase") for p in plan.exact_phrases])
        if phrase_q is not None:
            branches.append(any_country_q & phrase_q)

    # 2. Pairwise bilateral country text co-mention (bounded to first 5 starting countries to keep query compact)
    pair_queries: list[SearchQuery] = []
    capped = per_country_queries[:5]
    for i in range(len(capped)):
        for j in range(i + 1, len(capped)):
            pair_queries.append(capped[i] & capped[j])
    bilateral_text_q = _or_queries(pair_queries)
    if bilateral_text_q is not None:
        branches.append(bilateral_text_q)

    # 3. Any starting country AND conflict/question context terms (prevents pulling unrelated sports/weather)
    if plan.context_terms and any_country_q is not None:
        ctx_q = _or_queries([_phrase_or_plain(t) for t in plan.context_terms])
        if ctx_q is not None:
            branches.append(any_country_q & ctx_q)

    # Fallback ONLY if neither bilateral nor context terms could be constructed
    if not branches and any_country_q is not None:
        branches.append(any_country_q)

    return _or_queries(branches)


def _find_matched_terms(text: str, candidate_terms: list[str]) -> list[str]:
    if not text:
        return []
    low = text.lower()
    matched: list[str] = []
    for term in candidate_terms:
        tl = term.lower().strip()
        if not tl:
            continue
        if re.search(rf"\b{re.escape(tl)}", low):
            matched.append(term)
    return matched[:10]


def _extract_mentions_from_processed_event(ev: ProcessedEvent) -> list[str]:
    raw_ents = getattr(ev, "entities_detected", None)
    if isinstance(raw_ents, list):
        out = []
        for item in raw_ents[:15]:
            if isinstance(item, dict):
                txt = item.get("text") or item.get("name") or ""
                if txt:
                    out.append(str(txt))
            elif isinstance(item, str) and item.strip():
                out.append(item.strip())
        return out
    return []


def _tier_for_methods(methods: set[str]) -> int:
    has_kw = "KEYWORD_FTS" in methods
    has_bi = "METADATA_BILATERAL_TERRITORY" in methods
    has_uni = "METADATA_UNILATERAL_TERRITORY" in methods
    if has_bi and has_kw:
        return 1
    if has_uni and has_kw:
        return 2
    if has_bi:
        return 3
    if has_kw:
        return 4
    return 5


def retrieve_modern_evidence(
    investigation: ConflictInvestigation,
    plan: QueryPlan,
    *,
    retrieval_mode: str = "combined",
    source_type_filter: str = "",
) -> tuple[list[RetrievedEvidence], dict[str, Any]]:
    """
    Execute Modern Branch retrieval (`baseline` | `keyword_only` | `combined`)
    and return (list[RetrievedEvidence], diagnostics_dict).
    """
    limit = _DEPTH_LIMITS.get(investigation.depth, 90)
    iso3_list = plan.starting_iso3
    iso3_set = set(iso3_list)

    base_qs = ProcessedEvent.objects.select_related(
        "raw_event",
        "raw_event__source",
        "primary_territory",
        "secondary_territory",
        "resolution_audit",
    )

    filters_applied: dict[str, Any] = {
        "starting_iso3": iso3_list,
        "retrieval_mode": retrieval_mode,
        "era": "MODERN",
    }

    if investigation.start_date:
        base_qs = base_qs.filter(raw_event__published_at__date__gte=investigation.start_date)
        filters_applied["start_date"] = investigation.start_date.isoformat()
    if investigation.end_date:
        base_qs = base_qs.filter(raw_event__published_at__date__lte=investigation.end_date)
        filters_applied["end_date"] = investigation.end_date.isoformat()
    if source_type_filter:
        base_qs = base_qs.filter(raw_event__source__source_type__iexact=source_type_filter)
        filters_applied["source_type"] = source_type_filter.upper()

    # Optional focus-area category filter only when user explicitly requested narrow focus areas
    mapped_cats = sorted({
        _FOCUS_TO_CATEGORY[f.lower()]
        for f in plan.focus_areas
        if f.lower() in _FOCUS_TO_CATEGORY
    })
    if mapped_cats:
        base_qs = base_qs.filter(category__in=mapped_cats)
        filters_applied["categories"] = mapped_cats

    # Candidates keyed by ProcessedEvent.id (prevents duplicate evidence objects)
    candidates: dict[int, dict[str, Any]] = {}

    def _register_candidate(ev: ProcessedEvent, method: str, fts_rank: float | None = None) -> None:
        entry = candidates.get(ev.id)
        if entry is None:
            candidates[ev.id] = {
                "event": ev,
                "methods": {method},
                "fts_rank": fts_rank,
            }
        else:
            entry["methods"].add(method)
            if fts_rank is not None and (entry["fts_rank"] is None or fts_rank > entry["fts_rank"]):
                entry["fts_rank"] = fts_rank

    # Branch 1: Metadata Territory Attribution (active in 'baseline' and 'combined')
    if retrieval_mode in {"baseline", "combined"} and iso3_list:
        bilateral_q = Q(primary_territory__iso3__in=iso3_list) & Q(secondary_territory__iso3__in=iso3_list)
        bi_events = list(base_qs.filter(bilateral_q).order_by("-raw_event__published_at")[: limit // 2])
        bi_ids = {e.id for e in bi_events}
        for e in bi_events:
            _register_candidate(e, "METADATA_BILATERAL_TERRITORY")

        unilateral_q = Q(primary_territory__iso3__in=iso3_list) | Q(secondary_territory__iso3__in=iso3_list)
        uni_limit = max(10, limit - len(bi_events))
        uni_events = list(
            base_qs.filter(unilateral_q)
            .exclude(id__in=bi_ids)
            .order_by("-raw_event__published_at")[:uni_limit]
        )
        for e in uni_events:
            _register_candidate(e, "METADATA_UNILATERAL_TERRITORY")

    # Branch 2: PostgreSQL Full-Text Keyword Retrieval (active in 'keyword_only' and 'combined')
    # Searches ALL ProcessedEvents including unresolved/ambiguous without mutating attribution!
    if retrieval_mode in {"keyword_only", "combined"}:
        fts_query = _build_modern_fts_query(plan)
        if fts_query is not None:
            vector = (
                SearchVector("raw_event__title", weight="A", config="english")
                + SearchVector("raw_event__raw_content", weight="B", config="english")
            )
            kw_qs = (
                base_qs.annotate(search_vec=vector, fts_rank=SearchRank(vector, fts_query, cover_density=True))
                .filter(search_vec=fts_query)
                .order_by("-fts_rank", "-raw_event__published_at")[:limit]
            )
            for e in kw_qs:
                _register_candidate(e, "KEYWORD_FTS", fts_rank=round(float(e.fts_rank or 0.0), 6))

    # Transparent deterministic ranking (NO RRF, NO arbitrary weights, NO semantic scores)
    def _sort_key(item: dict[str, Any]):
        ev = item["event"]
        tier = _tier_for_methods(item["methods"])
        fts_r = item["fts_rank"] if item["fts_rank"] is not None else -1.0
        pub_ts = ev.raw_event.published_at.timestamp() if (ev.raw_event and ev.raw_event.published_at) else 0.0
        return (tier, -fts_r, -pub_ts, ev.id)

    ordered = sorted(candidates.values(), key=_sort_key)[:limit]

    # Build standardized RetrievedEvidence objects with Phase A2 hygiene
    syndication_tracker = SyndicationTracker()
    search_terms_for_explain = plan.all_country_terms_flat() + plan.context_terms + plan.exact_phrases
    results: list[RetrievedEvidence] = []

    unresolved_retrieved = 0
    keyword_only_retrieved = 0
    both_branches_retrieved = 0

    for item in ordered:
        ev: ProcessedEvent = item["event"]
        raw = ev.raw_event
        methods = sorted(item["methods"])
        has_kw = "KEYWORD_FTS" in item["methods"]
        has_meta = bool(item["methods"] & {"METADATA_BILATERAL_TERRITORY", "METADATA_UNILATERAL_TERRITORY"})
        if has_kw and has_meta:
            both_branches_retrieved += 1
        elif has_kw:
            keyword_only_retrieved += 1

        audit = getattr(ev, "resolution_audit", None)
        attr_status = audit.resolution_status if audit else "unknown"
        if attr_status in {"unresolved", "ambiguous"}:
            unresolved_retrieved += 1

        p_iso = ev.primary_territory.iso3.upper() if ev.primary_territory else ""
        s_iso = ev.secondary_territory.iso3.upper() if ev.secondary_territory else ""
        attributed = [x for x in (p_iso, s_iso) if x]
        starting_matched = sorted(set(attributed) & iso3_set)

        src_type_raw = (raw.source.source_type if raw and raw.source else "").upper()
        src_type = (
            InvestigationSource.SourceType.CURECONFLICT_GDELT
            if src_type_raw == "GDELT"
            else InvestigationSource.SourceType.CURECONFLICT_RSS
        )
        publisher = raw.source.name if raw and raw.source else "CureConflict Feed"
        title = (raw.title if raw else "") or f"Event #{ev.id}"
        excerpt = (getattr(raw, "raw_content", "") if raw else "") or title

        url_info = extract_source_url(raw)
        pub_dt = raw.published_at if raw else None
        pub_day = pub_dt.date().isoformat() if pub_dt else ""
        skey = make_stable_key("pe", ev.id)

        syn = syndication_tracker.classify(
            source_key=skey,
            canonical_url=url_info["canonical_url"],
            title=title,
            excerpt=excerpt[:1000],
            publisher=publisher,
            published_day=pub_day,
            country_pair=tuple(sorted(attributed)),
        )

        title_hits = _find_matched_terms(title, search_terms_for_explain)
        body_hits = _find_matched_terms(excerpt, search_terms_for_explain)
        kw_matches = {}
        if title_hits:
            kw_matches["title"] = title_hits
        if body_hits:
            kw_matches["raw_content"] = body_hits

        epistemic_cls = (
            "ALLEGATION"
            if _ALLEGATION_RE.search(f"{title} {excerpt}")
            else "SOURCE_REPORTED_CLAIM"
        )

        explain_parts = []
        if "METADATA_BILATERAL_TERRITORY" in item["methods"]:
            explain_parts.append(f"Bilateral territory attribution ({'/'.join(attributed)})")
        elif "METADATA_UNILATERAL_TERRITORY" in item["methods"]:
            explain_parts.append(f"Unilateral territory attribution ({'/'.join(attributed)})")
        if has_kw:
            matched_summary = ", ".join(sorted(set(title_hits + body_hits))[:5]) or "stemmed FTS terms"
            explain_parts.append(f"PostgreSQL FTS match ({matched_summary}; rank={item['fts_rank']})")
        if attr_status in {"unresolved", "ambiguous"}:
            explain_parts.append(f"Original territory attribution remains '{attr_status}' (not promoted by text match)")

        results.append(
            RetrievedEvidence(
                evidence_id=f"ev_{skey}",
                investigation_id=investigation.investigation_id,
                original_source_id=f"RawEvent:{raw.id}" if raw else f"ProcessedEvent:{ev.id}",
                source_name=publisher,
                source_type=src_type,
                publisher=publisher,
                source_domain=url_info["source_domain"],
                original_url=url_info["url"],
                canonical_url=url_info["canonical_url"],
                url_origin=url_info["url_origin"],
                url_provenance_status=url_info["url_provenance_status"],
                syndication_status=syn["syndication_status"],
                syndication_cluster_id=syn["syndication_cluster_id"],
                syndication_basis=syn["syndication_basis"],
                is_duplicate=syn["is_duplicate"],
                counts_as_independent_corroboration=syn["counts_as_independent_corroboration"],
                title=title,
                excerpt=excerpt[:1000],
                published_at=pub_dt.isoformat() if pub_dt else None,
                event_occurred_at=None,  # Explicitly None: never inferred from published_at
                event_date_precision="UNKNOWN",
                ingested_at=raw.ingested_at.isoformat() if (raw and getattr(raw, "ingested_at", None)) else None,
                processed_at=ev.processed_at.isoformat() if getattr(ev, "processed_at", None) else None,
                extracted_entity_mentions=_extract_mentions_from_processed_event(ev),
                starting_countries_matched=starting_matched,
                attributed_iso3=attributed,
                territory_attribution_status=attr_status,
                era_classification="MODERN",
                claim_epistemic_class=epistemic_cls,
                retrieval_methods=methods,
                keyword_matches=kw_matches,
                metadata_filters_applied=filters_applied,
                retrieval_explanation="; ".join(explain_parts),
                fts_rank=item["fts_rank"],
                semantic_score=None,
            )
        )

    diagnostics = {
        "total_returned": len(results),
        "unresolved_or_ambiguous_retrieved": unresolved_retrieved,
        "keyword_only_retrieved": keyword_only_retrieved,
        "both_branches_retrieved": both_branches_retrieved,
    }
    return results, diagnostics


def retrieve_historical_evidence(
    investigation: ConflictInvestigation,
    plan: QueryPlan,
    *,
    retrieval_mode: str = "combined",
) -> tuple[list[RetrievedEvidence], dict[str, Any]]:
    """
    Execute Historical Branch retrieval (strictly separated from modern news):
    1. Multi-country Track A canonical entity resolution (2..10 starting countries)
    2. PostgreSQL FTS over HistoricalEvent (name='A', description='B', actors='B')
       using curated read-only HistoricalEntityAlias expansion + optional year range.
    """
    if not investigation.historical_emphasis or not plan.starting_iso3:
        return [], {"contexts": [], "shared_historical_events": [], "historical_fts_hits": 0}

    filters_applied: dict[str, Any] = {
        "starting_iso3": plan.starting_iso3,
        "retrieval_mode": retrieval_mode,
        "era": "HISTORICAL",
    }
    start_year_filter = investigation.start_date.year if investigation.start_date else None
    end_year_filter = investigation.end_date.year if investigation.end_date else None
    if start_year_filter is not None:
        filters_applied["start_year"] = start_year_filter
    if end_year_filter is not None:
        filters_applied["end_year"] = end_year_filter

    by_code: dict[str, dict[str, Any]] = {}
    contexts: list[dict[str, Any]] = []
    shared_events: list[dict[str, Any]] = []

    # Branch A: Multi-country canonical entity metadata (active in 'baseline' and 'combined')
    if retrieval_mode in {"baseline", "combined"}:
        hist_payload = build_multi_country_historical_context(plan.starting_iso3)
        if hist_payload.get("found"):
            contexts = hist_payload.get("contexts") or []
            shared_events = hist_payload.get("shared_historical_events") or []
            for ctx in contexts:
                t_iso = (ctx.get("territory") or {}).get("iso3", "")
                for hev in ctx.get("historical_events") or []:
                    code = hev.get("event_code")
                    if not code:
                        continue
                    sy = hev.get("start_year")
                    ey = hev.get("end_year") or sy
                    if start_year_filter is not None and ey is not None and ey < start_year_filter:
                        continue
                    if end_year_filter is not None and sy is not None and sy > end_year_filter:
                        continue
                    entry = by_code.setdefault(
                        code,
                        {
                            "event_dict": hev,
                            "methods": set(),
                            "linked_isos": set(),
                            "fts_rank": None,
                        },
                    )
                    entry["methods"].add("HISTORICAL_CANONICAL_ENTITY")
                    if t_iso:
                        entry["linked_isos"].add(t_iso)

    # Branch B: PostgreSQL FTS over HistoricalEvent (active in 'keyword_only' and 'combined')
    hist_fts_hits = 0
    if retrieval_mode in {"keyword_only", "combined"} and HistoricalEvent is not None:
        hist_terms = plan.all_historical_terms_flat() + plan.context_terms + plan.exact_phrases
        fts_q = _or_queries([_phrase_or_plain(t) for t in hist_terms[:16] if t])
        if fts_q is not None:
            hq = HistoricalEvent.objects.select_related("primary_source").all()
            if start_year_filter is not None:
                hq = hq.filter(Q(end_year__gte=start_year_filter) | Q(end_year__isnull=True, start_year__gte=start_year_filter))
            if end_year_filter is not None:
                hq = hq.filter(start_year__lte=end_year_filter)

            hvec = (
                SearchVector("name", weight="A", config="english")
                + SearchVector("description", weight="B", config="english")
                + SearchVector(Cast("actors", TextField()), weight="B", config="english")
            )
            matched_hevs = list(
                hq.annotate(h_vec=hvec, h_rank=SearchRank(hvec, fts_q, cover_density=True))
                .filter(h_vec=fts_q)
                .order_by("-h_rank", "start_year")[:25]
            )
            hist_fts_hits = len(matched_hevs)
            for hev in matched_hevs:
                code = hev.event_code
                ev_dict = {
                    "event_code": code,
                    "name": hev.name,
                    "category": hev.category,
                    "start_year": hev.start_year,
                    "end_year": hev.end_year,
                    "date_precision": hev.date_precision or "year",
                    "description": (hev.description or "")[:600],
                    "source_url": hev.source_url or "",
                    "verification_status": hev.verification_status,
                    "evidence_verification_status": hev.evidence_verification_status,
                    "source_reference": hev.secondary_source_ref
                    or (hev.primary_source.title if hev.primary_source else "Curated Historical Registry"),
                    "actors": hev.actors if isinstance(hev.actors, list) else [],
                }
                entry = by_code.setdefault(
                    code,
                    {
                        "event_dict": ev_dict,
                        "methods": set(),
                        "linked_isos": set(),
                        "fts_rank": None,
                    },
                )
                entry["methods"].add("HISTORICAL_KEYWORD_FTS")
                entry["fts_rank"] = round(float(hev.h_rank or 0.0), 6)

    search_terms_for_explain = plan.all_historical_terms_flat() + plan.context_terms
    results: list[RetrievedEvidence] = []
    for code, entry in sorted(
        by_code.items(),
        key=lambda kv: (
            0 if len(kv[1]["methods"]) == 2 else (1 if "HISTORICAL_CANONICAL_ENTITY" in kv[1]["methods"] else 2),
            -(kv[1]["fts_rank"] or 0.0),
            kv[1]["event_dict"].get("start_year") or 9999,
        ),
    ):
        hev = entry["event_dict"]
        h_url = hev.get("source_url") or ""
        h_canon = canonicalize_url(h_url)
        skey = make_stable_key("hist_ev", code)
        name_hits = _find_matched_terms(hev.get("name") or "", search_terms_for_explain)
        desc_hits = _find_matched_terms(hev.get("description") or "", search_terms_for_explain)
        kw_matches = {}
        if name_hits:
            kw_matches["name"] = name_hits
        if desc_hits:
            kw_matches["description"] = desc_hits

        sy = hev.get("start_year")
        results.append(
            RetrievedEvidence(
                evidence_id=f"ev_{skey}",
                investigation_id=investigation.investigation_id,
                original_source_id=f"HistoricalEvent:{code}",
                source_name=hev.get("source_reference") or "CureConflict Track A Curated Historical Archive",
                source_type=InvestigationSource.SourceType.CURECONFLICT_HISTORICAL,
                publisher=hev.get("source_reference") or "CureConflict Track A Curated Historical Archive",
                source_domain="",
                original_url=h_url,
                canonical_url=h_canon,
                url_origin="TRACK_A_HISTORICAL_URL" if h_url else "NONE",
                url_provenance_status="PRESENT" if h_url else "MISSING_URL",
                syndication_status=SYNDICATION_UNDETERMINED,
                syndication_cluster_id=f"hist_{code}",
                syndication_basis="Curated Track A historical record (strictly separated from modern news).",
                is_duplicate=False,
                counts_as_independent_corroboration=True,
                title=hev.get("name") or "Historical Event",
                excerpt=hev.get("description") or hev.get("name") or "",
                published_at=None,
                event_occurred_at=str(sy) if sy is not None else None,
                event_date_precision=hev.get("date_precision") or "year",
                ingested_at=None,
                processed_at=None,
                extracted_entity_mentions=list(hev.get("actors") or []) if isinstance(hev.get("actors"), list) else [],
                starting_countries_matched=sorted(entry["linked_isos"]),
                attributed_iso3=sorted(entry["linked_isos"]),
                territory_attribution_status="historical_curated",
                era_classification="HISTORICAL",
                claim_epistemic_class="HISTORICAL_CURATED_RECORD",
                retrieval_methods=sorted(entry["methods"]),
                keyword_matches=kw_matches,
                metadata_filters_applied=filters_applied,
                retrieval_explanation=f"Track A historical retrieval via {', '.join(sorted(entry['methods']))}.",
                fts_rank=entry["fts_rank"],
                semantic_score=None,
            )
        )

    return results, {
        "contexts": contexts,
        "shared_historical_events": shared_events,
        "historical_fts_hits": hist_fts_hits,
    }
