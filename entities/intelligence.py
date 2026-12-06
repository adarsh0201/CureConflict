from django.db import connection
from django.db.models import Count
from entities.data_quality import (
    assess_entity_reliability,
    get_source_provenance_map,
    seed_historical_sources,
)
from entities.gis_models import HistoricalBoundary
from entities.models import CanonicalHistoricalEntity, HistoricalEntityAlias
from events.models import HistoricalEvent, HistoricalEventEntityLink
from linking.lineage_graph import TemporalLineageGraph


def get_sample_size_warning() -> str:
    cnt = HistoricalEvent.objects.count()
    return (
        f"Curated sample warning: The historical event registry currently contains {cnt} curated events. "
        "Counts reflect dataset coverage and must not be interpreted as actual historical frequency."
    )


SAMPLE_SIZE_WARNING = (
    "Curated sample warning: The historical event registry is a curated sample. "
    "Counts reflect dataset coverage and must not be interpreted as actual historical frequency."
)


def _resolve_entity_boundary_names(identifier: str) -> tuple[str, list[str], CanonicalHistoricalEntity | None]:
    """
    Resolve an identifier via CanonicalHistoricalEntity / HistoricalEntityAlias
    and return (display_name, list_of_boundary_entity_names, canonical_obj).
    """
    q = (identifier or "").strip()
    if not q:
        return q, [q], None

    canon = CanonicalHistoricalEntity.objects.prefetch_related("aliases").filter(
        canonical_id__iexact=q
    ).first() or CanonicalHistoricalEntity.objects.prefetch_related("aliases").filter(
        primary_name__iexact=q
    ).first()

    if canon is None:
        alias_qs = HistoricalEntityAlias.objects.select_related("entity").filter(
            alias_name__iexact=q, is_ambiguous=False
        )
        if not alias_qs.exists():
            alias_qs = HistoricalEntityAlias.objects.select_related("entity").filter(
                dataset_code__iexact=q, is_ambiguous=False
            )
        entities = {a.entity_id: a.entity for a in alias_qs}
        if len(entities) == 1:
            canon = next(iter(entities.values()))

    if canon is not None:
        names = {canon.primary_name}
        for al in canon.aliases.all():
            if not al.is_ambiguous and al.alias_type in ("canonical", "historical_variant", "truncated_code"):
                names.add(al.alias_name)
        return canon.primary_name, sorted(names), canon

    return q, [q], None


def build_data_readiness_report() -> dict:
    """
    Phase 8A: Audit data readiness across all CanonicalHistoricalEntity records
    and global HistoricalBoundary / HistoricalEvent tables (zero N+1 queries).
    """
    seed_historical_sources()
    prov_map = get_source_provenance_map()

    entities = list(CanonicalHistoricalEntity.objects.prefetch_related("aliases").all())
    boundary_stats = {}
    with connection.cursor() as cur:
        cur.execute(
            """
            SELECT LOWER(entity_name), COUNT(*), MIN(start_year), MAX(start_year)
            FROM entities_historicalboundary
            GROUP BY LOWER(entity_name)
            """
        )
        for nm, cnt, min_y, max_y in cur.fetchall():
            boundary_stats[nm] = {"count": cnt, "min_year": min_y, "max_year": max_y}

    link_counts = {}
    for row in (
        HistoricalEventEntityLink.objects.values("entity_id", "association_type")
        .annotate(cnt=Count("id"))
    ):
        eid = row["entity_id"]
        link_counts.setdefault(eid, {"directly_documented": 0, "geographically_correlated": 0, "inferred": 0})
        atype = row["association_type"]
        if atype in link_counts[eid]:
            link_counts[eid][atype] += row["cnt"]

    lg = TemporalLineageGraph()
    driver = lg.connect()
    neo4j_deg = {}
    if driver:
        rel_union = "|".join(sorted(lg.VALID_RELATIONSHIPS))
        with driver.session() as session:
            for rec in session.run(
                f"MATCH (h:HistoricalEntity)-[r:{rel_union}]-() RETURN h.entity_id AS eid, count(DISTINCT r) AS c"
            ):
                neo4j_deg[rec["eid"]] = int(rec["c"])
    lg.close()

    rows = []
    insufficient_entities = []
    for c in entities:
        candidate_names = {c.primary_name.lower()}
        for al in c.aliases.all():
            if not al.is_ambiguous and al.alias_type in ("canonical", "historical_variant", "truncated_code"):
                candidate_names.add(al.alias_name.lower())
        matched = [boundary_stats[nm] for nm in candidate_names if nm in boundary_stats]
        if matched:
            b = {
                "count": sum(m["count"] for m in matched),
                "min_year": min(m["min_year"] for m in matched),
                "max_year": max(m["max_year"] for m in matched),
            }
        else:
            b = {"count": 0, "min_year": None, "max_year": None}
        lc = link_counts.get(c.id, {"directly_documented": 0, "geographically_correlated": 0, "inferred": 0})
        total_evs = lc["directly_documented"] + lc["geographically_correlated"] + lc["inferred"]
        lin_cnt = neo4j_deg.get(c.canonical_id, 0)
        is_ready = b["count"] >= 2 and total_evs >= 1
        if not is_ready:
            insufficient_entities.append(c.primary_name)

        rows.append(
            {
                "canonical_id": c.canonical_id,
                "primary_name": c.primary_name,
                "classification": c.classification,
                "snapshot_count": b["count"],
                "year_range": [b["min_year"], b["max_year"]],
                "documented_event_count": total_evs,
                "directly_documented_count": lc["directly_documented"],
                "geographically_correlated_count": lc["geographically_correlated"],
                "inferred_count": lc["inferred"],
                "lineage_connection_count": lin_cnt,
                "source_provenance_status": prov_map.get("historical-basemaps", {}).get("verification_status", "unknown"),
                "comparative_ready": is_ready,
            }
        )

    return {
        "total_canonical_entities": len(entities),
        "total_boundary_records": HistoricalBoundary.objects.count(),
        "total_historical_events": HistoricalEvent.objects.count(),
        "comparative_ready_count": len(entities) - len(insufficient_entities),
        "insufficient_data_entities": insufficient_entities,
        "sample_size_warning": get_sample_size_warning(),
        "entities": rows,
    }


