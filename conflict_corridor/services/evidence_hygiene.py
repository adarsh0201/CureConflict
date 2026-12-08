"""
Phase A2 — Evidence Hygiene: GDELT URL Fallback & Conservative Syndication Detection.

Design principles:
- Never modifies original RawEvent / ProcessedEvent records.
- Never invents missing URLs; explicitly flags missing URL provenance.
- Never deletes duplicate records; preserves every retrieved source with derived
  investigation-scoped classification and basis.
- Conservative syndication detection preserves epistemic uncertainty:
    EXACT_URL_DUPLICATE
    LIKELY_SYNDICATION
    POSSIBLE_RELATED_REPORT
    INDEPENDENCE_UNDETERMINED
"""
from __future__ import annotations

import hashlib
import re
from typing import Any
from urllib.parse import urlsplit

from conflict_corridor.services.ai_provider import canonicalize_url

SYNDICATION_EXACT_URL = "EXACT_URL_DUPLICATE"
SYNDICATION_LIKELY = "LIKELY_SYNDICATION"
SYNDICATION_POSSIBLE_RELATED = "POSSIBLE_RELATED_REPORT"
SYNDICATION_UNDETERMINED = "INDEPENDENCE_UNDETERMINED"

_WIRE_PREFIX_RE = re.compile(
    r"^\s*(reuters|ap|afp|associated press|bbc|al jazeera|update\s*\d*|breaking|exclusive)\s*[:\-–—]\s*",
    re.IGNORECASE,
)
_STOPWORDS = frozenset({
    "the", "and", "for", "with", "from", "into", "over", "after", "amid", "says",
    "said", "that", "this", "have", "has", "are", "was", "were", "will", "not",
    "its", "their", "about", "more", "than", "new", "top", "live", "news",
})


def _validate_http_url(raw_url: str | None) -> tuple[str, bool]:
    """Validate and sanitize an HTTP(S) URL. Returns (clean_url, is_valid)."""
    if not raw_url:
        return "", False
    cleaned = re.sub(r"[\x00-\x1f\x7f\s]+", "", str(raw_url).strip())
    if not cleaned:
        return "", False
    try:
        parts = urlsplit(cleaned)
        scheme = (parts.scheme or "").lower()
        if scheme not in {"http", "https"} or not parts.netloc or "." not in parts.netloc:
            return "", False
        return cleaned[:1000], True
    except Exception:
        return "", False


def extract_source_url(raw_event: Any) -> dict[str, str]:
    """
    Extract and validate the original URL from a RawEvent:
    1. Primary: RawEvent.url
    2. Fallback: RawEvent.metadata['source_url'] (GDELT 2.0 compatibility)

    Never modifies RawEvent; never invents missing URLs.
    """
    if raw_event is None:
        return {
            "url": "",
            "canonical_url": "",
            "url_origin": "NONE",
            "url_provenance_status": "MISSING_URL",
            "source_domain": "",
        }

    direct_raw = getattr(raw_event, "url", "") or ""
    if str(direct_raw).strip():
        clean, ok = _validate_http_url(direct_raw)
        if ok:
            canon = canonicalize_url(clean)
            domain = (urlsplit(canon).netloc or "").lower().removeprefix("www.")
            return {
                "url": clean,
                "canonical_url": canon,
                "url_origin": "RAW_EVENT_URL",
                "url_provenance_status": "PRESENT",
                "source_domain": domain,
            }
        return {
            "url": "",
            "canonical_url": "",
            "url_origin": "RAW_EVENT_URL",
            "url_provenance_status": "INVALID_URL_DISCARDED",
            "source_domain": "",
        }

    meta = getattr(raw_event, "metadata", None)
    meta_raw = meta.get("source_url", "") if isinstance(meta, dict) else ""
    if str(meta_raw).strip():
        clean, ok = _validate_http_url(meta_raw)
        if ok:
            canon = canonicalize_url(clean)
            domain = (urlsplit(canon).netloc or "").lower().removeprefix("www.")
            return {
                "url": clean,
                "canonical_url": canon,
                "url_origin": "RAW_EVENT_METADATA_SOURCE_URL",
                "url_provenance_status": "PRESENT",
                "source_domain": domain,
            }
        return {
            "url": "",
            "canonical_url": "",
            "url_origin": "RAW_EVENT_METADATA_SOURCE_URL",
            "url_provenance_status": "INVALID_URL_DISCARDED",
            "source_domain": "",
        }

    return {
        "url": "",
        "canonical_url": "",
        "url_origin": "NONE",
        "url_provenance_status": "MISSING_URL",
        "source_domain": "",
    }


def normalize_title(title: str | None) -> str:
    if not title:
        return ""
    t = _WIRE_PREFIX_RE.sub("", str(title).strip())
    t = re.sub(r"[^a-z0-9\s]+", " ", t.lower())
    return re.sub(r"\s+", " ", t).strip()


def _meaningful_tokens(text: str | None) -> set[str]:
    norm = normalize_title(text)
    return {tok for tok in norm.split() if len(tok) >= 3 and tok not in _STOPWORDS}


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    inter = len(a & b)
    union = len(a | b)
    return inter / union if union else 0.0


def _make_cluster_id(seed: str) -> str:
    return "syn_" + hashlib.sha256(seed.encode("utf-8")).hexdigest()[:12]


