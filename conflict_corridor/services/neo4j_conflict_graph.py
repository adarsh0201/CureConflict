"""
Stage D — Scoped Neo4j Conflict Knowledge Graph Service.

Strict Isolation Guarantees:
- Uses ONLY dedicated investigation labels:
    :Investigation, :ConflictActor, :ConflictEvent, :InvestigationSource
- NEVER creates, modifies, or deletes existing :HistoricalEntity,
  :HistoricalEvent, :Country, :ModernState, or :TechGiant nodes or their
  relationships.
- Every node and relationship carries `investigation_id` for strict
  multi-investigation isolation and clean scoped teardown.
- Parameterized Cypher only (zero string interpolation of untrusted values).
- Only ingests evidence-backed (non-REJECTED) actors and relationships from
  the validated PostgreSQL Evidence Registry.
"""
from __future__ import annotations

import logging
from typing import Any

from django.conf import settings

from conflict_corridor.models import (
    ActorValidationStatus,
    ConflictInvestigation,
    InvestigationActor,
    InvestigationRelationship,
)

logger = logging.getLogger(__name__)


def _get_driver():
    try:
        from neo4j import GraphDatabase

        driver = GraphDatabase.driver(
            settings.NEO4J_URI,
            auth=(settings.NEO4J_USER, settings.NEO4J_PASSWORD),
        )
        driver.verify_connectivity()
        return driver
    except Exception as exc:
        logger.warning("Neo4j unavailable for conflict graph: %s", exc)
        return None


def ensure_conflict_graph_indexes() -> bool:
    driver = _get_driver()
    if not driver:
        return False
    statements = [
        "CREATE INDEX cc_investigation_id IF NOT EXISTS FOR (i:Investigation) ON (i.investigation_id)",
        "CREATE INDEX cc_actor_scope IF NOT EXISTS FOR (a:ConflictActor) ON (a.investigation_id, a.actor_key)",
        "CREATE INDEX cc_event_scope IF NOT EXISTS FOR (e:ConflictEvent) ON (e.investigation_id, e.event_key)",
    ]
    try:
        with driver.session() as session:
            for stmt in statements:
                session.run(stmt)
        return True
    except Exception as exc:
        logger.warning("Failed ensuring conflict graph indexes: %s", exc)
        return False
    finally:
        driver.close()


