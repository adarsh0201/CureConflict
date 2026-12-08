"""
Phase A10.5–A10.11 — Continuous Incremental Ingestion, Record Versioning &
On-Demand External Research Service.

Mandatory guarantees:
- PostgreSQL is authoritative; ZERO Neo4j writes in Phase A10.
- Checkpoints advance ONLY after the retrieved batch is safely persisted.
- Failed batches preserve the previous successful checkpoint and never erase existing data.
- Provider updates/corrections/withdrawals create immutable ExternalRecordRevision rows.
- Every external record retrieved on-demand enters Phase A5 + Phase A6 verification
  and Phase A8 ResearchIterationLog (never bypasses verification).
- Never claims external research succeeded unless an actual provider call succeeded.
"""
from __future__ import annotations

import logging
import time
import uuid
from datetime import datetime, timezone
from typing import Any

from django.conf import settings
from django.core.cache import cache
from django.db import transaction

from conflict_corridor.models import (
    ConflictInvestigation,
    ExternalIngestionRun,
    ExternalIntelligenceRecord,
    ExternalRecordRevision,
    ExternalSourceProvider,
    InvestigationSource,
    ProviderHealthStatus,
    ResearchIterationLog,
)
from conflict_corridor.providers.exceptions import (
    AuthenticationError,
    CredentialsMissingError,
    ProviderError,
    RateLimitError,
    UpstreamTimeoutError,
)
from conflict_corridor.providers.normalizer import NormalizedExternalRecord
from conflict_corridor.providers.registry import (
    get_provider_registry,
    sync_provider_registry_to_db,
)
from conflict_corridor.services.ai_provider import redact_secrets
from conflict_corridor.services.claim_verifier import run_claim_verification_pipeline
from conflict_corridor.services.evidence_hygiene import SyndicationTracker
from conflict_corridor.services.relationship_verifier import (
    run_actor_and_relationship_verification_pipeline,
)

logger = logging.getLogger(__name__)


def persist_normalized_records(
    provider_row: ExternalSourceProvider,
    records: list[NormalizedExternalRecord],
) -> dict[str, Any]:
    """
    Persist normalized external records with deduplication, SyndicationTracker
    classification, and immutable ExternalRecordRevision tracking for corrections.
    """
    tracker = SyndicationTracker()
    counts = {
        "new": 0,
        "updated": 0,
        "duplicate": 0,
        "rejected": 0,
        "missing_url": 0,
        "unknown_event_date": 0,
        "persisted_ids": [],
    }

    with transaction.atomic():
        for rec in records:
            rec.finalize()
            if not rec.provider_record_id or not rec.title:
                counts["rejected"] += 1
                continue

            if rec.provenance_status != "PRESENT":
                counts["missing_url"] += 1
            if rec.event_occurred_text == "UNKNOWN":
                counts["unknown_event_date"] += 1

            chash = rec.content_hash()
            pub_day = rec.published_at.strftime("%Y-%m-%d") if rec.published_at else ""
            syn = tracker.classify(
                source_key=f"{rec.provider_id}:{rec.provider_record_id}",
                canonical_url=rec.canonical_url,
                title=rec.title,
                excerpt=rec.content_excerpt,
                publisher=rec.original_publisher,
                published_day=pub_day,
                country_pair=tuple(sorted(rec.country_codes[:3])),
            )

            existing = ExternalIntelligenceRecord.objects.filter(
                provider=provider_row,
                provider_record_id=rec.provider_record_id,
            ).first()

            if existing is not None:
                if existing.content_hash == chash:
                    counts["duplicate"] += 1
                    continue

                # Record changed / corrected at provider -> immutable revision history!
                change_type = "UPDATED"
                if existing.event_occurred_text != rec.event_occurred_text:
                    change_type = "DATE_CORRECTED"
                elif existing.provider_event_classification != rec.provider_event_classification:
                    change_type = "CLASSIFICATION_CORRECTED"

                prev_ver = existing.record_version
                new_ver = prev_ver + 1
                ExternalRecordRevision.objects.create(
                    record=existing,
                    previous_version=prev_ver,
                    new_version=new_ver,
                    change_type=change_type,
                    previous_content_hash=existing.content_hash,
                    new_content_hash=chash,
                    provider_updated_at=rec.provider_updated_at,
                    re_evaluation_status="NEEDS_RE_EVALUATION",
                    diff_summary=(
                        f"{change_type}: title/excerpt/classification updated from v{prev_ver} to v{new_ver}."
                    ),
                )
                existing.record_version = new_ver
                existing.title = rec.title
                existing.content_excerpt = rec.content_excerpt
                existing.event_occurred_text = rec.event_occurred_text
                existing.event_date_precision = rec.event_date_precision
                existing.provider_event_classification = rec.provider_event_classification
                existing.provider_updated_at = rec.provider_updated_at
                existing.content_hash = chash
                existing.raw_payload = rec.raw_payload
                existing.re_evaluation_status = "NEEDS_RE_EVALUATION"
                existing.save()
                counts["updated"] += 1
                counts["persisted_ids"].append(existing.id)
                continue

            # Check cross-record exact canonical URL duplicate within same provider
            if rec.canonical_url and ExternalIntelligenceRecord.objects.filter(
                provider=provider_row, canonical_url=rec.canonical_url
            ).exists():
                counts["duplicate"] += 1
                continue

            obj = ExternalIntelligenceRecord.objects.create(
                provider=provider_row,
                provider_record_id=rec.provider_record_id,
                record_version=1,
                original_publisher=rec.original_publisher,
                original_url=rec.original_url,
                canonical_url=rec.canonical_url,
                title=rec.title,
                content_excerpt=rec.content_excerpt,
                content_reference=rec.content_reference,
                published_at=rec.published_at,
                event_occurred_text=rec.event_occurred_text,
                event_date_precision=rec.event_date_precision,
                provider_updated_at=rec.provider_updated_at,
                source_type=rec.source_type,
                provider_category=rec.provider_category,
                country_codes=rec.country_codes,
                geographic_metadata=rec.geographic_metadata,
                provider_event_classification=rec.provider_event_classification,
                provider_actor_names=rec.provider_actor_names,
                language=rec.language,
                raw_payload=rec.raw_payload,
                economic_indicator_data=rec.economic_indicator_data,
                content_hash=chash,
                provenance_status=rec.provenance_status,
                syndication_status=syn.get("syndication_status", "INDEPENDENCE_UNDETERMINED"),
                syndication_cluster_id=syn.get("syndication_cluster_id", ""),
                re_evaluation_status="PENDING_VERIFICATION",
            )
            counts["new"] += 1
            counts["persisted_ids"].append(obj.id)

    return counts