class SyndicationTracker:
    """
    Investigation-scoped conservative duplicate & syndication candidate tracker.

    Preserves every record and explicitly records the basis for any cluster
    without claiming proven source independence or dependence.
    """

    def __init__(self) -> None:
        self._by_canonical_url: dict[str, dict[str, Any]] = {}
        self._by_norm_title: dict[str, dict[str, Any]] = {}
        self._seen_records: list[dict[str, Any]] = []

    def classify(
        self,
        *,
        source_key: str,
        canonical_url: str,
        title: str,
        excerpt: str,
        publisher: str,
        published_day: str,
        country_pair: tuple[str, ...],
    ) -> dict[str, Any]:
        norm_t = normalize_title(title)
        title_tokens = _meaningful_tokens(title)
        excerpt_tokens = _meaningful_tokens(excerpt)

        # 1. Exact canonical URL match
        if canonical_url and canonical_url in self._by_canonical_url:
            lead = self._by_canonical_url[canonical_url]
            return {
                "syndication_status": SYNDICATION_EXACT_URL,
                "syndication_cluster_id": lead["cluster_id"],
                "syndication_basis": f"Exact canonical URL match with earlier record ({lead['source_key']}).",
                "is_duplicate": True,
                "counts_as_independent_corroboration": False,
            }

        # 2. Exact normalized title match (conservative: requires >= 5 meaningful tokens so short generic titles are never over-merged)
        if norm_t and len(title_tokens) >= 5 and norm_t in self._by_norm_title:
            lead = self._by_norm_title[norm_t]
            return {
                "syndication_status": SYNDICATION_LIKELY,
                "syndication_cluster_id": lead["cluster_id"],
                "syndication_basis": (
                    f"Identical normalized title ({len(title_tokens)} meaningful tokens) with earlier record "
                    f"({lead['source_key']}; publisher='{lead['publisher']}'). Treated as likely syndication, not independent corroboration."
                ),
                "is_duplicate": False,
                "counts_as_independent_corroboration": False,
            }

        # 3. Conservative near-duplicate text check when sufficient text exists (>= 12 meaningful tokens)
        if len(excerpt_tokens) >= 12:
            for prev in self._seen_records:
                if len(prev["excerpt_tokens"]) < 12:
                    continue
                sim = _jaccard(excerpt_tokens, prev["excerpt_tokens"])
                if sim >= 0.80:
                    return {
                        "syndication_status": SYNDICATION_LIKELY,
                        "syndication_cluster_id": prev["cluster_id"],
                        "syndication_basis": (
                            f"High token overlap (Jaccard={sim:.2f} over >=12 meaningful tokens) with "
                            f"earlier record ({prev['source_key']}). Flagged as likely syndication candidate."
                        ),
                        "is_duplicate": False,
                        "counts_as_independent_corroboration": False,
                    }

        # 4. Possible related report (same country pair + same publication day + >= 3 shared headline tokens)
        if published_day and len(title_tokens) >= 3:
            for prev in self._seen_records:
                if prev["published_day"] == published_day and prev["country_pair"] == country_pair and country_pair:
                    overlap = title_tokens & prev["title_tokens"]
                    if len(overlap) >= 3:
                        cluster_id = _make_cluster_id(source_key)
                        rec = {
                            "source_key": source_key,
                            "cluster_id": cluster_id,
                            "publisher": publisher,
                            "published_day": published_day,
                            "country_pair": country_pair,
                            "title_tokens": title_tokens,
                            "excerpt_tokens": excerpt_tokens,
                        }
                        self._register(rec, canonical_url, norm_t, len(title_tokens))
                        return {
                            "syndication_status": SYNDICATION_POSSIBLE_RELATED,
                            "syndication_cluster_id": cluster_id,
                            "syndication_basis": (
                                f"Shares country pair {list(country_pair)}, publication date {published_day}, "
                                f"and {len(overlap)} headline terms with {prev['source_key']}; dependence unconfirmed."
                            ),
                            "is_duplicate": False,
                            "counts_as_independent_corroboration": True,
                        }

        # 5. Default honest state: INDEPENDENCE_UNDETERMINED (different URLs/publishers do not prove independence)
        cluster_id = _make_cluster_id(canonical_url or source_key)
        rec = {
            "source_key": source_key,
            "cluster_id": cluster_id,
            "publisher": publisher,
            "published_day": published_day,
            "country_pair": country_pair,
            "title_tokens": title_tokens,
            "excerpt_tokens": excerpt_tokens,
        }
        self._register(rec, canonical_url, norm_t, len(title_tokens))
        basis = (
            "No exact URL or high-overlap text match found; source independence remains undetermined "
            "(missing URL limits duplicate detection)."
            if not canonical_url
            else "No exact URL or high-overlap text match found; source independence remains undetermined."
        )
        return {
            "syndication_status": SYNDICATION_UNDETERMINED,
            "syndication_cluster_id": cluster_id,
            "syndication_basis": basis,
            "is_duplicate": False,
            "counts_as_independent_corroboration": True,
        }

    def _register(self, rec: dict[str, Any], canonical_url: str, norm_t: str, title_token_count: int) -> None:
        self._seen_records.append(rec)
        if canonical_url and canonical_url not in self._by_canonical_url:
            self._by_canonical_url[canonical_url] = rec
        if norm_t and title_token_count >= 5 and norm_t not in self._by_norm_title:
            self._by_norm_title[norm_t] = rec
