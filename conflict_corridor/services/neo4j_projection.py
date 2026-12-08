"""
Phase A9.4–A9.8 — Controlled, Idempotent, Reversible Neo4j Graph Projection Service.

Mandatory guarantees:
- PostgreSQL is authoritative; Neo4j is strictly a derived projection.
- Uses ONLY dedicated Phase A9 Neo4j labels:
    :InvestigationProjection
    :InvestigationActor
    :InvestigationClaim
    :InvestigationEvidence
    :InvestigationRelationship
- NEVER creates, modifies, or deletes :HistoricalEntity, :HistoricalEvent,
  :Country, :TechGiant, or legacy Stage D :Investigation / :ConflictActor / :ConflictEvent.
- Strictly parameterized Cypher ONLY (zero string interpolation of untrusted content;
  zero arbitrary user-supplied Cypher).
- Optimistic concurrency & transaction-scoped locking prevent duplicate projections.
- Reference-aware rollback deletes ONLY graph elements owned by the target projection
  that are not referenced by any other active projection.
"""
from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import Any

from django.conf import settings
from django.db import transaction

from conflict_corridor.models import (
    ActorCandidate,
    ConflictInvestigation,
    EvidenceRecord,
    GraphProjectionLedgerEntry,
    GraphProjectionRun,
    InvestigationClaim,
    ProjectionEligibilityDecision,
    ProjectionEligibilityStatus,
    ProjectionRunStatus,
    VerifiedRelationshipCandidate,
)
from conflict_corridor.services.ai_provider import redact_secrets, sanitize_untrusted_text
from conflict_corridor.services.graph_projection_eligibility import (
    evaluate_investigation_projection_eligibility,
)

logger = logging.getLogger(__name__)

_PROJECTABLE_STATUSES = frozenset({
    ProjectionEligibilityStatus.ELIGIBLE,
    ProjectionEligibilityStatus.ELIGIBLE_AS_PROVISIONAL,
    ProjectionEligibilityStatus.ELIGIBLE_AS_ALLEGATION,
    ProjectionEligibilityStatus.ELIGIBLE_AS_DISPUTED,
    ProjectionEligibilityStatus.ELIGIBLE_AS_HISTORICAL,
})


def _get_neo4j_driver():
    try:
        from neo4j import GraphDatabase

        driver = GraphDatabase.driver(
            settings.NEO4J_URI,
            auth=(settings.NEO4J_USER, settings.NEO4J_PASSWORD),
        )
        driver.verify_connectivity()
        return driver
    except Exception as exc:
        logger.warning("Neo4j unavailable for Phase A9 projection: %s", redact_secrets(str(exc)))
        return None


def _ensure_a9_indexes(session) -> None:
    for stmt in [
        "CREATE INDEX a9_proj_key IF NOT EXISTS FOR (p:InvestigationProjection) ON (p.stable_key)",
        "CREATE INDEX a9_actor_key IF NOT EXISTS FOR (a:InvestigationActor) ON (a.stable_key)",
        "CREATE INDEX a9_claim_key IF NOT EXISTS FOR (c:InvestigationClaim) ON (c.stable_key)",
        "CREATE INDEX a9_evidence_key IF NOT EXISTS FOR (e:InvestigationEvidence) ON (e.stable_key)",
        "CREATE INDEX a9_rel_key IF NOT EXISTS FOR (r:InvestigationRelationship) ON (r.stable_key)",
    ]:
        session.run(stmt)


def _make_projection_id(inv_id: str, version: int) -> str:
    return f"PROJ-{inv_id}-V{version}-{uuid.uuid4().hex[:6].upper()}"


def _stable_key(inv_id: str, elem_type: str, pg_id: int | str) -> str:
    return f"a9:{inv_id}:{elem_type.lower()}:{pg_id}"


def _persist_eligibility_decisions(
    run: GraphProjectionRun,
    investigation: ConflictInvestigation,
    eval_data: dict[str, Any],
) -> None:
    rows = []
    for bucket in ("actor_decisions", "relationship_decisions", "claim_decisions", "evidence_decisions"):
        for d in eval_data.get(bucket, []):
            rows.append(
                ProjectionEligibilityDecision(
                    projection_run=run,
                    investigation=investigation,
                    candidate_type=d["candidate_type"],
                    postgres_record_id=d["postgres_record_id"],
                    pipeline_verification_status=str(d.get("pipeline_verification_status") or "")[:40],
                    human_review_status=str(d.get("human_review_status") or "NOT_REVIEWED")[:32],
                    human_validation_count=int(d.get("human_validation_count") or 0),
                    adjudication_status=str(d.get("adjudication_status") or "NONE")[:32],
                    projection_eligibility_status=d["projection_eligibility_status"],
                    graph_representation_type=str(d.get("graph_representation_type") or "NONE")[:48],
                    reasons=list(d.get("reasons") or []),
                )
            )
    if rows:
        ProjectionEligibilityDecision.objects.bulk_create(rows)


