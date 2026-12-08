"""
Phase A10.3 — Provider B: ACLED Conflict Data Connector.

Official documentation: https://apidocs.acleddata.com/
Endpoint: https://api.acleddata.com/acled/read
Requires registered ACLED_API_KEY and ACLED_EMAIL environment variables.
If credentials are absent, reports CREDENTIALS_MISSING (never invents keys).
"""
from __future__ import annotations

import os
from typing import Any

from conflict_corridor.providers.base import BaseProviderConnector
from conflict_corridor.providers.exceptions import CredentialsMissingError, SchemaValidationError
from conflict_corridor.providers.normalizer import NormalizedExternalRecord, parse_iso_datetime


class ACLEDConnector(BaseProviderConnector):
    provider_id = "acled_api"
    provider_name = "ACLED Political Violence & Protest API"
    provider_category = "CONFLICT_EVENTS"
    endpoint_identifier = "https://api.acleddata.com/acled/read"
    allowed_hosts = ("api.acleddata.com",)
    auth_type = "EMAIL_KEY_ENV"
    dataset_version = "ACLED_API"
    licensing_metadata = {
        "source": "Armed Conflict Location & Event Data Project (ACLED)",
        "license": "ACLED Terms of Use (registered access & attribution required)",
        "url": "https://acleddata.com/terms-of-use/",
    }
    retention_policy = "LICENSE_COMPLIANT_EVENT_METADATA"

    def has_credentials(self) -> bool:
        return bool(os.environ.get("ACLED_API_KEY") and os.environ.get("ACLED_EMAIL"))

    def missing_credential_names(self) -> list[str]:
        missing = []
        if not os.environ.get("ACLED_API_KEY"):
            missing.append("ACLED_API_KEY")
        if not os.environ.get("ACLED_EMAIL"):
            missing.append("ACLED_EMAIL")
        return missing

    def _parse_rows(self, data: Any) -> list[NormalizedExternalRecord]:
        if not isinstance(data, dict) or not isinstance(data.get("data"), list):
            raise SchemaValidationError("ACLED response must be a JSON object with a 'data' list.")

        records: list[NormalizedExternalRecord] = []
        for row in data["data"]:
            if not isinstance(row, dict):
                continue
            eid = str(row.get("event_id_cnty") or row.get("data_id") or "").strip()
            if not eid:
                continue
            ev_date = str(row.get("event_date") or "").strip() or "UNKNOWN"
            actors = [a for a in [row.get("actor1"), row.get("actor2")] if a]
            ev_type = " / ".join(p for p in [row.get("event_type"), row.get("sub_event_type")] if p)
            notes = str(row.get("notes") or "")
            country = str(row.get("country") or "")
            loc = str(row.get("location") or "")
            title = f"{ev_type}: {country} ({loc})" if loc else f"{ev_type}: {country}"

            rec = NormalizedExternalRecord(
                provider_id=self.provider_id,
                provider_record_id=eid,
                provider_category=self.provider_category,
                source_type="ACLED_EVENT",
                title=title,
                content_excerpt=notes,
                original_publisher=str(row.get("source") or "ACLED"),
                original_url="",  # ACLED cites source name rather than direct URL
                event_occurred_text=ev_date,
                event_date_precision="DAY" if len(ev_date) == 10 else "UNKNOWN",
                provider_updated_at=parse_iso_datetime(row.get("timestamp")),
                country_codes=[str(row.get("iso3") or "").upper()] if row.get("iso3") else [],
                geographic_metadata={
                    "country": country,
                    "admin1": row.get("admin1", ""),
                    "location": loc,
                    "latitude": row.get("latitude"),
                    "longitude": row.get("longitude"),
                },
                provider_event_classification=ev_type,
                provider_actor_names=[str(a) for a in actors],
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
        if not self.has_credentials():
            raise CredentialsMissingError(f"Missing ACLED credentials: {', '.join(self.missing_credential_names())}")
        params: dict[str, Any] = {
            "key": os.environ["ACLED_API_KEY"],
            "email": os.environ["ACLED_EMAIL"],
            "limit": min(100, max(1, int(limit))),
        }
        if cursor:
            params["timestamp"] = cursor
            params["timestamp_where"] = ">="
        data, headers, dur_ms = self.safe_get_json(self.endpoint_identifier, params=params)
        recs = self._parse_rows(data)
        next_cursor = str(max((int(r.raw_payload.get("timestamp", 0)) for r in recs if str(r.raw_payload.get("timestamp", "")).isdigit()), default=cursor or ""))
        return recs, {"next_cursor": next_cursor, "duration_ms": dur_ms, "headers": headers}

    def search_on_demand(
        self,
        *,
        query: str,
        country_iso3s: list[str] | None = None,
        limit: int = 10,
    ) -> tuple[list[NormalizedExternalRecord], dict[str, Any]]:
        if not self.has_credentials():
            raise CredentialsMissingError(f"Missing ACLED credentials: {', '.join(self.missing_credential_names())}")
        params: dict[str, Any] = {
            "key": os.environ["ACLED_API_KEY"],
            "email": os.environ["ACLED_EMAIL"],
            "limit": min(50, max(1, int(limit))),
        }
        if query:
            params["notes"] = query[:120]
            params["notes_where"] = "LIKE"
        data, headers, dur_ms = self.safe_get_json(self.endpoint_identifier, params=params)
        recs = self._parse_rows(data)
        return recs, {"duration_ms": dur_ms, "query": query, "headers": headers}