def sync_investigation_to_neo4j(investigation: ConflictInvestigation) -> dict[str, Any]:
    """
    Idempotently sync a validated investigation into its isolated Neo4j namespace.
    """
    driver = _get_driver()
    if not driver:
        return {"synced": False, "node_count": 0, "rel_count": 0, "error": "Neo4j unavailable"}

    inv_id = investigation.investigation_id
    actors = list(
        investigation.actors.exclude(validation_status=ActorValidationStatus.REJECTED)
    )
    relationships = list(
        investigation.relationships.select_related("source_actor", "target_actor")
        .exclude(validation_status=ActorValidationStatus.REJECTED)
    )
    events = list(investigation.events.all()[:60])

    try:
        ensure_conflict_graph_indexes()
        with driver.session() as session:
            # 1. Upsert Investigation anchor node
            session.run(
                """
                MERGE (i:Investigation {investigation_id: $inv_id})
                SET i.title = $title,
                    i.status = $status,
                    i.depth = $depth,
                    i.updated_at = datetime()
                """,
                inv_id=inv_id,
                title=investigation.title,
                status=investigation.status,
                depth=investigation.depth,
            )

            # 2. Upsert ConflictActor nodes
            for actor in actors:
                session.run(
                    """
                    MATCH (i:Investigation {investigation_id: $inv_id})
                    MERGE (a:ConflictActor {investigation_id: $inv_id, actor_key: $actor_key})
                    SET a.name = $name,
                        a.actor_type = $actor_type,
                        a.origin = $origin,
                        a.validation_status = $validation_status,
                        a.iso3 = $iso3,
                        a.canonical_entity_id = $canonical_entity_id,
                        a.evidence_count = $evidence_count
                    MERGE (i)-[:HAS_ACTOR {investigation_id: $inv_id}]->(a)
                    """,
                    inv_id=inv_id,
                    actor_key=actor.actor_key,
                    name=actor.name,
                    actor_type=actor.actor_type,
                    origin=actor.origin,
                    validation_status=actor.validation_status,
                    iso3=actor.iso3 or "",
                    canonical_entity_id=actor.canonical_entity_id or "",
                    evidence_count=actor.evidence_count,
                )

            # 3. Upsert validated Conflict Relationships (evidence-backed only!)
            for rel in relationships:
                if not rel.source_ids:
                    continue
                session.run(
                    """
                    MATCH (s:ConflictActor {investigation_id: $inv_id, actor_key: $src_key})
                    MATCH (t:ConflictActor {investigation_id: $inv_id, actor_key: $tgt_key})
                    MERGE (s)-[r:CONFLICT_REL {investigation_id: $inv_id, rel_key: $rel_key}]->(t)
                    SET r.relationship_type = $rel_type,
                        r.validation_status = $validation_status,
                        r.confidence = $confidence,
                        r.valid_from = $valid_from,
                        r.valid_to = $valid_to,
                        r.is_disputed = $is_disputed,
                        r.summary = $summary,
                        r.source_count = $source_count
                    """,
                    inv_id=inv_id,
                    rel_key=rel.rel_key,
                    src_key=rel.source_actor.actor_key,
                    tgt_key=rel.target_actor.actor_key,
                    rel_type=rel.relationship_type,
                    validation_status=rel.validation_status,
                    confidence=rel.confidence,
                    valid_from=rel.valid_from or "UNKNOWN",
                    valid_to=rel.valid_to or "UNKNOWN",
                    is_disputed=bool(rel.is_disputed),
                    summary=(rel.summary or "")[:400],
                    source_count=len(rel.source_ids or []),
                )

            # 4. Upsert ConflictEvent nodes (bounded for graph cleanliness)
            for ev in events[:30]:
                session.run(
                    """
                    MATCH (i:Investigation {investigation_id: $inv_id})
                    MERGE (e:ConflictEvent {investigation_id: $inv_id, event_key: $event_key})
                    SET e.title = $title,
                        e.year = $year,
                        e.era = $era,
                        e.category = $category,
                        e.confidence = $confidence
                    MERGE (i)-[:HAS_EVENT {investigation_id: $inv_id}]->(e)
                    """,
                    inv_id=inv_id,
                    event_key=ev.event_key,
                    title=ev.title[:240],
                    year=ev.year,
                    era=ev.era,
                    category=ev.category,
                    confidence=ev.confidence,
                )

            # Count scoped nodes & relationships in Neo4j
            nc = session.run(
                "MATCH (n {investigation_id: $inv_id}) WHERE n:Investigation OR n:ConflictActor OR n:ConflictEvent RETURN count(n) AS cnt",
                inv_id=inv_id,
            ).single()["cnt"]
            rc = session.run(
                "MATCH ()-[r {investigation_id: $inv_id}]->() RETURN count(r) AS cnt",
                inv_id=inv_id,
            ).single()["cnt"]

        investigation.neo4j_synced = True
        investigation.neo4j_node_count = int(nc)
        investigation.neo4j_rel_count = int(rc)
        investigation.save(update_fields=["neo4j_synced", "neo4j_node_count", "neo4j_rel_count"])
        return {"synced": True, "node_count": int(nc), "rel_count": int(rc)}
    except Exception as exc:
        logger.exception("Neo4j conflict graph sync failed for %s: %s", inv_id, exc)
        return {"synced": False, "node_count": 0, "rel_count": 0, "error": str(exc)}
    finally:
        driver.close()