def preview_investigation_projection(
    investigation: ConflictInvestigation,
    *,
    triggered_by: str = "system",
) -> dict[str, Any]:
    """
    Phase A9.8 — Dry-run preview of eligible & blocked candidates.
    Performs ZERO Neo4j writes.
    """
    eval_data = evaluate_investigation_projection_eligibility(investigation)
    next_ver = (
        investigation.projection_runs.order_by("-projection_version")
        .values_list("projection_version", flat=True)
        .first()
        or 0
    ) + 1
    proj_id = _make_projection_id(investigation.investigation_id, next_ver)
    run = GraphProjectionRun.objects.create(
        projection_id=proj_id,
        investigation=investigation,
        projection_version=next_ver,
        status=ProjectionRunStatus.PREVIEWED,
        is_dry_run=True,
        triggered_by=triggered_by,
        summary_counts=eval_data["summary"],
    )
    _persist_eligibility_decisions(run, investigation, eval_data)
    return {
        "projection_id": run.projection_id,
        "projection_version": run.projection_version,
        "status": run.status,
        "is_dry_run": True,
        "neo4j_writes": 0,
        "summary": eval_data["summary"],
        "actor_decisions": eval_data["actor_decisions"],
        "relationship_decisions": eval_data["relationship_decisions"],
        "claim_decisions": eval_data["claim_decisions"],
        "evidence_decisions": eval_data["evidence_decisions"],
    }


