"""
Phase A10.3 — Provider C: UCDP Georeferenced Event Dataset (GED) API Connector.

Official documentation: https://ucdp.uu.se/apidocs/
Endpoint: https://ucdpapi.pcr.uu.se/api/gedevents/24.1 (documented public API).
Preserves dataset version, violence type definitions, and event dates separately
from live news reports.
"""
from __future__ import annotations

from typing import Any

from conflict_corridor.providers.base import BaseProviderConnector
from conflict_corridor.providers.exceptions import SchemaValidationError
from conflict_corridor.providers.normalizer import NormalizedExternalRecord

_VIOLENCE_TYPES = {
    1: "STATE_BASED_CONFLICT",
    2: "NON_STATE_CONFLICT",
    3: "ONE_SIDED_VIOLENCE",
}


class UCDPConnector(BaseProviderConnector):
    provider_id = "ucdp_ged"
    provider_name = "Uppsala Conflict Data Program (UCDP GED API)"
    provider_category = "CONFLICT_EVENTS"
    endpoint_identifier = "https://ucdpapi.pcr.uu.se/api/gedevents/24.1"
    allowed_hosts = ("ucdpapi.pcr.uu.se",)
    auth_type = "PUBLIC_NO_AUTH"
    dataset_version = "24.1"
    licensing_metadata = {
        "source": "Uppsala Conflict Data Program (UCDP)",
        "license": "CC BY 4.0 (academic & attribution required)",
        "url": "https://ucdp.uu.se/apidocs/",
    }
    retention_policy = "CURATED_ACADEMIC_EVENT_DATASET"

    def _parse_rows(self, data: Any) -> list[NormalizedExternalRecord]:
        if not isinstance(data, dict) or not isinstance(data.get("Result"), list):
            raise SchemaValidationError("UCDP GED response must be a JSON object with a 'Result' list.")

        records: list[NormalizedExternalRecord] = []
        for row in data["Result"]:
            if not isinstance(row, dict):
                continue
            rid = str(row.get("id") or "").strip()
            if not rid:
                continue
            vtype = _VIOLENCE_TYPES.get(int(row.get("type_of_violence") or 0), "UNKNOWN_VIOLENCE_TYPE")
            side_a = str(row.get("side_a") or "").strip()
            side_b = str(row.get("side_b") or "").strip()
            country = str(row.get("country") or "").strip()
            date_start = str(row.get("date_start") or "")[:10] or "UNKNOWN"
            title = f"UCDP {vtype}: {side_a} vs {side_b} ({country})"
            excerpt = str(row.get("source_headline") or row.get("source_article") or title)

            rec = NormalizedExternalRecord(
                provider_id=self.provider_id,
                provider_record_id=f"ucdp_{self.dataset_version}_{rid}",
                provider_category=self.provider_category,
                source_type="UCDP_GED_EVENT",
                title=title,
                content_excerpt=excerpt,
                original_publisher=str(row.get("source_office") or "UCDP"),
                original_url="",
                event_occurred_text=date_start,
                event_date_precision="DAY" if len(date_start) == 10 else "UNKNOWN",
                country_codes=[country] if country else [],
                geographic_metadata={
                    "country": country,
                    "region": row.get("region", ""),
                    "adm_1": row.get("adm_1", ""),
                    "latitude": row.get("latitude"),
                    "longitude": row.get("longitude"),
                },
                provider_event_classification=f"{vtype}|dataset={self.dataset_version}",
                provider_actor_names=[a for a in [side_a, side_b] if a],
                raw_payload=row,
            ).finalize()
            records.append(rec)
        return records

    def fetch_incremental(
        self,
        *,
        cursor: str = "",
        limit: int = 25,
    ) -> tuple[list[NormalizedExternalRecord], dict[str, Any]]:
        page = int(cursor) if (cursor and cursor.isdigit()) else 1
        params = {"pagesize": min(100, max(1, int(limit))), "page": page}
        data, headers, dur_ms = self.safe_get_json(self.endpoint_identifier, params=params)
        recs = self._parse_rows(data)
        next_page = str(page + 1) if data.get("NextPageUrl") else str(page)
        return recs, {"next_cursor": next_page, "duration_ms": dur_ms, "headers": headers}

    def search_on_demand(
        self,
        *,
        query: str,
        country_iso3s: list[str] | None = None,
        limit: int = 10,
    ) -> tuple[list[NormalizedExternalRecord], dict[str, Any]]:
        params: dict[str, Any] = {"pagesize": min(50, max(1, int(limit))), "page": 1}
        if country_iso3s:
            params["Country"] = ",".join(c.upper() for c in country_iso3s[:5])
        data, headers, dur_ms = self.safe_get_json(self.endpoint_identifier, params=params)
        recs = self._parse_rows(data)
        return recs, {"duration_ms": dur_ms, "query": query, "headers": headers}
