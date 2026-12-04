import json
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path

import requests
from bs4 import BeautifulSoup
from django.conf import settings
from django.core.cache import cache
from django.db.models import Avg, Count, Max, Q
from django.utils import timezone

from ingestion.models import GdeltEvent
from linking.graph import get_country_structural_friction
from prediction.economic_ml import predict_economic_risk_xgb

_COUNTRIES_CACHE = None
_CCA3_MAP = None


def _load_countries():
    """Load the local countries.json index once per process."""
    global _COUNTRIES_CACHE, _CCA3_MAP
    if _COUNTRIES_CACHE is not None:
        return _COUNTRIES_CACHE, _CCA3_MAP

    path = Path(settings.BASE_DIR) / "static" / "data" / "countries.json"
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)

    _COUNTRIES_CACHE = data
    _CCA3_MAP = {c.get("cca3", "").upper(): c.get("name", {}).get("common", "") for c in data if c.get("cca3")}
    return _COUNTRIES_CACHE, _CCA3_MAP


def _find_country(identifier: str):
    """Resolve a country by ISO-2, ISO-3, common name, or official name."""
    countries, _ = _load_countries()
    q = (identifier or "").strip()
    q_upper = q.upper()
    q_lower = q.lower()

    # Exact ISO-2 or ISO-3
    for c in countries:
        if c.get("cca2", "").upper() == q_upper or c.get("cca3", "").upper() == q_upper:
            return c

    # Exact common or official name
    for c in countries:
        name_obj = c.get("name", {})
        if name_obj.get("common", "").lower() == q_lower or name_obj.get("official", "").lower() == q_lower:
            return c

    # Partial match fallback (e.g. "United States of America" -> "United States")
    for c in countries:
        common = c.get("name", {}).get("common", "").lower()
        if common and (common in q_lower or q_lower in common):
            return c

    return None


def _format_currency_compact(val):
    if val is None:
        return None
    if val >= 1e12:
        return f"${val / 1e12:.2f}T"
    if val >= 1e9:
        return f"${val / 1e9:.1f}B"
    if val >= 1e6:
        return f"${val / 1e6:.1f}M"
    return f"${val:,.0f}"


def _fetch_wb_indicator(iso2: str, indicator: str):
    url = f"https://api.worldbank.org/v2/country/{iso2}/indicator/{indicator}?format=json&per_page=6"
    try:
        resp = requests.get(url, timeout=8)
        if resp.status_code != 200:
            return None
        payload = resp.json()
        if isinstance(payload, list) and len(payload) > 1 and isinstance(payload[1], list):
            for entry in payload[1]:
                if entry.get("value") is not None:
                    return entry["value"], entry.get("date", "")
    except Exception:
        pass
    return None


def _clean_wiki_text(text: str) -> str:
    text = re.sub(r"\[\s*[\w\s\-]+\s*\]", "", text)  # Strip footnote brackets like [1], [note 2]
    text = re.sub(r"\s+", " ", text).strip()
    return text


def _fetch_wikipedia_infobox(page_title: str) -> dict:
    """Fetch and parse a Wikipedia page's infobox into key-value pairs."""
    url = "https://en.wikipedia.org/w/api.php"
    params = {
        "action": "parse",
        "page": page_title,
        "prop": "text",
        "format": "json",
        "redirects": 1,
    }
    headers = {"User-Agent": "CureConflict/1.0 (https://github.com/adarsh0201/CureConflict)"}
    try:
        resp = requests.get(url, params=params, headers=headers, timeout=6)
        if resp.status_code != 200:
            return {}
        data = resp.json()
        html = data.get("parse", {}).get("text", {}).get("*")
        if not html:
            return {}

        soup = BeautifulSoup(html, "html.parser")
        infobox = soup.find("table", class_="infobox")
        if not infobox:
            return {}

        rows = {}
        for tr in infobox.find_all("tr"):
            th = tr.find("th")
            td = tr.find("td")
            if th and td:
                key = _clean_wiki_text(th.get_text(" ", strip=True)).lower()
                val = _clean_wiki_text(td.get_text(" ", strip=True))
                if key and val:
                    rows[key] = val
        return rows
    except Exception:
        return {}