def execute_investigation_projection(
    investigation: ConflictInvestigation,
    *,
    triggered_by: str = "system",
    expected_latest_version: int | None = None,
) -> dict[str, Any]:
    """
    Phase A9.6 & A9.7 — Controlled, idempotent, optimistic-concurrency Neo4j projection.
    """
    with transaction.atomic():
        locked_inv = ConflictInvestigation.objects.select_for_update().get(pk=investigation.pk)
        latest_ver = (
            locked_inv.projection_runs.order_by("-projection_version")
            .values_list("projection_version", flat=True)
            .first()
            or 0
        )
        if expected_latest_version is not None and latest_ver != expected_latest_version:
            return {
                "status": "VERSION_CONFLICT",
                "error": f"Optimistic concurrency mismatch: expected version {expected_latest_version}, found {latest_ver}.",
                "latest_version": latest_ver,
            }

        eval_data = evaluate_investigation_projection_eligibility(locked_inv)
        next_ver = latest_ver + 1
        proj_id = _make_projection_id(locked_inv.investigation_id, next_ver)
        run = GraphProjectionRun.objects.create(
            projection_id=proj_id,
            investigation=locked_inv,
            projection_version=next_ver,
            status=ProjectionRunStatus.IN_PROGRESS,
            is_dry_run=False,
            triggered_by=triggered_by,
            summary_counts=eval_data["summary"],
        )
        _persist_eligibility_decisions(run, locked_inv, eval_data)

    driver = _get_neo4j_driver()
    if driver is None:
        run.status = ProjectionRunStatus.FAILED
        run.error_details = "Neo4j driver unavailable."
        run.save(update_fields=["status", "error_details"])
        return {
            "projection_id": run.projection_id,
            "projection_version": run.projection_version,
            "status": run.status,
            "error": run.error_details,
            "projected_nodes": 0,
            "projected_relationships": 0,
        }

    inv_id = locked_inv.investigation_id
    now_iso = datetime.now(timezone.utc).isoformat()
    actors_by_id = {a.id: a for a in locked_inv.actor_candidates.all()}
    rels_by_id = {r.id: r for r in locked_inv.relationship_candidates.select_related("source_actor", "target_actor", "claim").all()}
    claims_by_id = {c.id: c for c in locked_inv.claims.all()}
    evs_by_id = {e.id: e for e in locked_inv.evidence_records.all()}
    contra_by_claim: dict[int, list[int]] = {}
    for ct in locked_inv.claim_contradictions.all():
        contra_by_claim.setdefault(ct.claim_a_id, []).append(ct.id)
        if ct.claim_b_id:
            contra_by_claim.setdefault(ct.claim_b_id, []).append(ct.id)

    projected_nodes = 0
    projected_rels = 0
    failures: list[str] = []

    def _log_ledger(src_type: str, src_id: int, elem_type: str, label_or_type: str, skey: str, status: str = "PROJECTED", err: str = "") -> None:
        GraphProjectionLedgerEntry.objects.create(
            projection_run=run,
            investigation=locked_inv,
            source_record_type=src_type,
            source_record_id=src_id,
            graph_element_type=elem_type,
            graph_label_or_type=label_or_type,
            graph_stable_key=skey,
            projection_version=run.projection_version,
            status=status,
            error_details=err[:500],
        )

    try:
        with driver.session() as session:
            _ensure_a9_indexes(session)

            # 1. InvestigationProjection anchor node
            proj_anchor_key = _stable_key(inv_id, "projection", locked_inv.id)
            title_clean, _ = sanitize_untrusted_text(locked_inv.title, max_len=240)
            session.run(
                """
                MERGE (p:InvestigationProjection {stable_key: $skey})
                SET p.investigation_id = $inv_id,
                    p.postgres_record_id = $pg_id,
                    p.record_type = 'INVESTIGATION',
                    p.title = $title,
                    p.projection_id = $proj_id,
                    p.projection_version = $ver,
                    p.last_projected_at = $now_iso,
                    p.created_at = coalesce(p.created_at, $now_iso)
                """,
                skey=proj_anchor_key,
                inv_id=inv_id,
                pg_id=locked_inv.id,
                title=title_clean,
                proj_id=run.projection_id,
                ver=run.projection_version,
                now_iso=now_iso,
            )
            _log_ledger("INVESTIGATION", locked_inv.id, "NODE", "InvestigationProjection", proj_anchor_key)
            projected_nodes += 1

            # 2. Eligible InvestigationActor nodes
            for d in eval_data["actor_decisions"]:
                if d["projection_eligibility_status"] not in _PROJECTABLE_STATUSES:
                    continue
                actor = actors_by_id.get(d["postgres_record_id"])
                if not actor:
                    continue
                skey = _stable_key(inv_id, "actor", actor.id)
                name_clean, _ = sanitize_untrusted_text(actor.normalized_name, max_len=200)
                try:
                    session.run(
                        """
                        MATCH (p:InvestigationProjection {stable_key: $pkey})
                        MERGE (a:InvestigationActor {stable_key: $skey})
                        SET a.investigation_id = $inv_id,
                            a.postgres_record_id = $pg_id,
                            a.record_type = 'ACTOR',
                            a.candidate_key = $ckey,
                            a.name = $name,
                            a.entity_type = $etype,
                            a.resolved_iso3 = $iso3,
                            a.resolution_status = $res_st,
                            a.relevance_category = $rel_cat,
                            a.temporal_context = $tctx,
                            a.is_starting_country = $is_start,
                            a.pipeline_verification_status = $pipe_st,
                            a.human_review_status = $hum_st,
                            a.human_validation_count = $hum_cnt,
                            a.adjudication_status = $adj_st,
                            a.projection_eligibility_status = $elig_st,
                            a.graph_representation_type = $rep_type,
                            a.projection_id = $proj_id,
                            a.projection_version = $ver,
                            a.last_projected_at = $now_iso,
                            a.created_at = coalesce(a.created_at, $now_iso)
                        MERGE (p)-[r:HAS_ACTOR {stable_key: $rkey}]->(a)
                        SET r.investigation_id = $inv_id,
                            r.projection_id = $proj_id,
                            r.projection_version = $ver
                        """,
                        pkey=proj_anchor_key,
                        skey=skey,
                        rkey=f"{skey}:has_actor",
                        inv_id=inv_id,
                        pg_id=actor.id,
                        ckey=actor.candidate_key,
                        name=name_clean,
                        etype=actor.entity_type,
                        iso3=actor.resolved_iso3 or "",
                        res_st=actor.resolution_status,
                        rel_cat=actor.relevance_category,
                        tctx=actor.temporal_context or "",
                        is_start=bool(actor.is_starting_country),
                        pipe_st=d["pipeline_verification_status"],
                        hum_st=d["human_review_status"],
                        hum_cnt=d["human_validation_count"],
                        adj_st=d["adjudication_status"],
                        elig_st=d["projection_eligibility_status"],
                        rep_type=d["graph_representation_type"],
                        proj_id=run.projection_id,
                        ver=run.projection_version,
                        now_iso=now_iso,
                    )
                    _log_ledger("ACTOR", actor.id, "NODE", "InvestigationActor", skey)
                    _log_ledger("ACTOR", actor.id, "RELATIONSHIP", "HAS_ACTOR", f"{skey}:has_actor")
                    projected_nodes += 1
                    projected_rels += 1
                except Exception as exc:
                    err = redact_secrets(str(exc))
                    failures.append(f"Actor {actor.id}: {err}")
                    _log_ledger("ACTOR", actor.id, "NODE", "InvestigationActor", skey, status="FAILED", err=err)

            # 3. Eligible InvestigationEvidence nodes (compact provenance, never full articles)
            for d in eval_data["evidence_decisions"]:
                if d["projection_eligibility_status"] not in _PROJECTABLE_STATUSES:
                    continue
                ev = evs_by_id.get(d["postgres_record_id"])
                if not ev:
                    continue
                skey = _stable_key(inv_id, "evidence", ev.id)
                title_c, _ = sanitize_untrusted_text(ev.source_title, max_len=240)
                excerpt_c, _ = sanitize_untrusted_text(ev.excerpt, max_len=300)
                try:
                    session.run(
                        """
                        MATCH (p:InvestigationProjection {stable_key: $pkey})
                        MERGE (e:InvestigationEvidence {stable_key: $skey})
                        SET e.investigation_id = $inv_id,
                            e.postgres_record_id = $pg_id,
                            e.record_type = 'EVIDENCE',
                            e.evidence_key = $ev_key,
                            e.original_source_id = $orig_src_id,
                            e.source_title = $title,
                            e.publisher = $pub,
                            e.canonical_url = $url,
                            e.url_provenance_status = $url_st,
                            e.published_at = $pub_at,
                            e.event_occurred_text = $ev_date,
                            e.era_classification = $era,
                            e.syndication_status = $syn_st,
                            e.syndication_cluster_id = $syn_cl,
                            e.short_excerpt = $excerpt,
                            e.projection_id = $proj_id,
                            e.projection_version = $ver,
                            e.last_projected_at = $now_iso,
                            e.created_at = coalesce(e.created_at, $now_iso)
                        MERGE (p)-[r:HAS_EVIDENCE {stable_key: $rkey}]->(e)
                        SET r.investigation_id = $inv_id,
                            r.projection_id = $proj_id,
                            r.projection_version = $ver
                        """,
                        pkey=proj_anchor_key,
                        skey=skey,
                        rkey=f"{skey}:has_evidence",
                        inv_id=inv_id,
                        pg_id=ev.id,
                        ev_key=ev.evidence_key,
                        orig_src_id=ev.original_source_id,
                        title=title_c,
                        pub=(ev.publisher or "")[:120],
                        url=(ev.canonical_url or "")[:500],
                        url_st=ev.url_provenance_status,
                        pub_at=ev.published_at.isoformat() if ev.published_at else "",
                        ev_date=ev.event_occurred_text or "UNKNOWN",
                        era=ev.era_classification,
                        syn_st=ev.syndication_status,
                        syn_cl=ev.syndication_cluster_id or "",
                        excerpt=excerpt_c,
                        proj_id=run.projection_id,
                        ver=run.projection_version,
                        now_iso=now_iso,
                    )
                    _log_ledger("EVIDENCE", ev.id, "NODE", "InvestigationEvidence", skey)
                    _log_ledger("EVIDENCE", ev.id, "RELATIONSHIP", "HAS_EVIDENCE", f"{skey}:has_evidence")
                    projected_nodes += 1
                    projected_rels += 1
                except Exception as exc:
                    err = redact_secrets(str(exc))
                    failures.append(f"Evidence {ev.id}: {err}")
                    _log_ledger("EVIDENCE", ev.id, "NODE", "InvestigationEvidence", skey, status="FAILED", err=err)

            # 4. Eligible InvestigationClaim nodes
            for d in eval_data["claim_decisions"]:
                if d["projection_eligibility_status"] not in _PROJECTABLE_STATUSES:
                    continue
                clm = claims_by_id.get(d["postgres_record_id"])
                if not clm:
                    continue
                skey = _stable_key(inv_id, "claim", clm.id)
                ctext_c, _ = sanitize_untrusted_text(clm.claim_text, max_len=400)
                try:
                    session.run(
                        """
                        MATCH (p:InvestigationProjection {stable_key: $pkey})
                        MERGE (c:InvestigationClaim {stable_key: $skey})
                        SET c.investigation_id = $inv_id,
                            c.postgres_record_id = $pg_id,
                            c.record_type = 'CLAIM',
                            c.claim_key = $ckey,
                            c.claim_text = $ctext,
                            c.subject = $subj,
                            c.predicate = $pred,
                            c.object_entity = $obj,
                            c.attribution = $attr,
                            c.modality = $mod,
                            c.event_date_text = $edate,
                            c.event_date_precision = $eprec,
                            c.era_classification = $era,
                            c.pipeline_verification_status = $pipe_st,
                            c.human_review_status = $hum_st,
                            c.human_validation_count = $hum_cnt,
                            c.adjudication_status = $adj_st,
                            c.contradiction_ids = $cids,
                            c.projection_id = $proj_id,
                            c.projection_version = $ver,
                            c.last_projected_at = $now_iso,
                            c.created_at = coalesce(c.created_at, $now_iso)
                        MERGE (p)-[r:HAS_CLAIM {stable_key: $rkey}]->(c)
                        SET r.investigation_id = $inv_id,
                            r.projection_id = $proj_id,
                            r.projection_version = $ver
                        """,
                        pkey=proj_anchor_key,
                        skey=skey,
                        rkey=f"{skey}:has_claim",
                        inv_id=inv_id,
                        pg_id=clm.id,
                        ckey=clm.claim_key,
                        ctext=ctext_c,
                        subj=(clm.subject or "")[:180],
                        pred=(clm.predicate or "")[:180],
                        obj=(clm.object_entity or "")[:180],
                        attr=(clm.attribution or "")[:180],
                        mod=clm.modality,
                        edate=clm.event_date_text or "UNKNOWN",
                        eprec=clm.event_date_precision or "UNKNOWN",
                        era=clm.era_classification,
                        pipe_st=clm.verification_status,
                        hum_st=d["human_review_status"],
                        hum_cnt=d["human_validation_count"],
                        adj_st=d["adjudication_status"],
                        cids=contra_by_claim.get(clm.id, []),
                        proj_id=run.projection_id,
                        ver=run.projection_version,
                        now_iso=now_iso,
                    )
                    _log_ledger("CLAIM", clm.id, "NODE", "InvestigationClaim", skey)
                    _log_ledger("CLAIM", clm.id, "RELATIONSHIP", "HAS_CLAIM", f"{skey}:has_claim")
                    projected_nodes += 1
                    projected_rels += 1
                except Exception as exc:
                    err = redact_secrets(str(exc))
                    failures.append(f"Claim {clm.id}: {err}")
                    _log_ledger("CLAIM", clm.id, "NODE", "InvestigationClaim", skey, status="FAILED", err=err)

            # 5. Eligible InvestigationRelationship nodes + provenance links (SOURCE_ACTOR, TARGET_ACTOR, DERIVED_FROM_CLAIM, SUPPORTED_BY)
            for d in eval_data["relationship_decisions"]:
                if d["projection_eligibility_status"] not in _PROJECTABLE_STATUSES:
                    continue
                rel = rels_by_id.get(d["postgres_record_id"])
                if not rel:
                    continue
                skey = _stable_key(inv_id, "relationship", rel.id)
                src_skey = _stable_key(inv_id, "actor", rel.source_actor_id)
                tgt_skey = _stable_key(inv_id, "actor", rel.target_actor_id)
                clm_skey = _stable_key(inv_id, "claim", rel.claim_id)
                ev_ids = list(d.get("valid_evidence_ids") or [])
                src_rec_ids = [
                    evs_by_id[eid].original_source_id for eid in ev_ids if eid in evs_by_id
                ]
                try:
                    session.run(
                        """
                        MATCH (p:InvestigationProjection {stable_key: $pkey})
                        MATCH (sa:InvestigationActor {stable_key: $src_skey})
                        MATCH (ta:InvestigationActor {stable_key: $tgt_skey})
                        MERGE (rn:InvestigationRelationship {stable_key: $skey})
                        SET rn.investigation_id = $inv_id,
                            rn.postgres_record_id = $pg_id,
                            rn.record_type = 'RELATIONSHIP',
                            rn.rel_candidate_key = $rckey,
                            rn.original_predicate = $opred,
                            rn.normalized_relationship_type = $ntype,
                            rn.direction = $dir,
                            rn.claim_id = $claim_id,
                            rn.evidence_ids = $ev_ids,
                            rn.source_record_ids = $src_rec_ids,
                            rn.independent_cluster_count = $ind_cnt,
                            rn.supporting_cluster_count = $sup_cnt,
                            rn.contradicting_cluster_count = $con_cnt,
                            rn.era_classification = $era,
                            rn.event_start_text = $estart,
                            rn.event_end_text = $eend,
                            rn.event_date_precision = $eprec,
                            rn.attribution = $attr,
                            rn.modality = $mod,
                            rn.pipeline_verification_status = $pipe_st,
                            rn.human_review_status = $hum_st,
                            rn.human_validation_count = $hum_cnt,
                            rn.adjudication_status = $adj_st,
                            rn.projection_eligibility_status = $elig_st,
                            rn.graph_representation_type = $rep_type,
                            rn.contradiction_ids = $cids,
                            rn.projection_id = $proj_id,
                            rn.projection_version = $ver,
                            rn.last_projected_at = $now_iso,
                            rn.created_at = coalesce(rn.created_at, $now_iso)
                        MERGE (p)-[r0:HAS_RELATIONSHIP {stable_key: $rk0}]->(rn)
                        SET r0.investigation_id = $inv_id, r0.projection_id = $proj_id, r0.projection_version = $ver
                        MERGE (rn)-[r1:SOURCE_ACTOR {stable_key: $rk1}]->(sa)
                        SET r1.investigation_id = $inv_id, r1.projection_id = $proj_id, r1.projection_version = $ver
                        MERGE (rn)-[r2:TARGET_ACTOR {stable_key: $rk2}]->(ta)
                        SET r2.investigation_id = $inv_id, r2.projection_id = $proj_id, r2.projection_version = $ver
                        """,
                        pkey=proj_anchor_key,
                        src_skey=src_skey,
                        tgt_skey=tgt_skey,
                        skey=skey,
                        rk0=f"{skey}:has_rel",
                        rk1=f"{skey}:src_actor",
                        rk2=f"{skey}:tgt_actor",
                        inv_id=inv_id,
                        pg_id=rel.id,
                        rckey=rel.rel_candidate_key,
                        opred=(rel.original_predicate or "")[:180],
                        ntype=rel.normalized_relationship_type,
                        dir=rel.direction,
                        claim_id=rel.claim_id,
                        ev_ids=ev_ids,
                        src_rec_ids=src_rec_ids,
                        ind_cnt=rel.independent_cluster_count,
                        sup_cnt=rel.supporting_cluster_count,
                        con_cnt=rel.contradicting_cluster_count,
                        era=rel.era_classification,
                        estart=rel.event_start_text or "UNKNOWN",
                        eend=rel.event_end_text or "UNKNOWN",
                        eprec=rel.event_date_precision or "UNKNOWN",
                        attr=(rel.attribution or "")[:180],
                        mod=rel.modality,
                        pipe_st=d["pipeline_verification_status"],
                        hum_st=d["human_review_status"],
                        hum_cnt=d["human_validation_count"],
                        adj_st=d["adjudication_status"],
                        elig_st=d["projection_eligibility_status"],
                        rep_type=d["graph_representation_type"],
                        cids=contra_by_claim.get(rel.claim_id, []),
                        proj_id=run.projection_id,
                        ver=run.projection_version,
                        now_iso=now_iso,
                    )
                    _log_ledger("RELATIONSHIP", rel.id, "NODE", "InvestigationRelationship", skey)
                    _log_ledger("RELATIONSHIP", rel.id, "RELATIONSHIP", "HAS_RELATIONSHIP", f"{skey}:has_rel")
                    _log_ledger("RELATIONSHIP", rel.id, "RELATIONSHIP", "SOURCE_ACTOR", f"{skey}:src_actor")
                    _log_ledger("RELATIONSHIP", rel.id, "RELATIONSHIP", "TARGET_ACTOR", f"{skey}:tgt_actor")
                    projected_nodes += 1
                    projected_rels += 3

                    # Link relationship -> Claim
                    session.run(
                        """
                        MATCH (rn:InvestigationRelationship {stable_key: $skey})
                        MATCH (c:InvestigationClaim {stable_key: $clm_skey})
                        MERGE (rn)-[rc:DERIVED_FROM_CLAIM {stable_key: $rkc}]->(c)
                        SET rc.investigation_id = $inv_id, rc.projection_id = $proj_id, rc.projection_version = $ver
                        """,
                        skey=skey,
                        clm_skey=clm_skey,
                        rkc=f"{skey}:claim",
                        inv_id=inv_id,
                        proj_id=run.projection_id,
                        ver=run.projection_version,
                    )
                    _log_ledger("RELATIONSHIP", rel.id, "RELATIONSHIP", "DERIVED_FROM_CLAIM", f"{skey}:claim")
                    projected_rels += 1

                    # Link relationship -> Evidence records
                    for eid in ev_ids:
                        ev_skey = _stable_key(inv_id, "evidence", eid)
                        rk_ev = f"{skey}:ev:{eid}"
                        session.run(
                            """
                            MATCH (rn:InvestigationRelationship {stable_key: $skey})
                            MATCH (e:InvestigationEvidence {stable_key: $ev_skey})
                            MERGE (rn)-[re:SUPPORTED_BY {stable_key: $rk_ev}]->(e)
                            SET re.investigation_id = $inv_id, re.projection_id = $proj_id, re.projection_version = $ver
                            """,
                            skey=skey,
                            ev_skey=ev_skey,
                            rk_ev=rk_ev,
                            inv_id=inv_id,
                            proj_id=run.projection_id,
                            ver=run.projection_version,
                        )
                        _log_ledger("RELATIONSHIP", rel.id, "RELATIONSHIP", "SUPPORTED_BY", rk_ev)
                        projected_rels += 1
                except Exception as exc:
                    err = redact_secrets(str(exc))
                    failures.append(f"Relationship {rel.id}: {err}")
                    _log_ledger("RELATIONSHIP", rel.id, "NODE", "InvestigationRelationship", skey, status="FAILED", err=err)

        run.status = ProjectionRunStatus.PARTIAL_FAILURE if failures else ProjectionRunStatus.COMPLETED
        run.completed_at = datetime.now(timezone.utc)
        run.error_details = "; ".join(failures)[:1000]
        run.summary_counts = {
            **eval_data["summary"],
            "projected_nodes": projected_nodes,
            "projected_relationships": projected_rels,
            "projection_failures": len(failures),
        }
        run.save(update_fields=["status", "completed_at", "error_details", "summary_counts"])
        return {
            "projection_id": run.projection_id,
            "projection_version": run.projection_version,
            "status": run.status,
            "projected_nodes": projected_nodes,
            "projected_relationships": projected_rels,
            "projection_failures": len(failures),
            "summary": run.summary_counts,
        }
    except Exception as exc:
        err = redact_secrets(str(exc))[:1000]
        run.status = ProjectionRunStatus.FAILED
        run.error_details = err
        run.save(update_fields=["status", "error_details"])
        return {
            "projection_id": run.projection_id,
            "projection_version": run.projection_version,
            "status": run.status,
            "error": err,
            "projected_nodes": projected_nodes,
            "projected_relationships": projected_rels,
        }
    finally:
        driver.close()


