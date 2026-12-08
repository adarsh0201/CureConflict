"""
Phase A3 — Standardized RetrievedEvidence Output Contract.

Typed, provenance-preserving evidence container emitted by all retrieval
branches (Keyword FTS, Metadata Filtering, Historical Track A, and future
Phase A4 Semantic Retrieval) before downstream actor/relationship validation.

Epistemic guarantees:
- Preserves original source IDs, URLs, timestamps, and territory attribution status.
- Never infers event_occurred_at from published_at (remains None when unknown).
- Never promotes source-reported claims or allegations into verified facts.
- Never mutates unresolved territory attribution into confirmed country ownership.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

VALID_ERA_CLASSES = frozenset({"MODERN", "HISTORICAL"})
VALID_EPISTEMIC_CLASSES = frozenset({
    "SOURCE_REPORTED_CLAIM",
    "ALLEGATION",
    "HISTORICAL_CURATED_RECORD",
    "LINEAGE_REFERENCE",
    "ENCYCLOPEDIC_SUMMARY",
})


@dataclass
class RetrievedEvidence:
    evidence_id: str
    investigation_id: str
    original_source_id: str
    source_name: str
    source_type: str
    publisher: str
    source_domain: str
    original_url: str
    canonical_url: str
    url_origin: str
    url_provenance_status: str
    syndication_status: str
    syndication_cluster_id: str
    syndication_basis: str
    is_duplicate: bool
    counts_as_independent_corroboration: bool
    title: str
    excerpt: str
    published_at: str | None
    event_occurred_at: str | None
    event_date_precision: str
    ingested_at: str | None
    processed_at: str | None
    extracted_entity_mentions: list[str] = field(default_factory=list)
    starting_countries_matched: list[str] = field(default_factory=list)
    attributed_iso3: list[str] = field(default_factory=list)
    territory_attribution_status: str = "unknown"
    era_classification: str = "MODERN"
    claim_epistemic_class: str = "SOURCE_REPORTED_CLAIM"
    retrieval_methods: list[str] = field(default_factory=list)
    keyword_matches: dict[str, list[str]] = field(default_factory=dict)
    metadata_filters_applied: dict[str, Any] = field(default_factory=dict)
    retrieval_explanation: str = ""
    fts_rank: float | None = None
    semantic_score: float | None = None  # Cosine similarity retrieval signal (NOT probability/confidence)
    semantic_model_name: str | None = None
    semantic_rank: int | None = None
    keyword_rank: int | None = None
    metadata_rank: int | None = None
    rrf_score: float | None = None
    rrf_rank: int | None = None
    retrieval_branches: list[str] = field(default_factory=list)

    def validate(self) -> list[str]:
        errors: list[str] = []
        if not self.evidence_id:
            errors.append("evidence_id is required")
        if not self.original_source_id:
            errors.append("original_source_id is required")
        if self.era_classification not in VALID_ERA_CLASSES:
            errors.append(f"invalid era_classification: {self.era_classification}")
        if self.claim_epistemic_class not in VALID_EPISTEMIC_CLASSES:
            errors.append(f"invalid claim_epistemic_class: {self.claim_epistemic_class}")
        if not self.retrieval_methods:
            errors.append("retrieval_methods must be non-empty")
        if self.era_classification == "MODERN" and self.event_occurred_at == self.published_at and self.published_at is not None:
            errors.append("modern event_occurred_at must not be inferred from published_at")
        return errors

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