def _extract_wiki_insights(country_name: str, latlng: list) -> dict:
    """Extract Time Zone, Total States, Leadership, Religions, and Economic Sectors from Wikipedia."""
    # Map common geo names to exact Wikipedia country page titles if ambiguous
    wiki_title_overrides = {
        "Georgia": "Georgia (country)",
        "United States": "United States",
        "United States of America": "United States",
        "China": "China",
        "Russia": "Russia",
    }
    wiki_name = wiki_title_overrides.get(country_name, country_name)

    with ThreadPoolExecutor(max_workers=2) as pool:
        f_main = pool.submit(_fetch_wikipedia_infobox, wiki_name)
        f_econ = pool.submit(_fetch_wikipedia_infobox, f"Economy of {wiki_name}")
        main_box = f_main.result()
        econ_box = f_econ.result()

    # 1. Time zone
    time_zone = None
    for k, v in main_box.items():
        if "time zone" in k:
            time_zone = v[:60]
            break
    if not time_zone and latlng and len(latlng) == 2:
        offset = round(latlng[1] / 15)
        sign = "+" if offset >= 0 else ""
        time_zone = f"UTC{sign}{offset}:00 (Approx.)"

    # 2. Leadership (Government + President/PM/Monarch/Legislature)
    gov_type = None
    leaders = []
    for k, v in main_box.items():
        if k == "government":
            gov_type = v.split("(")[0].strip()
        elif any(role in k for role in ["president", "prime minister", "monarch", "chancellor", "king", "supreme leader"]) and "vice" not in k:
            role_label = k.replace("•", "").strip().title()
            leaders.append(f"{role_label}: {v.split('[')[0].strip()}")
    leadership_parts = []
    if gov_type:
        leadership_parts.append(gov_type)
    if leaders:
        leadership_parts.extend(leaders[:2])
    leadership = " | ".join(leadership_parts) if leadership_parts else None

    # 3. Religions
    religions = None
    for k, v in main_box.items():
        if "religion" in k:
            religions = v[:180] + ("..." if len(v) > 180 else "")
            break

    # 4. Total States / Administrative Divisions
    total_states = None
    for k, v in main_box.items():
        if any(term in k for term in ["subdivision", "states", "provinces", "regions", "administrative"]):
            total_states = v[:90]
            break

    # 5. Major Economic Sectors
    sectors = None
    for k, v in econ_box.items():
        if "gdp by sector" in k or "main industries" in k:
            sectors = v[:160] + ("..." if len(v) > 160 else "")
            break
    if not sectors:
        for k, v in econ_box.items():
            if "industry" in k or "sector" in k:
                sectors = v[:160]
                break

    # 6. Wikipedia Infobox fallbacks for Population & GDP if World Bank is slow
    wiki_pop = None
    wiki_gdp_ppp = None
    wiki_gdp_nom = None
    for k, v in main_box.items():
        if not wiki_pop and ("estimate" in k or "census" in k or k == "population"):
            if any(ch.isdigit() for ch in v) and ("million" in v.lower() or "billion" in v.lower() or "," in v):
                wiki_pop = v.split("(")[0].strip()[:40]
        if not wiki_gdp_ppp and "ppp" in k and "per capita" not in k:
            wiki_gdp_ppp = v.split("(")[0].strip()[:40]
        if not wiki_gdp_nom and "nominal" in k and "per capita" not in k:
            wiki_gdp_nom = v.split("(")[0].strip()[:40]
        if not wiki_gdp_ppp and k == "total" and "$" in v:
            # Some infoboxes list GDP (PPP) / Total directly
            pass

    return {
        "time_zone": time_zone,
        "leadership": leadership,
        "religions": religions,
        "total_states": total_states,
        "economic_sectors": sectors,
        "wiki_pop": wiki_pop,
        "wiki_gdp_ppp": wiki_gdp_ppp,
        "wiki_gdp_nom": wiki_gdp_nom,
    }


