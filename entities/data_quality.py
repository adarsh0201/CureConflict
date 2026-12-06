from django.db import connection
from django.db.models import Count, Min, Max
from entities.gis_models import HistoricalBoundary
from entities.models import (
    CanonicalHistoricalEntity,
    HistoricalEntityAlias,
    HistoricalSource,
    LineageVerificationRecord,
)
from linking.lineage_graph import TemporalLineageGraph


KNOWN_SOURCES = [
    {
        "dataset_key": "historical-basemaps",
        "title": "Historical Basemaps (World GeoJSON Archive)",
        "publisher": "André Ourednik / historical-basemaps Contributors",
        "source_url": "https://github.com/aourednik/historical-basemaps",
        "reference_citation": "Ourednik, A. (2021). Historical Basemaps. GitHub Repository.",
        "coverage_start_year": -8000,
        "coverage_end_year": 2012,
        "verification_status": "partially_verified",
        "notes": "Discrete historical world snapshots; some entities contain truncated ISO3 codes or incomplete snapshots (e.g. Russian Empire 1914).",
    },
    {
        "dataset_key": "cshapes-2.0",
        "title": "CShapes 2.0 Historical State Boundaries",
        "publisher": "ETH Zürich — International Conflict Research",
        "source_url": "https://icr.ethz.ch/data/cshapes/",
        "reference_citation": "Schvitz, G., Girardin, L., Rüegger, S., et al. (2022). Mapping the International System, 1886–2019: The CShapes 2.0 Dataset. JCR.",
        "coverage_start_year": 1886,
        "coverage_end_year": 2019,
        "verification_status": "verified",
        "notes": "Academic peer-reviewed state boundary dataset using COW/GW codes.",
    },
    {
        "dataset_key": "wikidata",
        "title": "Wikidata Structured Historical Events",
        "publisher": "Wikimedia Foundation",
        "source_url": "https://query.wikidata.org/",
        "reference_citation": "Wikidata Contributors (CC0 1.0 Public Domain).",
        "coverage_start_year": -3000,
        "coverage_end_year": 2026,
        "verification_status": "partially_verified",
        "notes": "CC0 1.0 structured historical event QIDs, dates, and coordinates. Requires independent archival or scholarly corroboration for independently_corroborated status.",
    },
    {
        "dataset_key": "loc-archives",
        "title": "Library of Congress — World Digital Library & Primary Archives",
        "publisher": "Library of Congress",
        "source_url": "https://www.loc.gov/",
        "reference_citation": "Library of Congress Digital Collections (Public Domain / U.S. Gov).",
        "coverage_start_year": 1000,
        "coverage_end_year": 2026,
        "verification_status": "verified",
        "notes": "Primary diplomatic treaties, manuscripts, and archival historical records.",
    },
    {
        "dataset_key": "uk-parliament-archives",
        "title": "UK Parliament Archives / Legislation.gov.uk",
        "publisher": "UK Parliament & The National Archives",
        "source_url": "https://www.legislation.gov.uk/",
        "reference_citation": "UK Public General Acts (Open Government Licence v3.0).",
        "coverage_start_year": 1707,
        "coverage_end_year": 2026,
        "verification_status": "verified",
        "notes": "Primary statutory acts (Acts of Union 1707, Government of India Act 1858, Indian Independence Act 1947).",
    },
    {
        "dataset_key": "alex-onb-rgbl",
        "title": "ALEX — Historische Rechts- und Gesetzestexte Online (Reichsgesetzblatt)",
        "publisher": "Österreichische Nationalbibliothek (Austrian National Library)",
        "source_url": "https://alex.onb.ac.at/",
        "reference_citation": "ÖNB ALEX Reichsgesetzblatt (1848–1918), including Austro-Hungarian Compromise (1867). Public Domain.",
        "coverage_start_year": 1804,
        "coverage_end_year": 1938,
        "verification_status": "partially_verified",
        "notes": "Supports constitutional establishment/dissolution dates for Austrian Empire (1804–1867) and Austria-Hungary (1867–1918). Limitation: legal text archive only; does not provide GIS boundary polygons.",
    },
    {
        "dataset_key": "bundesarchiv-verfassungen",
        "title": "German Constitutional Texts (1867 North German Confederation & 1871 German Empire)",
        "publisher": "German Federal Archives (Bundesarchiv) / Bundesgesetzblatt",
        "source_url": "https://www.bundesarchiv.de/",
        "reference_citation": "Verfassung des Norddeutschen Bundes (16 Apr 1867, BGBl. 1867 Nr. 1); Verfassung des Deutschen Reiches (16 Apr 1871). Public Domain.",
        "coverage_start_year": 1867,
        "coverage_end_year": 1918,
        "verification_status": "partially_verified",
        "notes": "Supports federal structure and dates for North German Confederation (1867–1871) and German Empire (1871–1918). Limitation: constitutional text only; does not provide GIS geometries.",
    },
    {
        "dataset_key": "gesetze-im-internet-gg-einigvtr",
        "title": "Basic Law (Grundgesetz, 1949) & Unification Treaty (Einigungsvertrag, 1990)",
        "publisher": "Federal Ministry of Justice (BMJ) / juris GmbH",
        "source_url": "https://www.gesetze-im-internet.de/einigvtr/",
        "reference_citation": "Grundgesetz (23 May 1949, BGBl. S. 1); Einigungsvertrag (31 Aug 1990, BGBl. 1990 II S. 885). Official German federal law.",
        "coverage_start_year": 1949,
        "coverage_end_year": 1990,
        "verification_status": "partially_verified",
        "notes": "Supports establishment and 3 Oct 1990 accession/reunification dates for Federal Republic of Germany (West Germany) and German Democratic Republic (East Germany). Limitation: statutory text; not boundary polygons.",
    },
    {
        "dataset_key": "un-treaty-series",
        "title": "League of Nations & United Nations Treaty Series (Post-WWI Peace Treaties)",
        "publisher": "United Nations",
        "source_url": "https://treaties.un.org/",
        "reference_citation": "Treaty of Saint-Germain-en-Laye (1919); Treaty of Trianon (1920); Treaty of Lausanne (1923). UN Public.",
        "coverage_start_year": 1919,
        "coverage_end_year": 1945,
        "verification_status": "partially_verified",
        "notes": "Supports international recognition and state-succession dates for Turkey, Austria-Hungary dissolution, and Czechoslovakia. Limitation: treaty delimitations require GIS cross-check.",
    },
    {
        "dataset_key": "czech-parliament-542-1992",
        "title": "Constitutional Act No. 542/1992 Coll. on the Dissolution of the CSFR",
        "publisher": "Parliament of the Czech Republic (Poslanecká sněmovna)",
        "source_url": "https://www.psp.cz/",
        "reference_citation": "Constitutional Act No. 542/1992 Coll. (adopted 25 Nov 1992, effective 31 Dec 1992 / 1 Jan 1993). Public Government Act.",
        "coverage_start_year": 1992,
        "coverage_end_year": 1993,
        "verification_status": "partially_verified",
        "notes": "Supports peaceful dissolution of Czechoslovakia (31 Dec 1992) and establishment of Czech Republic and Slovakia (1 Jan 1993). Limitation: statutory act; does not provide GIS boundary polygons.",
    },
]


