"""
Phase A10.3 — Provider E: NewsAPI Discovery Connector.

Official documentation: https://newsapi.org/docs/endpoints/everything
Endpoint: https://newsapi.org/v2/everything
Requires NEWSAPI_KEY (or NEWS_API_KEY) environment variable.
Treated strictly as a discovery provider (retains metadata & short excerpt only,
respecting publisher attribution and content restrictions).
"""
from __future__ import annotations

import hashlib
import os
from typing import Any

from conflict_corridor.providers.base import BaseProviderConnector
from conflict_corridor.providers.exceptions import CredentialsMissingError, SchemaValidationError
from conflict_corridor.providers.normalizer import NormalizedExternalRecord, parse_iso_datetime


class NewsAPIConnector(BaseProviderConnector):
    provider_id = "newsapi_v2"
    provider_name = "NewsAPI Everything v2"
    provider_category = "NEWS_DISCOVERY"
    endpoint_identifier = "https://newsapi.org/v2/everything"
    allowed_hosts = ("newsapi.org",)
    auth_type = "API_KEY_ENV"
    dataset_version = "v2"
    licensing_metadata = {
        "source": "NewsAPI.org",
        "license": "NewsAPI Terms (subscription required for production; attribution required)",
        "url": "https://newsapi.org/terms",
    }
    retention_policy = "METADATA_AND_SHORT_EXCERPT_ONLY"

    def _api_key(self) -> str:
        return (os.environ.get("NEWSAPI_KEY") or os.environ.get("NEWS_API_KEY") or "").strip()

    def has_credentials(self) -> bool:
        return bool(self._api_key())

    def missing_credential_names(self) -> list[str]:
        return [] if self.has_credentials() else ["NEWSAPI_KEY"]

    def _parse_articles(self, data: Any) -> list[NormalizedExternalRecord]:
        if not isinstance(data, dict) or not isinstance(data.get("articles"), list):
            raise SchemaValidationError("NewsAPI response must be a JSON object with an 'articles' list.")

        records: list[NormalizedExternalRecord] = []
        for art in data["articles"]:
            if not isinstance(art, dict):
                continue
            url = str(art.get("url") or "").strip()
            title = str(art.get("title") or "").strip()
            if not title and not url:
                continue
            src_obj = art.get("source") if isinstance(art.get("source"), dict) else {}
            pub_name = str(src_obj.get("name") or "")
            rid = hashlib.sha256(f"{url}|{title}".encode("utf-8")).hexdigest()[:24]
            excerpt = str(art.get("description") or title)[:400]

            rec = NormalizedExternalRecord(
                provider_id=self.provider_id,
                provider_record_id=f"newsapi_{rid}",
                provider_category=self.provider_category,
                source_type="NEWSAPI_ARTICLE",
                title=title or url,
                content_excerpt=excerpt,
                original_publisher=pub_name,
                original_url=url,
                published_at=parse_iso_datetime(art.get("publishedAt")),
                event_occurred_text="UNKNOWN",
                event_date_precision="UNKNOWN",
                raw_payload={"source": src_obj, "author": art.get("author"), "publishedAt": art.get("publishedAt")},
            ).finalize()
            records.append(rec)
        return records

    def fetch_incremental(
        self,
        *,
        cursor: str = "",
        limit: int = 20,
    ) -> tuple[list[NormalizedExternalRecord], dict[str, Any]]:
        if not self.has_credentials():
            raise CredentialsMissingError("Missing NEWSAPI_KEY environment variable.")
        params: dict[str, Any] = {
            "q": "geopolitics OR conflict OR sanctions OR diplomacy",
            "sortBy": "publishedAt",
            "pageSize": min(50, max(1, int(limit))),
            "language": "en",
        }
        if cursor:
            params["from"] = cursor
        data, headers, dur_ms = self.safe_get_json(
            self.endpoint_identifier,
            params=params,
            headers={"X-Api-Key": self._api_key()},
        )
        recs = self._parse_articles(data)
        latest_dt = max((r.published_at for r in recs if r.published_at), default=None)
        next_cursor = latest_dt.isoformat() if latest_dt else cursor
        return recs, {"next_cursor": next_cursor, "duration_ms": dur_ms, "headers": headers}

    def search_on_demand(
        self,
        *,
        query: str,
        country_iso3s: list[str] | None = None,
        limit: int = 10,
    ) -> tuple[list[NormalizedExternalRecord], dict[str, Any]]:
        if not self.has_credentials():
            raise CredentialsMissingError("Missing NEWSAPI_KEY environment variable.")
        params = {
            "q": (query or "conflict")[:120],
            "sortBy": "relevancy",
            "pageSize": min(25, max(1, int(limit))),
            "language": "en",
        }
        data, headers, dur_ms = self.safe_get_json(
            self.endpoint_identifier,
            params=params,
            headers={"X-Api-Key": self._api_key()},
        )
        recs = self._parse_articles(data)
        return recs, {"duration_ms": dur_ms, "query": query, "headers": headers}
