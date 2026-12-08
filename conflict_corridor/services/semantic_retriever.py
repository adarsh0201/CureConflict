"""
Phase A4 — Query-to-Event Semantic Retrieval Service (all-MiniLM-L6-v2 + Managed FAISS).

Strict epistemic & integrity guarantees:
- Uses ONLY the existing `all-MiniLM-L6-v2` (384-d, unit L2-normalized) model matching
  `linking.models.EventEmbedding`. Never silently falls back to incompatible TF-IDF or
  different embedding models.
- Consistency-checked FAISS `IndexFlatIP(384)` automatically refreshes atomically under
  a lock whenever `EventEmbedding` count / max_id / max_created_at changes.
- Records cosine similarity strictly as a retrieval signal (never % relevance or confidence).
- Never assigns country attribution based on semantic similarity; preserves original
  `TerritoryResolutionAudit` status (including `unresolved` and `ambiguous`).
- Historical semantic retrieval is explicitly reported unavailable (no compatible
  HistoricalEvent embeddings exist; modern embeddings are never mixed with Track A).
"""
from __future__ import annotations

import logging
import math
import re
import threading
import time
from typing import Any

import numpy as np
from django.db.models import Max

from conflict_corridor.models import ConflictInvestigation, InvestigationSource
from conflict_corridor.services.ai_provider import make_stable_key
from conflict_corridor.services.evidence_hygiene import SyndicationTracker, extract_source_url
from conflict_corridor.services.query_planner import QueryPlan
from conflict_corridor.services.retrieved_evidence import RetrievedEvidence
from events.models import ProcessedEvent
from linking.models import EventEmbedding

try:
    import faiss
except ImportError:
    faiss = None

try:
    from sentence_transformers import SentenceTransformer
except ImportError:
    SentenceTransformer = None

logger = logging.getLogger(__name__)

EXPECTED_MODEL_NAME = "all-MiniLM-L6-v2"
EXPECTED_DIM = 384
NORM_TOLERANCE = 0.02

_DEPTH_LIMITS = {
    "QUICK": 40,
    "STANDARD": 90,
    "DEEP": 160,
}

_ALLEGATION_RE = re.compile(
    r"\b(alleged|alleges|accused|claimed|claims|denied|denies|unverified|disputed)\b",
    re.IGNORECASE,
)

_MODEL_LOCK = threading.Lock()
_CACHED_MODEL: Any = None
_MODEL_LOAD_ERROR: str | None = None


def get_strict_minilm_model() -> tuple[Any, str | None]:
    """
    Load `all-MiniLM-L6-v2` strictly from local cache.
    Never downloads or substitutes a different model or incompatible TF-IDF vector space.
    """
    global _CACHED_MODEL, _MODEL_LOAD_ERROR
    with _MODEL_LOCK:
        if _CACHED_MODEL is not None:
            return _CACHED_MODEL, None
        if SentenceTransformer is None:
            _MODEL_LOAD_ERROR = "sentence_transformers package is not installed."
            return None, _MODEL_LOAD_ERROR
        try:
            _CACHED_MODEL = SentenceTransformer(EXPECTED_MODEL_NAME, local_files_only=True)
            _MODEL_LOAD_ERROR = None
            return _CACHED_MODEL, None
        except Exception as exc:
            _MODEL_LOAD_ERROR = f"Local {EXPECTED_MODEL_NAME} weights unavailable: {exc}"
            return None, _MODEL_LOAD_ERROR


def build_semantic_query_text(
    investigation: ConflictInvestigation,
    plan: QueryPlan,
) -> tuple[str, dict[str, Any]]:
    """
    Build a concise, reproducible semantic query string from the investigation's
    research question, title, starting country names, focus areas, and date window.
    """
    country_names = [
        (plan.country_terms.get(iso) or [iso])[0]
        for iso in plan.starting_iso3
    ]
    parts: list[str] = []
    if investigation.research_question and investigation.research_question.strip():
        parts.append(investigation.research_question.strip())
    if investigation.title and investigation.title.strip():
        parts.append(investigation.title.strip())
    if country_names:
        parts.append("Countries: " + ", ".join(country_names))
    if plan.focus_areas:
        parts.append("Focus: " + ", ".join(plan.focus_areas[:6]))
    if investigation.start_date or investigation.end_date:
        parts.append(f"Period: {plan.start_date or 'open'} to {plan.end_date or 'present'}")

    query_text = " | ".join(parts)[:512]
    components = {
        "research_question": investigation.research_question or "",
        "title": investigation.title or "",
        "starting_countries": country_names,
        "focus_areas": plan.focus_areas[:6],
        "start_date": plan.start_date,
        "end_date": plan.end_date,
        "rendered_query_text": query_text,
    }
    return query_text, components