def _compute_entity_evolution_series(entity_name: str, boundary_names: list[str] | None = None) -> list[dict]:
    """Compute consecutive snapshot areas (EPSG:6933) and deltas for an entity."""
    names = [n.lower() for n in (boundary_names or [entity_name]) if n]
    if not names:
        return []
    placeholders = ", ".join(["%s"] * len(names))
    with connection.cursor() as cur:
        cur.execute(
            f"""
            SELECT start_year,
                   BOOL_OR(NOT ST_IsValid(geom)) AS had_invalid,
                   COALESCE(ST_Area(ST_Transform(
                       ST_Union(
                           CASE WHEN ST_IsValid(geom) THEN ST_CollectionExtract(ST_MakeValid(ST_Intersection(geom, ST_MakeEnvelope(-179.999, -85.0, 179.999, 85.0, 4326))), 3)
                                ELSE ST_CollectionExtract(ST_MakeValid(ST_Intersection(ST_MakeValid(geom), ST_MakeEnvelope(-179.999, -85.0, 179.999, 85.0, 4326))), 3)
                           END
                       ),
                       6933
                   )) / 1000000.0, 0.0) AS area_km2
            FROM entities_historicalboundary
            WHERE LOWER(entity_name) IN ({placeholders})
            GROUP BY start_year
            ORDER BY start_year ASC
            """,
            names,
        )
        rows = cur.fetchall()

    series = []
    prev_y = None
    prev_a = None
    for yr, had_inv, area in rows:
        a = round(float(area or 0.0), 2)
        delta = round(a - prev_a, 2) if prev_a is not None else None
        pct = round((delta / prev_a) * 100.0, 2) if (prev_a and delta is not None) else None
        gap = (yr - prev_y) if prev_y is not None else None
        series.append(
            {
                "year": yr,
                "area_km2": a,
                "delta_km2": delta,
                "pct_change": pct,
                "gap_years": gap,
                "repaired_invalid_geometry": bool(had_inv),
                "temporal_uncertainty_note": (
                    f"{gap}-year gap between snapshots; intermediate territorial shifts unrecorded."
                    if gap and gap > 50
                    else None
                ),
            }
        )
        prev_y = yr
        prev_a = a
    return series