def _fallback_structural_prior(country: dict | None, code: str) -> float:
    """
    Compute a reproducible regional structural prior (0-100) without arbitrary
    per-country hash jitter, used only as a clearly labelled fallback when both
    live GDELT observations and Neo4j graph records are absent.
    """
    region = (country or {}).get("subregion") or (country or {}).get("region") or ""
    borders = (country or {}).get("borders") or []
    landlocked = bool((country or {}).get("landlocked", False))

    region_priors = {
        "Eastern Europe": 48.0,
        "Middle East": 52.0,
        "Western Asia": 50.0,
        "Eastern Africa": 46.0,
        "Middle Africa": 48.0,
        "Western Africa": 44.0,
        "Southern Asia": 42.0,
        "South-Eastern Asia": 34.0,
        "South America": 32.0,
        "Central America": 36.0,
        "Northern Africa": 40.0,
        "Eastern Asia": 30.0,
        "Southern Europe": 22.0,
        "Western Europe": 18.0,
        "Northern Europe": 16.0,
        "Northern America": 22.0,
        "Australia and New Zealand": 14.0,
        "Caribbean": 24.0,
    }
    base = region_priors.get(region, 28.0)
    border_pressure = min(16.0, len(borders) * 2.0)
    landlock_factor = 4.0 if landlocked else 0.0
    return round(max(10.0, min(85.0, base + border_pressure + landlock_factor)), 1)