class ManagedEventFaissIndex:
    """
    Consistency-checked in-memory FAISS IndexFlatIP(384) backed by `linking.EventEmbedding`.

    Consistency strategy:
    - Computes a lightweight DB fingerprint `(count, max_id, max_created_at)` for
      compatible `all-MiniLM-L6-v2` embeddings before every search.
    - If changed, builds a fresh index + stable `event_ids` mapping off-lock and swaps
      atomically so concurrent investigations never observe a partially built or stale index.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._fingerprint: tuple[int, int, str] | None = None
        self._index: Any = None
        self._matrix: np.ndarray | None = None
        self._event_ids: list[int] = []
        self._stats: dict[str, Any] = {}

    def _current_db_fingerprint(self) -> tuple[int, int, int, str, int]:
        """
        Compute a content-sensitive PostgreSQL fingerprint over compatible EventEmbedding
        rows that reliably detects inserts, deletes, AND in-place vector updates without
        requiring schema modifications on `linking.EventEmbedding`.
        """
        from django.db import connection

        with connection.cursor() as cur:
            cur.execute(
                """
                SELECT
                    COUNT(*),
                    COALESCE(SUM(id), 0),
                    COALESCE(MAX(id), 0),
                    COALESCE(MAX(created_at)::text, ''),
                    COALESCE(BIT_XOR(hashtext(id::text || ':' || md5(embedding_vector::text))), 0)
                FROM linking_eventembedding
                WHERE model_name = %s
                """,
                [EXPECTED_MODEL_NAME],
            )
            row = cur.fetchone() or (0, 0, 0, "", 0)
        return (int(row[0]), int(row[1]), int(row[2]), str(row[3]), int(row[4]))

    def invalidate(self) -> None:
        with self._lock:
            self._fingerprint = None

    def ensure_fresh(self) -> dict[str, Any]:
        fp = self._current_db_fingerprint()
        with self._lock:
            if self._fingerprint == fp and (self._index is not None or self._matrix is not None):
                return dict(self._stats)

        t0 = time.perf_counter()
        total_embs = EventEmbedding.objects.count()
        incompatible_model_count = EventEmbedding.objects.exclude(model_name=EXPECTED_MODEL_NAME).count()

        valid_ids: list[int] = []
        valid_vecs: list[list[float]] = []
        invalid_dim_count = 0
        invalid_norm_count = 0

        qs = (
            EventEmbedding.objects.filter(model_name=EXPECTED_MODEL_NAME)
            .order_by("id")
            .values_list("event_id", "embedding_vector")
        )
        for ev_id, vec in qs.iterator(chunk_size=1000):
            if not isinstance(vec, list) or len(vec) != EXPECTED_DIM:
                invalid_dim_count += 1
                continue
            norm = math.sqrt(sum(float(x) * float(x) for x in vec))
            if abs(norm - 1.0) > NORM_TOLERANCE:
                invalid_norm_count += 1
                continue
            valid_ids.append(int(ev_id))
            valid_vecs.append(vec)

        if valid_vecs:
            mat = np.asarray(valid_vecs, dtype=np.float32)
            if faiss is not None:
                idx = faiss.IndexFlatIP(EXPECTED_DIM)
                idx.add(mat)
            else:
                idx = None
        else:
            mat = np.zeros((0, EXPECTED_DIM), dtype=np.float32)
            idx = None

        build_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        stats = {
            "model_name": EXPECTED_MODEL_NAME,
            "expected_dim": EXPECTED_DIM,
            "backend": "faiss_IndexFlatIP" if idx is not None else "numpy_dot_fallback",
            "total_db_embeddings": total_embs,
            "indexed_count": len(valid_ids),
            "incompatible_model_count": incompatible_model_count,
            "invalid_dim_count": invalid_dim_count,
            "invalid_norm_count": invalid_norm_count,
            "build_ms": build_ms,
            "fingerprint": fp,
        }

        with self._lock:
            self._fingerprint = fp
            self._index = idx
            self._matrix = mat
            self._event_ids = valid_ids
            self._stats = stats
        return dict(stats)

    def search(self, query_vec: np.ndarray, top_k: int) -> tuple[list[tuple[int, float]], dict[str, Any]]:
        stats = self.ensure_fresh()
        with self._lock:
            idx = self._index
            mat = self._matrix
            event_ids = self._event_ids

        if not event_ids:
            return [], stats

        q = np.asarray(query_vec, dtype=np.float32).reshape(1, -1)
        if q.shape[1] != EXPECTED_DIM:
            raise ValueError(f"Query vector dimension mismatch: expected {EXPECTED_DIM}, got {q.shape[1]}")

        k = min(max(1, top_k), len(event_ids))
        hits: list[tuple[int, float]] = []
        if idx is not None:
            scores, indices = idx.search(q, k)
            for pos, score in zip(indices[0], scores[0]):
                if 0 <= int(pos) < len(event_ids):
                    hits.append((event_ids[int(pos)], round(float(score), 6)))
        else:
            sims = (mat @ q[0]).astype(np.float32)
            top_idx = np.argsort(-sims)[:k]
            for pos in top_idx:
                hits.append((event_ids[int(pos)], round(float(sims[int(pos)]), 6)))
        return hits, stats


_GLOBAL_FAISS_INDEX = ManagedEventFaissIndex()


def get_managed_faiss_index() -> ManagedEventFaissIndex:
    return _GLOBAL_FAISS_INDEX


def retrieve_semantic_modern_evidence(
    investigation: ConflictInvestigation,
    plan: QueryPlan,
    *,
    min_cosine: float = 0.25,
    source_type_filter: str = "",
) -> tuple[list[RetrievedEvidence], dict[str, Any]]:
    """
    Execute query-to-event semantic retrieval over existing `all-MiniLM-L6-v2`
    EventEmbedding vectors. Preserves original attribution status (including
    `unresolved` and `ambiguous`) without promoting country ownership.
    """
    t0 = time.perf_counter()
    limit = _DEPTH_LIMITS.get(investigation.depth, 90)
    query_text, query_components = build_semantic_query_text(investigation, plan)

    model, load_err = get_strict_minilm_model()
    if model is None:
        return [], {
            "status": "SEMANTIC_MODEL_UNAVAILABLE",
            "error": load_err,
            "model_name": EXPECTED_MODEL_NAME,
            "query_components": query_components,
            "historical_semantic_status": "UNAVAILABLE_NO_HISTORICAL_EMBEDDINGS",
            "total_returned": 0,
            "unresolved_or_ambiguous_retrieved": 0,
            "latency_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        }

    q_vec = model.encode([query_text], convert_to_numpy=True, normalize_embeddings=True)[0]
    q_norm = float(np.linalg.norm(q_vec))
    if abs(q_norm - 1.0) > NORM_TOLERANCE or q_vec.shape[0] != EXPECTED_DIM:
        return [], {
            "status": "QUERY_VECTOR_INVALID",
            "error": f"Unexpected query vector shape={q_vec.shape} norm={q_norm:.4f}",
            "model_name": EXPECTED_MODEL_NAME,
            "historical_semantic_status": "UNAVAILABLE_NO_HISTORICAL_EMBEDDINGS",
            "total_returned": 0,
            "unresolved_or_ambiguous_retrieved": 0,
        }

    # Bounded candidate retrieval before metadata/date filtering
    candidate_k = min(limit * 4, 300)
    raw_hits, index_stats = _GLOBAL_FAISS_INDEX.search(q_vec, top_k=candidate_k)
    score_by_pe_id = {pe_id: sc for pe_id, sc in raw_hits if sc >= min_cosine}
    if not score_by_pe_id:
        return [], {
            "status": "OK",
            "model_name": EXPECTED_MODEL_NAME,
            "query_components": query_components,
            "index_stats": index_stats,
            "historical_semantic_status": "UNAVAILABLE_NO_HISTORICAL_EMBEDDINGS",
            "total_returned": 0,
            "unresolved_or_ambiguous_retrieved": 0,
            "latency_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        }

    qs = ProcessedEvent.objects.select_related(
        "raw_event",
        "raw_event__source",
        "primary_territory",
        "secondary_territory",
        "resolution_audit",
    ).filter(id__in=list(score_by_pe_id.keys()))

    filters_applied: dict[str, Any] = {
        "era": "MODERN",
        "retrieval_mode": "semantic",
        "model_name": EXPECTED_MODEL_NAME,
        "min_cosine": min_cosine,
    }
    if investigation.start_date:
        qs = qs.filter(raw_event__published_at__date__gte=investigation.start_date)
        filters_applied["start_date"] = investigation.start_date.isoformat()
    if investigation.end_date:
        qs = qs.filter(raw_event__published_at__date__lte=investigation.end_date)
        filters_applied["end_date"] = investigation.end_date.isoformat()
    if source_type_filter:
        qs = qs.filter(raw_event__source__source_type__iexact=source_type_filter)
        filters_applied["source_type"] = source_type_filter.upper()

    events_by_id = {e.id: e for e in qs}
    # Preserve deterministic semantic ranking: cosine similarity DESC, then pe_id ASC
    ordered_ids = sorted(
        events_by_id.keys(),
        key=lambda eid: (-score_by_pe_id[eid], eid),
    )[:limit]

    iso3_set = set(plan.starting_iso3)
    syndication_tracker = SyndicationTracker()
    results: list[RetrievedEvidence] = []
    unresolved_cnt = 0

    for rank_idx, pe_id in enumerate(ordered_ids, start=1):
        ev = events_by_id[pe_id]
        raw = ev.raw_event
        cos_score = score_by_pe_id[pe_id]

        audit = getattr(ev, "resolution_audit", None)
        attr_status = audit.resolution_status if audit else "unknown"
        if attr_status in {"unresolved", "ambiguous"}:
            unresolved_cnt += 1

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

        epistemic_cls = (
            "ALLEGATION"
            if _ALLEGATION_RE.search(f"{title} {excerpt}")
            else "SOURCE_REPORTED_CLAIM"
        )
        explain = (
            f"Semantic similarity cosine={cos_score:.4f} via {EXPECTED_MODEL_NAME} (rank #{rank_idx}; "
            f"retrieval signal only, not a relevance probability)."
        )
        if attr_status in {"unresolved", "ambiguous"}:
            explain += f" Original territory attribution remains '{attr_status}' (not promoted by semantic match)."

        raw_ents = getattr(ev, "entities_detected", None)
        mentions = []
        if isinstance(raw_ents, list):
            for m in raw_ents[:15]:
                if isinstance(m, dict) and (m.get("text") or m.get("name")):
                    mentions.append(str(m.get("text") or m.get("name")))
                elif isinstance(m, str) and m.strip():
                    mentions.append(m.strip())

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
                event_occurred_at=None,
                event_date_precision="UNKNOWN",
                ingested_at=raw.ingested_at.isoformat() if (raw and getattr(raw, "ingested_at", None)) else None,
                processed_at=ev.processed_at.isoformat() if getattr(ev, "processed_at", None) else None,
                extracted_entity_mentions=mentions,
                starting_countries_matched=starting_matched,
                attributed_iso3=attributed,
                territory_attribution_status=attr_status,
                era_classification="MODERN",
                claim_epistemic_class=epistemic_cls,
                retrieval_methods=["SEMANTIC_MINILM_FAISS"],
                keyword_matches={},
                metadata_filters_applied=filters_applied,
                retrieval_explanation=explain,
                fts_rank=None,
                semantic_score=cos_score,
                semantic_model_name=EXPECTED_MODEL_NAME,
                semantic_rank=rank_idx,
                retrieval_branches=["semantic"],
            )
        )

    pe_total = ProcessedEvent.objects.count()
    missing_embs = max(0, pe_total - index_stats.get("indexed_count", 0))
    return results, {
        "status": "OK",
        "model_name": EXPECTED_MODEL_NAME,
        "query_components": query_components,
        "index_stats": index_stats,
        "missing_embedding_count": missing_embs,
        "historical_semantic_status": "UNAVAILABLE_NO_HISTORICAL_EMBEDDINGS",
        "total_returned": len(results),
        "unresolved_or_ambiguous_retrieved": unresolved_cnt,
        "latency_ms": round((time.perf_counter() - t0) * 1000.0, 2),
    }
