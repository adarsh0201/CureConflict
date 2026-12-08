"""
Phase A10.3 — Provider A: GDELT DOC 2.0 Discovery Connector.

Official documentation: https://blog.gdeltproject.org/gdelt-doc-2-0-api-debuts/
Endpoint: https://api.gdeltproject.org/api/v2/doc/doc (public, no API key required).
Complements CureConflict's existing `ingestion/` GDELT 2.0 Events pipeline without
duplicating it. Never invents missing URLs or full article content.
"""
from __future__ import annotations

import hashlib
from typing import Any

from conflict_corridor.providers.base import BaseProviderConnector
from conflict_corridor.providers.exceptions import SchemaValidationError
from conflict_corridor.providers.normalizer import NormalizedExternalRecord, parse_iso_datetime


class GDELTDocConnector(BaseProviderConnector):
    provider_id = "gdelt_doc_v2"
    provider_name = "GDELT DOC 2.0 API"
    provider_category = "NEWS_DISCOVERY"
    endpoint_identifier = "https://api.gdeltproject.org/api/v2/doc/doc"
    allowed_hosts = ("api.gdeltproject.org",)
    auth_type = "PUBLIC_NO_AUTH"
    dataset_version = "2.0"
    licensing_metadata = {
        "source": "GDELT Project",
        "license": "Open Data (attribution required)",
        "url": "https://www.gdeltproject.org/about.html",
    }
    retention_policy = "METADATA_AND_URL_REFERENCE_ONLY"

    def _parse_articles(self, data: Any) -> list[NormalizedExternalRecord]:
        if not isinstance(data, dict):
            raise SchemaValidationError("GDELT DOC 2.0 response must be a JSON object.")
        articles = data.get("articles")
        if articles is None:
            return []
        if not isinstance(articles, list):
            raise SchemaValidationError("GDELT DOC 2.0 'articles' field must be a list.")

        records: list[NormalizedExternalRecord] = []
        for art in articles:
            if not isinstance(art, dict):
                continue
            url = str(art.get("url") or "").strip()
            title = str(art.get("title") or "").strip()
            if not title and not url:
                continue
            rec_id = hashlib.sha256(f"{url}|{title}".encode("utf-8")).hexdigest()[:24]
            pub_dt = parse_iso_datetime(art.get("seendate"))
            rec = NormalizedExternalRecord(
                provider_id=self.provider_id,
                provider_record_id=f"gdelt_{rec_id}",
                provider_category=self.provider_category,
                source_type="GDELT_DOC_2",
                title=title or url,
                content_excerpt=title,  # GDELT DOC returns headline/metadata, not full article text
                original_publisher=str(art.get("domain") or ""),
                original_url=url,
                published_at=pub_dt,
                event_occurred_text="UNKNOWN",  # Never infer event date from seendate!
                event_date_precision="UNKNOWN",
                country_codes=[str(art.get("sourcecountry") or "").upper()] if art.get("sourcecountry") else [],
                language=str(art.get("language") or ""),
                raw_payload=art,
            ).finalize()
            records.append(rec)
        return records

    def fetch_incremental(
        self,
        *,
        cursor: str = "",
        limit: int = 25,
    ) -> tuple[list[NormalizedExternalRecord], dict[str, Any]]:
        params: dict[str, Any] = {
            "query": "(conflict OR military OR sanctions OR ceasefire OR diplomacy)",
            "mode": "ArtList",
            "format": "json",
            "sort": "DateDesc",
            "maxrecords": min(50, max(1, int(limit))),
            "timespan": "24h",
        }
        if cursor and cursor.isdigit() and len(cursor) == 14:
            params["startdatetime"] = cursor
        data, headers, dur_ms = self.safe_get_json(self.endpoint_identifier, params=params)
        recs = self._parse_articles(data)
        latest_dt = max((r.published_at for r in recs if r.published_at), default=None)
        next_cursor = latest_dt.strftime("%Y%m%d%H%M%S") if latest_dt else cursor
        return recs, {"next_cursor": next_cursor, "duration_ms": dur_ms, "headers": headers}

    def search_on_demand(
        self,
        *,
        query: str,
        country_iso3s: list[str] | None = None,
        limit: int = 10,
    ) -> tuple[list[NormalizedExternalRecord], dict[str, Any]]:
        q = (query or "conflict").strip()[:160]
        params = {
            "query": q,
            "mode": "ArtList",
            "format": "json",
            "sort": "HybridRel",
            "maxrecords": min(25, max(1, int(limit))),
        }
        data, headers, dur_ms = self.safe_get_json(self.endpoint_identifier, params=params)
        recs = self._parse_articles(data)
        return recs, {"duration_ms": dur_ms, "query": q, "headers": headers}
