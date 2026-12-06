from __future__ import annotations

from collections import Counter
from django.db.models import Q

from entities.data_quality import get_source_provenance_map
from entities.gis_models import HistoricalBoundary
from entities.models import (
    CanonicalHistoricalEntity,
    HistoricalEntityAlias,
    LineageVerificationRecord,
)
from events.models import HistoricalEventEntityLink
from linking.lineage_graph import TemporalLineageGraph


CLASSIFICATIONS = (
    "VERIFIED",
    "PARTIALLY_VERIFIED",
    "UNVERIFIED",
    "CONFLICTING",
    "ANACHRONISTIC",
    "MISSING_DATA",
)

PRIORITY_TRANSITIONS = [
    {
        "transition_id": "TRANS_SOUTH_ASIA_1947_1956",
        "title": "British Raj -> Dominions -> Republic of India & Islamic Republic of Pakistan",
        "canonical_ids": [
            "ENT_MUGHAL_EMPIRE",
            "ENT_BRITISH_EIC",
            "ENT_BRITISH_RAJ",
            "ENT_DOMINION_OF_INDIA",
            "ENT_DOMINION_OF_PAKISTAN",
            "ENT_INDIA",
            "ENT_PAKISTAN",
        ],
        "expected_milestones": [1858, 1947, 1950, 1956],
        "notes": "Requires intermediate Dominion entities (1947-1950 / 1947-1956) and pre-establishment geometry protection for India (1950+) and Pakistan (1956+).",
    },
    {
        "transition_id": "TRANS_USSR_1917_1991",
        "title": "Russian Empire -> Soviet Union -> Russia & Successor Republics",
        "canonical_ids": [
            "ENT_TSARDOM_OF_MUSCOVY",
            "ENT_RUSSIAN_EMPIRE",
            "ENT_SOVIET_UNION",
        ],
        "unmapped_boundary_terms": ["USSR", "Soviet", "Russia"],
        "expected_milestones": [1917, 1922, 1991],
        "notes": "Checks whether Soviet Union (1922-1991) has mapped boundary snapshots and valid lineage transitions.",
    },
    {
        "transition_id": "TRANS_OTTOMAN_1920_1923",
        "title": "Ottoman Empire -> Ottoman Sultanate -> Republic of Turkey & Successor States",
        "canonical_ids": [
            "ENT_OTTOMAN_EMPIRE",
            "ENT_OTTOMAN_SULTANATE",
        ],
        "unmapped_boundary_terms": ["Turkey"],
        "expected_milestones": [1920, 1922, 1923],
        "notes": "Checks late-Ottoman dissolution (1920-1922) and Treaty of Lausanne (1923) linkage.",
    },
    {
        "transition_id": "TRANS_MUGHAL_EIC_1757_1858",
        "title": "Mughal Empire -> Regional Powers / British EIC -> British Raj",
        "canonical_ids": [
            "ENT_MUGHAL_EMPIRE",
            "ENT_BRITISH_EIC",
            "ENT_BRITISH_RAJ",
        ],
        "expected_milestones": [1757, 1857, 1858],
        "notes": "Verifies Mughal dissolution (1857), British EIC dissolution (1858), and British Raj establishment (1858).",
    },
    {
        "transition_id": "TRANS_AUSTRO_HUNGARIAN_1918",
        "title": "Austro-Hungarian Empire -> Austria, Hungary & Successor States",
        "canonical_ids": [],
        "unmapped_boundary_terms": ["Austria", "Austrian", "Hungary"],
        "expected_milestones": [1867, 1918, 1920],
        "notes": "Checks canonical registry coverage for Austrian Empire / Austria-Hungary / Kingdom of Hungary.",
    },
    {
        "transition_id": "TRANS_YUGOSLAVIA_1991_1992",
        "title": "Yugoslavia -> Successor States",
        "canonical_ids": [],
        "unmapped_boundary_terms": ["Yugoslavia"],
        "expected_milestones": [1918, 1945, 1991, 1992],
        "notes": "Checks canonical registry and lineage coverage for Yugoslavia and post-1991 breakup.",
    },
    {
        "transition_id": "TRANS_BRITISH_COLONIAL_DECOLONIZATION",
        "title": "British Colonial Territories -> Independent States",
        "canonical_ids": [
            "ENT_UNITED_KINGDOM",
            "ENT_BRITISH_RAJ",
            "ENT_DOMINION_OF_INDIA",
            "ENT_DOMINION_OF_PAKISTAN",
        ],
        "expected_milestones": [1707, 1947, 1950, 1956],
        "notes": "Checks UK lineage connections and colonial-to-dominion-to-republic transitions.",
    },
    {
        "transition_id": "TRANS_GERMANY_1871_1990",
        "title": "German Empire / Nazi Germany -> Post-War German States",
        "canonical_ids": ["ENT_HOLY_ROMAN_EMPIRE"],
        "unmapped_boundary_terms": ["German", "Prussia", "Germany"],
        "expected_milestones": [1806, 1871, 1918, 1933, 1945, 1949, 1990],
        "notes": "Checks canonical registry coverage for German Empire, Weimar/Nazi Germany, and post-war German states.",
    },
    {
        "transition_id": "TRANS_CZECHOSLOVAKIA_1993",
        "title": "Czechoslovakia -> Czech Republic & Slovakia",
        "canonical_ids": [],
        "unmapped_boundary_terms": ["Czechoslovakia"],
        "expected_milestones": [1918, 1938, 1945, 1993],
        "notes": "Checks canonical registry and lineage coverage for Czechoslovakia and 1993 dissolution.",
    },
]