def delete_investigation_graph(investigation_id: str) -> int:
    """
    Safely delete ONLY scoped investigation nodes in Neo4j.
    Never touches :HistoricalEntity, :HistoricalEvent, :Country, or :TechGiant.
    """
    driver = _get_driver()
    if not driver:
        return 0
    try:
        with driver.session() as session:
            rec = session.run(
                """
                MATCH (n {investigation_id: $inv_id})
                WHERE n:Investigation OR n:ConflictActor OR n:ConflictEvent OR n:InvestigationSource
                WITH collect(n) AS nodes, count(n) AS cnt
                FOREACH (x IN nodes | DETACH DELETE x)
                RETURN cnt
                """,
                inv_id=investigation_id,
            ).single()
            return int(rec["cnt"]) if rec else 0
    finally:
        driver.close()


def build_graph_payload(investigation: ConflictInvestigation) -> dict[str, Any]:
    """
    Build the interactive graph payload for the frontend, enriched with
    provenance (sources & findings) from PostgreSQL and synced status from Neo4j.
    """
    sources_by_id = {
        s.id: {
            "id": s.id,
            "title": s.title,
            "url": s.url,
            "publisher": s.publisher,
            "source_type": s.source_type,
            "published_at": s.published_at.isoformat() if s.published_at else None,
        }
        for s in investigation.sources.all()
    }
    findings_by_id = {
        f.id: {
            "id": f.id,
            "claim_type": f.claim_type,
            "statement": f.statement,
            "validation_status": f.validation_status,
            "confidence": f.confidence,
            "supporting_excerpt": f.supporting_excerpt,
            "dispute_notes": f.dispute_notes,
            "source_ids": f.source_ids,
        }
        for f in investigation.findings.all()
    }

    actors = list(investigation.actors.exclude(validation_status=ActorValidationStatus.REJECTED))
    relationships = list(
        investigation.relationships.select_related("source_actor", "target_actor")
        .exclude(validation_status=ActorValidationStatus.REJECTED)
    )

    # Pre-index findings by actor_key for click-to-inspect provenance
    actor_findings: dict[str, list[dict[str, Any]]] = {}
    for f in findings_by_id.values():
        pass
    for f_obj in investigation.findings.all():
        for akey in f_obj.actor_keys or []:
            actor_findings.setdefault(akey, []).append(findings_by_id[f_obj.id])

    nodes = []
    for a in actors:
        f_list = actor_findings.get(a.actor_key, [])[:8]
        s_ids = sorted({sid for f in f_list for sid in (f.get("source_ids") or [])})
        nodes.append(
            {
                "id": a.actor_key,
                "label": a.name,
                "actor_type": a.actor_type,
                "actor_type_label": a.get_actor_type_display(),
                "origin": a.origin,
                "validation_status": a.validation_status,
                "iso3": a.iso3,
                "canonical_entity_id": a.canonical_entity_id,
                "description": a.description,
                "evidence_count": a.evidence_count,
                "findings": f_list,
                "sources": [sources_by_id[sid] for sid in s_ids if sid in sources_by_id][:8],
            }
        )

    edges = []
    for r in relationships:
        f_list = [findings_by_id[fid] for fid in (r.finding_ids or []) if fid in findings_by_id]
        s_list = [sources_by_id[sid] for sid in (r.source_ids or []) if sid in sources_by_id]
        edges.append(
            {
                "id": r.rel_key,
                "source": r.source_actor.actor_key,
                "target": r.target_actor.actor_key,
                "source_name": r.source_actor.name,
                "target_name": r.target_actor.name,
                "relationship_type": r.relationship_type,
                "relationship_label": r.get_relationship_type_display(),
                "validation_status": r.validation_status,
                "confidence": r.confidence,
                "valid_from": r.valid_from,
                "valid_to": r.valid_to,
                "is_disputed": r.is_disputed,
                "contradiction_note": r.contradiction_note,
                "summary": r.summary,
                "findings": f_list,
                "sources": s_list,
            }
        )

    return {
        "investigation_id": investigation.investigation_id,
        "neo4j_synced": investigation.neo4j_synced,
        "neo4j_node_count": investigation.neo4j_node_count,
        "neo4j_rel_count": investigation.neo4j_rel_count,
        "actor_types": sorted({n["actor_type"] for n in nodes}),
        "relationship_types": sorted({e["relationship_type"] for e in edges}),
        "nodes": nodes,
        "edges": edges,
    }
