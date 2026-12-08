"""
Conflict Corridor — AI Conflict Investigation Agent API Views.

Endpoints under /api/conflict-corridor/investigations/:
- GET  /                              List saved investigations
- POST /                              Create & queue a new investigation (requires >= 2 starting countries)
- GET  /territories/                  Searchable canonical Territory picker options
- GET  /<inv_id>/                     Investigation detail, status, stage history & counts
- POST /<inv_id>/retry/               Idempotent retry
- POST /<inv_id>/cancel/              Cancel queued/running investigation
- GET  /<inv_id>/graph/               Scoped Neo4j/PostgreSQL interactive knowledge graph
- GET  /<inv_id>/evidence/            Filterable Evidence Registry (findings, sources, actors, relationships)
- GET  /<inv_id>/timeline/            Chronological historical + modern events
- GET  /<inv_id>/report/              16-section structured investigation report
- GET/POST /<inv_id>/follow-up/       Evidence-grounded follow-up Q&A
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Any

from django.db.models import Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from conflict_corridor.models import (
    ActorCandidate,
    ActorOrigin,
    ActorRelationshipReviewAnnotation,
    ActorValidationStatus,
    AdjudicationStatus,
    ClaimReviewAnnotation,
    ConflictInvestigation,
    EvaluationBenchmarkItem,
    EvaluationDimension,
    EvaluationOutcome,
    EvidenceRecord,
    HumanEvaluationAnnotation,
    IdentityResolutionStatus,
    InvestigationClaim,
    InvestigationCountry,
    InvestigationDepth,
    InvestigationRun,
    InvestigationStatus,
    RelationshipVerificationStatus,
    ReviewAnnotationStatus,
    VerifiedRelationshipCandidate,
)
from conflict_corridor.services.ai_provider import sanitize_untrusted_text
from conflict_corridor.services.neo4j_conflict_graph import (
    build_graph_payload,
    sync_investigation_to_neo4j,
)
from conflict_corridor.services.orchestrator import execute_investigation_pipeline
from conflict_corridor.services.report_generator import answer_follow_up_question
from entities.models import Territory

logger = logging.getLogger(__name__)


def _parse_json_body(request) -> dict[str, Any]:
    try:
        raw = request.body.decode("utf-8") if request.body else "{}"
        data = json.loads(raw or "{}")
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _parse_date(raw: str | None):
    if not raw:
        return None
    try:
        return datetime.strptime(str(raw).strip()[:10], "%Y-%m-%d").date()
    except ValueError:
        return None


def _dispatch_investigation(investigation: ConflictInvestigation, run: InvestigationRun, run_sync: bool = False) -> None:
    if run_sync:
        execute_investigation_pipeline(investigation.investigation_id, run.id)
        return
    try:
        from conflict_corridor.tasks import run_conflict_investigation_task

        async_res = run_conflict_investigation_task.delay(investigation.investigation_id, run.id)
        run.celery_task_id = str(async_res.id or "")
        run.save(update_fields=["celery_task_id"])
    except Exception as exc:
        logger.warning("Celery dispatch unavailable (%s); falling back to synchronous execution.", exc)
        execute_investigation_pipeline(investigation.investigation_id, run.id)


def _serialize_investigation_summary(inv: ConflictInvestigation) -> dict[str, Any]:
    countries = list(inv.countries.all())
    return {
        "investigation_id": inv.investigation_id,
        "title": inv.title,
        "description": inv.description,
        "research_question": inv.research_question,
        "start_date": inv.start_date.isoformat() if inv.start_date else None,
        "end_date": inv.end_date.isoformat() if inv.end_date else None,
        "depth": inv.depth,
        "focus_areas": inv.focus_areas,
        "historical_emphasis": inv.historical_emphasis,
        "status": inv.status,
        "current_stage": inv.current_stage,
        "stage_history": inv.stage_history,
        "warnings": inv.warnings,
        "error_message": inv.error_message,
        "provider_used": inv.provider_used,
        "neo4j_synced": inv.neo4j_synced,
        "neo4j_node_count": inv.neo4j_node_count,
        "neo4j_rel_count": inv.neo4j_rel_count,
        "created_at": inv.created_at.isoformat(),
        "updated_at": inv.updated_at.isoformat(),
        "completed_at": inv.completed_at.isoformat() if inv.completed_at else None,
        "starting_countries": [
            {
                "iso3": c.iso3,
                "name": c.name,
                "origin": c.origin,
                "validation_status": c.validation_status,
                "evidence_count": c.evidence_count,
            }
            for c in countries
            if c.origin == ActorOrigin.USER_PROVIDED
        ],
        "discovered_countries_count": sum(1 for c in countries if c.origin == ActorOrigin.AI_DISCOVERED),
        "counts": {
            "sources": inv.sources.count(),
            "unique_sources": inv.sources.filter(is_duplicate=False).count(),
            "actors": inv.actors.count(),
            "relationships": inv.relationships.count(),
            "findings": inv.findings.count(),
            "events": inv.events.count(),
            "follow_ups": inv.follow_ups.count(),
        },
    }


@require_GET
def investigation_territories(request):
    """Searchable list of canonical Territory options for the country multi-select."""
    q = (request.GET.get("q") or "").strip()[:80]
    qs = Territory.objects.all().order_by("name")
    if q:
        qs = qs.filter(Q(name__icontains=q) | Q(iso3__icontains=q) | Q(iso2__icontains=q))
    items = [
        {"iso3": t.iso3, "iso2": t.iso2, "name": t.name}
        for t in qs[:260]
    ]
    return JsonResponse({"territories": items, "count": len(items)})


@require_http_methods(["GET", "POST"])
def investigations_collection(request):
    if request.method == "GET":
        qs = ConflictInvestigation.objects.prefetch_related("countries").all()[:50]
        return JsonResponse(
            {
                "investigations": [_serialize_investigation_summary(inv) for inv in qs],
                "count": len(qs),
            }
        )

    # POST: Create & queue new investigation
    payload = _parse_json_body(request)
    title, _ = sanitize_untrusted_text(payload.get("title"), max_len=240)
    description, _ = sanitize_untrusted_text(payload.get("description"), max_len=1000)
    research_question, _ = sanitize_untrusted_text(payload.get("research_question"), max_len=600)

    if not title:
        return JsonResponse({"error": "Conflict title is required."}, status=400)

    raw_countries = payload.get("starting_countries") or payload.get("countries") or []
    if not isinstance(raw_countries, list):
        return JsonResponse({"error": "starting_countries must be a list of ISO3 codes or country names."}, status=400)

    resolved_territories: list[Territory] = []
    seen_iso3: set[str] = set()
    for item in raw_countries:
        token = str(item or "").strip()
        if not token:
            continue
        terr = (
            Territory.objects.filter(
                Q(iso3__iexact=token) | Q(iso2__iexact=token) | Q(name__iexact=token)
            )
            .first()
        )
        if terr and terr.iso3.upper() not in seen_iso3:
            seen_iso3.add(terr.iso3.upper())
            resolved_territories.append(terr)

    if len(resolved_territories) < 2:
        return JsonResponse(
            {
                "error": "At least 2 distinct valid starting countries are required to launch a conflict investigation.",
                "resolved_count": len(resolved_territories),
            },
            status=400,
        )
    if len(resolved_territories) > 10:
        return JsonResponse(
            {
                "error": "A maximum of 10 starting countries is supported per investigation.",
                "resolved_count": len(resolved_territories),
            },
            status=400,
        )

    depth = str(payload.get("depth") or InvestigationDepth.STANDARD).upper()
    if depth not in {c[0] for c in InvestigationDepth.choices}:
        depth = InvestigationDepth.STANDARD

    focus_areas = payload.get("focus_areas") or []
    if not isinstance(focus_areas, list):
        focus_areas = []
    focus_areas = [str(f).strip()[:64] for f in focus_areas if str(f).strip()][:8]

    inv = ConflictInvestigation.objects.create(
        title=title,
        description=description,
        research_question=research_question,
        start_date=_parse_date(payload.get("start_date")),
        end_date=_parse_date(payload.get("end_date")),
        depth=depth,
        focus_areas=focus_areas,
        historical_emphasis=bool(payload.get("historical_emphasis", True)),
        status=InvestigationStatus.QUEUED,
        current_stage=InvestigationStatus.QUEUED,
        stage_history=[
            {
                "stage": InvestigationStatus.QUEUED,
                "timestamp": datetime.utcnow().isoformat() + "Z",
                "detail": f"Investigation created with {len(resolved_territories)} user-selected starting countries.",
            }
        ],
    )

    for terr in resolved_territories:
        InvestigationCountry.objects.create(
            investigation=inv,
            territory=terr,
            iso3=terr.iso3.upper(),
            name=terr.name,
            origin=ActorOrigin.USER_PROVIDED,
            validation_status=ActorValidationStatus.CONFIRMED,
            rationale="Selected by user as a mandatory starting country.",
        )

    run = InvestigationRun.objects.create(
        investigation=inv,
        run_number=1,
        status=InvestigationStatus.QUEUED,
    )

    run_sync = bool(payload.get("run_sync", False))
    _dispatch_investigation(inv, run, run_sync=run_sync)
    inv.refresh_from_db()

    return JsonResponse(_serialize_investigation_summary(inv), status=201)


@require_GET
def investigation_detail(request, inv_id: str):
    inv = get_object_or_404(ConflictInvestigation.objects.prefetch_related("countries"), investigation_id=inv_id)
    data = _serialize_investigation_summary(inv)
    data["discovered_countries"] = [
        {
            "iso3": c.iso3,
            "name": c.name,
            "origin": c.origin,
            "validation_status": c.validation_status,
            "evidence_count": c.evidence_count,
            "rationale": c.rationale,
        }
        for c in inv.countries.filter(origin=ActorOrigin.AI_DISCOVERED)
    ]
    data["runs"] = [
        {
            "run_number": r.run_number,
            "status": r.status,
            "started_at": r.started_at.isoformat(),
            "finished_at": r.finished_at.isoformat() if r.finished_at else None,
            "error_message": r.error_message,
        }
        for r in inv.runs.all()[:5]
    ]
    return JsonResponse(data)


@require_POST
def investigation_retry(request, inv_id: str):
    inv = get_object_or_404(ConflictInvestigation, investigation_id=inv_id)
    payload = _parse_json_body(request)
    next_run_num = (inv.runs.first().run_number + 1) if inv.runs.exists() else 1

    inv.status = InvestigationStatus.QUEUED
    inv.current_stage = InvestigationStatus.QUEUED
    inv.error_message = ""
    inv.save(update_fields=["status", "current_stage", "error_message", "updated_at"])

    run = InvestigationRun.objects.create(
        investigation=inv,
        run_number=next_run_num,
        status=InvestigationStatus.QUEUED,
    )
    _dispatch_investigation(inv, run, run_sync=bool(payload.get("run_sync", False)))
    inv.refresh_from_db()
    return JsonResponse(_serialize_investigation_summary(inv))


@require_POST
def investigation_cancel(request, inv_id: str):
    inv = get_object_or_404(ConflictInvestigation, investigation_id=inv_id)
    if inv.status in {
        InvestigationStatus.COMPLETED,
        InvestigationStatus.COMPLETED_WITH_WARNINGS,
    }:
        return JsonResponse({"error": "Cannot cancel a completed investigation."}, status=400)
    inv.status = InvestigationStatus.CANCELLED
    inv.current_stage = InvestigationStatus.CANCELLED
    inv.save(update_fields=["status", "current_stage", "updated_at"])
    return JsonResponse(_serialize_investigation_summary(inv))


@require_GET
def investigation_graph(request, inv_id: str):
    inv = get_object_or_404(ConflictInvestigation, investigation_id=inv_id)
    if not inv.neo4j_synced and inv.status in {
        InvestigationStatus.COMPLETED,
        InvestigationStatus.COMPLETED_WITH_WARNINGS,
    }:
        sync_investigation_to_neo4j(inv)
        inv.refresh_from_db()
    return JsonResponse(build_graph_payload(inv))


@require_GET
def investigation_evidence(request, inv_id: str):
    inv = get_object_or_404(ConflictInvestigation, investigation_id=inv_id)
    confidence_filter = (request.GET.get("confidence") or "").strip().upper()
    claim_filter = (request.GET.get("claim_type") or "").strip().upper()

    findings_qs = inv.findings.all()
    if confidence_filter:
        findings_qs = findings_qs.filter(confidence=confidence_filter)
    if claim_filter:
        findings_qs = findings_qs.filter(claim_type=claim_filter)

    return JsonResponse(
        {
            "investigation_id": inv.investigation_id,
            "findings": [
                {
                    "id": f.id,
                    "claim_type": f.claim_type,
                    "statement": f.statement,
                    "supporting_excerpt": f.supporting_excerpt,
                    "validation_status": f.validation_status,
                    "confidence": f.confidence,
                    "source_ids": f.source_ids,
                    "actor_keys": f.actor_keys,
                    "event_date": f.event_date.isoformat() if f.event_date else None,
                    "date_precision": f.date_precision,
                    "dispute_notes": f.dispute_notes,
                }
                for f in findings_qs[:100]
            ],
            "sources": [
                {
                    "id": s.id,
                    "source_type": s.source_type,
                    "title": s.title,
                    "url": s.url,
                    "publisher": s.publisher,
                    "published_at": s.published_at.isoformat() if s.published_at else None,
                    "is_duplicate": s.is_duplicate,
                }
                for s in inv.sources.all()[:120]
            ],
            "actors": [
                {
                    "actor_key": a.actor_key,
                    "name": a.name,
                    "actor_type": a.actor_type,
                    "actor_type_label": a.get_actor_type_display(),
                    "origin": a.origin,
                    "validation_status": a.validation_status,
                    "iso3": a.iso3,
                    "evidence_count": a.evidence_count,
                }
                for a in inv.actors.all()
            ],
            "relationships": [
                {
                    "rel_key": r.rel_key,
                    "source_name": r.source_actor.name,
                    "target_name": r.target_actor.name,
                    "relationship_type": r.relationship_type,
                    "validation_status": r.validation_status,
                    "confidence": r.confidence,
                    "valid_from": r.valid_from,
                    "valid_to": r.valid_to,
                    "is_disputed": r.is_disputed,
                    "contradiction_note": r.contradiction_note,
                    "summary": r.summary,
                    "source_count": len(r.source_ids or []),
                }
                for r in inv.relationships.select_related("source_actor", "target_actor")
            ],
        }
    )


@require_GET
def investigation_timeline(request, inv_id: str):
    inv = get_object_or_404(ConflictInvestigation, investigation_id=inv_id)
    era_filter = (request.GET.get("era") or "").strip().upper()
    qs = inv.events.all()
    if era_filter in {"HISTORICAL", "MODERN"}:
        qs = qs.filter(era=era_filter)
    return JsonResponse(
        {
            "investigation_id": inv.investigation_id,
            "events": [
                {
                    "event_key": e.event_key,
                    "title": e.title,
                    "event_date": e.event_date.isoformat() if e.event_date else None,
                    "year": e.year,
                    "era": e.era,
                    "category": e.category,
                    "summary": e.summary,
                    "actor_keys": e.actor_keys,
                    "source_ids": e.source_ids,
                    "confidence": e.confidence,
                }
                for e in qs[:120]
            ],
        }
    )


@require_GET
def investigation_report(request, inv_id: str):
    inv = get_object_or_404(ConflictInvestigation, investigation_id=inv_id)
    report = getattr(inv, "report", None)
    if report is None:
        return JsonResponse(
            {"investigation_id": inv.investigation_id, "ready": False, "sections": {}},
            status=200,
        )
    return JsonResponse(
        {
            "investigation_id": inv.investigation_id,
            "ready": True,
            "executive_summary": report.executive_summary,
            "overall_confidence": report.overall_confidence,
            "provider_used": report.provider_used,
            "generated_at": report.generated_at.isoformat(),
            "sections": report.sections,
        }
    )


@require_http_methods(["GET", "POST"])
def investigation_follow_up(request, inv_id: str):
    inv = get_object_or_404(ConflictInvestigation, investigation_id=inv_id)
    if request.method == "GET":
        return JsonResponse(
            {
                "investigation_id": inv.investigation_id,
                "follow_ups": [
                    {
                        "id": fu.id,
                        "question": fu.question,
                        "answer": fu.answer,
                        "cited_finding_ids": fu.cited_finding_ids,
                        "cited_source_ids": fu.cited_source_ids,
                        "cited_actor_keys": fu.cited_actor_keys,
                        "confidence": fu.confidence,
                        "provider_used": fu.provider_used,
                        "created_at": fu.created_at.isoformat(),
                    }
                    for fu in inv.follow_ups.all()
                ],
            }
        )

    payload = _parse_json_body(request)
    question = (payload.get("question") or "").strip()
    if not question:
        return JsonResponse({"error": "Follow-up question is required."}, status=400)

    fu = answer_follow_up_question(inv, question)
    return JsonResponse(
        {
            "id": fu.id,
            "question": fu.question,
            "answer": fu.answer,
            "cited_finding_ids": fu.cited_finding_ids,
            "cited_source_ids": fu.cited_source_ids,
            "cited_actor_keys": fu.cited_actor_keys,
            "confidence": fu.confidence,
            "provider_used": fu.provider_used,
            "created_at": fu.created_at.isoformat(),
        },
        status=201,
    )


@require_GET
def investigation_evidence_registry(request, inv_id: str):
    """Phase A5 — Paginated investigation-scoped Evidence Registry API."""
    inv = get_object_or_404(ConflictInvestigation, investigation_id=inv_id)
    era = (request.GET.get("era") or "").strip().upper()
    syn = (request.GET.get("syndication_status") or "").strip().upper()
    try:
        page = max(1, int(request.GET.get("page", 1)))
        page_size = min(100, max(1, int(request.GET.get("page_size", 25))))
    except (TypeError, ValueError):
        page, page_size = 1, 25

    qs = inv.evidence_records.all()
    if era in {"MODERN", "HISTORICAL"}:
        qs = qs.filter(era_classification=era)
    if syn:
        qs = qs.filter(syndication_status=syn)

    total = qs.count()
    offset = (page - 1) * page_size
    items = [
        {
            "id": e.id,
            "evidence_key": e.evidence_key,
            "original_source_id": e.original_source_id,
            "original_source_type": e.original_source_type,
            "evidence_origin": e.evidence_origin,
            "era_classification": e.era_classification,
            "source_title": e.source_title,
            "publisher": e.publisher,
            "canonical_url": e.canonical_url,
            "original_url": e.original_url,
            "url_provenance_status": e.url_provenance_status,
            "source_domain": e.source_domain,
            "excerpt": e.excerpt,
            "published_at": e.published_at.isoformat() if e.published_at else None,
            "event_occurred_text": e.event_occurred_text or None,
            "event_date_precision": e.event_date_precision,
            "ingested_at": e.ingested_at.isoformat() if e.ingested_at else None,
            "processed_at": e.processed_at.isoformat() if e.processed_at else None,
            "retrieved_at": e.retrieved_at.isoformat(),
            "retrieval_methods": e.retrieval_methods,
            "retrieval_ranks": e.retrieval_ranks,
            "syndication_status": e.syndication_status,
            "syndication_cluster_id": e.syndication_cluster_id,
            "syndication_basis": e.syndication_basis,
            "counts_as_independent_corroboration": e.counts_as_independent_corroboration,
            "territory_attribution_status": e.territory_attribution_status,
            "provenance_limitations": e.provenance_limitations,
        }
        for e in qs[offset : offset + page_size]
    ]
    return JsonResponse(
        {
            "investigation_id": inv.investigation_id,
            "total": total,
            "page": page,
            "page_size": page_size,
            "results": items,
        }
    )


@require_GET
def investigation_claims(request, inv_id: str):
    """Phase A5 — Paginated investigation-scoped Claims, Evidence Links & Contradictions API."""
    inv = get_object_or_404(ConflictInvestigation, investigation_id=inv_id)
    status_filter = (request.GET.get("status") or "").strip().upper()
    era = (request.GET.get("era") or "").strip().upper()
    modality = (request.GET.get("modality") or "").strip().upper()
    try:
        page = max(1, int(request.GET.get("page", 1)))
        page_size = min(100, max(1, int(request.GET.get("page_size", 25))))
    except (TypeError, ValueError):
        page, page_size = 1, 25

    qs = inv.claims.prefetch_related("evidence_links__evidence").all()
    if status_filter:
        qs = qs.filter(verification_status=status_filter)
    if era in {"MODERN", "HISTORICAL"}:
        qs = qs.filter(era_classification=era)
    if modality:
        qs = qs.filter(modality=modality)

    total = qs.count()
    offset = (page - 1) * page_size
    claims_data = []
    for c in qs[offset : offset + page_size]:
        claims_data.append(
            {
                "id": c.id,
                "claim_key": c.claim_key,
                "subject": c.subject,
                "predicate": c.predicate,
                "object_entity": c.object_entity,
                "claim_text": c.claim_text,
                "era_classification": c.era_classification,
                "event_date_text": c.event_date_text,
                "event_date_precision": c.event_date_precision,
                "geographic_context": c.geographic_context,
                "extracted_actor_candidates": c.extracted_actor_candidates,
                "modality": c.modality,
                "attribution": c.attribution,
                "extraction_method": c.extraction_method,
                "extracted_at": c.extracted_at.isoformat(),
                "verification_status": c.verification_status,
                "verification_explanation": c.verification_explanation,
                "verification_method": c.verification_method,
                "verified_at": c.verified_at.isoformat() if c.verified_at else None,
                "source_record_count": c.source_record_count,
                "independent_cluster_count": c.independent_cluster_count,
                "corroborating_cluster_count": c.corroborating_cluster_count,
                "contradicting_cluster_count": c.contradicting_cluster_count,
                "review_status": c.review_status,
                "evidence_links": [
                    {
                        "evidence_id": lk.evidence_id,
                        "evidence_key": lk.evidence.evidence_key,
                        "original_source_id": lk.evidence.original_source_id,
                        "stance": lk.stance,
                        "supporting_excerpt": lk.supporting_excerpt,
                        "relevance_explanation": lk.relevance_explanation,
                        "attribution": lk.attribution,
                        "is_direct": lk.is_direct,
                        "syndication_status": lk.evidence.syndication_status,
                        "verification_method": lk.verification_method,
                    }
                    for lk in c.evidence_links.all()
                ],
            }
        )

    contradictions_data = [
        {
            "id": ct.id,
            "claim_a_id": ct.claim_a_id,
            "claim_b_id": ct.claim_b_id,
            "contradiction_type": ct.contradiction_type,
            "explanation": ct.explanation,
            "evidence_ids": ct.evidence_ids,
            "detection_method": ct.detection_method,
            "detected_at": ct.detected_at.isoformat(),
        }
        for ct in inv.claim_contradictions.all()[:50]
    ]

    return JsonResponse(
        {
            "investigation_id": inv.investigation_id,
            "total": total,
            "page": page,
            "page_size": page_size,
            "results": claims_data,
            "contradictions": contradictions_data,
        }
    )


@require_http_methods(["GET", "POST"])
def investigation_claim_reviews(request, inv_id: str, claim_id: int):
    """Phase A5 — Human Review & Annotation API scoped to investigation + claim."""
    inv = get_object_or_404(ConflictInvestigation, investigation_id=inv_id)
    claim = get_object_or_404(InvestigationClaim, pk=claim_id, investigation=inv)

    if request.method == "GET":
        anns = [
            {
                "id": a.id,
                "claim_id": a.claim_id,
                "overall_status": a.overall_status,
                "dimensions": a.dimensions,
                "rationale": a.rationale,
                "reviewer": a.reviewer,
                "reviewed_at": a.reviewed_at.isoformat() if a.reviewed_at else None,
                "created_at": a.created_at.isoformat(),
            }
            for a in claim.review_annotations.all()
        ]
        return JsonResponse(
            {
                "investigation_id": inv.investigation_id,
                "claim_id": claim.id,
                "review_status": claim.review_status,
                "annotations": anns,
            }
        )

    payload = _parse_json_body(request)
    status_val = str(payload.get("overall_status") or "").strip().upper()
    valid_statuses = {c[0] for c in ReviewAnnotationStatus.choices}
    if status_val not in valid_statuses:
        return JsonResponse(
            {"error": f"Invalid overall_status. Must be one of: {sorted(valid_statuses)}"},
            status=400,
        )

    rationale, _ = sanitize_untrusted_text(payload.get("rationale"), max_len=1000)
    if status_val != ReviewAnnotationStatus.UNREVIEWED and not rationale:
        return JsonResponse(
            {"error": "A human rationale is required for any completed review annotation."},
            status=400,
        )

    reviewer, _ = sanitize_untrusted_text(payload.get("reviewer") or "human_reviewer", max_len=120)
    dimensions = payload.get("dimensions") if isinstance(payload.get("dimensions"), dict) else {}

    now_dt = datetime.now(timezone.utc)
    ann = ClaimReviewAnnotation.objects.create(
        investigation=inv,
        claim=claim,
        overall_status=status_val,
        dimensions=dimensions,
        rationale=rationale,
        reviewer=reviewer,
        reviewed_at=now_dt if status_val != ReviewAnnotationStatus.UNREVIEWED else None,
    )
    claim.review_status = status_val
    claim.save(update_fields=["review_status"])

    return JsonResponse(
        {
            "id": ann.id,
            "investigation_id": inv.investigation_id,
            "claim_id": claim.id,
            "overall_status": ann.overall_status,
            "dimensions": ann.dimensions,
            "rationale": ann.rationale,
            "reviewer": ann.reviewer,
            "reviewed_at": ann.reviewed_at.isoformat() if ann.reviewed_at else None,
        },
        status=201,
    )


@require_GET
def investigation_actor_candidates(request, inv_id: str):
    """Phase A6A — Paginated investigation-scoped Actor Candidates & Relevance API."""
    inv = get_object_or_404(ConflictInvestigation, investigation_id=inv_id)
    rel_cat = (request.GET.get("relevance_category") or "").strip().upper()
    res_st = (request.GET.get("resolution_status") or "").strip().upper()
    etype = (request.GET.get("entity_type") or "").strip().upper()
    try:
        page = max(1, int(request.GET.get("page", 1)))
        page_size = min(100, max(1, int(request.GET.get("page_size", 25))))
    except (TypeError, ValueError):
        page, page_size = 1, 25

    qs = inv.actor_candidates.all()
    if rel_cat:
        qs = qs.filter(relevance_category=rel_cat)
    if res_st:
        qs = qs.filter(resolution_status=res_st)
    if etype:
        qs = qs.filter(entity_type=etype)

    total = qs.count()
    offset = (page - 1) * page_size
    results = [
        {
            "id": a.id,
            "candidate_key": a.candidate_key,
            "original_name": a.original_name,
            "normalized_name": a.normalized_name,
            "entity_type": a.entity_type,
            "is_starting_country": a.is_starting_country,
            "resolution_status": a.resolution_status,
            "resolved_iso3": a.resolved_iso3,
            "resolved_canonical_id": a.resolved_canonical_id,
            "resolution_method": a.resolution_method,
            "resolution_explanation": a.resolution_explanation,
            "aliases_matched": a.aliases_matched,
            "relevance_category": a.relevance_category,
            "documented_roles": a.documented_roles,
            "temporal_context": a.temporal_context,
            "relevance_explanation": a.relevance_explanation,
            "classification_method": a.classification_method,
            "supporting_claim_ids": a.supporting_claim_ids,
            "supporting_evidence_ids": a.supporting_evidence_ids,
            "contradicting_evidence_ids": a.contradicting_evidence_ids,
            "source_record_count": a.source_record_count,
            "independent_cluster_count": a.independent_cluster_count,
            "supporting_cluster_count": a.supporting_cluster_count,
            "contradicting_cluster_count": a.contradicting_cluster_count,
            "unknown_independence_count": a.unknown_independence_count,
            "review_status": a.review_status,
        }
        for a in qs[offset : offset + page_size]
    ]
    return JsonResponse(
        {
            "investigation_id": inv.investigation_id,
            "total": total,
            "page": page,
            "page_size": page_size,
            "results": results,
        }
    )


@require_GET
def investigation_relationship_candidates(request, inv_id: str):
    """Phase A6B — Paginated investigation-scoped Claim-Derived Relationship Candidates API."""
    inv = get_object_or_404(ConflictInvestigation, investigation_id=inv_id)
    vstatus = (request.GET.get("verification_status") or "").strip().upper()
    era = (request.GET.get("era") or "").strip().upper()
    try:
        page = max(1, int(request.GET.get("page", 1)))
        page_size = min(100, max(1, int(request.GET.get("page_size", 25))))
    except (TypeError, ValueError):
        page, page_size = 1, 25

    qs = inv.relationship_candidates.select_related("source_actor", "target_actor", "claim").all()
    if vstatus:
        qs = qs.filter(verification_status=vstatus)
    if era in {"MODERN", "HISTORICAL"}:
        qs = qs.filter(era_classification=era)

    total = qs.count()
    offset = (page - 1) * page_size
    results = [
        {
            "id": r.id,
            "rel_candidate_key": r.rel_candidate_key,
            "source_actor_id": r.source_actor_id,
            "source_actor_name": r.source_actor.normalized_name,
            "target_actor_id": r.target_actor_id,
            "target_actor_name": r.target_actor.normalized_name,
            "original_predicate": r.original_predicate,
            "normalized_relationship_type": r.normalized_relationship_type,
            "direction": r.direction,
            "claim_id": r.claim_id,
            "original_claim_text": r.original_claim_text,
            "evidence_ids": r.evidence_ids,
            "attribution": r.attribution,
            "modality": r.modality,
            "era_classification": r.era_classification,
            "event_start_text": r.event_start_text,
            "event_end_text": r.event_end_text,
            "event_date_precision": r.event_date_precision,
            "geographic_context": r.geographic_context,
            "source_record_count": r.source_record_count,
            "independent_cluster_count": r.independent_cluster_count,
            "supporting_cluster_count": r.supporting_cluster_count,
            "contradicting_cluster_count": r.contradicting_cluster_count,
            "unknown_independence_count": r.unknown_independence_count,
            "verification_status": r.verification_status,
            "verification_explanation": r.verification_explanation,
            "verification_method": r.verification_method,
            "verified_at": r.verified_at.isoformat() if r.verified_at else None,
            "review_status": r.review_status,
        }
        for r in qs[offset : offset + page_size]
    ]
    return JsonResponse(
        {
            "investigation_id": inv.investigation_id,
            "total": total,
            "page": page,
            "page_size": page_size,
            "results": results,
        }
    )


def _handle_a6_review(request, inv: ConflictInvestigation, *, target_type: str, target_obj):
    if request.method == "GET":
        anns = [
            {
                "id": a.id,
                "target_type": a.target_type,
                "overall_status": a.overall_status,
                "dimensions": a.dimensions,
                "rationale": a.rationale,
                "reviewer": a.reviewer,
                "reviewed_at": a.reviewed_at.isoformat() if a.reviewed_at else None,
            }
            for a in target_obj.review_annotations.all()
        ]
        return JsonResponse(
            {
                "investigation_id": inv.investigation_id,
                "target_type": target_type,
                "target_id": target_obj.id,
                "review_status": target_obj.review_status,
                "annotations": anns,
            }
        )

    payload = _parse_json_body(request)
    status_val = str(payload.get("overall_status") or "").strip().upper()
    valid_statuses = {c[0] for c in ReviewAnnotationStatus.choices}
    if status_val not in valid_statuses:
        return JsonResponse({"error": f"Invalid overall_status. Must be one of: {sorted(valid_statuses)}"}, status=400)

    rationale, _ = sanitize_untrusted_text(payload.get("rationale"), max_len=1000)
    if status_val != ReviewAnnotationStatus.UNREVIEWED and not rationale:
        return JsonResponse({"error": "A human rationale is required for completed reviews."}, status=400)

    reviewer, _ = sanitize_untrusted_text(payload.get("reviewer") or "human_reviewer", max_len=120)
    dimensions = payload.get("dimensions") if isinstance(payload.get("dimensions"), dict) else {}
    now_dt = datetime.now(timezone.utc)

    create_kwargs = {
        "investigation": inv,
        "target_type": target_type,
        "overall_status": status_val,
        "dimensions": dimensions,
        "rationale": rationale,
        "reviewer": reviewer,
        "reviewed_at": now_dt if status_val != ReviewAnnotationStatus.UNREVIEWED else None,
    }
    if target_type == ActorRelationshipReviewAnnotation.TargetType.ACTOR:
        create_kwargs["actor_candidate"] = target_obj
    else:
        create_kwargs["relationship_candidate"] = target_obj

    ann = ActorRelationshipReviewAnnotation.objects.create(**create_kwargs)
    target_obj.review_status = status_val
    target_obj.save(update_fields=["review_status"])

    return JsonResponse(
        {
            "id": ann.id,
            "investigation_id": inv.investigation_id,
            "target_type": target_type,
            "target_id": target_obj.id,
            "overall_status": ann.overall_status,
            "dimensions": ann.dimensions,
            "rationale": ann.rationale,
            "reviewer": ann.reviewer,
            "reviewed_at": ann.reviewed_at.isoformat() if ann.reviewed_at else None,
        },
        status=201,
    )


@require_http_methods(["GET", "POST"])
def investigation_actor_candidate_reviews(request, inv_id: str, actor_id: int):
    inv = get_object_or_404(ConflictInvestigation, investigation_id=inv_id)
    actor = get_object_or_404(ActorCandidate, pk=actor_id, investigation=inv)
    return _handle_a6_review(
        request, inv, target_type=ActorRelationshipReviewAnnotation.TargetType.ACTOR, target_obj=actor
    )


@require_http_methods(["GET", "POST"])
def investigation_relationship_candidate_reviews(request, inv_id: str, rel_id: int):
    inv = get_object_or_404(ConflictInvestigation, investigation_id=inv_id)
    rel = get_object_or_404(VerifiedRelationshipCandidate, pk=rel_id, investigation=inv)
    return _handle_a6_review(
        request, inv, target_type=ActorRelationshipReviewAnnotation.TargetType.RELATIONSHIP, target_obj=rel
    )


@require_GET
def investigation_a6_evaluation(request, inv_id: str):
    """Phase A6 — Evaluation summary strictly separating automated vs human-reviewed classifications."""
    from conflict_corridor.evaluation.metrics import compute_claim_review_metrics

    inv = get_object_or_404(ConflictInvestigation, investigation_id=inv_id)
    actors = list(inv.actor_candidates.all())
    rels = list(inv.relationship_candidates.all())

    actor_anns = list(
        inv.a6_review_annotations.filter(target_type=ActorRelationshipReviewAnnotation.TargetType.ACTOR)
        .values("overall_status")
    )
    rel_anns = list(
        inv.a6_review_annotations.filter(target_type=ActorRelationshipReviewAnnotation.TargetType.RELATIONSHIP)
        .values("overall_status")
    )

    return JsonResponse(
        {
            "investigation_id": inv.investigation_id,
            "automated_summary": {
                "total_actor_candidates": len(actors),
                "unreviewed_actors": sum(1 for a in actors if a.review_status == ReviewAnnotationStatus.UNREVIEWED),
                "unresolved_or_ambiguous_identities": sum(
                    1 for a in actors if a.resolution_status in {IdentityResolutionStatus.AMBIGUOUS, IdentityResolutionStatus.UNRESOLVED}
                ),
                "total_relationship_candidates": len(rels),
                "unreviewed_relationships": sum(1 for r in rels if r.review_status == ReviewAnnotationStatus.UNREVIEWED),
                "disputed_relationships": sum(
                    1 for r in rels if r.verification_status == RelationshipVerificationStatus.DISPUTED
                ),
            },
            "human_reviewed_actor_metrics": compute_claim_review_metrics(actor_anns),
            "human_reviewed_relationship_metrics": compute_claim_review_metrics(rel_anns),
        }
    )


# =============================================================================
# Phase A7 — Human Evaluation, Benchmarking, Disagreement & Adjudication APIs
# =============================================================================


def _verify_record_belongs_to_investigation(
    inv: ConflictInvestigation, record_type: str, record_id: int
) -> bool:
    """Enforce strict investigation isolation for Phase A7 annotations."""
    rt = (record_type or "").strip().lower()
    if rt == "evidence":
        return EvidenceRecord.objects.filter(pk=record_id, investigation=inv).exists()
    if rt == "claim":
        return InvestigationClaim.objects.filter(pk=record_id, investigation=inv).exists()
    if rt == "actor":
        return ActorCandidate.objects.filter(pk=record_id, investigation=inv).exists()
    if rt == "relationship":
        return VerifiedRelationshipCandidate.objects.filter(pk=record_id, investigation=inv).exists()
    if rt == "benchmark_item":
        return EvaluationBenchmarkItem.objects.filter(pk=record_id, investigation=inv).exists()
    return False


@require_GET
def evaluation_coverage_audit(request):
    """Phase A7.1 — Real-time human annotation coverage audit across all evaluation dimensions."""
    from conflict_corridor.evaluation.a7_evaluator import build_annotation_coverage_audit

    return JsonResponse(build_annotation_coverage_audit())


@require_http_methods(["GET", "POST"])
def investigation_a7_annotations(request, inv_id: str):
    """
    Phase A7.3 — Versioned, immutable-history human evaluation annotations.
    Supports multi-reviewer independent annotations, disagreement detection,
    and explicit superseding without overwriting prior reviews.
    """
    inv = get_object_or_404(ConflictInvestigation, investigation_id=inv_id)

    if request.method == "GET":
        dimension = (request.GET.get("dimension") or "").strip().upper()
        record_type = (request.GET.get("record_type") or "").strip().lower()
        qs = inv.human_evaluation_annotations.all()
        if dimension:
            qs = qs.filter(dimension=dimension)
        if record_type:
            qs = qs.filter(record_type=record_type)

        results = [
            {
                "id": a.id,
                "benchmark_item_id": a.benchmark_item_id,
                "record_type": a.record_type,
                "record_id": a.record_id,
                "dimension": a.dimension,
                "label": a.label,
                "specific_label": a.specific_label,
                "rationale": a.rationale,
                "evidence_excerpt": a.evidence_excerpt,
                "reviewer_id": a.reviewer_id,
                "annotation_version": a.annotation_version,
                "is_independent_review": a.is_independent_review,
                "adjudication_status": a.adjudication_status,
                "adjudicated_by": a.adjudicated_by,
                "adjudication_rationale": a.adjudication_rationale,
                "supersedes_id": a.supersedes_id,
                "created_at": a.created_at.isoformat(),
            }
            for a in qs[:200]
        ]
        return JsonResponse(
            {
                "investigation_id": inv.investigation_id,
                "total": qs.count(),
                "annotations": results,
            }
        )

    payload = _parse_json_body(request)
    record_type = str(payload.get("record_type") or "").strip().lower()
    try:
        record_id = int(payload.get("record_id"))
    except (TypeError, ValueError):
        return JsonResponse({"error": "record_id must be a valid integer."}, status=400)

    if not _verify_record_belongs_to_investigation(inv, record_type, record_id):
        return JsonResponse(
            {"error": f"Record {record_type}:{record_id} not found in investigation {inv.investigation_id}."},
            status=404,
        )

    dimension = str(payload.get("dimension") or "").strip().upper()
    valid_dimensions = {c[0] for c in EvaluationDimension.choices}
    if dimension not in valid_dimensions:
        return JsonResponse(
            {"error": f"Invalid dimension. Must be one of: {sorted(valid_dimensions)}"},
            status=400,
        )

    label = str(payload.get("label") or "").strip().upper()
    valid_labels = {c[0] for c in EvaluationOutcome.choices}
    if label not in valid_labels:
        return JsonResponse(
            {"error": f"Invalid label. Must be one of: {sorted(valid_labels)}"},
            status=400,
        )

    rationale, _ = sanitize_untrusted_text(payload.get("rationale"), max_len=2000)
    if not rationale:
        return JsonResponse({"error": "A non-empty human rationale is required."}, status=400)

    reviewer_id, _ = sanitize_untrusted_text(payload.get("reviewer_id"), max_len=120)
    if not reviewer_id:
        return JsonResponse({"error": "reviewer_id is required."}, status=400)

    specific_label, _ = sanitize_untrusted_text(payload.get("specific_label") or "", max_len=64)
    evidence_excerpt, _ = sanitize_untrusted_text(payload.get("evidence_excerpt") or "", max_len=1000)
    is_independent = bool(payload.get("is_independent_review", True))

    benchmark_item = None
    if payload.get("benchmark_item_id") is not None:
        benchmark_item = get_object_or_404(
            EvaluationBenchmarkItem,
            pk=payload["benchmark_item_id"],
            investigation=inv,
        )

    supersedes = None
    version = 1
    if payload.get("supersedes_id") is not None:
        supersedes = get_object_or_404(
            HumanEvaluationAnnotation,
            pk=payload["supersedes_id"],
            investigation=inv,
        )
        version = supersedes.annotation_version + 1
    else:
        prior_same_reviewer = (
            HumanEvaluationAnnotation.objects.filter(
                investigation=inv,
                record_type=record_type,
                record_id=record_id,
                dimension=dimension,
                reviewer_id=reviewer_id,
                is_independent_review=is_independent,
            )
            .order_by("-annotation_version", "-id")
            .first()
        )
        if prior_same_reviewer is not None:
            supersedes = prior_same_reviewer
            version = prior_same_reviewer.annotation_version + 1

    ann = HumanEvaluationAnnotation.objects.create(
        investigation=inv,
        benchmark_item=benchmark_item,
        record_type=record_type,
        record_id=record_id,
        dimension=dimension,
        label=label,
        specific_label=specific_label,
        rationale=rationale,
        evidence_excerpt=evidence_excerpt,
        reviewer_id=reviewer_id,
        annotation_version=version,
        is_independent_review=is_independent,
        adjudication_status=AdjudicationStatus.PENDING,
        supersedes=supersedes,
    )

    # Detect agreement vs disagreement across latest independent reviews per reviewer
    if is_independent:
        ind_anns = list(
            HumanEvaluationAnnotation.objects.filter(
                investigation=inv,
                record_type=record_type,
                record_id=record_id,
                dimension=dimension,
                is_independent_review=True,
            ).order_by("annotation_version", "id")
        )
        latest_by_reviewer: dict[str, HumanEvaluationAnnotation] = {}
        for item in ind_anns:
            latest_by_reviewer[item.reviewer_id] = item

        if len(latest_by_reviewer) >= 2:
            distinct_labels = {item.label for item in latest_by_reviewer.values()}
            new_status = (
                AdjudicationStatus.AGREED if len(distinct_labels) == 1 else AdjudicationStatus.DISAGREED
            )
            ids_to_update = [
                item.id
                for item in latest_by_reviewer.values()
                if item.adjudication_status != AdjudicationStatus.ADJUDICATED
            ]
            if ids_to_update:
                HumanEvaluationAnnotation.objects.filter(id__in=ids_to_update).update(
                    adjudication_status=new_status
                )
                ann.refresh_from_db()

    return JsonResponse(
        {
            "id": ann.id,
            "investigation_id": inv.investigation_id,
            "record_type": ann.record_type,
            "record_id": ann.record_id,
            "dimension": ann.dimension,
            "label": ann.label,
            "specific_label": ann.specific_label,
            "rationale": ann.rationale,
            "reviewer_id": ann.reviewer_id,
            "annotation_version": ann.annotation_version,
            "is_independent_review": ann.is_independent_review,
            "adjudication_status": ann.adjudication_status,
            "supersedes_id": ann.supersedes_id,
            "created_at": ann.created_at.isoformat(),
        },
        status=201,
    )


@require_POST
def investigation_a7_adjudicate(request, inv_id: str):
    """
    Phase A7.3 — Explicit adjudication endpoint for reviewer disagreements.
    Preserves all prior reviewer annotations intact and records a versioned
    ADJUDICATED resolution with mandatory adjudicator rationale.
    """
    inv = get_object_or_404(ConflictInvestigation, investigation_id=inv_id)
    payload = _parse_json_body(request)

    record_type = str(payload.get("record_type") or "").strip().lower()
    try:
        record_id = int(payload.get("record_id"))
    except (TypeError, ValueError):
        return JsonResponse({"error": "record_id must be a valid integer."}, status=400)

    if not _verify_record_belongs_to_investigation(inv, record_type, record_id):
        return JsonResponse(
            {"error": f"Record {record_type}:{record_id} not found in investigation {inv.investigation_id}."},
            status=404,
        )

    dimension = str(payload.get("dimension") or "").strip().upper()
    valid_dimensions = {c[0] for c in EvaluationDimension.choices}
    if dimension not in valid_dimensions:
        return JsonResponse(
            {"error": f"Invalid dimension. Must be one of: {sorted(valid_dimensions)}"},
            status=400,
        )

    final_label = str(payload.get("final_label") or "").strip().upper()
    valid_labels = {c[0] for c in EvaluationOutcome.choices}
    if final_label not in valid_labels:
        return JsonResponse(
            {"error": f"Invalid final_label. Must be one of: {sorted(valid_labels)}"},
            status=400,
        )

    adjudicated_by, _ = sanitize_untrusted_text(payload.get("adjudicated_by"), max_len=120)
    if not adjudicated_by:
        return JsonResponse({"error": "adjudicated_by is required."}, status=400)

    adjudication_rationale, _ = sanitize_untrusted_text(payload.get("adjudication_rationale"), max_len=2000)
    if not adjudication_rationale:
        return JsonResponse({"error": "adjudication_rationale is required."}, status=400)

    specific_label, _ = sanitize_untrusted_text(payload.get("specific_label") or "", max_len=64)

    existing_qs = HumanEvaluationAnnotation.objects.filter(
        investigation=inv,
        record_type=record_type,
        record_id=record_id,
        dimension=dimension,
    )
    if not existing_qs.exists():
        return JsonResponse(
            {"error": "Cannot adjudicate an item with no existing reviewer annotations."},
            status=400,
        )

    max_ver = max(existing_qs.values_list("annotation_version", flat=True))
    existing_qs.update(
        adjudication_status=AdjudicationStatus.ADJUDICATED,
        adjudicated_by=adjudicated_by,
        adjudication_rationale=adjudication_rationale,
    )

    adj = HumanEvaluationAnnotation.objects.create(
        investigation=inv,
        benchmark_item=existing_qs.first().benchmark_item,
        record_type=record_type,
        record_id=record_id,
        dimension=dimension,
        label=final_label,
        specific_label=specific_label,
        rationale=adjudication_rationale,
        reviewer_id=adjudicated_by,
        annotation_version=max_ver + 1,
        is_independent_review=False,
        adjudication_status=AdjudicationStatus.ADJUDICATED,
        adjudicated_by=adjudicated_by,
        adjudication_rationale=adjudication_rationale,
    )

    return JsonResponse(
        {
            "id": adj.id,
            "investigation_id": inv.investigation_id,
            "record_type": adj.record_type,
            "record_id": adj.record_id,
            "dimension": adj.dimension,
            "final_label": adj.label,
            "adjudication_status": adj.adjudication_status,
            "adjudicated_by": adj.adjudicated_by,
            "adjudication_rationale": adj.adjudication_rationale,
            "annotation_version": adj.annotation_version,
            "created_at": adj.created_at.isoformat(),
        },
        status=201,
    )


@require_GET
def investigation_a7_evaluation(request, inv_id: str):
    """Phase A7 — Comprehensive human evaluation, IAA, false-verified safety & calibration-guard report."""
    from conflict_corridor.evaluation.a7_evaluator import build_investigation_evaluation_report

    inv = get_object_or_404(ConflictInvestigation, investigation_id=inv_id)
    return JsonResponse(build_investigation_evaluation_report(inv))


# =============================================================================
# Phase A8 — Grounded Autonomous Conflict Research Agent APIs (PG-Only)
# =============================================================================


@require_http_methods(["GET", "POST"])
def investigation_research_plan(request, inv_id: str):
    """Phase A8.2 — Get or generate a persistent, non-presumptive ResearchPlan."""
    from conflict_corridor.services.research_planner import build_research_plan

    inv = get_object_or_404(ConflictInvestigation, investigation_id=inv_id)
    if request.method == "POST":
        payload = _parse_json_body(request)
        force_new = bool(payload.get("force_new_version", False))
        try:
            plan = build_research_plan(inv, force_new_version=force_new)
        except ValueError as exc:
            return JsonResponse({"error": str(exc)}, status=400)
        status_code = 201
    else:
        plan = inv.research_plans.first()
        if plan is None:
            return JsonResponse({"investigation_id": inv.investigation_id, "plan": None, "tasks": []})
        status_code = 200

    tasks = [
        {
            "id": t.id,
            "task_key": t.task_key,
            "category": t.category,
            "research_question": t.research_question,
            "objective": t.objective,
            "required_evidence_type": t.required_evidence_type,
            "starting_entities": t.starting_entities,
            "temporal_scope": t.temporal_scope,
            "retrieval_strategy": t.retrieval_strategy,
            "priority_tier": t.priority_tier,
            "priority_rationale": t.priority_rationale,
            "completion_criteria": t.completion_criteria,
            "status": t.status,
            "is_duplicate": t.is_duplicate,
        }
        for t in plan.tasks.all()
    ]
    return JsonResponse(
        {
            "investigation_id": inv.investigation_id,
            "plan": {
                "id": plan.id,
                "plan_version": plan.plan_version,
                "research_question": plan.research_question,
                "starting_iso3s": plan.starting_iso3s,
                "depth": plan.depth,
                "date_scope": plan.date_scope,
                "external_search_available": plan.external_search_available,
                "deterministic_mode": plan.deterministic_mode,
                "provider_metadata": plan.provider_metadata,
                "status": plan.status,
                "termination_reason": plan.termination_reason,
                "created_at": plan.created_at.isoformat(),
            },
            "tasks": tasks,
        },
        status=status_code,
    )


@require_POST
def investigation_autonomous_run(request, inv_id: str):
    """Phase A8.3 — Execute a bounded, PostgreSQL-only autonomous research run (ZERO Neo4j writes)."""
    from conflict_corridor.services.autonomous_orchestrator import execute_autonomous_research

    inv = get_object_or_404(ConflictInvestigation, investigation_id=inv_id)
    payload = _parse_json_body(request)
    try:
        res = execute_autonomous_research(
            inv.investigation_id,
            max_iterations=payload.get("max_iterations"),
            max_sources=payload.get("max_sources"),
            max_model_calls=payload.get("max_model_calls"),
            timeout_seconds=payload.get("timeout_seconds"),
            resume=bool(payload.get("resume", False)),
        )
    except ValueError as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    return JsonResponse(res, status=200)


@require_GET
def investigation_research_activity(request, inv_id: str):
    """Phase A8.14 — Structured research plan, iterations, contradictions & gaps for UI & audit."""
    inv = get_object_or_404(ConflictInvestigation, investigation_id=inv_id)
    plan = inv.research_plans.first()
    tasks = (
        [
            {
                "task_key": t.task_key,
                "category": t.category,
                "research_question": t.research_question,
                "priority_tier": t.priority_tier,
                "status": t.status,
                "retrieval_strategy": t.retrieval_strategy,
                "priority_rationale": t.priority_rationale,
            }
            for t in plan.tasks.all()
        ]
        if plan
        else []
    )
    iterations = [
        {
            "iteration_number": it.iteration_number,
            "task_key": it.task.task_key if it.task else None,
            "research_question": it.research_question,
            "retrieval_method": it.retrieval_method,
            "action_rationale": it.action_rationale,
            "retrieved_sources_count": len(it.retrieved_source_ids or []),
            "new_evidence_count": len(it.new_evidence_ids or []),
            "new_claims_count": len(it.new_claim_ids or []),
            "new_actors_count": len(it.new_actor_candidate_ids or []),
            "new_relationships_count": len(it.new_relationship_candidate_ids or []),
            "verification_outcomes": it.verification_outcomes,
            "termination_reason": it.termination_reason,
            "started_at": it.started_at.isoformat(),
            "finished_at": it.finished_at.isoformat() if it.finished_at else None,
        }
        for it in inv.research_iterations.select_related("task").all()[:50]
    ]
    contradictions = [
        {
            "analysis_key": ca.analysis_key,
            "category": ca.contradiction_category,
            "side_a_summary": ca.side_a_summary,
            "side_b_summary": ca.side_b_summary,
            "claim_ids": ca.claim_ids,
            "evidence_ids": ca.evidence_ids,
            "follow_up_questions": ca.follow_up_questions,
            "assessment_notes": ca.assessment_notes,
        }
        for ca in inv.contradiction_analyses.all()[:50]
    ]
    gaps = [
        {
            "gap_key": g.gap_key,
            "gap_type": g.gap_type,
            "description": g.description,
            "why_it_matters": g.why_it_matters,
            "missing_evidence_type": g.missing_evidence_type,
            "dataset_availability": g.dataset_availability,
            "status": g.status,
            "suggested_next_query": g.suggested_next_query,
        }
        for g in inv.research_gaps.all()[:50]
    ]

    return JsonResponse(
        {
            "investigation_id": inv.investigation_id,
            "status": inv.status,
            "current_stage": inv.current_stage,
            "counts_disclaimer": "Activity counts show pipeline progress only and do not represent empirical accuracy.",
            "progress_counts": {
                "sources_examined": inv.sources.count(),
                "evidence_records": inv.evidence_records.count(),
                "claims_analyzed": inv.claims.count(),
                "actors_proposed": inv.actor_candidates.count(),
                "relationships_proposed": inv.relationship_candidates.count(),
                "contradictions_analyzed": len(contradictions),
                "unresolved_gaps": sum(1 for g in gaps if g["status"] != "ADDRESSED"),
            },
            "plan": (
                {
                    "plan_version": plan.plan_version,
                    "status": plan.status,
                    "termination_reason": plan.termination_reason,
                    "deterministic_mode": plan.deterministic_mode,
                    "external_search_available": plan.external_search_available,
                    "provider_metadata": plan.provider_metadata,
                }
                if plan
                else None
            ),
            "tasks": tasks,
            "iterations": iterations,
            "contradictions": contradictions,
            "gaps": gaps,
        }
    )


# =============================================================================
# Phase A9 — Controlled, Reversible Neo4j Graph Projection APIs
# =============================================================================


def _authorize_projection_mutation(request) -> tuple[bool, str]:
    """
    Phase A9.11 — Separate read permissions from projection/rollback mutations.
    Requires authenticated staff user OR explicit operator authorization header.
    """
    import os

    if getattr(request, "user", None) and request.user.is_authenticated and request.user.is_staff:
        return True, f"staff:{request.user.username}"
    expected_tok = os.environ.get("PROJECTION_OPERATOR_TOKEN", "authorized_operator")
    provided = request.META.get("HTTP_X_PROJECTION_OPERATOR", "").strip()
    if provided and provided == expected_tok:
        return True, "operator_header"
    return False, ""


def _reject_arbitrary_cypher(payload: dict[str, Any]) -> JsonResponse | None:
    if any(k.lower() in {"cypher", "query", "raw_cypher", "statement"} for k in payload.keys()):
        return JsonResponse(
            {"error": "Arbitrary Cypher execution is strictly prohibited."},
            status=400,
        )
    return None


@require_GET
def investigation_projection_preview(request, inv_id: str):
    """Phase A9.8 — Read-only dry-run eligibility preview (ZERO Neo4j writes)."""
    from conflict_corridor.services.neo4j_projection import preview_investigation_projection

    inv = get_object_or_404(ConflictInvestigation, investigation_id=inv_id)
    return JsonResponse(preview_investigation_projection(inv, triggered_by="preview_api"))


@require_POST
def investigation_projection_execute(request, inv_id: str):
    """Phase A9.6 — Authorized, idempotent, optimistic-concurrency Neo4j projection."""
    from conflict_corridor.services.neo4j_projection import execute_investigation_projection

    allowed, actor_label = _authorize_projection_mutation(request)
    if not allowed:
        return JsonResponse(
            {"error": "Explicit operator or staff authorization is required for graph projection."},
            status=403,
        )
    inv = get_object_or_404(ConflictInvestigation, investigation_id=inv_id)
    payload = _parse_json_body(request)
    cypher_err = _reject_arbitrary_cypher(payload)
    if cypher_err:
        return cypher_err

    res = execute_investigation_projection(
        inv,
        triggered_by=actor_label,
        expected_latest_version=payload.get("expected_latest_version"),
    )
    status_code = 409 if res.get("status") == "VERSION_CONFLICT" else 200
    return JsonResponse(res, status=status_code)


@require_GET
def investigation_projection_status(request, inv_id: str):
    """Phase A9.9 & A9.11 — Read-only projection status, ledger, and blocked candidate inspection."""
    from conflict_corridor.services.neo4j_projection import inspect_projected_graph

    inv = get_object_or_404(ConflictInvestigation, investigation_id=inv_id)
    return JsonResponse(inspect_projected_graph(inv))


@require_POST
def investigation_projection_reconcile(request, inv_id: str):
    """Phase A9.8 & A9.12 — Authorized reconciliation of Neo4j against authoritative PostgreSQL."""
    from conflict_corridor.services.neo4j_projection import reconcile_investigation_projection

    allowed, actor_label = _authorize_projection_mutation(request)
    if not allowed:
        return JsonResponse(
            {"error": "Explicit operator or staff authorization is required for graph reconciliation."},
            status=403,
        )
    inv = get_object_or_404(ConflictInvestigation, investigation_id=inv_id)
    payload = _parse_json_body(request)
    cypher_err = _reject_arbitrary_cypher(payload)
    if cypher_err:
        return cypher_err

    return JsonResponse(reconcile_investigation_projection(inv, triggered_by=actor_label))


@require_POST
def investigation_projection_rollback(request, inv_id: str):
    """Phase A9.8 — Authorized reference-aware rollback of a specific projection_id."""
    from conflict_corridor.models import GraphProjectionRun
    from conflict_corridor.services.neo4j_projection import rollback_investigation_projection

    allowed, _ = _authorize_projection_mutation(request)
    if not allowed:
        return JsonResponse(
            {"error": "Explicit operator or staff authorization is required for projection rollback."},
            status=403,
        )
    inv = get_object_or_404(ConflictInvestigation, investigation_id=inv_id)
    payload = _parse_json_body(request)
    cypher_err = _reject_arbitrary_cypher(payload)
    if cypher_err:
        return cypher_err

    proj_id = str(payload.get("projection_id") or "").strip()
    if not proj_id:
        return JsonResponse({"error": "projection_id is required for rollback."}, status=400)
    if not GraphProjectionRun.objects.filter(projection_id=proj_id, investigation=inv).exists():
        return JsonResponse({"error": f"Projection {proj_id} not found in investigation {inv.investigation_id}."}, status=404)

    reason, _ = sanitize_untrusted_text(payload.get("reason") or "Operator rollback", max_len=500)
    return JsonResponse(rollback_investigation_projection(inv, proj_id, reason=reason))


@require_GET
def investigation_projection_element_provenance(request, inv_id: str, element_type: str, pg_id: int):
    """Phase A9.9 — Read-only provenance inspection for a single projected actor or relationship."""
    from conflict_corridor.services.graph_projection_eligibility import get_human_review_state

    inv = get_object_or_404(ConflictInvestigation, investigation_id=inv_id)
    et = element_type.strip().lower()
    if et == "actor":
        obj = get_object_or_404(ActorCandidate, pk=pg_id, investigation=inv)
        human = get_human_review_state(inv, "actor", obj.id)
        return JsonResponse(
            {
                "investigation_id": inv.investigation_id,
                "element_type": "ACTOR",
                "postgres_record_id": obj.id,
                "name": obj.normalized_name,
                "entity_type": obj.entity_type,
                "resolution_status": obj.resolution_status,
                "relevance_category": obj.relevance_category,
                "temporal_context": obj.temporal_context,
                "supporting_claim_ids": obj.supporting_claim_ids,
                "supporting_evidence_ids": obj.supporting_evidence_ids,
                **human,
            }
        )
    if et == "relationship":
        obj = get_object_or_404(
            VerifiedRelationshipCandidate.objects.select_related("source_actor", "target_actor", "claim"),
            pk=pg_id,
            investigation=inv,
        )
        human = get_human_review_state(inv, "relationship", obj.id)
        return JsonResponse(
            {
                "investigation_id": inv.investigation_id,
                "element_type": "RELATIONSHIP",
                "postgres_record_id": obj.id,
                "source_actor": obj.source_actor.normalized_name,
                "target_actor": obj.target_actor.normalized_name,
                "original_predicate": obj.original_predicate,
                "normalized_relationship_type": obj.normalized_relationship_type,
                "direction": obj.direction,
                "era_classification": obj.era_classification,
                "event_start_text": obj.event_start_text,
                "event_end_text": obj.event_end_text,
                "pipeline_verification_status": obj.verification_status,
                "claim_id": obj.claim_id,
                "claim_text": obj.original_claim_text,
                "evidence_ids": obj.evidence_ids,
                "independent_cluster_count": obj.independent_cluster_count,
                **human,
            }
        )
    return JsonResponse({"error": "element_type must be 'actor' or 'relationship'."}, status=400)


# =============================================================================
# Phase A10 — Continuous Intelligence Acquisition & On-Demand Research APIs
# =============================================================================


@require_GET
def external_sources_list(request):
    """Phase A10.15 — List registered external intelligence providers (zero secrets exposed)."""
    from conflict_corridor.providers.registry import get_provider_registry, sync_provider_registry_to_db

    providers = sync_provider_registry_to_db()
    reg = get_provider_registry()
    items = []
    for p in providers:
        conn = reg.get(p.provider_id)
        items.append(
            {
                "provider_id": p.provider_id,
                "provider_name": p.provider_name,
                "provider_category": p.provider_category,
                "endpoint_identifier": p.endpoint_identifier,
                "auth_type": p.auth_type,
                "is_enabled": p.is_enabled,
                "has_credentials": conn.has_credentials() if conn else False,
                "missing_credentials": conn.missing_credential_names() if conn else [],
                "health_status": p.health_status,
                "dataset_version": p.dataset_version,
                "licensing_metadata": p.licensing_metadata,
                "retention_policy": p.retention_policy,
            }
        )
    return JsonResponse({"providers": items, "total": len(items)})


@require_GET
def external_sources_health(request):
    """Phase A10.11 & A10.1 — Provider health, schedule & freshness telemetry (no reliability scores)."""
    from conflict_corridor.providers.registry import get_provider_registry, sync_provider_registry_to_db
    from conflict_corridor.services.continuous_ingestion import get_provider_schedule_map

    providers = sync_provider_registry_to_db()
    reg = get_provider_registry()
    sched_map = get_provider_schedule_map()
    health_rows = []
    for p in providers:
        conn = reg.get(p.provider_id)
        sched = sched_map.get(p.provider_id)
        last_outcome = (p.config_metadata or {}).get("last_run_outcome") or ""
        if not p.is_enabled:
            op_state = "DISABLED"
        elif conn and not conn.has_credentials():
            op_state = "CREDENTIALS_MISSING"
        elif last_outcome in {"AUTH_FAILED", "TIMED_OUT", "RATE_LIMITED", "CHECKED_ZERO_RESULTS"}:
            op_state = last_outcome
        elif sched:
            op_state = "SCHEDULED"
        else:
            op_state = "ENABLED_UNSCHEDULED"

        health_rows.append(
            {
                "provider_id": p.provider_id,
                "provider_name": p.provider_name,
                "provider_category": p.provider_category,
                "is_enabled": p.is_enabled,
                "is_scheduled": bool(sched),
                "beat_schedule_key": sched["beat_key"] if sched else None,
                "beat_schedule": sched["schedule"] if sched else None,
                "operational_state": op_state,
                "last_run_outcome": last_outcome or None,
                "health_status": p.health_status,
                "has_credentials": conn.has_credentials() if conn else False,
                "missing_credentials": conn.missing_credential_names() if conn else [],
                "last_attempted_fetch": p.last_attempted_fetch.isoformat() if p.last_attempted_fetch else None,
                "last_successful_fetch": p.last_successful_fetch.isoformat() if p.last_successful_fetch else None,
                "last_failed_fetch": p.last_failed_fetch.isoformat() if p.last_failed_fetch else None,
                "latest_publication_date": p.latest_publication_date.isoformat() if p.latest_publication_date else None,
                "consecutive_failures": p.consecutive_failures,
                "rate_limit_state": p.rate_limit_state,
                "avg_retrieval_duration_ms": p.avg_retrieval_duration_ms,
                "records_retrieved_total": p.records_retrieved_total,
                "records_updated_total": p.records_updated_total,
                "duplicate_records_total": p.duplicate_records_total,
                "records_rejected_total": p.records_rejected_total,
                "last_cursor": p.last_cursor,
            }
        )
    return JsonResponse({"providers": health_rows})


@require_GET
def external_sources_coverage(request):
    """Phase A10.12 — Historical & dataset coverage across external providers."""
    from conflict_corridor.models import ExternalIntelligenceRecord
    from conflict_corridor.providers.registry import sync_provider_registry_to_db

    providers = sync_provider_registry_to_db()
    rows = []
    for p in providers:
        rec_qs = ExternalIntelligenceRecord.objects.filter(provider=p)
        rows.append(
            {
                "provider_id": p.provider_id,
                "provider_name": p.provider_name,
                "provider_category": p.provider_category,
                "dataset_version": p.dataset_version,
                "earliest_available_date": p.earliest_available_date or None,
                "latest_available_date": p.latest_available_date or None,
                "backfill_status": p.backfill_status,
                "last_backfill_at": p.last_backfill_at.isoformat() if p.last_backfill_at else None,
                "stored_records": rec_qs.count(),
                "records_without_url": rec_qs.exclude(provenance_status="PRESENT").count(),
                "records_unknown_event_date": rec_qs.filter(event_occurred_text="UNKNOWN").count(),
                "records_pending_verification": rec_qs.filter(re_evaluation_status="PENDING_VERIFICATION").count(),
            }
        )
    return JsonResponse({"coverage": rows})


@require_GET
def external_ingestion_status(request):
    """Phase A10.15 — Aggregate continuous ingestion status."""
    from conflict_corridor.models import ExternalIngestionRun, ExternalIntelligenceRecord
    from conflict_corridor.providers.registry import sync_provider_registry_to_db

    providers = sync_provider_registry_to_db()
    runs_qs = ExternalIngestionRun.objects.all()
    return JsonResponse(
        {
            "providers_total": len(providers),
            "providers_healthy": sum(1 for p in providers if p.health_status == "HEALTHY"),
            "providers_credentials_missing": sum(1 for p in providers if p.health_status == "CREDENTIALS_MISSING"),
            "total_external_records": ExternalIntelligenceRecord.objects.count(),
            "successful_runs": runs_qs.filter(status="COMPLETED").count(),
            "failed_runs": runs_qs.filter(status__in=["FAILED", "RATE_LIMITED"]).count(),
        }
    )


@require_http_methods(["GET", "POST"])
def external_ingestion_runs(request):
    """
    Phase A10.15 — GET lists recent external ingestion runs; POST triggers an
    isolated ingestion run for an explicitly registered provider_id (rejects arbitrary URLs).
    """
    from conflict_corridor.models import ExternalIngestionRun
    from conflict_corridor.services.continuous_ingestion import run_continuous_ingestion_for_provider

    if request.method == "GET":
        runs = [
            {
                "run_key": r.run_key,
                "provider_id": r.provider.provider_id,
                "run_mode": r.run_mode,
                "status": r.status,
                "records_fetched": r.records_fetched,
                "records_new": r.records_new,
                "records_updated": r.records_updated,
                "records_duplicate": r.records_duplicate,
                "records_rejected": r.records_rejected,
                "duration_ms": r.duration_ms,
                "error_message": r.error_message,
                "started_at": r.started_at.isoformat(),
                "finished_at": r.finished_at.isoformat() if r.finished_at else None,
            }
            for r in ExternalIngestionRun.objects.select_related("provider").all()[:50]
        ]
        return JsonResponse({"runs": runs})

    payload = _parse_json_body(request)
    if any(k.lower() in {"url", "endpoint", "target_url", "raw_url"} for k in payload.keys()):
        return JsonResponse({"error": "Arbitrary provider URLs are strictly rejected."}, status=400)
    provider_id = str(payload.get("provider_id") or "").strip()
    if not provider_id:
        return JsonResponse({"error": "provider_id is required."}, status=400)
    limit = min(50, max(1, int(payload.get("limit") or 10)))
    res = run_continuous_ingestion_for_provider(provider_id, limit=limit)
    status_code = 404 if res.get("status") == "UNKNOWN_PROVIDER" else 200
    return JsonResponse(res, status=status_code)


@require_POST
def investigation_external_research(request, inv_id: str):
    """Phase A10.8B — Trigger bounded on-demand external API retrieval for an investigation."""
    from conflict_corridor.services.continuous_ingestion import run_on_demand_external_research

    inv = get_object_or_404(ConflictInvestigation, investigation_id=inv_id)
    payload = _parse_json_body(request)
    if any(k.lower() in {"url", "endpoint", "target_url", "raw_url"} for k in payload.keys()):
        return JsonResponse({"error": "Arbitrary external URLs are strictly rejected."}, status=400)

    query, _ = sanitize_untrusted_text(payload.get("query") or "", max_len=200)
    provider_ids = payload.get("provider_ids") if isinstance(payload.get("provider_ids"), list) else None
    max_requests = min(6, max(1, int(payload.get("max_requests") or 3)))
    max_results = min(15, max(1, int(payload.get("max_results_per_provider") or 5)))

    res = run_on_demand_external_research(
        inv,
        query=query,
        provider_ids=provider_ids,
        max_requests=max_requests,
        max_results_per_provider=max_results,
    )
    return JsonResponse(res, status=200)


@require_GET
def investigation_source_coverage(request, inv_id: str):
    """Phase A10.14 — Investigation-scoped source freshness, diversity, and external coverage."""
    inv = get_object_or_404(ConflictInvestigation, investigation_id=inv_id)
    evs = list(inv.evidence_records.all())
    ext_runs = list(inv.external_ingestion_runs.select_related("provider").all()[:20])
    return JsonResponse(
        {
            "investigation_id": inv.investigation_id,
            "postgres_evidence_total": len(evs),
            "external_api_evidence_count": sum(1 for e in evs if e.original_source_type == "EXTERNAL_API"),
            "distinct_syndication_clusters": len({e.syndication_cluster_id for e in evs if e.syndication_cluster_id}),
            "duplicate_or_syndicated_count": sum(
                1 for e in evs if e.syndication_status in {"EXACT_URL_DUPLICATE", "LIKELY_SYNDICATION"}
            ),
            "missing_url_count": sum(1 for e in evs if e.url_provenance_status != "PRESENT"),
            "external_research_runs": [
                {
                    "run_key": r.run_key,
                    "provider_id": r.provider.provider_id,
                    "status": r.status,
                    "records_fetched": r.records_fetched,
                    "records_new": r.records_new,
                    "records_duplicate": r.records_duplicate,
                    "started_at": r.started_at.isoformat(),
                }
                for r in ext_runs
            ],
        }
    )


# =============================================================================
# Phase A11 — Human Evaluation & Evidence Review Workspace APIs
# =============================================================================


def _resolve_review_identity(request) -> tuple[str | None, str]:
    """
    Phase A11.1 Hardened Identity & RBAC Resolver.
    Strictly uses server-side Django authentication and Group/Staff/Superuser
    assignments. Untrusted client headers (X-Review-Role, X-Reviewer-Id) are
    ALWAYS ignored so ordinary clients can never spoof identities or escalate roles.
    """
    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated:
        return None, ""

    groups = set(user.groups.values_list("name", flat=True))
    if user.is_superuser or "admin" in groups:
        return "admin", user.username
    if user.is_staff or "adjudicator" in groups or "senior_reviewer" in groups:
        return "adjudicator", user.username
    if "reviewer" in groups:
        return "reviewer", user.username
    return None, user.username


@require_GET
def review_workspace_dashboard(request):
    """Phase A11.3A — Read-only Review Dashboard & per-dimension coverage."""
    from conflict_corridor.services.review_workspace import build_review_dashboard

    inv_id = (request.GET.get("investigation_id") or "").strip() or None
    return JsonResponse(build_review_dashboard(investigation_id=inv_id))


@require_GET
def review_workspace_queue(request):
    """Phase A11.3B & A11.1 — Bounded, filterable review queue with strict HELD_OUT_TEST protection."""
    from conflict_corridor.services.review_workspace import build_review_queue

    role, rev_id = _resolve_review_identity(request)
    req_split = (request.GET.get("split") or "").strip().upper() or None
    if req_split == "HELD_OUT_TEST" and role != "admin":
        return JsonResponse(
            {"error": "Only administrators may filter or inspect HELD_OUT_TEST benchmark items."},
            status=403,
        )
    try:
        page = max(1, int(request.GET.get("page", 1)))
        page_size = min(50, max(1, int(request.GET.get("page_size", 20))))
    except (TypeError, ValueError):
        page, page_size = 1, 20

    data = build_review_queue(
        dimension=(request.GET.get("dimension") or EvaluationDimension.CLAIM_VERIFICATION).strip().upper(),
        investigation_id=(request.GET.get("investigation_id") or "").strip() or None,
        era=(request.GET.get("era") or "").strip().upper() or None,
        review_status=(request.GET.get("review_status") or "").strip().upper() or None,
        split=req_split,
        current_reviewer_id=rev_id or None,
        role=role or "reviewer",
        page=page,
        page_size=page_size,
    )
    return JsonResponse(data)


@require_GET
def review_workspace_item_detail(request, inv_id: str, record_type: str, record_id: int):
    """Phase A11.3C — Evidence-first review detail with blind reviewer isolation."""
    from conflict_corridor.services.review_workspace import build_review_item_detail

    inv = get_object_or_404(ConflictInvestigation, investigation_id=inv_id)
    role, rev_id = _resolve_review_identity(request)
    dim = (request.GET.get("dimension") or EvaluationDimension.CLAIM_VERIFICATION).strip().upper()
    try:
        data = build_review_item_detail(
            inv,
            record_type=record_type,
            record_id=record_id,
            dimension=dim,
            current_reviewer_id=rev_id or None,
            role=role or "reviewer",
        )
    except (EvidenceRecord.DoesNotExist, InvestigationClaim.DoesNotExist, ActorCandidate.DoesNotExist, VerifiedRelationshipCandidate.DoesNotExist):
        return JsonResponse({"error": "Review item not found in this investigation."}, status=404)
    except ValueError as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    return JsonResponse(data)


@require_POST
def review_workspace_submit_annotation(request):
    """
    Phase A11.5 & A11.6 — Role-guarded immutable human annotation submission.
    Never modifies other reviewers' submissions, A5/A6 statuses, or Neo4j.
    """
    role, reviewer_id = _resolve_review_identity(request)
    if role not in {"reviewer", "adjudicator", "admin"} or not reviewer_id:
        return JsonResponse({"error": "Authorized reviewer role and identity are required."}, status=403)

    payload = _parse_json_body(request)
    inv_id = str(payload.get("investigation_id") or "").strip()
    inv = get_object_or_404(ConflictInvestigation, investigation_id=inv_id)

    record_type = str(payload.get("record_type") or "").strip().lower()
    try:
        record_id = int(payload.get("record_id"))
    except (TypeError, ValueError):
        return JsonResponse({"error": "record_id must be an integer."}, status=400)

    if not _verify_record_belongs_to_investigation(inv, record_type, record_id):
        return JsonResponse({"error": "Record does not belong to the specified investigation."}, status=404)

    dimension = str(payload.get("dimension") or "").strip().upper()
    if dimension not in {c[0] for c in EvaluationDimension.choices}:
        return JsonResponse({"error": "Invalid evaluation dimension."}, status=400)

    label = str(payload.get("label") or "").strip().upper()
    if label not in {c[0] for c in EvaluationOutcome.choices}:
        return JsonResponse({"error": "Invalid evaluation outcome."}, status=400)

    rationale, _ = sanitize_untrusted_text(payload.get("rationale"), max_len=2000)
    if not rationale:
        return JsonResponse({"error": "A written rationale is mandatory."}, status=400)

    specific_label, _ = sanitize_untrusted_text(payload.get("specific_label") or "", max_len=64)
    evidence_excerpt, _ = sanitize_untrusted_text(payload.get("evidence_excerpt") or "", max_len=1000)

    supersedes = None
    version = 1
    if payload.get("supersedes_id") is not None:
        supersedes = get_object_or_404(HumanEvaluationAnnotation, pk=payload["supersedes_id"], investigation=inv)
        if supersedes.reviewer_id != reviewer_id:
            return JsonResponse({"error": "Reviewers cannot modify or supersede another reviewer's annotation."}, status=403)
        version = supersedes.annotation_version + 1
    else:
        prior_own = (
            HumanEvaluationAnnotation.objects.filter(
                investigation=inv,
                record_type=record_type,
                record_id=record_id,
                dimension=dimension,
                reviewer_id=reviewer_id,
                is_independent_review=True,
            )
            .order_by("-annotation_version", "-id")
            .first()
        )
        if prior_own is not None:
            supersedes = prior_own
            version = prior_own.annotation_version + 1

    bm = EvaluationBenchmarkItem.objects.filter(
        investigation=inv, record_type=record_type, record_id=record_id
    ).first()

    ann = HumanEvaluationAnnotation.objects.create(
        investigation=inv,
        benchmark_item=bm,
        record_type=record_type,
        record_id=record_id,
        dimension=dimension,
        label=label,
        specific_label=specific_label,
        rationale=rationale,
        evidence_excerpt=evidence_excerpt,
        reviewer_id=reviewer_id,
        annotation_version=version,
        is_independent_review=True,
        adjudication_status=AdjudicationStatus.PENDING,
        supersedes=supersedes,
    )

    # Multi-reviewer agreement / disagreement detection
    ind_anns = list(
        HumanEvaluationAnnotation.objects.filter(
            investigation=inv,
            record_type=record_type,
            record_id=record_id,
            dimension=dimension,
            is_independent_review=True,
        ).order_by("annotation_version", "id")
    )
    latest_by_rev = {a.reviewer_id: a for a in ind_anns}
    if len(latest_by_rev) >= 2:
        new_status = (
            AdjudicationStatus.AGREED
            if len({a.label for a in latest_by_rev.values()}) == 1
            else AdjudicationStatus.DISAGREED
        )
        ids_to_update = [
            a.id for a in latest_by_rev.values() if a.adjudication_status != AdjudicationStatus.ADJUDICATED
        ]
        if ids_to_update:
            HumanEvaluationAnnotation.objects.filter(id__in=ids_to_update).update(adjudication_status=new_status)
            ann.refresh_from_db()

    return JsonResponse(
        {
            "id": ann.id,
            "investigation_id": inv.investigation_id,
            "record_type": ann.record_type,
            "record_id": ann.record_id,
            "dimension": ann.dimension,
            "label": ann.label,
            "specific_label": ann.specific_label,
            "reviewer_id": ann.reviewer_id,
            "annotation_version": ann.annotation_version,
            "adjudication_status": ann.adjudication_status,
            "supersedes_id": ann.supersedes_id,
            "created_at": ann.created_at.isoformat(),
        },
        status=201,
    )


@require_POST
def review_workspace_adjudicate(request):
    """Phase A11.6 — Adjudicator/Admin-only disagreement resolution preserving original reviews."""
    role, adjudicator_id = _resolve_review_identity(request)
    if role not in {"adjudicator", "admin"} or not adjudicator_id:
        return JsonResponse({"error": "Only authorized adjudicators or administrators may adjudicate disagreements."}, status=403)

    payload = _parse_json_body(request)
    inv_id = str(payload.get("investigation_id") or "").strip()
    inv = get_object_or_404(ConflictInvestigation, investigation_id=inv_id)

    record_type = str(payload.get("record_type") or "").strip().lower()
    try:
        record_id = int(payload.get("record_id"))
    except (TypeError, ValueError):
        return JsonResponse({"error": "record_id must be an integer."}, status=400)
    if not _verify_record_belongs_to_investigation(inv, record_type, record_id):
        return JsonResponse({"error": "Record does not belong to the specified investigation."}, status=404)

    dimension = str(payload.get("dimension") or "").strip().upper()
    final_label = str(payload.get("final_label") or "").strip().upper()
    rationale, _ = sanitize_untrusted_text(payload.get("adjudication_rationale"), max_len=2000)
    if dimension not in {c[0] for c in EvaluationDimension.choices}:
        return JsonResponse({"error": "Invalid evaluation dimension."}, status=400)
    if final_label not in {c[0] for c in EvaluationOutcome.choices}:
        return JsonResponse({"error": "Invalid final_label."}, status=400)
    if not rationale:
        return JsonResponse({"error": "A written adjudication_rationale is mandatory."}, status=400)

    existing_qs = HumanEvaluationAnnotation.objects.filter(
        investigation=inv, record_type=record_type, record_id=record_id, dimension=dimension
    )
    if not existing_qs.exists():
        return JsonResponse({"error": "No existing reviewer annotations to adjudicate."}, status=400)

    max_ver = max(existing_qs.values_list("annotation_version", flat=True))
    existing_qs.update(
        adjudication_status=AdjudicationStatus.ADJUDICATED,
        adjudicated_by=adjudicator_id,
        adjudication_rationale=rationale,
    )
    adj = HumanEvaluationAnnotation.objects.create(
        investigation=inv,
        benchmark_item=existing_qs.first().benchmark_item,
        record_type=record_type,
        record_id=record_id,
        dimension=dimension,
        label=final_label,
        rationale=rationale,
        reviewer_id=adjudicator_id,
        annotation_version=max_ver + 1,
        is_independent_review=False,
        adjudication_status=AdjudicationStatus.ADJUDICATED,
        adjudicated_by=adjudicator_id,
        adjudication_rationale=rationale,
    )
    return JsonResponse(
        {
            "id": adj.id,
            "final_label": adj.label,
            "adjudicated_by": adj.adjudicated_by,
            "adjudication_status": adj.adjudication_status,
            "is_independent_review": adj.is_independent_review,
            "annotation_version": adj.annotation_version,
        },
        status=201,
    )


@require_http_methods(["GET", "POST"])
def review_workspace_sample_benchmark(request):
    """
    Phase A11.7 & A11.1 — Adjudicator/Admin-only stratified real-record benchmark sampler.
    GET (or POST with dry_run=true) performs a read-only dry-run preview (0 DB writes).
    POST with dry_run=false idempotently persists EvaluationBenchmarkItem records.
    """
    from conflict_corridor.services.review_workspace import build_stratified_benchmark_sample

    role, _ = _resolve_review_identity(request)
    if role not in {"adjudicator", "admin"}:
        return JsonResponse({"error": "Only authorized adjudicators or administrators may sample benchmarks."}, status=403)

    if request.method == "GET":
        inv_id = (request.GET.get("investigation_id") or "").strip() or None
        try:
            max_per_bucket = min(25, max(1, int(request.GET.get("max_per_bucket") or 10)))
        except (TypeError, ValueError):
            max_per_bucket = 10
        return JsonResponse(
            build_stratified_benchmark_sample(
                investigation_id=inv_id, max_per_bucket=max_per_bucket, dry_run=True
            )
        )

    payload = _parse_json_body(request)
    inv_id = (payload.get("investigation_id") or "").strip() or None
    max_per_bucket = min(25, max(1, int(payload.get("max_per_bucket") or 10)))
    dry_run = bool(payload.get("dry_run", False))
    return JsonResponse(
        build_stratified_benchmark_sample(
            investigation_id=inv_id, max_per_bucket=max_per_bucket, dry_run=dry_run
        )
    )


@require_GET
def review_workspace_export_dataset(request):
    """Phase A11.9 — Export versioned evaluation dataset (HELD_OUT_TEST requires admin role)."""
    from conflict_corridor.services.review_workspace import export_evaluation_dataset

    role, _ = _resolve_review_identity(request)
    include_held_out = str(request.GET.get("include_held_out") or "").lower() in {"1", "true", "yes"}
    if include_held_out and role != "admin":
        return JsonResponse({"error": "Only administrators may export HELD_OUT_TEST annotations."}, status=403)
    return JsonResponse(export_evaluation_dataset(include_held_out=include_held_out))