def seed_historical_sources() -> list[HistoricalSource]:
    """Idempotently populate HistoricalSource provenance records."""
    out = []
    for item in KNOWN_SOURCES:
        obj, _ = HistoricalSource.objects.update_or_create(
            dataset_key=item["dataset_key"],
            defaults={k: v for k, v in item.items() if k != "dataset_key"},
        )
        out.append(obj)
    return out


def get_source_provenance_map() -> dict:
    """Return a mapping of dataset_key -> serialized provenance metadata."""
    seed_historical_sources()
    return {
        s.dataset_key: {
            "dataset_key": s.dataset_key,
            "title": s.title,
            "publisher": s.publisher,
            "source_url": s.source_url,
            "reference_citation": s.reference_citation,
            "coverage_start_year": s.coverage_start_year,
            "coverage_end_year": s.coverage_end_year,
            "verification_status": s.verification_status,
        }
        for s in HistoricalSource.objects.all()
    }


def audit_entity_snapshot_coverage(entity_name: str) -> dict | None:
    """
    Analyze HistoricalBoundary records for a single entity:
    snapshot gaps, consecutive EPSG:6933 area anomalies, invalid geometries, and provenance.
    """
    with connection.cursor() as cur:
        cur.execute(
            """
            SELECT start_year, end_year, iso3, source_dataset,
                   NOT ST_IsValid(geom) AS is_invalid,
                   COALESCE(ST_Area(ST_Transform(
                       ST_CollectionExtract(ST_MakeValid(ST_Intersection(geom, ST_MakeEnvelope(-179.999, -85.0, 179.999, 85.0, 4326))), 3),
                       6933
                   )) / 1000000.0, 0.0) AS area_km2
            FROM entities_historicalboundary
            WHERE LOWER(entity_name) = LOWER(%s)
            ORDER BY start_year ASC
            """,
            [entity_name],
        )
        rows = cur.fetchall()

    if not rows:
        return None

    prov_map = get_source_provenance_map()
    snapshots = []
    gaps = []
    area_anomalies = []
    invalid_count = 0
    iso3_set = set()
    dataset_set = set()

    prev_y = None
    prev_area = None
    for yr, end_yr, iso3, ds, is_inv, area_km2 in rows:
        area_val = round(float(area_km2 or 0.0), 2)
        if is_inv:
            invalid_count += 1
        if iso3:
            iso3_set.add(iso3)
        if ds:
            dataset_set.add(ds)

        snapshots.append(
            {
                "start_year": yr,
                "end_year": end_yr,
                "iso3": iso3,
                "source_dataset": ds,
                "is_invalid": bool(is_inv),
                "area_km2": area_val,
            }
        )

        if prev_y is not None:
            gap = yr - prev_y
            if gap > 150:
                gaps.append({"from_year": prev_y, "to_year": yr, "gap_years": gap})
        if prev_area is not None and prev_area > 0 and area_val > 0:
            ratio = area_val / prev_area
            if ratio < 0.20 or ratio > 5.0:
                area_anomalies.append(
                    {
                        "from_year": prev_y,
                        "to_year": yr,
                        "from_area_km2": prev_area,
                        "to_area_km2": area_val,
                        "ratio": round(ratio, 3),
                    }
                )
        prev_y = yr
        prev_area = area_val

    return {
        "entity_name": entity_name,
        "snapshot_count": len(snapshots),
        "min_year": snapshots[0]["start_year"],
        "max_year": snapshots[-1]["start_year"],
        "iso3_variants": sorted(iso3_set),
        "invalid_geometry_count": invalid_count,
        "temporal_gaps": gaps,
        "area_anomalies": area_anomalies,
        "provenance": [prov_map[d] for d in sorted(dataset_set) if d in prov_map],
        "missing_provenance_datasets": [d for d in sorted(dataset_set) if d not in prov_map],
        "snapshots": snapshots,
    }


