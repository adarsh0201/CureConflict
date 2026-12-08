"""
Phase A3 — Conservative Query Planner & Read-Only Alias Expansion.

Builds a transparent, auditable QueryPlan from:
- Investigation title, research question, focus areas, and date boundaries
- User-provided starting countries (canonical Territory records, read-only)
- Curated Track A CanonicalHistoricalEntity & non-ambiguous HistoricalEntityAlias (read-only)

Strict rules:
- No hardcoded conflict-specific whitelists or expected-actor lists.
- No LLM dependency.
- Preserves original user query alongside every recorded expansion term and reason.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Any

from django.db.models import Q

from conflict_corridor.models import ConflictInvestigation
from entities.models import CanonicalHistoricalEntity, HistoricalEntityAlias, Territory

_STOPWORDS = frozenset({
    "the", "and", "for", "with", "from", "into", "about", "between", "over",
    "what", "which", "who", "how", "why", "when", "where", "does", "have",
    "has", "are", "was", "were", "that", "this", "these", "those", "there",
    "any", "recent", "current", "documented", "exist", "exists", "involve",
    "involving", "involved", "link", "links", "linking", "across", "among",
    "conflict", "tensions", "relations", "situation", "developments",
    "investigation", "evidence", "sources", "reports", "countries", "country",
})

# Formal diplomatic prefixes/suffixes stripped algorithmically to derive common country forms
_FORMAL_PATTERNS = [
    re.compile(r",\s*(Islamic Republic of|Republic of|State of|Federation|Plurinational State of|Bolivarian Republic of|Democratic Republic of the|People's Republic of)$", re.IGNORECASE),
    re.compile(r"\s+(Federation|Republic)$", re.IGNORECASE),
    re.compile(r"^(Republic of|Kingdom of|State of|Islamic Republic of|United Republic of)\s+", re.IGNORECASE),
]


def _derive_common_country_forms(canonical_name: str) -> list[str]:
    """Derive safe, non-ambiguous shorter forms from a canonical Territory name."""
    name = (canonical_name or "").strip()
    if not name:
        return []
    forms = [name]
    cur = name
    for pat in _FORMAL_PATTERNS:
        stripped = pat.sub("", cur).strip(" ,")
        if stripped and len(stripped) >= 4 and stripped.lower() != cur.lower():
            cur = stripped
            if cur not in forms:
                forms.append(cur)
    # Handle "Russian Federation" -> "Russia" cleanly via standard suffix
    if name.lower() == "russian federation" and "Russia" not in forms:
        forms.append("Russia")
    return forms


@dataclass
class QueryPlan:
    original_title: str
    original_question: str
    starting_iso3: list[str]
    country_terms: dict[str, list[str]]  # iso3 -> [canonical_name, common_form...]
    historical_aliases: dict[str, list[str]]  # iso3 -> [curated non-ambiguous historical aliases]
    context_terms: list[str]
    exact_phrases: list[str]
    focus_areas: list[str]
    start_date: str | None
    end_date: str | None
    historical_emphasis: bool
    expansion_log: list[dict[str, str]] = field(default_factory=list)

    def all_country_terms_flat(self) -> list[str]:
        out: list[str] = []
        seen: set[str] = set()
        for terms in self.country_terms.values():
            for t in terms:
                if t.lower() not in seen:
                    seen.add(t.lower())
                    out.append(t)
        return out

    def all_historical_terms_flat(self) -> list[str]:
        out: list[str] = []
        seen: set[str] = set()
        for terms in list(self.country_terms.values()) + list(self.historical_aliases.values()):
            for t in terms:
                if t.lower() not in seen:
                    seen.add(t.lower())
                    out.append(t)
        return out

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def build_query_plan(investigation: ConflictInvestigation) -> QueryPlan:
    """
    Construct a conservative, auditable QueryPlan from the investigation and
    read-only CureConflict canonical registries.
    """
    country_rows = list(investigation.countries.all())
    starting_iso3 = [c.iso3.upper() for c in country_rows if c.iso3]
    territories = {
        t.iso3.upper(): t
        for t in Territory.objects.filter(iso3__in=starting_iso3)
    }

    country_terms: dict[str, list[str]] = {}
    historical_aliases: dict[str, list[str]] = {}
    expansion_log: list[dict[str, str]] = []

    for c in country_rows:
        iso = c.iso3.upper()
        terr = territories.get(iso)
        cname = terr.name if terr else c.name
        forms = _derive_common_country_forms(cname)
        country_terms[iso] = forms
        for f in forms:
            if f != cname:
                expansion_log.append(
                    {
                        "term": f,
                        "source": f"Territory:{iso}",
                        "reason": f"Derived common name from canonical Territory '{cname}'.",
                    }
                )

        # Read-only Track A canonical entity & non-ambiguous alias expansion
        if investigation.historical_emphasis:
            aliases_for_iso: list[str] = []
            exact_canon = CanonicalHistoricalEntity.objects.filter(primary_name__iexact=cname).first()
            alias_matches = list(
                HistoricalEntityAlias.objects.select_related("entity")
                .filter(is_ambiguous=False)
                .filter(Q(alias_name__iexact=iso) | Q(alias_name__iexact=cname))
            )
            canon_entities = []
            if exact_canon:
                canon_entities.append(exact_canon)
            for am in alias_matches:
                if am.entity not in canon_entities:
                    canon_entities.append(am.entity)

            for ce in canon_entities[:2]:
                if ce.primary_name not in aliases_for_iso:
                    aliases_for_iso.append(ce.primary_name)
                    if ce.primary_name.lower() != cname.lower():
                        expansion_log.append(
                            {
                                "term": ce.primary_name,
                                "source": f"CanonicalHistoricalEntity:{ce.canonical_id}",
                                "reason": f"Curated Track A historical entity for {iso}.",
                            }
                        )
                # Include up to 4 non-ambiguous curated aliases for this canonical historical entity
                sub_aliases = (
                    HistoricalEntityAlias.objects.filter(entity=ce, is_ambiguous=False)
                    .values_list("alias_name", flat=True)[:4]
                )
                for sa in sub_aliases:
                    if sa and len(sa) >= 4 and sa not in aliases_for_iso:
                        aliases_for_iso.append(sa)
                        expansion_log.append(
                            {
                                "term": sa,
                                "source": f"HistoricalEntityAlias:{ce.canonical_id}",
                                "reason": f"Read-only curated non-ambiguous historical alias for '{ce.primary_name}'.",
                            }
                        )
            historical_aliases[iso] = aliases_for_iso

    # Extract quoted exact phrases from user query
    raw_text = f"{investigation.title or ''} {investigation.research_question or ''}"
    exact_phrases = [
        p.strip()
        for p in re.findall(r'"([^"]{3,80})"', raw_text)
        if p.strip()
    ]

    # Extract bounded conflict/topic context terms strictly from user input + focus areas
    country_words_lower = {
        w.lower()
        for terms in country_terms.values()
        for t in terms
        for w in re.findall(r"[A-Za-z]+", t)
    }
    focus_areas = [str(f).strip() for f in (investigation.focus_areas or []) if str(f).strip()][:8]
    topic_source = f"{investigation.title or ''} {investigation.research_question or ''} {' '.join(focus_areas)}"
    raw_tokens = re.findall(r"[A-Za-z][A-Za-z0-9\-]{2,}", topic_source)
    context_terms: list[str] = []
    seen_ctx: set[str] = set()
    for tok in raw_tokens:
        tl = tok.lower()
        if tl in _STOPWORDS or tl in country_words_lower or tl in seen_ctx:
            continue
        if len(tl) < 3:
            continue
        seen_ctx.add(tl)
        context_terms.append(tok)
        if len(context_terms) >= 8:
            break

    return QueryPlan(
        original_title=investigation.title or "",
        original_question=investigation.research_question or "",
        starting_iso3=starting_iso3,
        country_terms=country_terms,
        historical_aliases=historical_aliases,
        context_terms=context_terms,
        exact_phrases=exact_phrases,
        focus_areas=focus_areas,
        start_date=investigation.start_date.isoformat() if investigation.start_date else None,
        end_date=investigation.end_date.isoformat() if investigation.end_date else None,
        historical_emphasis=bool(investigation.historical_emphasis),
        expansion_log=expansion_log,
    )
