"""
Benchmark Query & Human-Review Evidence Annotation Schemas (Phase A2).

Epistemic guarantees:
- Never invents or auto-assigns relevance labels.
- Distinguishes RELEVANT evidence from MENTIONS_ONLY, IRRELEVANT, UNCERTAIN, and UNREVIEWED.
- Requires explicit rationale for any human-reviewed relevance decision.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

VALID_CATEGORIES = frozenset({
    "bilateral_conflict",
    "multi_country",
    "ambiguous_names",
    "syndicated_reporting",
    "historical_modern_boundary",
    "negative_sparse",
})

VALID_RELEVANCE_LABELS = frozenset({
    "RELEVANT",
    "MENTIONS_ONLY",
    "IRRELEVANT",
    "UNCERTAIN",
    "UNREVIEWED",
})

VALID_DEPTHS = frozenset({"QUICK", "STANDARD", "DEEP"})


@dataclass(frozen=True)
class BenchmarkQuery:
    query_id: str
    category: str
    title: str
    starting_countries: list[str]
    research_question: str = ""
    start_date: str | None = None
    end_date: str | None = None
    depth: str = "QUICK"
    historical_emphasis: bool = True
    expected_behavior_note: str = ""

    def validate(self) -> list[str]:
        errors: list[str] = []
        if not self.query_id or not self.query_id.strip():
            errors.append("query_id is required")
        if self.category not in VALID_CATEGORIES:
            errors.append(f"invalid category: {self.category}")
        if not self.title or not self.title.strip():
            errors.append("title is required")
        if not isinstance(self.starting_countries, list) or len(self.starting_countries) < 2:
            errors.append("starting_countries must contain at least 2 ISO3 codes")
        if len(self.starting_countries) > 10:
            errors.append("starting_countries exceeds safe maximum of 10")
        if len({c.upper() for c in self.starting_countries}) != len(self.starting_countries):
            errors.append("starting_countries contains duplicates")
        if self.depth not in VALID_DEPTHS:
            errors.append(f"invalid depth: {self.depth}")
        return errors

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class EvidenceAnnotation:
    query_id: str
    evidence_key: str
    source_type: str
    era: str
    title: str
    excerpt: str = ""
    publisher: str = ""
    url: str = ""
    published_at: str | None = None
    retrieval_methods: list[str] = field(default_factory=list)
    keyword_matches: dict[str, list[str]] = field(default_factory=dict)
    semantic_score: float | None = None
    rrf_rank: int | None = None
    territory_attribution_status: str = "unknown"
    syndication_status: str = "INDEPENDENCE_UNDETERMINED"
    relevance_label: str = "UNREVIEWED"
    is_syndicated_duplicate: bool | None = None
    rationale: str = ""
    uncertainty_note: str = ""
    reviewer: str = ""
    reviewed_at: str = ""

    def validate(self) -> list[str]:
        errors: list[str] = []
        if not self.query_id:
            errors.append("query_id is required")
        if not self.evidence_key:
            errors.append("evidence_key is required")
        if self.relevance_label not in VALID_RELEVANCE_LABELS:
            errors.append(f"invalid relevance_label: {self.relevance_label}")
        if self.relevance_label != "UNREVIEWED" and not self.rationale.strip():
            errors.append("human-reviewed annotation must include a rationale")
        if self.relevance_label == "UNCERTAIN" and not self.uncertainty_note.strip():
            errors.append("UNCERTAIN annotation should include an uncertainty_note")
        return errors

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def validate_benchmark_suite(raw_queries: list[dict[str, Any]]) -> tuple[list[BenchmarkQuery], list[str]]:
    queries: list[BenchmarkQuery] = []
    errors: list[str] = []
    seen_ids: set[str] = set()
    for idx, item in enumerate(raw_queries):
        q = BenchmarkQuery(
            query_id=str(item.get("query_id") or ""),
            category=str(item.get("category") or ""),
            title=str(item.get("title") or ""),
            starting_countries=list(item.get("starting_countries") or []),
            research_question=str(item.get("research_question") or ""),
            start_date=item.get("start_date"),
            end_date=item.get("end_date"),
            depth=str(item.get("depth") or "QUICK"),
            historical_emphasis=bool(item.get("historical_emphasis", True)),
            expected_behavior_note=str(item.get("expected_behavior_note") or ""),
        )
        q_errs = q.validate()
        if q.query_id in seen_ids:
            q_errs.append(f"duplicate query_id: {q.query_id}")
        seen_ids.add(q.query_id)
        if q_errs:
            errors.append(f"Query[{idx}] ({q.query_id}): " + "; ".join(q_errs))
        queries.append(q)
    return queries, errors