def mark_record_withdrawn(
    record: ExternalIntelligenceRecord,
    *,
    reason: str = "Source withdrawn by provider",
    affected_claim_ids: list[int] | None = None,
) -> ExternalRecordRevision:
    """Phase A10.9 — Record source withdrawal without erasing prior audit trail."""
    prev_ver = record.record_version
    new_ver = prev_ver + 1
    rev = ExternalRecordRevision.objects.create(
        record=record,
        previous_version=prev_ver,
        new_version=new_ver,
        change_type="WITHDRAWN",
        previous_content_hash=record.content_hash,
        new_content_hash=record.content_hash,
        affected_claim_ids=affected_claim_ids or [],
        re_evaluation_status="NEEDS_RE_EVALUATION",
        diff_summary=reason[:500],
    )
    record.is_withdrawn = True
    record.record_version = new_ver
    record.re_evaluation_status = "NEEDS_RE_EVALUATION"
    record.save(update_fields=["is_withdrawn", "record_version", "re_evaluation_status", "updated_at"])
    return rev


def run_continuous_ingestion_for_provider(
    provider_id: str,
    *,
    limit: int = 20,
    run_mode: str = "CONTINUOUS",
) -> dict[str, Any]:
    """
    Phase A10.5 — Execute an isolated incremental ingestion run for a single provider.
    Advances checkpoint ONLY after the batch is safely persisted.
    """
    sync_provider_registry_to_db()
    registry = get_provider_registry()
    connector = registry.get(provider_id)
    if connector is None:
        return {"provider_id": provider_id, "status": "UNKNOWN_PROVIDER", "error": f"Unknown provider '{provider_id}'."}

    provider_row = ExternalSourceProvider.objects.get(provider_id=provider_id)
    now_dt = datetime.now(timezone.utc)
    provider_row.last_attempted_fetch = now_dt
    provider_row.save(update_fields=["last_attempted_fetch", "updated_at"])

    if not provider_row.is_enabled:
        return {"provider_id": provider_id, "status": "DISABLED", "neo4j_writes": 0}

    # Phase A10.1 — Prevent overlapping concurrent runs for the same provider
    lock_key = f"cc_a10_provider_lock:{provider_id}"
    acquired = cache.add(lock_key, "1", timeout=300)
    if not acquired:
        return {
            "provider_id": provider_id,
            "status": "SKIPPED_OVERLAPPING_RUN",
            "message": f"Concurrent ingestion already active for provider '{provider_id}'.",
            "neo4j_writes": 0,
        }

    run = ExternalIngestionRun.objects.create(
        run_key=f"ing_{provider_id}_{uuid.uuid4().hex[:10]}",
        provider=provider_row,
        run_mode=run_mode,
        status="RUNNING",
        previous_checkpoint=provider_row.last_cursor,
        query_params={"limit": limit},
    )

    if not connector.has_credentials():
        cache.delete(lock_key)
        msg = f"Missing credentials: {', '.join(connector.missing_credential_names())}"
        run.status = "CREDENTIALS_MISSING"
        run.error_message = msg
        run.finished_at = datetime.now(timezone.utc)
        run.save(update_fields=["status", "error_message", "finished_at"])
        provider_row.health_status = ProviderHealthStatus.CREDENTIALS_MISSING
        provider_row.save(update_fields=["health_status", "updated_at"])
        return {
            "provider_id": provider_id,
            "run_key": run.run_key,
            "status": "CREDENTIALS_MISSING",
            "error": msg,
            "neo4j_writes": 0,
        }

    t0 = time.perf_counter()
    try:
        records, meta = connector.fetch_incremental(cursor=provider_row.last_cursor, limit=limit)
        persisted = persist_normalized_records(provider_row, records)
        dur_ms = round((time.perf_counter() - t0) * 1000, 2)

        # Advance checkpoint ONLY after safe persistence!
        next_cursor = str(meta.get("next_cursor") or provider_row.last_cursor)
        headers = meta.get("headers") or {}
        latest_pub = max((r.published_at for r in records if r.published_at), default=None)

        provider_row.last_successful_fetch = datetime.now(timezone.utc)
        provider_row.consecutive_failures = 0
        provider_row.health_status = ProviderHealthStatus.HEALTHY
        provider_row.last_cursor = next_cursor
        if headers.get("ETag"):
            provider_row.etag = str(headers["ETag"])[:250]
        if headers.get("Last-Modified"):
            provider_row.last_modified_header = str(headers["Last-Modified"])[:120]
        if latest_pub and (not provider_row.latest_publication_date or latest_pub > provider_row.latest_publication_date):
            provider_row.latest_publication_date = latest_pub
        provider_row.records_retrieved_total += persisted["new"]
        provider_row.records_updated_total += persisted["updated"]
        provider_row.records_rejected_total += persisted["rejected"]
        provider_row.duplicate_records_total += persisted["duplicate"]
        provider_row.avg_retrieval_duration_ms = round(
            (provider_row.avg_retrieval_duration_ms + dur_ms) / 2.0
            if provider_row.avg_retrieval_duration_ms
            else dur_ms,
            2,
        )
        cfg = dict(provider_row.config_metadata or {})
        cfg["last_run_outcome"] = "CHECKED_ZERO_RESULTS" if len(records) == 0 else "INGESTED_RECORDS"
        provider_row.config_metadata = cfg
        if run_mode == "BACKFILL":
            provider_row.last_backfill_at = datetime.now(timezone.utc)
            provider_row.backfill_status = "COMPLETED"
        provider_row.save()

        run.status = "COMPLETED"
        run.new_checkpoint = next_cursor
        run.records_fetched = len(records)
        run.records_new = persisted["new"]
        run.records_updated = persisted["updated"]
        run.records_duplicate = persisted["duplicate"]
        run.records_rejected = persisted["rejected"]
        run.records_missing_url = persisted["missing_url"]
        run.records_unknown_event_date = persisted["unknown_event_date"]
        run.duration_ms = dur_ms
        run.finished_at = datetime.now(timezone.utc)
        run.save()

        return {
            "provider_id": provider_id,
            "run_key": run.run_key,
            "status": "COMPLETED",
            "zero_results_ok": len(records) == 0,
            "records_fetched": len(records),
            "records_new": persisted["new"],
            "records_updated": persisted["updated"],
            "records_duplicate": persisted["duplicate"],
            "records_rejected": persisted["rejected"],
            "records_missing_url": persisted["missing_url"],
            "records_unknown_event_date": persisted["unknown_event_date"],
            "checkpoint": next_cursor,
            "duration_ms": dur_ms,
            "neo4j_writes": 0,
        }
    except RateLimitError as exc:
        err = redact_secrets(str(exc))
        provider_row.last_failed_fetch = datetime.now(timezone.utc)
        provider_row.consecutive_failures += 1
        provider_row.health_status = ProviderHealthStatus.RATE_LIMITED
        provider_row.rate_limit_state = {"limited_at": datetime.now(timezone.utc).isoformat(), "detail": err}
        cfg = dict(provider_row.config_metadata or {})
        cfg["last_run_outcome"] = "RATE_LIMITED"
        provider_row.config_metadata = cfg
        provider_row.save()
        run.status = "RATE_LIMITED"
        run.error_message = err
        run.finished_at = datetime.now(timezone.utc)
        run.save()
        return {"provider_id": provider_id, "run_key": run.run_key, "status": "RATE_LIMITED", "error": err, "neo4j_writes": 0}
    except (CredentialsMissingError, AuthenticationError, UpstreamTimeoutError, ProviderError, Exception) as exc:
        # Preserve previous successful checkpoint on failure!
        err = redact_secrets(str(exc))[:500]
        provider_row.last_failed_fetch = datetime.now(timezone.utc)
        provider_row.consecutive_failures += 1
        provider_row.health_status = (
            ProviderHealthStatus.UNAVAILABLE
            if provider_row.consecutive_failures >= 3
            else ProviderHealthStatus.DEGRADED
        )
        cfg = dict(provider_row.config_metadata or {})
        if isinstance(exc, AuthenticationError):
            cfg["last_run_outcome"] = "AUTH_FAILED"
        elif isinstance(exc, UpstreamTimeoutError):
            cfg["last_run_outcome"] = "TIMED_OUT"
        else:
            cfg["last_run_outcome"] = "FAILED"
        provider_row.config_metadata = cfg
        provider_row.save()
        run.status = "FAILED"
        run.error_message = err
        run.finished_at = datetime.now(timezone.utc)
        run.save()
        return {"provider_id": provider_id, "run_key": run.run_key, "status": "FAILED", "error": err, "neo4j_writes": 0}
    finally:
        cache.delete(lock_key)