def analyze_entity_intelligence(entity_name: str, canonical_meta: dict | None = None) -> dict:
    """
    Phase 8B, 8C & 8G: Explainable Historical Intelligence profile for a single polity.
    Generates traceable descriptive/correlated findings from PostGIS, Neo4j, and HistoricalEvents.
    """
    resolved_name, boundary_names, canon_obj = _resolve_entity_boundary_names(entity_name)
    if canonical_meta is None and canon_obj is not None:
        canonical_meta = {
            "canonical_id": canon_obj.canonical_id,
            "primary_name": canon_obj.primary_name,
            "classification": canon_obj.classification,
            "identity_confidence": canon_obj.identity_confidence,
            "verification_status": canon_obj.verification_status,
        }

    series = _compute_entity_evolution_series(resolved_name, boundary_names=boundary_names)
    rel_target = boundary_names[0] if (not series and boundary_names) else resolved_name
    if series:
        # Use first matching boundary entity_name for reliability assessment if primary_name has no direct rows
        with connection.cursor() as cur:
            cur.execute(
                "SELECT entity_name FROM entities_historicalboundary WHERE LOWER(entity_name) = LOWER(%s) LIMIT 1",
                [resolved_name],
            )
            if not cur.fetchone() and boundary_names:
                for bn in boundary_names:
                    cur.execute(
                        "SELECT entity_name FROM entities_historicalboundary WHERE LOWER(entity_name) = LOWER(%s) LIMIT 1",
                        [bn],
                    )
                    row = cur.fetchone()
                    if row:
                        rel_target = row[0]
                        break
    reliability = assess_entity_reliability(rel_target, canonical_meta=canonical_meta)

    lg = TemporalLineageGraph()
    lineage_graph = lg.get_entity_lineage(
        canonical_meta["canonical_id"] if canonical_meta else resolved_name
    )
    lg.close()

    ev_links = list(
        HistoricalEventEntityLink.objects.select_related("event", "event__primary_source", "entity")
        .filter(entity__primary_name__iexact=resolved_name)
        .order_by("event__start_year")
    )

    events_summary = [
        {
            "event_code": lk.event.event_code,
            "name": lk.event.name,
            "category": lk.event.category,
            "start_year": lk.event.start_year,
            "end_year": lk.event.end_year,
            "association_type": lk.association_type,
            "relationship_type": lk.relationship_type,
            "source_reference": lk.event.secondary_source_ref or (lk.event.primary_source.title if lk.event.primary_source else "Wikidata"),
            "primary_source_key": lk.event.primary_source.dataset_key if lk.event.primary_source else None,
            "verification_status": lk.event.verification_status,
            "evidence_verification_status": lk.event.evidence_verification_status,
        }
        for lk in ev_links
    ]

    # Generate structured, traceable findings (descriptive by default)
    findings = []
    if len(series) >= 2:
        first_s, last_s = series[0], series[-1]
        net = round(last_s["area_km2"] - first_s["area_km2"], 2)
        pct = round((net / first_s["area_km2"]) * 100.0, 2) if first_s["area_km2"] > 0 else 0.0
        direction = "increased" if net >= 0 else "decreased"
        findings.append(
            {
                "title": f"Long-Span Territorial Change ({first_s['year']}–{last_s['year']})",
                "description": (
                    f"Between the available snapshots of {first_s['year']} and {last_s['year']}, "
                    f"the recorded territorial area of {entity_name} {direction} from "
                    f"{first_s['area_km2']:,.1f} km² to {last_s['area_km2']:,.1f} km² "
                    f"({net:+,.1f} km², {pct:+.2f}%)."
                ),
                "entities": [entity_name],
                "period": f"{first_s['year']}–{last_s['year']}",
                "methodology": "EPSG:6933 equal-area PostGIS calculation across earliest and latest available snapshots.",
                "record_ids": [f"boundary:{entity_name}:{first_s['year']}", f"boundary:{entity_name}:{last_s['year']}"],
                "source_references": ["historical-basemaps"],
                "data_coverage": f"{len(series)} discrete snapshots",
                "reliability_limitations": reliability.get("classification_rules", ""),
                "classification": "descriptive",
            }
        )

        # Peak extent finding
        peak = max(series, key=lambda s: s["area_km2"])
        findings.append(
            {
                "title": f"Peak Recorded Extent ({peak['year']})",
                "description": (
                    f"Across {len(series)} available snapshots, {entity_name}'s maximum recorded extent "
                    f"occurred in {peak['year']} at {peak['area_km2']:,.1f} km²."
                ),
                "entities": [entity_name],
                "period": str(peak["year"]),
                "methodology": "Maximum of EPSG:6933 snapshot areas across available HistoricalBoundary records.",
                "record_ids": [f"boundary:{entity_name}:{peak['year']}"],
                "source_references": ["historical-basemaps"],
                "data_coverage": f"{len(series)} discrete snapshots",
                "reliability_limitations": "Peak reflects only recorded snapshot years; intermediate peaks may be uncaptured.",
                "classification": "descriptive",
            }
        )

    if lineage_graph.get("predecessors") or lineage_graph.get("successors"):
        preds = [p.get("from_name") for p in lineage_graph.get("predecessors", [])]
        succs = [s.get("to_name") for s in lineage_graph.get("successors", [])]
        findings.append(
            {
                "title": "Documented Political Lineage Transitions",
                "description": (
                    f"Neo4j records {len(preds)} predecessor link(s) ({', '.join(preds) or 'none'}) and "
                    f"{len(succs)} successor link(s) ({', '.join(succs) or 'none'}) for {entity_name}. "
                    f"Political succession is tracked independently of geometric overlap."
                ),
                "entities": [entity_name] + preds + succs,
                "period": f"{series[0]['year']}–{series[-1]['year']}" if series else "N/A",
                "methodology": "Neo4j TemporalLineageGraph traversal across 8 controlled transition types.",
                "record_ids": [canonical_meta["canonical_id"]] if canonical_meta else [entity_name],
                "source_references": list({e.get("source_reference", "Neo4j") for e in lineage_graph.get("timeline", [])}),
                "data_coverage": f"{len(lineage_graph.get('timeline', []))} lineage edges",
                "reliability_limitations": "Political succession does not imply identical territorial inheritance.",
                "classification": "descriptive",
            }
        )

    if events_summary:
        doc_cnt = sum(1 for e in events_summary if e["association_type"] == "directly_documented")
        geo_cnt = sum(1 for e in events_summary if e["association_type"] == "geographically_correlated")
        findings.append(
            {
                "title": "Associated Historical Events",
                "description": (
                    f"{len(events_summary)} curated historical events are linked to {entity_name} "
                    f"({doc_cnt} directly documented, {geo_cnt} geographically correlated)."
                ),
                "entities": [entity_name],
                "period": f"{events_summary[0]['start_year']}–{events_summary[-1]['start_year']}",
                "methodology": "HistoricalEventEntityLink registry + PostGIS ST_Contains spatial correlation.",
                "record_ids": [e["event_code"] for e in events_summary],
                "source_references": list({e["source_reference"] for e in events_summary}),
                "data_coverage": SAMPLE_SIZE_WARNING,
                "reliability_limitations": "Curated sample; spatial correlation does not establish causation.",
                "classification": "correlated" if geo_cnt > 0 and doc_cnt == 0 else "descriptive",
            }
        )

    return {
        "entity_name": resolved_name,
        "canonical_entity": canonical_meta,
        "territorial_evolution": series,
        "political_transitions": lineage_graph,
        "historical_events": events_summary,
        "findings": findings,
        "reliability": reliability,
        "sample_size_warning": get_sample_size_warning(),
    }


