"""
Phase A10.3 — Provider F: World Bank Indicators API v2 Connector.

Official documentation: https://datahelpdesk.worldbank.org/knowledgebase/topics/125589-developer-information
Endpoint: https://api.worldbank.org/v2 (public, no API key required).
Kept strictly in a separate ECONOMIC domain — never infers conflict causation
from economic indicators.
"""
from __future__ import annotations

from typing import Any

from conflict_corridor.providers.base import BaseProviderConnector
from conflict_corridor.providers.exceptions import SchemaValidationError
from conflict_corridor.providers.normalizer import NormalizedExternalRecord

DEFAULT_INDICATORS = (
    ("MS.MIL.XPND.GD.ZS", "Military expenditure (% of GDP)"),
    ("NY.GDP.MKTP.CD", "GDP (current US$)"),
    ("FP.CPI.TOTL.ZG", "Inflation, consumer prices (annual %)"),
)


class WorldBankConnector(BaseProviderConnector):
    provider_id = "world_bank_v2"
    provider_name = "World Bank Indicators API v2"
    provider_category = "ECONOMIC"
    endpoint_identifier = "https://api.worldbank.org/v2"
    allowed_hosts = ("api.worldbank.org",)
    auth_type = "PUBLIC_NO_AUTH"
    dataset_version = "v2"
    licensing_metadata = {
        "source": "The World Bank Open Data",
        "license": "CC BY 4.0",
        "url": "https://datacatalog.worldbank.org/public-licenses",
    }
    retention_policy = "STRUCTURED_ECONOMIC_INDICATOR_DOMAIN"

    def _parse_indicator_response(self, data: Any, indicator_code: str) -> list[NormalizedExternalRecord]:
        if not isinstance(data, list) or len(data) < 2 or not isinstance(data[1], list):
            raise SchemaValidationError("World Bank v2 response must be a 2-element JSON list [meta, rows].")

        meta_hdr = data[0] if isinstance(data[0], dict) else {}
        records: list[NormalizedExternalRecord] = []
        for row in data[1]:
            if not isinstance(row, dict):
                continue
            val = row.get("value")
            if val is None:
                continue
            iso3 = str(row.get("countryiso3code") or "").upper()
            cname = str((row.get("country") or {}).get("value") or iso3)
            ind_name = str((row.get("indicator") or {}).get("value") or indicator_code)
            obs_year = str(row.get("date") or "").strip() or "UNKNOWN"
            rid = f"wb_{iso3}_{indicator_code}_{obs_year}"
            title = f"{cname} ({iso3}) — {ind_name} ({obs_year}): {val}"

            rec = NormalizedExternalRecord(
                provider_id=self.provider_id,
                provider_record_id=rid,
                provider_category=self.provider_category,
                source_type="WORLD_BANK_INDICATOR",
                title=title,
                content_excerpt=f"Economic indicator only (does not imply conflict causation): {title}",
                original_publisher="World Bank",
                original_url=f"https://data.worldbank.org/indicator/{indicator_code}?locations={iso3}" if iso3 else "",
                event_occurred_text=obs_year,
                event_date_precision="YEAR" if len(obs_year) == 4 and obs_year.isdigit() else "UNKNOWN",
                country_codes=[iso3] if iso3 else [],
                provider_event_classification=f"ECONOMIC_INDICATOR:{indicator_code}",
                economic_indicator_data={
                    "indicator_code": indicator_code,
                    "indicator_name": ind_name,
                    "country_iso3": iso3,
                    "country_name": cname,
                    "observation_period": obs_year,
                    "value": val,
                    "unit": str(row.get("unit") or ""),
                    "last_updated": meta_hdr.get("lastupdated", ""),
                },
                raw_payload=row,
            ).finalize()
            records.append(rec)
        return records

    def fetch_incremental(
        self,
        *,
        cursor: str = "",
        limit: int = 10,
    ) -> tuple[list[NormalizedExternalRecord], dict[str, Any]]:
        ind_code = DEFAULT_INDICATORS[0][0]
        url = f"{self.endpoint_identifier}/country/WLD/indicator/{ind_code}"
        params = {"format": "json", "per_page": min(25, max(1, int(limit))), "mrv": 5}
        data, headers, dur_ms = self.safe_get_json(url, params=params)
        recs = self._parse_indicator_response(data, ind_code)
        latest_yr = max((r.event_occurred_text for r in recs if r.event_occurred_text.isdigit()), default=cursor)
        return recs, {"next_cursor": latest_yr, "duration_ms": dur_ms, "headers": headers}

    def search_on_demand(
        self,
        *,
        query: str,
        country_iso3s: list[str] | None = None,
        limit: int = 5,
    ) -> tuple[list[NormalizedExternalRecord], dict[str, Any]]:
        iso_str = ";".join(c.upper() for c in (country_iso3s or ["WLD"])[:5])
        ind_code = DEFAULT_INDICATORS[0][0]
        url = f"{self.endpoint_identifier}/country/{iso_str}/indicator/{ind_code}"
        params = {"format": "json", "per_page": min(20, max(1, int(limit))), "mrv": 3}
        data, headers, dur_ms = self.safe_get_json(url, params=params)
        recs = self._parse_indicator_response(data, ind_code)
        return recs, {"duration_ms": dur_ms, "indicator_code": ind_code, "headers": headers}