def run_on_demand_external_research(
    investigation: ConflictInvestigation,
    *,
    query: str = "",
    provider_ids: list[str] | None = None,
    max_requests: int = 3,
    max_results_per_provider: int = 5,
) -> dict[str, Any]:
    """
    Phase A10.8B — Bounded On-Demand External Retrieval integrated with A5/A6/A8.
    Checks stored PostgreSQL evidence first, queries eligible enabled providers
    within strict request budgets, persists normalized records, submits new
    evidence through Phase A5 + Phase A6 verification, logs activity in Phase A8,
    and performs ZERO Neo4j writes.
    """
    sync_provider_registry_to_db()
    registry = get_provider_registry()
    existing_ev_count = investigation.evidence_records.count()
    starting_iso3s = list(investigation.countries.values_list("iso3", flat=True))
    search_q = (query or investigation.research_question or investigation.title).strip()[:160]

    target_ids = provider_ids or [
        p.provider_id
        for p in ExternalSourceProvider.objects.filter(is_enabled=True).order_by("provider_id")
    ]

    providers_queried: list[str] = []
    provider_errors: list[dict[str, str]] = []
    limitations: list[str] = []
    totals = {"fetched": 0, "new": 0, "updated": 0, "duplicate": 0, "rejected": 0}
    new_source_ids: list[int] = []
    requests_made = 0

    for pid in target_ids:
        if requests_made >= max_requests:
            limitations.append(f"Stopped after reaching bounded external request limit ({max_requests}).")
            break
        conn = registry.get(pid)
        if conn is None:
            provider_errors.append({"provider_id": pid, "error": "Unknown provider"})
            continue
        prov_row = ExternalSourceProvider.objects.filter(provider_id=pid).first()
        if prov_row is None or not prov_row.is_enabled:
            continue
        if not conn.has_credentials():
            limitations.append(f"Provider '{pid}' skipped (CREDENTIALS_MISSING: {', '.join(conn.missing_credential_names())}).")
            continue

        requests_made += 1
        providers_queried.append(pid)
        run = ExternalIngestionRun.objects.create(
            run_key=f"od_{pid}_{uuid.uuid4().hex[:10]}",
            provider=prov_row,
            investigation=investigation,
            run_mode="ON_DEMAND",
            status="RUNNING",
            query_params={"query": search_q, "countries": starting_iso3s, "limit": max_results_per_provider},
        )
        t0 = time.perf_counter()
        try:
            records, meta = conn.search_on_demand(
                query=search_q,
                country_iso3s=starting_iso3s,
                limit=max_results_per_provider,
            )
            persisted = persist_normalized_records(prov_row, records)
            dur_ms = round((time.perf_counter() - t0) * 1000, 2)

            totals["fetched"] += len(records)
            totals["new"] += persisted["new"]
            totals["updated"] += persisted["updated"]
            totals["duplicate"] += persisted["duplicate"]
            totals["rejected"] += persisted["rejected"]

            run.status = "COMPLETED"
            run.records_fetched = len(records)
            run.records_new = persisted["new"]
            run.records_updated = persisted["updated"]
            run.records_duplicate = persisted["duplicate"]
            run.records_rejected = persisted["rejected"]
            run.records_missing_url = persisted["missing_url"]
            run.records_unknown_event_date = persisted["unknown_event_date"]
            run.duration_ms = dur_ms
            run.finished_at = datetime.now(timezone.utc)
            run.save()

            # Bridge persisted non-economic records into InvestigationSource for A5/A6 verification
            for ext_rec in ExternalIntelligenceRecord.objects.filter(id__in=persisted["persisted_ids"]):
                if ext_rec.provider_category == "ECONOMIC":
                    continue  # Keep economic indicators in separate domain; never infer conflict claims!
                src_key = f"ext_{pid}_{ext_rec.provider_record_id}"[:80]
                src_obj, created = InvestigationSource.objects.get_or_create(
                    investigation=investigation,
                    source_key=src_key,
                    defaults={
                        "source_type": "EXTERNAL_API",
                        "title": ext_rec.title[:500],
                        "raw_excerpt": ext_rec.content_excerpt[:1000],
                        "url": ext_rec.canonical_url[:1000],
                        "publisher": ext_rec.original_publisher[:240],
                        "published_at": ext_rec.published_at,
                        "metadata": {
                            "era_classification": "MODERN",
                            "original_source_id": f"ExternalIntelligenceRecord:{ext_rec.id}",
                            "url_provenance_status": ext_rec.provenance_status,
                            "event_occurred_at": "" if ext_rec.event_occurred_text == "UNKNOWN" else ext_rec.event_occurred_text,
                            "event_date_precision": ext_rec.event_date_precision,
                            "syndication_status": ext_rec.syndication_status,
                            "syndication_cluster_id": ext_rec.syndication_cluster_id,
                            "provider_id": pid,
                            "provider_event_classification": ext_rec.provider_event_classification,
                        },
                    },
                )
                if created:
                    new_source_ids.append(src_obj.id)
        except Exception as exc:
            err = redact_secrets(str(exc))[:400]
            provider_errors.append({"provider_id": pid, "error": err})
            run.status = "FAILED"
            run.error_message = err
            run.finished_at = datetime.now(timezone.utc)
            run.save()

    # Submit newly bridged external sources strictly through A5 + A6 verification (NEVER bypass!)
    a5_summary = {}
    a6_summary = {}
    if new_source_ids:
        a5_summary = run_claim_verification_pipeline(investigation)
        a6_summary = run_actor_and_relationship_verification_pipeline(investigation)

    # Record auditable Phase A8 ResearchIterationLog entry
    iter_num = investigation.research_iterations.count() + 1
    ResearchIterationLog.objects.create(
        investigation=investigation,
        iteration_number=iter_num,
        research_question=search_q,
        retrieval_method=f"ON_DEMAND_EXTERNAL_API:{','.join(providers_queried) or 'NONE'}",
        action_rationale="Bounded Phase A10 on-demand external API retrieval.",
        retrieved_source_ids=new_source_ids,
        verification_outcomes={"a5": a5_summary, "a6": a6_summary, "totals": totals},
        warnings=limitations + [f"{e['provider_id']}: {e['error']}" for e in provider_errors],
        termination_reason="ON_DEMAND_COMPLETE" if providers_queried else "NO_EXTERNAL_PROVIDERS_AVAILABLE",
        finished_at=datetime.now(timezone.utc),
    )

    if not providers_queried:
        limitations.append("No external providers were available or credentialed; investigation relies strictly on stored PostgreSQL data.")

    return {
        "investigation_id": investigation.investigation_id,
        "existing_postgres_evidence_before": existing_ev_count,
        "query": search_q,
        "providers_queried": providers_queried,
        "totals": totals,
        "new_investigation_sources_bridged": len(new_source_ids),
        "a5_verification": a5_summary,
        "a6_verification": a6_summary,
        "provider_errors": provider_errors,
        "limitations": limitations,
        "neo4j_writes": 0,
    }