def compute_hybrid_unrest_score(iso3: str) -> dict:
    """
    Compute audited Unrest Score (0-100) with explicit data-quality & confidence indicators.
    Provisional default weights (configurable via settings):
      - UNREST_STRUCTURAL_WEIGHT (default 0.60): Neo4j Structural Friction Index
      - UNREST_EVENT_WEIGHT (default 0.40): Deduplicated rolling GDELT/ProcessedEvent intensity
    """
    from django.conf import settings
    from events.models import ProcessedEvent

    w_struct = float(getattr(settings, "UNREST_STRUCTURAL_WEIGHT", 0.60))
    w_event = float(getattr(settings, "UNREST_EVENT_WEIGHT", 0.40))
    w_total = max(1e-6, w_struct + w_event)
    w_struct /= w_total
    w_event /= w_total
    window_days = int(getattr(settings, "UNREST_GDELT_WINDOW_DAYS", 30))

    country_obj = _find_country(iso3)
    code = (country_obj.get("cca3") if country_obj else (iso3 or "")).strip().upper()

    # 1. Neo4j Structural Friction Baseline (only when Neo4j has actual country nodes/edges)
    neo4j_res = get_country_structural_friction(code)
    neo4j_connected = bool(neo4j_res.get("neo4j_connected", False))
    neo4j_has_data = neo4j_connected and (
        neo4j_res.get("wars_count", 0) > 0
        or neo4j_res.get("resource_dependencies", 0) > 0
        or neo4j_res.get("structural_friction_index", 0) > 0
    )
    neo4j_score = float(neo4j_res.get("structural_friction_index", 0))

    # 2. Rolling GDELT Event Window (deduplicated by global_event_id, excluding nulls)
    today = timezone.now().date()
    cutoff_30d = today - timedelta(days=window_days)
    cutoff_7d = today - timedelta(days=7)
    cutoff_90d = today - timedelta(days=90)

    gdelt_base = GdeltEvent.objects.filter(
        Q(actor1_country=code) | Q(actor2_country=code),
        goldstein_score__isnull=False,
    )
    rows_30d = list(
        gdelt_base.filter(event_date__gte=cutoff_30d)
        .values("global_event_id", "goldstein_score", "cameo_code", "event_date")
    )

    seen_gids = set()
    dedup_gs = []
    latest_event_date = None
    for r in rows_30d:
        gid = r.get("global_event_id")
        if gid and gid in seen_gids:
            continue
        if gid:
            seen_gids.add(gid)
        dedup_gs.append(float(r["goldstein_score"]))
        ev_d = r.get("event_date")
        if ev_d and (latest_event_date is None or ev_d > latest_event_date):
            latest_event_date = ev_d

    event_count_30d = len(dedup_gs)
    event_count_7d = gdelt_base.filter(event_date__gte=cutoff_7d).values("global_event_id").distinct().count()
    event_count_90d = gdelt_base.filter(event_date__gte=cutoff_90d).values("global_event_id").distinct().count()

    # Secondary check on ProcessedEvent if GDELT table is empty
    proc_qs = ProcessedEvent.objects.filter(
        Q(primary_territory__iso3=code) | Q(secondary_territory__iso3=code),
        raw_event__published_at__date__gte=cutoff_30d,
    )
    proc_count_30d = proc_qs.count()

    fallback_prior = None
    is_fallback = False

    if event_count_30d > 0:
        avg_goldstein = sum(dedup_gs) / event_count_30d
        clamped_g = max(-10.0, min(10.0, avg_goldstein))
        gdelt_normalized = round(((10.0 - clamped_g) / 20.0) * 100.0, 2)
        gdelt_raw = round(clamped_g, 2)
        event_component = gdelt_normalized
        last_refresh = latest_event_date.isoformat() if latest_event_date else None
    elif proc_count_30d > 0:
        proc_agg = proc_qs.aggregate(
            avg_gs=Avg("goldstein_score"),
            latest_dt=Max("raw_event__published_at"),
        )
        avg_gs = proc_agg["avg_gs"] if proc_agg["avg_gs"] is not None else -1.0
        clamped_g = max(-10.0, min(10.0, float(avg_gs)))
        gdelt_normalized = round(((10.0 - clamped_g) / 20.0) * 100.0, 2)
        gdelt_raw = round(clamped_g, 2)
        event_component = gdelt_normalized
        last_refresh = proc_agg["latest_dt"].isoformat() if proc_agg.get("latest_dt") else None
    else:
        gdelt_normalized = None
        gdelt_raw = None
        last_refresh = None
        fallback_prior = _fallback_structural_prior(country_obj, code)
        event_component = fallback_prior
        is_fallback = True

    if neo4j_has_data and (event_count_30d > 0 or proc_count_30d > 0):
        final_score = int(round(max(0.0, min(100.0, (w_struct * neo4j_score) + (w_event * event_component)))))
        data_quality = "available"
        confidence = "high" if event_count_30d >= 20 else "medium"
    elif neo4j_has_data:
        # Neo4j structural data exists, but recent GDELT observations are missing
        final_score = int(round(max(0.0, min(100.0, (w_struct * neo4j_score) + (w_event * fallback_prior)))))
        data_quality = "partial"
        confidence = "medium"
        is_fallback = True
    elif event_count_30d > 0 or proc_count_30d > 0:
        # Recent events exist, but no Neo4j structural record
        fallback_prior = _fallback_structural_prior(country_obj, code)
        final_score = int(round(max(0.0, min(100.0, (w_struct * fallback_prior) + (w_event * event_component)))))
        data_quality = "partial"
        confidence = "medium"
        is_fallback = True
    else:
        # Insufficient observations: report regional structural fallback explicitly
        final_score = int(round(fallback_prior))
        data_quality = "insufficient_observations"
        confidence = "low"
        is_fallback = True

    return {
        "unrest_score": final_score,
        "data_quality": data_quality,
        "confidence": confidence,
        "methodology_version": "unrest-v2.1-audited",
        "observation_window_days": window_days,
        "last_data_refresh": last_refresh,
        "signals": {
            "neo4j_structural_score": int(round(neo4j_score)),
            "neo4j_has_data": neo4j_has_data,
            "neo4j_weight": round(w_struct, 2),
            "neo4j_connected": neo4j_connected,
            "gdelt_30d_goldstein_avg": gdelt_raw,
            "gdelt_30d_normalized_score": gdelt_normalized,
            "gdelt_30d_event_count": event_count_30d,
            "gdelt_7d_event_count": event_count_7d,
            "gdelt_90d_event_count": event_count_90d,
            "processed_event_30d_count": proc_count_30d,
            "gdelt_weight": round(w_event, 2),
            "fallback_prior_score": fallback_prior,
            "is_fallback": is_fallback,
        },
    }


