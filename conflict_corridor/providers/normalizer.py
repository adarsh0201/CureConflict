"""
Phase A10.6 & A10.13 — Common Normalization Contract & Security Validators.

Enforces:
- Strict approved-host allowlist (SSRF protection).
- Safe URL validation (http/https only, blocks private/loopback/metadata IPs).
- Distinct timestamps (publication date is NEVER copied into event_occurred_text).
- Untrusted text sanitization against prompt/SQL/Cypher/XSS injection.
- Stable SHA-256 content hashing for deduplication & correction detection.
"""
from __future__ import annotations

import hashlib
import ipaddress
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlsplit

from conflict_corridor.providers.exceptions import SSRFBlockedError
from conflict_corridor.services.ai_provider import sanitize_untrusted_text
from conflict_corridor.services.evidence_hygiene import canonicalize_url

MAX_RESPONSE_BYTES = 2 * 1024 * 1024  # 2 MiB hard cap per provider response


def validate_approved_url(url: str, allowed_hosts: tuple[str, ...] | list[str]) -> str:
    """
    Validate that `url` uses http/https, targets an explicitly approved provider host,
    and does not point to loopback/private/link-local/metadata IP addresses (SSRF guard).
    """
    if not url or not isinstance(url, str):
        raise SSRFBlockedError("Empty or invalid URL.")
    parts = urlsplit(url.strip())
    if parts.scheme.lower() not in {"https", "http"}:
        raise SSRFBlockedError(f"Unsupported URL scheme: '{parts.scheme}'.")
    host = (parts.hostname or "").lower().strip()
    if not host:
        raise SSRFBlockedError("Missing hostname in URL.")

    # Block raw IP literals (including 127.0.0.1, 169.254.169.254, 10.x, ::1)
    try:
        ipaddress.ip_address(host)
        raise SSRFBlockedError(f"Direct IP addresses are blocked by SSRF policy: '{host}'.")
    except ValueError:
        pass

    allowed = {h.lower().strip() for h in allowed_hosts if h}
    if host not in allowed:
        raise SSRFBlockedError(f"Host '{host}' is not in approved allowlist {sorted(allowed)}.")
    return url.strip()


def parse_iso_datetime(raw: Any) -> datetime | None:
    if raw is None or raw == "":
        return None
    if isinstance(raw, datetime):
        return raw if raw.tzinfo else raw.replace(tzinfo=timezone.utc)
    s = str(raw).strip()
    # Handle GDELT compact YYYYMMDDTHHMMSSZ format
    if len(s) == 16 and s.endswith("Z") and s[8] == "T" and s[:8].isdigit():
        try:
            return datetime.strptime(s, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
        except ValueError:
            return None
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


@dataclass
class NormalizedExternalRecord:
    provider_id: str
    provider_record_id: str
    provider_category: str
    source_type: str
    title: str
    content_excerpt: str = ""
    original_publisher: str = ""
    original_url: str = ""
    canonical_url: str = ""
    content_reference: str = ""
    published_at: datetime | None = None
    event_occurred_text: str = "UNKNOWN"
    event_date_precision: str = "UNKNOWN"
    provider_updated_at: datetime | None = None
    country_codes: list[str] = field(default_factory=list)
    geographic_metadata: dict[str, Any] = field(default_factory=dict)
    provider_event_classification: str = ""
    provider_actor_names: list[str] = field(default_factory=list)
    language: str = ""
    raw_payload: dict[str, Any] = field(default_factory=dict)
    economic_indicator_data: dict[str, Any] = field(default_factory=dict)
    provenance_status: str = "PRESENT"

    def finalize(self) -> "NormalizedExternalRecord":
        """Sanitize untrusted text, canonicalize URL without inventing missing ones, and compute content_hash."""
        self.title, _ = sanitize_untrusted_text(self.title, max_len=500)
        self.content_excerpt, _ = sanitize_untrusted_text(self.content_excerpt, max_len=1200)
        self.original_publisher, _ = sanitize_untrusted_text(self.original_publisher, max_len=240)
        if self.original_url:
            parts = urlsplit(self.original_url.strip())
            if parts.scheme.lower() in {"http", "https"} and parts.netloc:
                self.canonical_url = canonicalize_url(self.original_url.strip())
                self.provenance_status = "PRESENT"
            else:
                self.original_url = ""
                self.canonical_url = ""
                self.provenance_status = "INVALID_URL_DISCARDED"
        else:
            self.canonical_url = ""
            self.provenance_status = "MISSING_URL"

        if not self.event_occurred_text:
            self.event_occurred_text = "UNKNOWN"
            self.event_date_precision = "UNKNOWN"
        return self

    def content_hash(self) -> str:
        seed = "|".join([
            self.provider_id,
            self.title.lower(),
            self.content_excerpt.lower()[:400],
            self.event_occurred_text,
            self.provider_event_classification,
        ])
        return hashlib.sha256(seed.encode("utf-8")).hexdigest()