NON_SOVEREIGN_LABEL_CLASSIFICATIONS = {
    "germany (france)": "occupation_zone",
    "germany (soviet)": "occupation_zone",
    "germany (uk)": "occupation_zone",
    "germany (usa)": "occupation_zone",
    "korea (ussr)": "occupation_zone",
    "austrian netherlands": "colonial_or_administrative_territory",
    "milano (austria)": "colonial_or_administrative_territory",
    "german e. africa (tanganyika)": "colonial_or_administrative_territory",
    "german south-west africa": "colonial_or_administrative_territory",
    "east prussia": "subnational_or_ethnographic_label",
    "prussians": "subnational_or_ethnographic_label",
    "germanic tribes": "subnational_or_ethnographic_label",
    "south russia": "subnational_or_ethnographic_label",
    "white russia": "subnational_or_ethnographic_label",
}


def _fetch_neo4j_lineage_map() -> tuple[dict[str, list[dict]], bool]:
    """
    Query Neo4j for political lineage edges (excluding HistoricalEvent edges)
    keyed by canonical_id / name. Uses `r.year`.
    """
    edge_map: dict[str, list[dict]] = {}
    graph = TemporalLineageGraph()
    driver = graph.connect()
    if not driver:
        return edge_map, False
    try:
        with driver.session() as session:
            result = session.run(
                """
                MATCH (a)-[r]->(b)
                WHERE NOT a:HistoricalEvent AND NOT b:HistoricalEvent
                RETURN labels(a) AS src_labels,
                       coalesce(a.entity_id, a.iso3, a.name) AS src_id,
                       coalesce(a.name, a.iso3, a.entity_id) AS src_name,
                       type(r) AS rel_type,
                       r.year AS transition_year,
                       r.event_name AS event_name,
                       labels(b) AS dst_labels,
                       coalesce(b.entity_id, b.iso3, b.name) AS dst_id,
                       coalesce(b.name, b.iso3, b.entity_id) AS dst_name
                """
            )
            for rec in result:
                item = {
                    "src_id": rec["src_id"],
                    "src_name": rec["src_name"],
                    "rel_type": rec["rel_type"],
                    "transition_year": rec["transition_year"],
                    "event_name": rec["event_name"],
                    "dst_id": rec["dst_id"],
                    "dst_name": rec["dst_name"],
                }
                for key in (rec["src_id"], rec["src_name"], rec["dst_id"], rec["dst_name"]):
                    if key:
                        edge_map.setdefault(str(key), []).append(item)
        return edge_map, True
    finally:
        graph.close()