def resolve_lineage_source(
    src_ref: str,
    existing_source: HistoricalSource | None,
    sources_by_key: dict[str, HistoricalSource],
) -> HistoricalSource | None:
    """
    Resolve a lineage relationship's source_reference to a registered HistoricalSource
    without silently falling back to historical-basemaps or erasing existing provenance.
    """
    ref_lower = (src_ref or "").strip().lower()
    if ref_lower:
        # Prefer specific institutional/archival dataset_keys over generic historical-basemaps
        matches = [
            (key, src)
            for key, src in sources_by_key.items()
            if key.lower() in ref_lower
        ]
        if matches:
            non_basemaps = [src for key, src in matches if key != "historical-basemaps"]
            if non_basemaps:
                return non_basemaps[0]
            return matches[0][1]
    # Preserve existing valid provenance if src_ref is missing or unresolved
    return existing_source


def audit_lineage_verification() -> dict:
    """
    Cross-check Neo4j lineage edges against CanonicalHistoricalEntity lifespans
    and evidence citations, persisting LineageVerificationRecord rows idempotently.
    """
    get_source_provenance_map()
    sources_by_key = {s.dataset_key: s for s in HistoricalSource.objects.all()}
    canon_map = {c.canonical_id: c for c in CanonicalHistoricalEntity.objects.all()}

    lg = TemporalLineageGraph()
    driver = lg.connect()
    if not driver:
        return {"records": [], "summary": {"verified": 0, "partially_verified": 0, "unverified": 0, "conflicting": 0}}

    rel_union = "|".join(sorted(lg.VALID_RELATIONSHIPS))
    with driver.session() as session:
        rows = session.run(
            f"""
            MATCH (src)-[r:{rel_union}]->(dst)
            RETURN COALESCE(src.entity_id, src.iso3) AS src_id,
                   src.name AS src_name,
                   src.start_year AS src_start,
                   src.end_year AS src_end,
                   type(r) AS rel_type,
                   r.year AS yr,
                   r.source_reference AS src_ref,
                   r.explanation AS expl,
                   r.verification_status AS edge_ver,
                   COALESCE(dst.entity_id, dst.iso3) AS dst_id,
                   dst.name AS dst_name,
                   dst.start_year AS dst_start,
                   dst.end_year AS dst_end
            ORDER BY r.year ASC
            """
        )
        edges = [dict(r) for r in rows]
    lg.close()

    records_out = []
    counts = {"verified": 0, "partially_verified": 0, "unverified": 0, "conflicting": 0}
    seen_pairs = {}

    for e in edges:
        src_id = e["src_id"]
        dst_id = e["dst_id"]
        rel_type = e["rel_type"]
        yr = int(e["yr"] or 0)
        src_ref = (e.get("src_ref") or "").strip()
        expl = (e.get("expl") or "").strip()
        has_evidence = bool(src_ref and expl)

        src_canon = canon_map.get(src_id)
        dst_canon = canon_map.get(dst_id)
        src_start = src_canon.start_year if src_canon else e.get("src_start")
        src_end = src_canon.end_year if src_canon else e.get("src_end")
        dst_start = dst_canon.start_year if dst_canon else e.get("dst_start")

        chronology_valid = True
        conflicts = []
        if src_start is not None and yr < (src_start - 10):
            chronology_valid = False
            conflicts.append(f"Transition {yr} precedes source origin ({src_start}).")
        if src_end is not None and yr > (src_end + 25):
            chronology_valid = False
            conflicts.append(f"Transition {yr} occurs >25y after source end ({src_end}).")
        if dst_start is not None and yr < (dst_start - 25):
            chronology_valid = False
            conflicts.append(f"Transition {yr} occurs >25y before target origin ({dst_start}).")

        pair_key = (src_id, dst_id, yr)
        if pair_key in seen_pairs and seen_pairs[pair_key] != rel_type:
            conflicts.append(f"Multiple relationship types claimed for {src_id}->{dst_id} in {yr}.")
        seen_pairs[pair_key] = rel_type

        edge_ver = (e.get("edge_ver") or "").strip().lower()
        if not chronology_valid or conflicts:
            status = "conflicting"
        elif edge_ver in ("partially_verified", "unverified", "conflicting"):
            status = edge_ver
        elif has_evidence:
            status = "verified"
        elif expl or src_ref:
            status = "partially_verified"
        else:
            status = "unverified"

        existing_rec = LineageVerificationRecord.objects.select_related("source").filter(
            source_entity_id=src_id,
            target_entity_id=dst_id,
            relationship_type=rel_type,
            transition_year=yr,
        ).first()
        resolved_source = resolve_lineage_source(
            src_ref,
            existing_rec.source if existing_rec else None,
            sources_by_key,
        )

        counts[status] = counts.get(status, 0) + 1
        LineageVerificationRecord.objects.update_or_create(
            source_entity_id=src_id,
            target_entity_id=dst_id,
            relationship_type=rel_type,
            transition_year=yr,
            defaults={
                "verification_status": status,
                "chronology_valid": chronology_valid,
                "has_evidence": has_evidence,
                "evidence_summary": f"{src_ref}: {expl}" if has_evidence else (src_ref or expl or ""),
                "source": resolved_source,
                "conflict_notes": " ".join(conflicts),
            },
        )
        records_out.append(
            {
                "source_entity_id": src_id,
                "source_name": e.get("src_name"),
                "target_entity_id": dst_id,
                "target_name": e.get("dst_name"),
                "relationship_type": rel_type,
                "transition_year": yr,
                "verification_status": status,
                "chronology_valid": chronology_valid,
                "has_evidence": has_evidence,
                "source_reference": src_ref,
                "conflict_notes": " ".join(conflicts),
            }
        )

    return {"records": records_out, "summary": counts}