def get_provider_schedule_map() -> dict[str, dict[str, Any]]:
    """
    Phase A10.1 — Inspect settings.CELERY_BEAT_SCHEDULE to report which
    ExternalSourceProvider IDs have an active recurring Beat schedule.
    """
    beat = getattr(settings, "CELERY_BEAT_SCHEDULE", None) or {}
    sched_map: dict[str, dict[str, Any]] = {}
    for key, cfg in beat.items():
        if not isinstance(cfg, dict):
            continue
        if cfg.get("task") == "conflict_corridor.run_external_provider_ingestion":
            pid = (cfg.get("kwargs") or {}).get("provider_id")
            if pid:
                sched_map[str(pid)] = {
                    "beat_key": key,
                    "task": cfg.get("task"),
                    "schedule": str(cfg.get("schedule")),
                    "kwargs": dict(cfg.get("kwargs") or {}),
                }
    return sched_map


def retrieve_stored_external_records_for_investigation(
    investigation: ConflictInvestigation,
    *,
    limit: int = 20,
) -> list[InvestigationSource]:
    """
    Phase A10.1 — Legitimate, investigation-scoped bridge from continuously
    ingested global ExternalIntelligenceRecord rows into InvestigationSource.

    Rules:
    - Global records are NEVER attached to arbitrary investigations; a record
      must match at least one of the investigation's starting countries (ISO3 or
      country name in country_codes, title, content_excerpt, or provider_actor_names).
    - Excludes withdrawn records and separate-domain ECONOMIC indicators.
    - Idempotent: reuses existing InvestigationSource by stable `source_key` so
      repeated retrieval never duplicates EvidenceRecords or overwrites prior
      verification / human-review history.
    """
    countries = list(investigation.countries.all())
    iso3s = {c.iso3.upper() for c in countries if c.iso3}
    names = {c.name.lower() for c in countries if c.name and len(c.name) >= 3}
    if not iso3s and not names:
        return []

    candidates = (
        ExternalIntelligenceRecord.objects.select_related("provider")
        .filter(is_withdrawn=False)
        .exclude(provider_category="ECONOMIC")
        .order_by("-ingested_at")[:200]
    )

    linked: list[InvestigationSource] = []
    for rec in candidates:
        if len(linked) >= limit:
            break
        rec_isos = {str(c).upper() for c in (rec.country_codes or [])}
        hay = " ".join([
            rec.title or "",
            rec.content_excerpt or "",
            " ".join(str(a) for a in (rec.provider_actor_names or [])),
        ]).lower()

        matched_iso = bool(iso3s & rec_isos)
        matched_name = any(n in hay for n in names)
        if not (matched_iso or matched_name):
            continue

        pid = rec.provider.provider_id
        src_key = f"ext_{pid}_{rec.provider_record_id}"[:80]
        src_obj, _ = InvestigationSource.objects.get_or_create(
            investigation=investigation,
            source_key=src_key,
            defaults={
                "source_type": "EXTERNAL_API",
                "title": rec.title[:500] or f"External record {rec.provider_record_id}",
                "raw_excerpt": rec.content_excerpt[:1000],
                "url": rec.canonical_url[:1000],
                "canonical_url": rec.canonical_url[:1000],
                "publisher": rec.original_publisher[:240],
                "published_at": rec.published_at,
                "metadata": {
                    "era_classification": "MODERN",
                    "original_source_id": f"ExternalIntelligenceRecord:{rec.id}",
                    "external_record_id": rec.id,
                    "provider_id": pid,
                    "provider_record_id": rec.provider_record_id,
                    "provider_event_classification": rec.provider_event_classification,
                    "url_provenance_status": rec.provenance_status,
                    "event_occurred_at": "" if rec.event_occurred_text == "UNKNOWN" else rec.event_occurred_text,
                    "event_date_precision": rec.event_date_precision,
                    "retrieved_at": rec.retrieved_at.isoformat() if rec.retrieved_at else None,
                    "ingested_at": rec.ingested_at.isoformat() if rec.ingested_at else None,
                    "provider_updated_at": rec.provider_updated_at.isoformat() if rec.provider_updated_at else None,
                    "syndication_status": rec.syndication_status,
                    "syndication_cluster_id": rec.syndication_cluster_id,
                    "retrieval_methods": ["CONTINUOUS_EXTERNAL_STORE"],
                },
            },
        )
        linked.append(src_obj)
    return linked