def get_aggregated_country_profile(identifier: str) -> dict | None:
    """
    Aggregate country profile from local REST Countries schema, World Bank Open Data API,
    and Wikipedia Infoboxes, with 24-hour Django caching.
    """
    country = _find_country(identifier)
    if not country:
        return None

    iso2 = country.get("cca2", "")
    iso3 = country.get("cca3", "")
    common_name = country.get("name", {}).get("common", identifier)
    cache_key = f"country_profile_v1_{iso3 or common_name.lower().replace(' ', '_')}"

    # Always compute fresh hybrid unrest score (Neo4j 60% + PostgreSQL 30-day GDELT 40%)
    unrest_payload = compute_hybrid_unrest_score(iso3)
    economic_risk = predict_economic_risk_xgb(iso3, unrest_payload["unrest_score"])

    cached = cache.get(cache_key)
    if cached:
        cached["unrest_score"] = unrest_payload["unrest_score"]
        cached["data_quality"] = unrest_payload["data_quality"]
        cached["confidence"] = unrest_payload["confidence"]
        cached["methodology_version"] = unrest_payload["methodology_version"]
        cached["observation_window_days"] = unrest_payload["observation_window_days"]
        cached["last_data_refresh"] = unrest_payload["last_data_refresh"]
        cached["signals"] = unrest_payload["signals"]
        cached["economic_risk"] = economic_risk
        return cached

    _, cca3_map = _load_countries()

    # Map border CCA3 codes -> full country names
    border_codes = country.get("borders") or []
    neighbor_names = [cca3_map.get(code.upper(), code) for code in border_codes if code]

    # Fetch World Bank metrics + Wikipedia infobox concurrently
    with ThreadPoolExecutor(max_workers=4) as pool:
        f_pop = pool.submit(_fetch_wb_indicator, iso2, "SP.POP.TOTL")
        f_gdp_nom = pool.submit(_fetch_wb_indicator, iso2, "NY.GDP.MKTP.CD")
        f_gdp_ppp = pool.submit(_fetch_wb_indicator, iso2, "NY.GDP.MKTP.PP.CD")
        f_wiki = pool.submit(_extract_wiki_insights, common_name, country.get("latlng"))

        pop_res = f_pop.result()
        gdp_nom_res = f_gdp_nom.result()
        gdp_ppp_res = f_gdp_ppp.result()
        wiki = f_wiki.result()

    population_str = f"{int(pop_res[0]):,} ({pop_res[1]})" if pop_res else wiki.get("wiki_pop")
    gdp_nominal_str = f"{_format_currency_compact(gdp_nom_res[0])} ({gdp_nom_res[1]})" if gdp_nom_res else wiki.get("wiki_gdp_nom")
    gdp_ppp_str = f"{_format_currency_compact(gdp_ppp_res[0])} ({gdp_ppp_res[1]})" if gdp_ppp_res else wiki.get("wiki_gdp_ppp")

    code2_lower = iso2.lower()
    payload = {
        "name": common_name,
        "official_name": country.get("name", {}).get("official", common_name),
        "iso2": iso2,
        "iso3": iso3,
        "flag_svg": f"https://flagcdn.com/{code2_lower}.svg" if code2_lower else "",
        "flag_alt": f"Flag of {common_name}",
        "region": country.get("region") or "Data Unavailable",
        "subregion": country.get("subregion") or "",
        "capital": (country.get("capital") or ["Data Unavailable"])[0],
        "time_zone": wiki.get("time_zone") or "Data Unavailable",
        "neighbors": neighbor_names,
        "neighbors_text": ", ".join(neighbor_names) if neighbor_names else "Island Nation / None",
        "total_states": wiki.get("total_states") or "Data Unavailable",
        "population": population_str or "Data Unavailable",
        "leadership": wiki.get("leadership") or "Data Unavailable",
        "religions": wiki.get("religions") or "Data Unavailable",
        "gdp_ppp": gdp_ppp_str or "Data Unavailable",
        "gdp_nominal": gdp_nominal_str or "Data Unavailable",
        "economic_sectors": wiki.get("economic_sectors") or "Data Unavailable",
        "unrest_score": unrest_payload["unrest_score"],
        "data_quality": unrest_payload["data_quality"],
        "confidence": unrest_payload["confidence"],
        "methodology_version": unrest_payload["methodology_version"],
        "observation_window_days": unrest_payload["observation_window_days"],
        "last_data_refresh": unrest_payload["last_data_refresh"],
        "signals": unrest_payload["signals"],
        "economic_risk": economic_risk,
    }

    cache.set(cache_key, payload, timeout=86400)
    return payload
