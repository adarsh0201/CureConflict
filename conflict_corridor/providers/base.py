"""
Phase A10.2 — Base Provider Connector Interface.

Provides shared:
- Credential check
- SSRF-guarded HTTP GET with timeout, response-size cap, retry on 429/5xx,
  and secret redaction
- Standardized connectivity check, incremental retrieval, and on-demand search
"""
from __future__ import annotations

import logging
import time
from abc import ABC, abstractmethod
from typing import Any

import requests

from conflict_corridor.providers.exceptions import (
    AuthenticationError,
    CredentialsMissingError,
    PayloadTooLargeError,
    ProviderError,
    RateLimitError,
    SchemaValidationError,
    UpstreamTimeoutError,
)
from conflict_corridor.providers.normalizer import (
    MAX_RESPONSE_BYTES,
    NormalizedExternalRecord,
    validate_approved_url,
)
from conflict_corridor.services.ai_provider import redact_secrets

logger = logging.getLogger(__name__)


class BaseProviderConnector(ABC):
    provider_id: str = ""
    provider_name: str = ""
    provider_category: str = "NEWS_DISCOVERY"
    endpoint_identifier: str = ""
    allowed_hosts: tuple[str, ...] = ()
    auth_type: str = "PUBLIC_NO_AUTH"
    licensing_metadata: dict[str, Any] = {}
    retention_policy: str = "METADATA_AND_EXCERPT_ONLY"
    dataset_version: str = ""
    supported_query_types: tuple[str, ...] = ("INCREMENTAL", "ON_DEMAND")
    default_timeout: int = 12
    max_retries: int = 2

    def has_credentials(self) -> bool:
        """Override in authenticated providers."""
        return True

    def missing_credential_names(self) -> list[str]:
        return []

    def registry_defaults(self) -> dict[str, Any]:
        return {
            "provider_name": self.provider_name,
            "provider_category": self.provider_category,
            "endpoint_identifier": self.endpoint_identifier,
            "allowed_hosts": list(self.allowed_hosts),
            "auth_type": self.auth_type,
            "dataset_version": self.dataset_version,
            "licensing_metadata": dict(self.licensing_metadata),
            "retention_policy": self.retention_policy,
            "config_metadata": {"supported_query_types": list(self.supported_query_types)},
        }

    def safe_get_json(
        self,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        timeout: int | None = None,
    ) -> tuple[Any, dict[str, str], float]:
        """
        Execute an SSRF-checked, size-bounded, timeout-bounded HTTP GET returning
        `(parsed_json, response_headers, duration_ms)`. Never logs secrets.
        """
        validated_url = validate_approved_url(url, self.allowed_hosts)
        req_headers = {"User-Agent": "CureConflict-ResearchAgent/1.0 (+https://cureconflict.local)"}
        if headers:
            req_headers.update(headers)
        t_out = timeout or self.default_timeout

        last_exc: Exception | None = None
        for attempt in range(self.max_retries):
            t0 = time.perf_counter()
            try:
                resp = requests.get(validated_url, params=params, headers=req_headers, timeout=t_out)
                dur_ms = round((time.perf_counter() - t0) * 1000, 2)
                if resp.status_code in {401, 403}:
                    raise AuthenticationError(f"{self.provider_id} authentication failed (HTTP {resp.status_code}).")
                if resp.status_code == 429:
                    if attempt + 1 < self.max_retries:
                        continue
                    raise RateLimitError(f"{self.provider_id} rate limited (HTTP 429).")
                if resp.status_code >= 500:
                    if attempt + 1 < self.max_retries:
                        continue
                    raise ProviderError(f"{self.provider_id} upstream server error (HTTP {resp.status_code}).")
                if not resp.ok:
                    raise ProviderError(f"{self.provider_id} HTTP {resp.status_code}.")

                raw_bytes = resp.content or b""
                if len(raw_bytes) > MAX_RESPONSE_BYTES:
                    raise PayloadTooLargeError(
                        f"{self.provider_id} response exceeded {MAX_RESPONSE_BYTES} bytes ({len(raw_bytes)} bytes)."
                    )
                try:
                    data = resp.json()
                except Exception as exc:
                    raise SchemaValidationError(f"{self.provider_id} malformed JSON: {exc}") from exc
                return data, dict(resp.headers or {}), dur_ms
            except (AuthenticationError, RateLimitError, PayloadTooLargeError, SchemaValidationError):
                raise
            except requests.Timeout as exc:
                last_exc = UpstreamTimeoutError(f"{self.provider_id} request timed out after {t_out}s.")
                if attempt + 1 < self.max_retries:
                    continue
                raise last_exc from exc
            except requests.RequestException as exc:
                safe_msg = redact_secrets(str(exc))
                last_exc = ProviderError(f"{self.provider_id} network error: {safe_msg}")
                if attempt + 1 < self.max_retries:
                    continue
                raise last_exc from exc

        raise last_exc or ProviderError(f"{self.provider_id} request failed.")

    def check_connectivity(self) -> dict[str, Any]:
        """Run a lightweight connectivity check (honestly reporting CREDENTIALS_MISSING if unconfigured)."""
        if not self.has_credentials():
            return {
                "provider_id": self.provider_id,
                "status": "CREDENTIALS_MISSING",
                "connected": False,
                "missing_credentials": self.missing_credential_names(),
                "message": f"Missing required environment variables: {', '.join(self.missing_credential_names())}",
            }
        try:
            records, meta = self.search_on_demand(query="conflict", country_iso3s=[], limit=1)
            return {
                "provider_id": self.provider_id,
                "status": "HEALTHY",
                "connected": True,
                "sample_count": len(records),
                "duration_ms": meta.get("duration_ms"),
                "message": "Live connectivity check succeeded.",
            }
        except RateLimitError as exc:
            return {"provider_id": self.provider_id, "status": "RATE_LIMITED", "connected": False, "message": str(exc)}
        except ProviderError as exc:
            return {"provider_id": self.provider_id, "status": "UNAVAILABLE", "connected": False, "message": str(exc)}

    @abstractmethod
    def fetch_incremental(
        self,
        *,
        cursor: str = "",
        limit: int = 25,
    ) -> tuple[list[NormalizedExternalRecord], dict[str, Any]]:
        """Retrieve new/updated records since `cursor`. Returns `(records, meta_with_next_cursor)`."""

    @abstractmethod
    def search_on_demand(
        self,
        *,
        query: str,
        country_iso3s: list[str] | None = None,
        limit: int = 10,
    ) -> tuple[list[NormalizedExternalRecord], dict[str, Any]]:
        """On-demand topic/country search returning normalized records + metadata."""