def discover_canonical_expansion_candidates(limit: int = 15) -> list[dict]:
    """Identify high-snapshot HistoricalBoundary entities not yet in CanonicalHistoricalEntity."""
    registered = set(CanonicalHistoricalEntity.objects.values_list("primary_name", flat=True))
    registered_aliases = set(HistoricalEntityAlias.objects.values_list("alias_name", flat=True))
    excluded = registered | registered_aliases | {"Unknown Territory"}

    rows = (
        HistoricalBoundary.objects.values("entity_name")
        .annotate(
            snapshot_count=Count("id"),
            min_year=Min("start_year"),
            max_year=Max("start_year"),
            code_count=Count("iso3", distinct=True),
        )
        .order_by("-snapshot_count")[:80]
    )

    candidates = []
    for r in rows:
        name = r["entity_name"]
        if name in excluded:
            continue
        candidates.append(
            {
                "entity_name": name,
                "snapshot_count": r["snapshot_count"],
                "min_year": r["min_year"],
                "max_year": r["max_year"],
                "distinct_code_count": r["code_count"],
                "has_code_inconsistency": r["code_count"] > 1,
            }
        )
        if len(candidates) >= limit:
            break
    return candidates


def build_quality_overview() -> dict:
    """Aggregate global Historical Data Quality metrics for API and dashboard."""
    prov_map = get_source_provenance_map()
    total_records = HistoricalBoundary.objects.count()
    distinct_entities = HistoricalBoundary.objects.values("entity_name").distinct().count()
    canonical_count = CanonicalHistoricalEntity.objects.count()
    distinct_snapshot_years = HistoricalBoundary.objects.values("start_year").distinct().count()

    with connection.cursor() as cur:
        cur.execute("SELECT COUNT(*) FROM entities_historicalboundary WHERE NOT ST_IsValid(geom)")
        invalid_geom_count = int(cur.fetchone()[0] or 0)
        cur.execute(
            """
            SELECT COUNT(*) FROM (
                SELECT entity_name FROM entities_historicalboundary
                GROUP BY entity_name HAVING COUNT(DISTINCT iso3) > 1
            ) t
            """
        )
        multi_code_entities = int(cur.fetchone()[0] or 0)
        cur.execute(
            """
            SELECT COUNT(*) FROM (
                SELECT entity_name FROM entities_historicalboundary
                GROUP BY entity_name HAVING COUNT(*) < 2
            ) t
            """
        )
        insufficient_snapshot_entities = int(cur.fetchone()[0] or 0)
        cur.execute(
            """
            SELECT
                SUM(CASE WHEN start_year < 500 THEN 1 ELSE 0 END),
                SUM(CASE WHEN start_year >= 500 AND start_year < 1500 THEN 1 ELSE 0 END),
                SUM(CASE WHEN start_year >= 1500 AND start_year < 1800 THEN 1 ELSE 0 END),
                SUM(CASE WHEN start_year >= 1800 THEN 1 ELSE 0 END)
            FROM entities_historicalboundary
            """
        )
        b_ancient, b_med, b_em, b_mod = [int(x or 0) for x in cur.fetchone()]

    known_keys = set(prov_map.keys())
    verified_source_keys = {k for k, v in prov_map.items() if v.get("verification_status") == "verified"}
    covered_records = HistoricalBoundary.objects.filter(source_dataset__in=known_keys).count()
    provenance_pct = round((covered_records / total_records) * 100.0, 1) if total_records > 0 else 0.0
    canonical_pct = round((canonical_count / distinct_entities) * 100.0, 2) if distinct_entities > 0 else 0.0

    incomplete_provenance_entities = (
        HistoricalBoundary.objects.exclude(source_dataset__in=verified_source_keys)
        .values("entity_name")
        .distinct()
        .count()
    )

    from events.models import HistoricalEvent, HistoricalEventEntityLink

    ev_total = HistoricalEvent.objects.count()
    ev_src_dist = {}
    for row in HistoricalEvent.objects.values("primary_source__dataset_key").annotate(c=Count("id")):
        ev_src_dist[row["primary_source__dataset_key"] or "unattributed"] = row["c"]

    ev_ver_dist = {}
    for row in HistoricalEvent.objects.values("evidence_verification_status").annotate(c=Count("id")):
        ev_ver_dist[row["evidence_verification_status"] or "unverified"] = row["c"]

    link_dist = {}
    for row in HistoricalEventEntityLink.objects.values("association_type").annotate(c=Count("id")):
        link_dist[row["association_type"]] = row["c"]
    canon_with_events = HistoricalEventEntityLink.objects.values("entity_id").distinct().count()

    ev_periods = {
        "Ancient (<500)": HistoricalEvent.objects.filter(start_year__lt=500).count(),
        "Medieval (500-1499)": HistoricalEvent.objects.filter(start_year__gte=500, start_year__lt=1500).count(),
        "Early Modern (1500-1799)": HistoricalEvent.objects.filter(start_year__gte=1500, start_year__lt=1800).count(),
        "Modern (1800+)": HistoricalEvent.objects.filter(start_year__gte=1800).count(),
    }

    lineage_audit = audit_lineage_verification()
    candidates = discover_canonical_expansion_candidates(limit=10)

    warnings = []
    if invalid_geom_count > 0:
        warnings.append(f"{invalid_geom_count} HistoricalBoundary rows fail ST_IsValid and require ST_MakeValid.")
    if multi_code_entities > 0:
        warnings.append(f"{multi_code_entities} entities have multiple/truncated ISO3 codes across snapshots.")
    if insufficient_snapshot_entities > 0:
        warnings.append(f"{insufficient_snapshot_entities} entities have only 1 snapshot (insufficient for longitudinal comparison).")
    if canonical_pct < 5.0:
        warnings.append(f"Canonical registry covers {canonical_count} of {distinct_entities} entities ({canonical_pct}%); {len(candidates)} high-priority candidates queued.")
    if lineage_audit["summary"].get("conflicting", 0) > 0:
        warnings.append(f"{lineage_audit['summary']['conflicting']} lineage edges flagged with chronological or claim conflicts.")

    return {
        "total_boundary_records": total_records,
        "total_historical_entities": distinct_entities,
        "canonical_entity_count": canonical_count,
        "canonical_coverage_pct": canonical_pct,
        "distinct_snapshot_years": distinct_snapshot_years,
        "invalid_geometry_count": invalid_geom_count,
        "multi_code_entities_count": multi_code_entities,
        "insufficient_snapshot_entities_count": insufficient_snapshot_entities,
        "incomplete_provenance_entities_count": incomplete_provenance_entities,
        "source_provenance_coverage_pct": provenance_pct,
        "provenance_accuracy_note": (
            "100% source provenance coverage means every boundary record is traced to an ingested dataset; "
            "it does NOT mean 100% historical boundary accuracy."
        ),
        "total_historical_events": ev_total,
        "event_source_distribution": ev_src_dist,
        "event_verification_distribution": ev_ver_dist,
        "historical_period_coverage": {
            "boundaries": {
                "Ancient (<500)": b_ancient,
                "Medieval (500-1499)": b_med,
                "Early Modern (1500-1799)": b_em,
                "Modern (1800+)": b_mod,
            },
            "events": ev_periods,
        },
        "entity_event_association_coverage": {
            "total_links": sum(link_dist.values()),
            "by_association_type": link_dist,
            "canonical_entities_with_events": canon_with_events,
            "canonical_entities_total": canonical_count,
        },
        "sources": list(prov_map.values()),
        "lineage_verification_summary": lineage_audit["summary"],
        "expansion_candidates": candidates,
        "data_quality_warnings": warnings,
    }