def rollback_investigation_projection(
    investigation: ConflictInvestigation,
    projection_id: str,
    *,
    reason: str = "Explicit operator rollback",
) -> dict[str, Any]:
    """
    Phase A9.8 — Reference-aware reversible projection rollback.
    Deletes ONLY Neo4j elements owned by `projection_id` whose `graph_stable_key`
    is NOT still actively projected by any other non-reversed GraphProjectionRun.
    NEVER touches :HistoricalEntity, :HistoricalEvent, or PostgreSQL source records.
    """
    run = GraphProjectionRun.objects.get(projection_id=projection_id, investigation=investigation)
    entries = list(run.ledger_entries.filter(status=GraphProjectionLedgerEntry.EntryStatus.PROJECTED))
    if not entries:
        run.status = ProjectionRunStatus.ROLLED_BACK
        run.rolled_back_at = datetime.now(timezone.utc)
        run.rollback_reason = reason
        run.save(update_fields=["status", "rolled_back_at", "rollback_reason"])
        return {
            "projection_id": projection_id,
            "status": run.status,
            "deleted_nodes": 0,
            "deleted_relationships": 0,
            "preserved_shared_elements": 0,
        }

    driver = _get_neo4j_driver()
    if driver is None:
        return {"projection_id": projection_id, "status": "FAILED", "error": "Neo4j unavailable"}

    deleted_rels = 0
    deleted_nodes = 0
    preserved_shared = 0
    now_dt = datetime.now(timezone.utc)

    # Delete relationships first, then nodes (only if unreferenced by other active runs!)
    rel_entries = [e for e in entries if e.graph_element_type == GraphProjectionLedgerEntry.ElementType.RELATIONSHIP]
    node_entries = [e for e in entries if e.graph_element_type == GraphProjectionLedgerEntry.ElementType.NODE]

    try:
        with driver.session() as session:
            for e in rel_entries:
                still_shared = (
                    GraphProjectionLedgerEntry.objects.filter(
                        graph_stable_key=e.graph_stable_key,
                        status=GraphProjectionLedgerEntry.EntryStatus.PROJECTED,
                    )
                    .exclude(projection_run_id=run.id)
                    .exists()
                )
                if still_shared:
                    preserved_shared += 1
                else:
                    session.run(
                        "MATCH ()-[r {stable_key: $skey, investigation_id: $inv_id}]->() DELETE r",
                        skey=e.graph_stable_key,
                        inv_id=investigation.investigation_id,
                    )
                    deleted_rels += 1
                e.status = GraphProjectionLedgerEntry.EntryStatus.REVERSED
                e.reversed_at = now_dt
                e.reversal_reason = reason
                e.save(update_fields=["status", "reversed_at", "reversal_reason"])

            for e in node_entries:
                still_shared = (
                    GraphProjectionLedgerEntry.objects.filter(
                        graph_stable_key=e.graph_stable_key,
                        status=GraphProjectionLedgerEntry.EntryStatus.PROJECTED,
                    )
                    .exclude(projection_run_id=run.id)
                    .exists()
                )
                if still_shared:
                    preserved_shared += 1
                else:
                    # Strictly scoped to Phase A9 labels ONLY — NEVER touches HistoricalEntity!
                    session.run(
                        """
                        MATCH (n {stable_key: $skey, investigation_id: $inv_id})
                        WHERE n:InvestigationProjection OR n:InvestigationActor OR n:InvestigationClaim
                           OR n:InvestigationEvidence OR n:InvestigationRelationship
                        DETACH DELETE n
                        """,
                        skey=e.graph_stable_key,
                        inv_id=investigation.investigation_id,
                    )
                    deleted_nodes += 1
                e.status = GraphProjectionLedgerEntry.EntryStatus.REVERSED
                e.reversed_at = now_dt
                e.reversal_reason = reason
                e.save(update_fields=["status", "reversed_at", "reversal_reason"])

        run.status = ProjectionRunStatus.ROLLED_BACK
        run.rolled_back_at = now_dt
        run.rollback_reason = reason
        run.save(update_fields=["status", "rolled_back_at", "rollback_reason"])
        return {
            "projection_id": projection_id,
            "status": run.status,
            "deleted_nodes": deleted_nodes,
            "deleted_relationships": deleted_rels,
            "preserved_shared_elements": preserved_shared,
        }
    finally:
        driver.close()