CODE_COLLISION_GUARDED_ENTITIES = frozenset({
    "ENT_RUSSIA",
    "ENT_TSARDOM_OF_MUSCOVY",
    "ENT_MONGOL_EMPIRE",
    "ENT_AINU",
    "ENT_ETHIOPIA",
})


def match_canonical_entity_boundaries(
    entity: CanonicalHistoricalEntity,
    aliases: list[HistoricalEntityAlias],
):
    """
    Build a Q filter matching HistoricalBoundary rows for a canonical entity.
    Phase 8.4B1 safeguard: for the 5 code-collision-guarded entities
    (RUS/RUSSIA, MUSCOVY, MONGOLS, AINU, X_ETHIOPIA/ETHIOPIA), code-only matching
    must not override contradictory source labels.
    """
    names = {entity.primary_name}
    codes = set()
    for alias in aliases:
        if alias.alias_name:
            names.add(alias.alias_name)
        if alias.dataset_code:
            codes.add(alias.dataset_code)

    q = Q()
    for name in names:
        q |= Q(entity_name__iexact=name)
    if entity.canonical_id not in CODE_COLLISION_GUARDED_ENTITIES:
        for code in codes:
            q |= Q(iso3__iexact=code)
    return HistoricalBoundary.objects.filter(q)


def _entity_boundary_queryset(entity: CanonicalHistoricalEntity, aliases: list[HistoricalEntityAlias]):
    """Backward-compatible wrapper around match_canonical_entity_boundaries."""
    return match_canonical_entity_boundaries(entity, aliases)


def _find_unmapped_boundary_labels(terms: list[str], known_names_lower: set[str]) -> list[dict]:
    if not terms:
        return []
    q = Q()
    for term in terms:
        q |= Q(entity_name__icontains=term)
    rows = (
        HistoricalBoundary.objects.filter(q)
        .values("entity_name", "iso3", "source_dataset")
        .distinct()
    )
    unmapped = []
    seen = set()
    for row in rows:
        ename = row["entity_name"]
        if ename.lower() not in known_names_lower and ename not in seen:
            seen.add(ename)
            snaps = sorted(
                HistoricalBoundary.objects.filter(entity_name=ename)
                .values_list("start_year", flat=True)
                .distinct()
            )
            unmapped.append(
                {
                    "entity_name": ename,
                    "iso3": row["iso3"],
                    "source_dataset": row["source_dataset"],
                    "snapshot_years": snaps,
                    "label_classification": NON_SOVEREIGN_LABEL_CLASSIFICATIONS.get(
                        ename.lower(), "unmapped_sovereign_candidate"
                    ),
                }
            )
    return unmapped