def assess_entity_reliability(
    entity_name: str,
    requested_year: int | None = None,
    snap_policy: dict | None = None,
    canonical_meta: dict | None = None,
    lineage_graph: dict | None = None,
) -> dict:
    """
    Phase 6.1B & 6.1C: Entity-specific 5-dimension reliability assessment.
    Separately evaluates Temporal Coverage, Spatial Integrity, Source Provenance,
    Entity Identity, and Lineage Evidence without conflating availability with
    historical verification.
    """
    with connection.cursor() as cur:
        cur.execute(
            """
            SELECT start_year, iso3, source_dataset, NOT ST_IsValid(geom) AS is_invalid
            FROM entities_historicalboundary
            WHERE LOWER(entity_name) = LOWER(%s)
            ORDER BY start_year ASC
            """,
            [entity_name],
        )
        rows = cur.fetchall()

    if not rows:
        if canonical_meta is None:
            canon = CanonicalHistoricalEntity.objects.filter(primary_name__iexact=entity_name).first()
            if canon:
                canonical_meta = {
                    "canonical_id": canon.canonical_id,
                    "primary_name": canon.primary_name,
                    "classification": canon.classification,
                    "start_year": canon.start_year,
                    "end_year": canon.end_year,
                    "identity_confidence": canon.identity_confidence,
                    "verification_status": canon.verification_status,
                    "source_reference": canon.source_reference,
                }
        if lineage_graph is None and canonical_meta:
            try:
                lg = TemporalLineageGraph()
                lineage_graph = lg.get_entity_lineage(canonical_meta["canonical_id"])
                lg.close()
            except Exception:
                lineage_graph = {"predecessors": [], "successors": [], "timeline": []}

        preds = (lineage_graph or {}).get("predecessors") or []
        succs = (lineage_graph or {}).get("successors") or []
        tl_edges = (lineage_graph or {}).get("timeline") or []
        verified_edges = [e for e in tl_edges if (e.get("verification_status") or "").lower() == "verified"]

        id_status = (
            "verified"
            if canonical_meta and canonical_meta.get("verification_status") == "verified"
            else ("moderate" if canonical_meta else "unmapped")
        )
        lin_status = (
            "verified"
            if len(verified_edges) > 0
            else ("partially_verified" if (len(preds) + len(succs) + len(tl_edges)) > 0 else "unverified")
        )

        return {
            "entity_name": canonical_meta["primary_name"] if canonical_meta else entity_name,
            "available": False,
            "has_geometry": False,
            "reason": "no_historical_geometry",
            "requested_year": requested_year,
            "actual_snapshot_year": None,
            "snapshot_difference_years": None,
            "snapshot_direction": "unavailable",
            "snapshot_available": False,
            "selection_method": "no_geometry",
            "snapshot_notice": (
                f"No HistoricalBoundary geometry records exist in PostGIS for "
                f"{canonical_meta['primary_name'] if canonical_meta else entity_name}. "
                f"Map boundaries and territorial area metrics are unavailable."
            ),
            "overall_classification": "INSUFFICIENT EVIDENCE",
            "classification_rules": "No HistoricalBoundary records found for this entity.",
            "limitations_note": "Canonical entity metadata and lineage may be available, but no boundary geometry or spatial provenance exists in PostGIS.",
            "dimensions": {
                "temporal_coverage": {
                    "status": "unavailable",
                    "snapshot_count": 0,
                    "earliest_snapshot": None,
                    "latest_snapshot": None,
                },
                "spatial_integrity": {
                    "status": "unavailable",
                    "repair_required": False,
                    "invalid_snapshot_years": [],
                },
                "source_provenance": {
                    "status": "missing",
                    "sources": [],
                },
                "entity_identity": {
                    "status": id_status,
                    "canonical_id": canonical_meta.get("canonical_id") if canonical_meta else None,
                    "iso3_variants": [],
                },
                "lineage_evidence": {
                    "status": lin_status,
                    "predecessor_count": len(preds),
                    "successor_count": len(succs),
                    "verified_edge_count": len(verified_edges),
                },
            },
        }

    avail_years = sorted({r[0] for r in rows})
    iso3_variants = sorted({r[1] for r in rows if r[1]})
    datasets = sorted({r[2] for r in rows if r[2]})
    invalid_rows = [r[0] for r in rows if r[3]]

    if snap_policy is None:
        from api.views import resolve_snapshot_policy

        target_y = requested_year if requested_year is not None else avail_years[-1]
        snap_policy = resolve_snapshot_policy(avail_years, target_y)

    req_y = snap_policy.get("requested_year", requested_year)
    act_y = snap_policy.get("actual_snapshot_year")
    diff_y = snap_policy.get("snapshot_difference_years")
    direction = snap_policy.get("snapshot_direction", "unavailable")
    snap_avail = bool(snap_policy.get("snapshot_available"))

    if not snap_avail:
        approx_notice = f"No boundary snapshot is available for {req_y} (earliest recorded: {avail_years[0]})."
        temp_status = "unavailable"
    elif diff_y == 0:
        approx_notice = "Exact-year boundary snapshot available."
        temp_status = "exact"
    else:
        approx_notice = (
            f"Historical boundary approximation: You selected {req_y}, but the available boundary data is from "
            f"{act_y} ({diff_y} years {direction}). This map does not represent a verified boundary for {req_y}."
        )
        temp_status = "approximate"

    prov_map = get_source_provenance_map()
    prov_records = [prov_map[d] for d in datasets if d in prov_map]
    traceable_prov = len(prov_records) > 0
    if not traceable_prov:
        prov_status = "missing"
    elif any(p["verification_status"] == "verified" for p in prov_records):
        prov_status = "verified"
    else:
        prov_status = "partially_verified"

    repair_required = len(invalid_rows) > 0
    spatial_status = "repaired_required" if repair_required else "valid"

    if canonical_meta is None:
        canon = CanonicalHistoricalEntity.objects.filter(primary_name__iexact=entity_name).first()
        if canon:
            canonical_meta = {
                "canonical_id": canon.canonical_id,
                "identity_confidence": canon.identity_confidence,
                "aliases": list(canon.aliases.values("alias_name", "dataset_code")),
            }

    canon_mapped = canonical_meta is not None
    ident_consistent = len(iso3_variants) <= 1
    if canon_mapped and ident_consistent:
        id_status = "verified"
    elif canon_mapped or ident_consistent:
        id_status = "moderate"
    else:
        id_status = "unmapped"

    if lineage_graph is None:
        lg = TemporalLineageGraph()
        lineage_graph = lg.get_entity_lineage(
            canonical_meta["canonical_id"] if canonical_meta else entity_name
        )
        lg.close()

    preds = lineage_graph.get("predecessors", []) if lineage_graph else []
    succs = lineage_graph.get("successors", []) if lineage_graph else []
    edges = lineage_graph.get("timeline", []) if lineage_graph else []
    verified_edges = [e for e in edges if (e.get("verification_status") or "").lower() == "verified"]
    has_citations = any(bool(e.get("source_reference")) for e in edges)
    if verified_edges and has_citations:
        lin_status = "verified"
    elif edges:
        lin_status = "partial"
    else:
        lin_status = "none_recorded"

    # Transparent Overall Classification Rules (never conflates geometry validity with historical truth)
    if not snap_avail or not traceable_prov:
        overall = "INSUFFICIENT EVIDENCE"
        rule_desc = "Missing snapshot coverage for the requested year or missing traceable source provenance."
    elif repair_required or not canon_mapped or (diff_y is not None and diff_y > 150) or lin_status == "none_recorded":
        overall = "LIMITED DATA"
        rule_desc = "Technical geometry repair required, unmapped canonical identity, >150y snapshot gap, or no lineage citations."
    elif temp_status == "approximate" or prov_status != "verified" or not ident_consistent:
        overall = "MODERATE CONFIDENCE"
        rule_desc = "Traceable source and canonical identity, but uses a preceding snapshot approximation, multi-code identifier, or partially verified source."
    else:
        overall = "HIGH CONFIDENCE"
        rule_desc = "Exact-year snapshot, valid PostGIS geometry, verified source provenance, consistent canonical identity, and cited lineage."

    return {
        "entity_name": entity_name,
        "available": True,
        "requested_year": req_y,
        "actual_snapshot_year": act_y,
        "snapshot_difference_years": diff_y,
        "snapshot_direction": direction,
        "snapshot_available": snap_avail,
        "selection_method": snap_policy.get("selection_method"),
        "snapshot_notice": approx_notice,
        "overall_classification": overall,
        "classification_rules": rule_desc,
        "limitations_note": "Technical geometry validity and source attribution do not independently guarantee historical boundary precision.",
        "dimensions": {
            "temporal_coverage": {
                "status": temp_status,
                "available_years": avail_years,
                "earliest_snapshot": avail_years[0],
                "latest_snapshot": avail_years[-1],
                "snapshot_count": len(avail_years),
                "requested_year": req_y,
                "actual_snapshot_year": act_y,
                "snapshot_difference_years": diff_y,
                "snapshot_direction": direction,
                "selection_method": snap_policy.get("selection_method"),
            },
            "spatial_integrity": {
                "status": spatial_status,
                "st_is_valid": not repair_required,
                "repair_required": repair_required,
                "invalid_snapshot_years": invalid_rows,
                "usable_for_calculations": True,
            },
            "source_provenance": {
                "status": prov_status,
                "traceable_provenance": traceable_prov,
                "sources": prov_records,
            },
            "entity_identity": {
                "status": id_status,
                "canonical_mapped": canon_mapped,
                "canonical_id": canonical_meta.get("canonical_id") if canonical_meta else None,
                "matched_aliases": [
                    a.get("dataset_code") or a.get("alias_name")
                    for a in (canonical_meta.get("aliases") or [])
                ] if canonical_meta else [],
                "iso3_variants": iso3_variants,
                "identifier_consistent": ident_consistent,
                "matching_confidence": canonical_meta.get("identity_confidence") if canonical_meta else "unregistered",
            },
            "lineage_evidence": {
                "status": lin_status,
                "predecessor_count": len(preds),
                "successor_count": len(succs),
                "verified_edge_count": len(verified_edges),
                "has_citations": has_citations,
            },
        },
    }