def reconcile_investigation_projection(
    investigation: ConflictInvestigation,
    *,
    triggered_by: str = "reconciler",
) -> dict[str, Any]:
    """
    Phase A9.8 & A9.12 — Reconcile Neo4j projection against current authoritative
    PostgreSQL state (including any new human rejections or status changes).
    Removes newly-blocked elements and updates changed elements without deleting
    PostgreSQL source records or human review history.
    """
    eval_data = evaluate_investigation_projection_eligibility(investigation)
    blocked_keys: set[str] = set()
    inv_id = investigation.investigation_id
    for bucket, etype in (
        ("actor_decisions", "actor"),
        ("relationship_decisions", "relationship"),
        ("claim_decisions", "claim"),
    ):
        for d in eval_data.get(bucket, []):
            if d["projection_eligibility_status"] not in _PROJECTABLE_STATUSES:
                blocked_keys.add(_stable_key(inv_id, etype, d["postgres_record_id"]))

    removed_count = 0
    driver = _get_neo4j_driver()
    if driver is not None and blocked_keys:
        now_dt = datetime.now(timezone.utc)
        try:
            with driver.session() as session:
                for skey in blocked_keys:
                    session.run(
                        """
                        MATCH (n {stable_key: $skey, investigation_id: $inv_id})
                        WHERE n:InvestigationActor OR n:InvestigationClaim OR n:InvestigationRelationship
                        DETACH DELETE n
                        """,
                        skey=skey,
                        inv_id=inv_id,
                    )
                    updated = GraphProjectionLedgerEntry.objects.filter(
                        investigation=investigation,
                        graph_stable_key=skey,
                        status=GraphProjectionLedgerEntry.EntryStatus.PROJECTED,
                    ).update(
                        status=GraphProjectionLedgerEntry.EntryStatus.RECONCILED,
                        reversed_at=now_dt,
                        reversal_reason="Removed during reconciliation (candidate now BLOCKED or HUMAN_REJECTED).",
                    )
                    if updated:
                        removed_count += 1
        finally:
            driver.close()

    # Re-project any remaining eligible elements cleanly
    proj_res = execute_investigation_projection(investigation, triggered_by=triggered_by)
    return {
        "investigation_id": inv_id,
        "reconciled": True,
        "removed_blocked_elements": removed_count,
        "projection_result": proj_res,
    }