def analyze_event_patterns(
    start_year: int | None = None,
    end_year: int | None = None,
    category: str | None = None,
    group_by: str = "era",
) -> dict:
    """
    Phase 8D & 8E: Exploratory aggregation of HistoricalEvent categories,
    chronological periods (era/century), and spatial coordinates.
    """
    qs = HistoricalEvent.objects.select_related("primary_source", "associated_snapshot").prefetch_related("entity_links__entity").all()
    if start_year is not None:
        qs = qs.filter(start_year__gte=start_year)
    if end_year is not None:
        qs = qs.filter(start_year__lte=end_year)
    if category:
        qs = qs.filter(category__iexact=category)

    events = list(qs.order_by("start_year", "name"))
    by_category = {}
    by_period = {}
    spatial_points = []

    for ev in events:
        by_category[ev.category] = by_category.get(ev.category, 0) + 1
        if group_by == "century":
            c = ((ev.start_year - 1) // 100) + 1 if ev.start_year > 0 else ((ev.start_year // 100) - 1)
            p_key = f"{c}th c."
        else:
            p_key = ev.historical_period or ("Medieval" if ev.start_year < 1500 else ("Early Modern" if ev.start_year < 1800 else "Modern"))
        by_period[p_key] = by_period.get(p_key, 0) + 1

        if ev.location_geom:
            spatial_points.append(
                {
                    "event_code": ev.event_code,
                    "name": ev.name,
                    "category": ev.category,
                    "start_year": ev.start_year,
                    "location_name": ev.location_name,
                    "coordinates": [round(ev.location_geom.x, 4), round(ev.location_geom.y, 4)],
                    "snapshot_year": ev.associated_snapshot.start_year if ev.associated_snapshot else None,
                    "snapshot_entity": ev.associated_snapshot.entity_name if ev.associated_snapshot else None,
                    "temporal_difference_years": abs(ev.start_year - ev.associated_snapshot.start_year) if ev.associated_snapshot else None,
                    "source_reference": ev.secondary_source_ref or "Wikidata",
                }
            )

    return {
        "total_events": len(events),
        "filters": {"start_year": start_year, "end_year": end_year, "category": category, "group_by": group_by},
        "dataset": "HistoricalEvent (Wikidata CC0 + Archival/Academic Citations)",
        "sample_size_warning": get_sample_size_warning(),
        "by_category": by_category,
        "by_period": by_period,
        "spatial_distribution": spatial_points,
    }


def compare_historical_entities(entity_a: str, entity_b: str) -> dict:
    """
    Phase 8F & 8.1: Side-by-side comparative historical intelligence across two polities.
    Implements comparable-period analysis, temporal gap reporting, explicit peak-area
    semantics, event-association counting definitions, and coverage disparity warnings.
    """
    prof_a = analyze_entity_intelligence(entity_a)
    prof_b = analyze_entity_intelligence(entity_b)

    def _summarize(p):
        ser = p["territorial_evolution"]
        areas = [s["area_km2"] for s in ser]
        years = [s["year"] for s in ser]
        gaps = [s["gap_years"] for s in ser if s.get("gap_years") is not None]
        max_gap = max(gaps) if gaps else 0
        gaps_over_50 = [
            {"from_year": ser[i - 1]["year"], "to_year": ser[i]["year"], "gap_years": ser[i]["gap_years"]}
            for i in range(1, len(ser))
            if (ser[i].get("gap_years") or 0) > 50
        ]
        span = [years[0], years[-1]] if years else [None, None]
        net = round(areas[-1] - areas[0], 2) if len(ser) >= 2 else 0.0
        cats = {}
        assoc_counts = {"directly_documented": 0, "geographically_correlated": 0, "inferred": 0}
        distinct_event_codes = set()
        for ev in p["historical_events"]:
            cats[ev["category"]] = cats.get(ev["category"], 0) + 1
            at = ev.get("association_type")
            if at in assoc_counts:
                assoc_counts[at] += 1
            distinct_event_codes.add(ev["event_code"])
        lg = p["political_transitions"]
        prov = p["reliability"].get("dimensions", {}).get("source_provenance", {})
        return {
            "entity_name": p["entity_name"],
            "snapshot_count": len(ser),
            "snapshot_years": years,
            "year_span": span,
            "max_gap_years": max_gap,
            "gaps_over_50y": gaps_over_50,
            "earliest_area_km2": areas[0] if areas else None,
            "latest_area_km2": areas[-1] if areas else None,
            "peak_area_km2": max(areas) if areas else None,
            "peak_area_year": years[areas.index(max(areas))] if areas else None,
            "net_change_km2": net,
            "event_count": len(distinct_event_codes),
            "event_link_count": len(p["historical_events"]),
            "event_counts_by_association": assoc_counts,
            "event_categories": cats,
            "lineage_edge_count": len(lg.get("predecessors", [])) + len(lg.get("successors", [])),
            "source_coverage": {
                "dataset": "historical-basemaps",
                "status": prov.get("status", "unknown"),
            },
            "reliability_classification": p["reliability"].get("overall_classification"),
        }

    sum_a = _summarize(prof_a)
    sum_b = _summarize(prof_b)

    # Comparable-period analysis (no interpolation; only actual snapshots in overlap window)
    overlap_span = None
    comp_available = False
    comp_limitation = None
    comp_a_stats = None
    comp_b_stats = None
    non_overlapping = {"entity_a": None, "entity_b": None}

    if sum_a["year_span"][0] is not None and sum_b["year_span"][0] is not None:
        o_start = max(sum_a["year_span"][0], sum_b["year_span"][0])
        o_end = min(sum_a["year_span"][1], sum_b["year_span"][1])
        if o_start <= o_end:
            overlap_span = [o_start, o_end]
            ser_a_ov = [s for s in prof_a["territorial_evolution"] if o_start <= s["year"] <= o_end]
            ser_b_ov = [s for s in prof_b["territorial_evolution"] if o_start <= s["year"] <= o_end]

            def _period_slice(ser_ov):
                if not ser_ov:
                    return {"snapshot_count": 0, "snapshot_years": [], "earliest_area_km2": None, "latest_area_km2": None, "peak_area_km2": None}
                ars = [x["area_km2"] for x in ser_ov]
                return {
                    "snapshot_count": len(ser_ov),
                    "snapshot_years": [x["year"] for x in ser_ov],
                    "earliest_area_km2": ars[0],
                    "latest_area_km2": ars[-1],
                    "peak_area_km2": max(ars),
                }

            comp_a_stats = _period_slice(ser_a_ov)
            comp_b_stats = _period_slice(ser_b_ov)
            comp_available = bool(ser_a_ov and ser_b_ov)
            if not comp_available:
                comp_limitation = (
                    f"Although lifespans overlap ({o_start}–{o_end}), at least one entity has zero recorded "
                    "snapshots inside the overlapping period. No interpolated values are generated."
                )
            elif len(ser_a_ov) < 2 or len(ser_b_ov) < 2:
                comp_limitation = (
                    f"Comparable period {o_start}–{o_end} has fewer than 2 snapshots for one entity "
                    f"({sum_a['entity_name']}: {len(ser_a_ov)}, {sum_b['entity_name']}: {len(ser_b_ov)}); "
                    "longitudinal change within the overlap period is incomplete."
                )

            non_overlapping["entity_a"] = [y for y in sum_a["snapshot_years"] if y < o_start or y > o_end]
            non_overlapping["entity_b"] = [y for y in sum_b["snapshot_years"] if y < o_start or y > o_end]
        else:
            comp_limitation = (
                f"No overlapping historical observation period: {sum_a['entity_name']} ({sum_a['year_span'][0]}–{sum_a['year_span'][1]}) "
                f"and {sum_b['entity_name']} ({sum_b['year_span'][0]}–{sum_b['year_span'][1]}) are chronologically disjoint."
            )
            non_overlapping["entity_a"] = sum_a["snapshot_years"]
            non_overlapping["entity_b"] = sum_b["snapshot_years"]
    else:
        comp_limitation = "Snapshot coverage missing for one or both entities; comparable-period analysis unavailable."

    warnings = []
    if comp_limitation:
        warnings.append(comp_limitation)
    sa_cnt, sb_cnt = sum_a["snapshot_count"], sum_b["snapshot_count"]
    if min(sa_cnt, sb_cnt) < 2:
        warnings.append(
            f"Insufficient snapshot coverage: {sum_a['entity_name']} has {sa_cnt} snapshot(s) and "
            f"{sum_b['entity_name']} has {sb_cnt} snapshot(s)."
        )
    elif max(sa_cnt, sb_cnt) / max(1, min(sa_cnt, sb_cnt)) >= 2.0 or abs(sa_cnt - sb_cnt) >= 5:
        warnings.append(
            f"Unequal snapshot coverage: {sum_a['entity_name']} ({sa_cnt} snapshots) vs "
            f"{sum_b['entity_name']} ({sb_cnt} snapshots). Full-span metrics reflect different observation densities."
        )
    if sum_a["event_count"] == 0 or sum_b["event_count"] == 0:
        warnings.append("One or both entities have zero documented events in the curated historical event registry.")
    warnings.append(get_sample_size_warning())

    return {
        "entity_a": sum_a,
        "entity_b": sum_b,
        "comparable_period": {
            "available": comp_available,
            "overlap_span": overlap_span,
            "entity_a": comp_a_stats,
            "entity_b": comp_b_stats,
            "limitation_note": comp_limitation,
        },
        "non_overlapping_coverage": non_overlapping,
        "peak_area_note": (
            "Peak recorded area reflects only the maximum EPSG:6933 polygon area among available discrete "
            "HistoricalBoundary snapshots. It is not a measure of military, economic, or political superiority."
        ),
        "event_counting_methodology": (
            "Event counts reflect distinct HistoricalEvent records linked via HistoricalEventEntityLink "
            "(broken down into directly_documented vs geographically_correlated vs inferred associations). "
            "Geographic correlation indicates spatial/temporal overlap only."
        ),
        "comparative_warnings": warnings,
        "methodology": "Area metrics use EPSG:6933 equal-area PostGIS calculations across discrete snapshots without interpolation; events and lineage come from curated registries.",
    }
