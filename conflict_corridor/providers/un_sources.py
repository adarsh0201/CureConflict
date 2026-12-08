"""
Phase A10.3 — Provider D: United Nations Digital Library Official API Connector.

Official resource: https://digitallibrary.un.org/
Uses the documented Invenio JSON API (`of=recjson`) to retrieve official UN
Security Council resolutions, Secretary-General reports, and institutional documents
without brittle HTML scraping.
"""
from __future__ import annotations

from typing import Any

from conflict_corridor.providers.base import BaseProviderConnector
from conflict_corridor.providers.exceptions import SchemaValidationError
from conflict_corridor.providers.normalizer import NormalizedExternalRecord, parse_iso_datetime


class UNDigitalLibraryConnector(BaseProviderConnector):
    provider_id = "un_digital_library"
    provider_name = "United Nations Digital Library (Invenio JSON API)"
    provider_category = "INSTITUTIONAL"
    endpoint_identifier = "https://digitallibrary.un.org/search"
    allowed_hosts = ("digitallibrary.un.org",)
    auth_type = "PUBLIC_NO_AUTH"
    dataset_version = "invenio_recjson"
    licensing_metadata = {
        "source": "United Nations Dag Hammarskjold Library",
        "license": "UN Official Documents (public access with attribution)",
        "url": "https://digitallibrary.un.org/",
    }
    retention_policy = "OFFICIAL_DOCUMENT_METADATA_AND_REFERENCE"

    def _parse_docs(self, data: Any) -> list[NormalizedExternalRecord]:
        if not isinstance(data, list):
            raise SchemaValidationError("UN Digital Library recjson response must be a JSON list.")

        records: list[NormalizedExternalRecord] = []
        for doc in data:
            if not isinstance(doc, dict):
                continue
            recid = str(doc.get("recid") or "").strip()
            if not recid:
                continue
            title_obj = doc.get("title") or {}
            title = (
                str(title_obj.get("title") or "")
                if isinstance(title_obj, dict)
                else str(title_obj)
            ).strip()
            if not title:
                title = f"UN Document #{recid}"
            doc_url = f"https://digitallibrary.un.org/record/{recid}"
            pub_raw = doc.get("creation_date") or doc.get("imprint", {}).get("date") if isinstance(doc.get("imprint"), dict) else doc.get("creation_date")
            pub_dt = parse_iso_datetime(pub_raw)
            ev_date = str(pub_raw or "")[:10] if pub_raw else "UNKNOWN"
            abstract = doc.get("abstract") or {}
            excerpt = str(abstract.get("summary") if isinstance(abstract, dict) else abstract or title)

            rec = NormalizedExternalRecord(
                provider_id=self.provider_id,
                provider_record_id=f"un_doc_{recid}",
                provider_category=self.provider_category,
                source_type="UN_OFFICIAL_DOCUMENT",
                title=title,
                content_excerpt=excerpt,
                original_publisher="United Nations",
                original_url=doc_url,
                published_at=pub_dt,
                event_occurred_text=ev_date if len(ev_date) >= 4 else "UNKNOWN",
                event_date_precision="DAY" if len(ev_date) == 10 else ("YEAR" if len(ev_date) == 4 else "UNKNOWN"),
                provider_event_classification="UN_INSTITUTIONAL_DOCUMENT",
                raw_payload={"recid": recid, "title": title, "creation_date": pub_raw},
            ).finalize()
            records.append(rec)
        return records

    def fetch_incremental(
        self,
        *,
        cursor: str = "",
        limit: int = 20,
    ) -> tuple[list[NormalizedExternalRecord], dict[str, Any]]:
        params = {
            "p": "Security Council",
            "of": "recjson",
            "rg": min(25, max(1, int(limit))),
            "sf": "year",
            "so": "d",
        }
        data, headers, dur_ms = self.safe_get_json(self.endpoint_identifier, params=params)
        recs = self._parse_docs(data)
        next_cursor = recs[0].provider_record_id if recs else cursor
        return recs, {"next_cursor": next_cursor, "duration_ms": dur_ms, "headers": headers}

    def search_on_demand(
        self,
        *,
        query: str,
        country_iso3s: list[str] | None = None,
        limit: int = 10,
    ) -> tuple[list[NormalizedExternalRecord], dict[str, Any]]:
        q = (query or "Security Council").strip()[:120]
        params = {"p": q, "of": "recjson", "rg": min(20, max(1, int(limit))), "sf": "year", "so": "d"}
        data, headers, dur_ms = self.safe_get_json(self.endpoint_identifier, params=params)
        recs = self._parse_docs(data)
        return recs, {"duration_ms": dur_ms, "query": q, "headers": headers}