def inspect_projected_graph(investigation: ConflictInvestigation) -> dict[str, Any]:
    """
    Phase A9.9 & A9.11 — Read-only provenance inspection of projected Neo4j elements
    alongside blocked/ambiguous PostgreSQL candidates for separate UI display.
    """
    eval_data = evaluate_investigation_projection_eligibility(investigation)
    latest_run = investigation.projection_runs.first()
    active_ledger = list(
        investigation.projection_ledger_entries.filter(
            status=GraphProjectionLedgerEntry.EntryStatus.PROJECTED
        ).values(
            "source_record_type",
            "source_record_id",
            "graph_element_type",
            "graph_label_or_type",
            "graph_stable_key",
            "projection_version",
        )[:200]
    )

    return {
        "investigation_id": investigation.investigation_id,
        "latest_projection": (
            {
                "projection_id": latest_run.projection_id,
                "projection_version": latest_run.projection_version,
                "status": latest_run.status,
                "is_dry_run": latest_run.is_dry_run,
                "summary_counts": latest_run.summary_counts,
                "created_at": latest_run.created_at.isoformat(),
                "completed_at": latest_run.completed_at.isoformat() if latest_run.completed_at else None,
            }
            if latest_run
            else None
        ),
        "eligibility_summary": eval_data["summary"],
        "projected_ledger_entries": active_ledger,
        "blocked_or_ambiguous_actors": [
            d for d in eval_data["actor_decisions"]
            if d["projection_eligibility_status"] not in _PROJECTABLE_STATUSES
        ],
        "blocked_or_unverified_relationships": [
            d for d in eval_data["relationship_decisions"]
            if d["projection_eligibility_status"] not in _PROJECTABLE_STATUSES
        ],
    }