def build_global_continuity_audit() -> dict:
    """
    Phase 8.2 Global Historical Entity & Territorial Continuity Audit.
    Read-only diagnostic across all CanonicalHistoricalEntity records,
    HistoricalBoundary snapshots, Neo4j lineage edges, and HistoricalEvents.
    """
    provenance_map = get_source_provenance_map()
    entities = list(CanonicalHistoricalEntity.objects.all().order_by("primary_name"))
    aliases_by_entity: dict[int, list[HistoricalEntityAlias]] = {}
    known_names_lower: set[str] = set()

    for entity in entities:
        known_names_lower.add(entity.primary_name.lower())
    for alias in HistoricalEntityAlias.objects.select_related("entity").all():
        aliases_by_entity.setdefault(alias.entity_id, []).append(alias)
        if alias.alias_name:
            known_names_lower.add(alias.alias_name.lower())

    lineage_map, neo4j_connected = _fetch_neo4j_lineage_map()
    lineage_verifications = {
        (v.source_entity_id, v.target_entity_id): v.verification_status
        for v in LineageVerificationRecord.objects.all()
    }

    findings: list[dict] = []
    entity_summaries: list[dict] = []
    classification_counts: Counter = Counter()
    severity_counts: Counter = Counter()

    pre_establishment_count = 0
    post_dissolution_count = 0
    anachronistic_record_count = 0
    missing_lineage_count = 0
    unverified_transition_count = 0
    missing_snapshot_count = 0
    valid_date_range_count = 0

    finding_seq = 0

    def add_finding(
        *,
        entity_id: str,
        entity_name: str,
        finding_type: str,
        classification: str,
        severity: str,
        summary: str,
        evidence: str,
        details: dict | None = None,
    ):
        nonlocal finding_seq
        finding_seq += 1
        classification_counts[classification] += 1
        severity_counts[severity] += 1
        findings.append(
            {
                "id": f"AUDIT-{finding_seq:04d}",
                "entity_id": entity_id,
                "entity_name": entity_name,
                "finding_type": finding_type,
                "classification": classification,
                "severity": severity,
                "summary": summary,
                "evidence": evidence,
                "details": details or {},
            }
        )

    for entity in entities:
        aliases = aliases_by_entity.get(entity.id, [])
        date_range_valid = entity.start_year is not None and (
            entity.end_year is None or entity.end_year >= entity.start_year
        )
        if date_range_valid:
            valid_date_range_count += 1
        else:
            add_finding(
                entity_id=entity.canonical_id,
                entity_name=entity.primary_name,
                finding_type="invalid_date_range",
                classification="CONFLICTING",
                severity="confirmed",
                summary=f"{entity.primary_name} has invalid canonical existence dates ({entity.start_year}..{entity.end_year}).",
                evidence="CanonicalHistoricalEntity start_year/end_year validation.",
                details={"start_year": entity.start_year, "end_year": entity.end_year},
            )

        boundaries = list(
            _entity_boundary_queryset(entity, aliases).values(
                "id", "entity_name", "iso3", "start_year", "end_year", "source_dataset"
            )
        )
        snap_years = sorted({b["start_year"] for b in boundaries})
        pre_years = sorted(
            {b["start_year"] for b in boundaries if entity.start_year is not None and b["start_year"] < entity.start_year}
        )
        post_years = sorted(
            {b["start_year"] for b in boundaries if entity.end_year is not None and b["start_year"] > entity.end_year}
        )
        valid_years = [y for y in snap_years if y not in pre_years and y not in post_years]

        if pre_years:
            pre_establishment_count += len(pre_years)
            anachronistic_record_count += len(pre_years)
            add_finding(
                entity_id=entity.canonical_id,
                entity_name=entity.primary_name,
                finding_type="pre_establishment_snapshot",
                classification="ANACHRONISTIC",
                severity="confirmed",
                summary=f"{entity.primary_name} ({entity.start_year}..{entity.end_year or 'present'}) has {len(pre_years)} pre-establishment boundary snapshot(s): {pre_years}.",
                evidence="HistoricalBoundary records match canonical name/alias prior to canonical start_year; runtime policy blocks rendering them.",
                details={"pre_establishment_years": pre_years, "canonical_start_year": entity.start_year},
            )

        if post_years:
            post_dissolution_count += len(post_years)
            anachronistic_record_count += len(post_years)
            add_finding(
                entity_id=entity.canonical_id,
                entity_name=entity.primary_name,
                finding_type="post_dissolution_snapshot",
                classification="ANACHRONISTIC",
                severity="confirmed",
                summary=f"{entity.primary_name} ({entity.start_year}..{entity.end_year}) has {len(post_years)} post-dissolution boundary snapshot(s): {post_years}.",
                evidence="HistoricalBoundary records appear after canonical end_year; runtime policy prevents post-dissolution leakage.",
                details={"post_dissolution_years": post_years, "canonical_end_year": entity.end_year},
            )

        if not valid_years:
            missing_snapshot_count += 1
            add_finding(
                entity_id=entity.canonical_id,
                entity_name=entity.primary_name,
                finding_type="missing_historical_snapshots",
                classification="MISSING_DATA",
                severity="confirmed",
                summary=f"{entity.primary_name} ({entity.start_year}..{entity.end_year or 'present'}) has 0 valid HistoricalBoundary snapshots.",
                evidence="No boundary geometry falls within canonical validity period.",
                details={"raw_snapshot_years": snap_years},
            )

        # Lineage audit
        edges = lineage_map.get(entity.canonical_id) or lineage_map.get(entity.primary_name) or []
        unique_edges = []
        seen_edge_keys = set()
        for e in edges:
            ek = (e["src_id"], e["rel_type"], e["dst_id"], e["transition_year"])
            if ek not in seen_edge_keys:
                seen_edge_keys.add(ek)
                unique_edges.append(e)

        if neo4j_connected and not unique_edges:
            missing_lineage_count += 1
            add_finding(
                entity_id=entity.canonical_id,
                entity_name=entity.primary_name,
                finding_type="missing_lineage_relationship",
                classification="MISSING_DATA",
                severity="suspected",
                summary=f"{entity.primary_name} has no Neo4j political lineage edges.",
                evidence="Neo4j TemporalLineageGraph returned 0 incoming or outgoing transition edges.",
                details={"canonical_id": entity.canonical_id},
            )
        else:
            for edge in unique_edges:
                ty = edge.get("transition_year")
                if ty is None:
                    unverified_transition_count += 1
                    add_finding(
                        entity_id=entity.canonical_id,
                        entity_name=entity.primary_name,
                        finding_type="unverified_transition",
                        classification="UNVERIFIED",
                        severity="suspected",
                        summary=f"Lineage edge {edge['src_name']} -[{edge['rel_type']}]-> {edge['dst_name']} lacks a transition year.",
                        evidence="Neo4j edge missing `r.year` metadata.",
                        details=edge,
                    )
                else:
                    if (
                        (entity.start_year is not None and ty < entity.start_year)
                        or (entity.end_year is not None and ty > entity.end_year)
                    ):
                        # Only flag if this entity is the source/target and transition falls strictly outside its bounds by > 1 year
                        gap = (entity.start_year - ty) if (entity.start_year is not None and ty < entity.start_year) else (ty - entity.end_year)
                        if gap > 1:
                            unverified_transition_count += 1
                            add_finding(
                                entity_id=entity.canonical_id,
                                entity_name=entity.primary_name,
                                finding_type="lineage_date_mismatch",
                                classification="CONFLICTING",
                                severity="suspected",
                                summary=f"Lineage edge {edge['src_name']} -[{edge['rel_type']} ({ty})]-> {edge['dst_name']} falls outside {entity.primary_name} bounds ({entity.start_year}..{entity.end_year or 'present'}).",
                                evidence="Neo4j `r.year` compared against CanonicalHistoricalEntity existence period.",
                                details=edge,
                            )

                v_status = lineage_verifications.get((edge["src_id"], edge["dst_id"]))
                if v_status in ("unverified", "disputed"):
                    unverified_transition_count += 1
                    add_finding(
                        entity_id=entity.canonical_id,
                        entity_name=entity.primary_name,
                        finding_type="unverified_transition",
                        classification="UNVERIFIED" if v_status == "unverified" else "CONFLICTING",
                        severity="suspected",
                        summary=f"Lineage transition {edge['src_name']} -> {edge['dst_name']} has verification status '{v_status}'.",
                        evidence="LineageVerificationRecord status audit.",
                        details={"verification_status": v_status, **edge},
                    )

        # Event date conflicts
        event_links = list(
            HistoricalEventEntityLink.objects.filter(entity=entity).select_related("event", "event__primary_source")
        )
        for link in event_links:
            ev = link.event
            out_of_bounds = (
                (entity.start_year is not None and ev.start_year < entity.start_year)
                or (entity.end_year is not None and ev.start_year > entity.end_year)
            )
            if out_of_bounds:
                if link.association_type == "directly_documented":
                    add_finding(
                        entity_id=entity.canonical_id,
                        entity_name=entity.primary_name,
                        finding_type="event_date_conflict",
                        classification="CONFLICTING",
                        severity="suspected",
                        summary=f"Directly documented event '{ev.name}' ({ev.start_year}) falls outside {entity.primary_name} ({entity.start_year}..{entity.end_year or 'present'}).",
                        evidence="HistoricalEvent.start_year vs CanonicalHistoricalEntity date bounds; may represent a founding/dissolution precursor.",
                        details={
                            "event_code": ev.event_code,
                            "event_year": ev.start_year,
                            "association_type": link.association_type,
                            "relationship_type": link.relationship_type,
                        },
                    )
                else:
                    add_finding(
                        entity_id=entity.canonical_id,
                        entity_name=entity.primary_name,
                        finding_type="indirect_event_correlation",
                        classification="PARTIALLY_VERIFIED",
                        severity="suspected",
                        summary=f"Indirect ({link.association_type}) event '{ev.name}' ({ev.start_year}) linked to {entity.primary_name} ({entity.start_year}..{entity.end_year or 'present'}).",
                        evidence="Preserved as non-direct correlation rather than direct participation.",
                        details={
                            "event_code": ev.event_code,
                            "event_year": ev.start_year,
                            "association_type": link.association_type,
                        },
                    )

        # Determine overall entity audit status
        entity_findings = [f for f in findings if f["entity_id"] == entity.canonical_id]
        if any(f["classification"] == "ANACHRONISTIC" for f in entity_findings):
            entity_status = "ANACHRONISTIC"
        elif any(f["classification"] == "CONFLICTING" for f in entity_findings):
            entity_status = "CONFLICTING"
        elif any(f["classification"] == "MISSING_DATA" for f in entity_findings):
            entity_status = "MISSING_DATA"
        elif entity.verification_status == "verified" and not entity_findings:
            entity_status = "VERIFIED"
        elif entity.verification_status == "disputed":
            entity_status = "CONFLICTING"
        else:
            entity_status = "PARTIALLY_VERIFIED" if entity.verification_status == "provisional" or entity_findings else "VERIFIED"

        dataset_keys = sorted({b["source_dataset"] for b in boundaries})
        entity_summaries.append(
            {
                "canonical_id": entity.canonical_id,
                "primary_name": entity.primary_name,
                "classification": entity.classification,
                "start_year": entity.start_year,
                "end_year": entity.end_year,
                "verification_status": entity.verification_status,
                "identity_confidence": entity.identity_confidence,
                "audit_classification": entity_status,
                "raw_snapshot_count": len(snap_years),
                "valid_snapshot_count": len(valid_years),
                "pre_establishment_years": pre_years,
                "post_dissolution_years": post_years,
                "lineage_edge_count": len(unique_edges),
                "event_link_count": len(event_links),
                "source_datasets": dataset_keys,
                "finding_count": len(entity_findings),
            }
        )

    # Priority Transitions Audit
    entity_by_id = {e["canonical_id"]: e for e in entity_summaries}
    priority_transition_results = []
    seen_unmapped_names: set[str] = set()
    unmapped_sovereign_labels: set[str] = set()
    non_sovereign_labels: set[str] = set()

    for trans in PRIORITY_TRANSITIONS:
        involved = [entity_by_id[cid] for cid in trans["canonical_ids"] if cid in entity_by_id]
        unmapped = _find_unmapped_boundary_labels(trans.get("unmapped_boundary_terms", []), known_names_lower)
        trans_findings = [f for f in findings if f["entity_id"] in trans["canonical_ids"]]
        sovereign_unmapped = []
        for item in unmapped:
            l_cls = item.get("label_classification", "unmapped_sovereign_candidate")
            if l_cls != "unmapped_sovereign_candidate":
                non_sovereign_labels.add(item["entity_name"])
                continue
            sovereign_unmapped.append(item)
            unmapped_sovereign_labels.add(item["entity_name"])
            if item["entity_name"] not in seen_unmapped_names:
                seen_unmapped_names.add(item["entity_name"])
                add_finding(
                    entity_id="UNMAPPED",
                    entity_name=item["entity_name"],
                    finding_type="unmapped_priority_polity",
                    classification="MISSING_DATA",
                    severity="suspected",
                    summary=f"Priority transition polity '{item['entity_name']}' ({item['iso3']}) exists in HistoricalBoundary ({len(item['snapshot_years'])} snapshots) without a CanonicalHistoricalEntity entry.",
                    evidence=f"Matched during priority transition audit '{trans['title']}'.",
                    details={"transition_id": trans["transition_id"], **item},
                )

        if any(f["classification"] in ("ANACHRONISTIC", "CONFLICTING") for f in trans_findings):
            t_status = "CONFLICTING" if any(f["classification"] == "CONFLICTING" for f in trans_findings) else "ANACHRONISTIC"
        elif sovereign_unmapped or any(f["classification"] == "MISSING_DATA" for f in trans_findings):
            t_status = "MISSING_DATA"
        elif involved:
            t_status = "VERIFIED"
        else:
            t_status = "UNVERIFIED"

        priority_transition_results.append(
            {
                "transition_id": trans["transition_id"],
                "title": trans["title"],
                "expected_milestones": trans["expected_milestones"],
                "notes": trans["notes"],
                "audit_classification": t_status,
                "canonical_entities": [
                    {
                        "canonical_id": e["canonical_id"],
                        "primary_name": e["primary_name"],
                        "start_year": e["start_year"],
                        "end_year": e["end_year"],
                        "valid_snapshot_count": e["valid_snapshot_count"],
                        "audit_classification": e["audit_classification"],
                    }
                    for e in involved
                ],
                "unmapped_boundary_polities": unmapped,
                "finding_count": len(trans_findings) + len(sovereign_unmapped),
            }
        )

    verified_sources = sum(1 for s in provenance_map.values() if s["verification_status"] == "verified")
    total_sources = len(provenance_map)
    evidence_supported_dates_count = sum(
        1 for e in entities
        if e.start_year is not None
        and (e.end_year is None or e.end_year >= e.start_year)
        and e.verification_status == "verified"
    )
    mapped_boundary_records = sum(e["valid_snapshot_count"] for e in entity_summaries)
    affected_entities_count = len({
        f["entity_id"] if f["entity_id"] != "UNMAPPED" else f"UNMAPPED:{f['entity_name']}"
        for f in findings
    })
    affected_records_count = (
        anachronistic_record_count
        + len(unmapped_sovereign_labels)
        + sum(
            1 for f in findings
            if f["finding_type"] in (
                "event_date_conflict",
                "indirect_event_correlation",
                "lineage_date_mismatch",
                "unverified_transition",
                "missing_historical_snapshots",
                "missing_lineage_relationship",
                "invalid_date_range",
            )
        )
    )

    from entities.geometry_diagnostics import build_geometry_diagnostics

    geometry_diagnostics = build_geometry_diagnostics(match_canonical_entity_boundaries)

    return {
        "total_entities_audited": len(entities),
        "entities_with_valid_date_ranges": valid_date_range_count,
        "entities_with_populated_date_ranges": valid_date_range_count,
        "entities_with_evidence_supported_date_ranges": evidence_supported_dates_count,
        "neo4j_connected": neo4j_connected,
        "summary": {
            "classifications": {c: classification_counts.get(c, 0) for c in CLASSIFICATIONS},
            "severity": {
                "confirmed": severity_counts.get("confirmed", 0),
                "suspected": severity_counts.get("suspected", 0),
            },
            "total_findings": len(findings),
            "counts": {
                "findings": len(findings),
                "affected_records": affected_records_count,
                "affected_entities": affected_entities_count,
            },
            "mapped_boundary_records": mapped_boundary_records,
            "unmapped_polity_labels_count": len(unmapped_sovereign_labels),
            "non_sovereign_labels_count": len(non_sovereign_labels),
            "unresolved_boundary_attribution_count": anachronistic_record_count + len(unmapped_sovereign_labels),
            "pre_establishment_snapshots": pre_establishment_count,
            "post_dissolution_snapshots": post_dissolution_count,
            "anachronistic_records": anachronistic_record_count,
            "missing_lineage_relationships": missing_lineage_count,
            "unverified_transitions": unverified_transition_count,
            "unverified_lineage_relationships": unverified_transition_count,
            "missing_historical_transitions": missing_lineage_count,
            "missing_historical_snapshots": missing_snapshot_count,
            "geometry_warning_counts": geometry_diagnostics["counts"],
            "source_verification_coverage": {
                "verified_sources": verified_sources,
                "total_sources": total_sources,
                "coverage_pct": round((verified_sources / total_sources) * 100, 1) if total_sources else 0.0,
            },
        },
        "geometry_diagnostics": geometry_diagnostics,
        "priority_transitions": priority_transition_results,
        "findings": findings,
        "entities": entity_summaries,
    }
