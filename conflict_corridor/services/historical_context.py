"""
Conflict Corridor — Historical Context Integration Service (Read-Only).

Bridges a modern ISO3 Territory (or bilateral pair ISO3-ISO3) to curated Track A
CanonicalHistoricalEntity records, Neo4j political lineage, and curated HistoricalEvents.

Epistemic Safeguards:
- Strictly contextual historical background (Track A) — never treated as proof of modern causation.
- Never fabricates historical links for modern territories lacking a canonical historical entity.
- Uses exact primary_name or unambiguous HistoricalEntityAlias / ISO3 matching only.
"""
from __future__ import annotations

from typing import Any

from django.db.models import Q

from entities.models import CanonicalHistoricalEntity, HistoricalEntityAlias, Territory
try:
    from events.models import HistoricalEventEntityLink
except ImportError:
    HistoricalEventEntityLink = None
from linking.lineage_graph import TemporalLineageGraph


def _resolve_territory_to_canonical(territory: Territory) -> tuple[CanonicalHistoricalEntity | None, str | None]:
    """
    Resolve a modern Territory to a CanonicalHistoricalEntity strictly via:
    1) Exact primary_name match
    2) Unambiguous non-ambiguous HistoricalEntityAlias match on ISO3 or name
    Never fuzzy-merges distinct historical polities.
    """
    exact = CanonicalHistoricalEntity.objects.filter(primary_name__iexact=territory.name).first()
    if exact:
        return exact, "exact_primary_name"

    alias_qs = (
        HistoricalEntityAlias.objects.select_related("entity")
        .filter(is_ambiguous=False)
        .filter(
            Q(dataset_code__iexact=territory.iso3)
            | Q(alias_name__iexact=territory.iso3)
            | Q(alias_name__iexact=territory.name)
        )
    )
    candidates = {a.entity_id: a.entity for a in alias_qs}
    if len(candidates) == 1:
        return next(iter(candidates.values())), "unambiguous_alias_or_iso3"

    # If multiple historical polities share an ISO3 (e.g. Russia / Russian Empire / USSR),
    # prefer the currently active modern canonical entity (end_year is None) if unique.
    if len(candidates) > 1:
        active = [e for e in candidates.values() if e.end_year is None]
        if len(active) == 1:
            return active[0], "active_modern_canonical_match"

    return None, None


def _build_single_territory_context(territory: Territory) -> dict[str, Any]:
    canon, match_method = _resolve_territory_to_canonical(territory)
    if canon is None:
        return {
            "territory": {"iso3": territory.iso3, "name": territory.name, "region": territory.region},
            "has_historical_context": False,
            "match_method": None,
            "canonical_entity": None,
            "lineage": {"predecessors": [], "successors": [], "timeline": []},
            "historical_events": [],
            "notice": (
                f"No CanonicalHistoricalEntity record is currently mapped to {territory.name} ({territory.iso3}). "
                f"Historical lineage and curated Track A events are unavailable for this territory."
            ),
        }

    lineage_graph = {"node": None, "predecessors": [], "successors": [], "timeline": []}
    try:
        lg = TemporalLineageGraph()
        lineage_graph = lg.get_entity_lineage(canon.canonical_id)
        lg.close()
    except Exception:
        pass

    # Gather curated HistoricalEvents linked to this entity AND its direct predecessors
    related_ids = {canon.canonical_id}
    for p in lineage_graph.get("predecessors") or []:
        if p.get("from_id"):
            related_ids.add(p["from_id"])

    ev_links = (
        HistoricalEventEntityLink.objects.select_related("event", "event__primary_source", "entity")
        .filter(entity__canonical_id__in=list(related_ids))
        .order_by("event__start_year", "event__event_code")
    ) if HistoricalEventEntityLink is not None else []
    seen_ev_codes = set()
    events_out = []
    for lk in ev_links:
        ev = lk.event
        if ev.event_code in seen_ev_codes:
            continue
        seen_ev_codes.add(ev.event_code)
        events_out.append(
            {
                "event_code": ev.event_code,
                "name": ev.name,
                "category": ev.category,
                "start_year": ev.start_year,
                "end_year": ev.end_year,
                "date_precision": getattr(ev, "date_precision", "year") or "year",
                "description": (getattr(ev, "description", "") or "")[:600],
                "source_url": getattr(ev, "source_url", "") or "",
                "linked_entity": lk.entity.primary_name,
                "association_type": lk.association_type,
                "relationship_type": lk.relationship_type,
                "verification_status": ev.verification_status,
                "evidence_verification_status": ev.evidence_verification_status,
                "source_reference": ev.secondary_source_ref
                or (ev.primary_source.title if ev.primary_source else "Curated Historical Registry"),
            }
        )

    return {
        "territory": {"iso3": territory.iso3, "name": territory.name, "region": territory.region},
        "has_historical_context": True,
        "match_method": match_method,
        "canonical_entity": {
            "canonical_id": canon.canonical_id,
            "primary_name": canon.primary_name,
            "classification": canon.classification,
            "start_year": canon.start_year,
            "end_year": canon.end_year,
            "identity_confidence": canon.identity_confidence,
            "verification_status": canon.verification_status,
            "source_reference": canon.source_reference,
        },
        "lineage": {
            "predecessors": lineage_graph.get("predecessors") or [],
            "successors": lineage_graph.get("successors") or [],
            "timeline": lineage_graph.get("timeline") or [],
        },
        "historical_events": events_out,
        "notice": None,
    }