def get_quality_drilldown_records(metric: str, page: int = 1, page_size: int = 15, query: str = "") -> dict:
    """
    Phase 6.1D: Paginated drill-down records for the interactive Historical Data Quality dashboard.
    """
    page = max(1, page)
    page_size = min(50, max(1, page_size))
    offset = (page - 1) * page_size
    q = (query or "").strip()

    if metric == "invalid_geometries":
        with connection.cursor() as cur:
            where = "WHERE NOT ST_IsValid(geom)" + (" AND LOWER(entity_name) LIKE LOWER(%s)" if q else "")
            params = [f"%{q}%"] if q else []
            cur.execute(f"SELECT COUNT(*) FROM entities_historicalboundary {where}", params)
            total = int(cur.fetchone()[0] or 0)
            cur.execute(
                f"""
                SELECT id, entity_name, iso3, start_year, source_dataset, ST_IsValidReason(geom)
                FROM entities_historicalboundary
                {where}
                ORDER BY entity_name, start_year
                LIMIT %s OFFSET %s
                """,
                params + [page_size, offset],
            )
            items = [
                {
                    "id": r[0],
                    "entity_name": r[1],
                    "iso3": r[2],
                    "start_year": r[3],
                    "source_dataset": r[4],
                    "reason": r[5],
                }
                for r in cur.fetchall()
            ]
        return {"metric": metric, "total": total, "page": page, "page_size": page_size, "results": items}

    if metric == "multi_code_entities":
        with connection.cursor() as cur:
            having = "HAVING COUNT(DISTINCT iso3) > 1"
            where = "WHERE LOWER(entity_name) LIKE LOWER(%s)" if q else ""
            params = [f"%{q}%"] if q else []
            cur.execute(
                f"SELECT COUNT(*) FROM (SELECT entity_name FROM entities_historicalboundary {where} GROUP BY entity_name {having}) t",
                params,
            )
            total = int(cur.fetchone()[0] or 0)
            cur.execute(
                f"""
                SELECT entity_name, ARRAY_AGG(DISTINCT iso3 ORDER BY iso3), COUNT(*)
                FROM entities_historicalboundary
                {where}
                GROUP BY entity_name
                {having}
                ORDER BY COUNT(*) DESC, entity_name
                LIMIT %s OFFSET %s
                """,
                params + [page_size, offset],
            )
            items = [
                {"entity_name": r[0], "iso3_variants": r[1], "snapshot_count": r[2]}
                for r in cur.fetchall()
            ]
        return {"metric": metric, "total": total, "page": page, "page_size": page_size, "results": items}

    if metric == "canonical_registry":
        qs = CanonicalHistoricalEntity.objects.prefetch_related("aliases").all()
        if q:
            qs = qs.filter(primary_name__icontains=q)
        total_mapped = qs.count()
        mapped = [
            {
                "canonical_id": c.canonical_id,
                "primary_name": c.primary_name,
                "classification": c.classification,
                "verification_status": c.verification_status,
                "alias_count": c.aliases.count(),
                "status": "mapped",
            }
            for c in qs[offset : offset + page_size]
        ]
        unmapped = discover_canonical_expansion_candidates(limit=10)
        return {
            "metric": metric,
            "total": total_mapped,
            "page": page,
            "page_size": page_size,
            "results": mapped,
            "unmapped_candidates": unmapped,
        }

    if metric == "boundary_snapshots":
        with connection.cursor() as cur:
            where = "WHERE LOWER(entity_name) LIKE LOWER(%s)" if q else ""
            params = [f"%{q}%"] if q else []
            cur.execute(f"SELECT COUNT(DISTINCT entity_name) FROM entities_historicalboundary {where}", params)
            total = int(cur.fetchone()[0] or 0)
            cur.execute(
                f"""
                SELECT entity_name, COUNT(*), MIN(start_year), MAX(start_year)
                FROM entities_historicalboundary
                {where}
                GROUP BY entity_name
                ORDER BY COUNT(*) DESC, entity_name
                LIMIT %s OFFSET %s
                """,
                params + [page_size, offset],
            )
            items = [
                {"entity_name": r[0], "snapshot_count": r[1], "min_year": r[2], "max_year": r[3]}
                for r in cur.fetchall()
            ]
        return {"metric": metric, "total": total, "page": page, "page_size": page_size, "results": items}

    if metric == "lineage_verified":
        audit = audit_lineage_verification()
        recs = audit["records"]
        if q:
            ql = q.lower()
            recs = [r for r in recs if ql in (r.get("source_name") or "").lower() or ql in (r.get("target_name") or "").lower()]
        total = len(recs)
        return {"metric": metric, "total": total, "page": page, "page_size": page_size, "results": recs[offset : offset + page_size]}

    if metric == "provenance_coverage":
        prov_map = get_source_provenance_map()
        rows = list(HistoricalBoundary.objects.values("source_dataset").annotate(record_count=Count("id")).order_by("-record_count"))
        items = [
            {
                "source_dataset": r["source_dataset"],
                "record_count": r["record_count"],
                "provenance": prov_map.get(r["source_dataset"]),
            }
            for r in rows
        ]
        return {"metric": metric, "total": len(items), "page": 1, "page_size": len(items), "results": items}

    return {"error": f"Unknown metric '{metric}'."}