def build_historical_context(territory_query: str | None = None, pair_query: str | None = None) -> dict[str, Any]:
    """
    Return contextual Track A historical lineage and curated events for a modern
    Territory ISO3/name or bilateral pair (e.g. IND-PAK).
    """
    territories: list[Territory] = []

    if pair_query and "-" in pair_query:
        parts = [p.strip().upper() for p in pair_query.split("-", 1)]
        for code in parts:
            t = Territory.objects.filter(Q(iso3=code) | Q(iso2=code)).first()
            if t and t not in territories:
                territories.append(t)
    elif territory_query:
        tq = territory_query.strip()
        t = Territory.objects.filter(
            Q(iso3__iexact=tq) | Q(iso2__iexact=tq) | Q(name__iexact=tq)
        ).first()
        if t:
            territories.append(t)

    if not territories:
        return {
            "found": False,
            "error": "Specify a valid modern Territory (ISO3/name) or bilateral pair (e.g. IND-PAK).",
            "context_disclaimer": (
                "Historical context (Track A) provides curated background only and does not prove "
                "modern conflict causation."
            ),
            "contexts": [],
            "shared_historical_events": [],
        }

    contexts = [_build_single_territory_context(t) for t in territories]

    shared_events = []
    if len(contexts) == 2:
        ev_map_a = {e["event_code"]: e for e in contexts[0]["historical_events"]}
        ev_map_b = {e["event_code"]: e for e in contexts[1]["historical_events"]}
        shared_codes = sorted(set(ev_map_a.keys()) & set(ev_map_b.keys()))
        shared_events = [ev_map_a[c] for c in shared_codes]

    return {
        "found": True,
        "context_disclaimer": (
            "Track A Historical Context is provided strictly as curated background (predecessor polities, "
            "documented historical transitions, and past wars/treaties). Historical proximity does not "
            "prove modern conflict causation and is never mixed into modern event counts."
        ),
        "contexts": contexts,
        "shared_historical_events": shared_events,
    }


def build_multi_country_historical_context(iso3_codes: list[str]) -> dict[str, Any]:
    """
    Phase A2 — Multi-country Track A historical context retrieval supporting 2..10
    starting countries (read-only over CanonicalHistoricalEntity, HistoricalEntityAlias,
    HistoricalEventEntityLink, and Neo4j lineage).

    Never fabricates historical links for unmapped territories or countries without
    shared documented Track A events.
    """
    seen: set[str] = set()
    territories: list[Territory] = []
    for raw_code in (iso3_codes or [])[:10]:
        code = str(raw_code or "").strip().upper()
        if not code or code in seen:
            continue
        t = Territory.objects.filter(Q(iso3__iexact=code) | Q(iso2__iexact=code)).first()
        if t:
            seen.add(code)
            territories.append(t)

    disclaimer = (
        "Track A Historical Context is provided strictly as curated background (predecessor polities, "
        "documented historical transitions, and past wars/treaties). Historical proximity does not "
        "prove modern conflict causation and is never mixed into modern event counts."
    )

    if not territories:
        return {
            "found": False,
            "context_disclaimer": disclaimer,
            "requested_count": len(iso3_codes or []),
            "resolved_territory_count": 0,
            "contexts": [],
            "shared_historical_events": [],
        }

    contexts = [_build_single_territory_context(t) for t in territories]

    # Identify curated Track A historical events linked to >= 2 of the starting countries
    event_by_code: dict[str, dict[str, Any]] = {}
    countries_by_event: dict[str, list[str]] = {}
    for ctx in contexts:
        iso = ctx["territory"]["iso3"]
        for ev in ctx.get("historical_events") or []:
            code = ev["event_code"]
            event_by_code.setdefault(code, ev)
            if iso not in countries_by_event.setdefault(code, []):
                countries_by_event[code].append(iso)

    shared_events = []
    for code, linked_isos in sorted(countries_by_event.items()):
        if len(linked_isos) >= 2:
            ev_copy = dict(event_by_code[code])
            ev_copy["linked_iso3"] = linked_isos
            shared_events.append(ev_copy)

    return {
        "found": True,
        "context_disclaimer": disclaimer,
        "requested_count": len(iso3_codes or []),
        "resolved_territory_count": len(territories),
        "contexts": contexts,
        "shared_historical_events": shared_events,
    }
