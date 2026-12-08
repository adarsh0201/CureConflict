"""
Phase N1 — Live News Quality Classification, CAMEO Human Descriptions,
and Conservative Deduplication / Source Independence Annotation.

Design principles:
- Zero database migrations; operates read-only on existing RawEvent / ProcessedEvent data.
- 100% deterministic (no LLM dependency).
- Strict epistemic honesty:
  * Never treats a structured GDELT event record without a linked article as a published news article.
  * Never fabricates headlines, URLs, publishers, descriptions, or publication timestamps.
  * Never guesses unknown or invalid CAMEO codes.
  * Never claims independent corroboration merely because two URLs or publishers differ.
"""
from __future__ import annotations

import html
import re
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from conflict_corridor.services.evidence_hygiene import (
    SYNDICATION_EXACT_URL,
    SYNDICATION_LIKELY,
    SYNDICATION_POSSIBLE_RELATED,
    SYNDICATION_UNDETERMINED,
    SyndicationTracker,
    extract_source_url,
    normalize_title,
)

# ---------------------------------------------------------------------------
# Quality Tiers & Record Kinds
# ---------------------------------------------------------------------------
TIER_COMPLETE = "COMPLETE"
TIER_PARTIALLY_COMPLETE = "PARTIALLY_COMPLETE"
TIER_EVENT_ONLY = "EVENT_ONLY"
TIER_INSUFFICIENT = "INSUFFICIENT"

KIND_ARTICLE = "ARTICLE"
KIND_STRUCTURED_EVENT = "STRUCTURED_EVENT"

_TIER_PRIORITY = {
    TIER_COMPLETE: 0,
    TIER_PARTIALLY_COMPLETE: 1,
    TIER_EVENT_ONLY: 2,
    TIER_INSUFFICIENT: 3,
}

# ---------------------------------------------------------------------------
# Official CAMEO Taxonomy Mapping (2-digit root + 3-digit event codes)
# Source: CAMEO Event and Actor Codebook (Gerner, Schrodt, Yilmaz)
# ---------------------------------------------------------------------------
CAMEO_ROOT_DESCRIPTIONS: dict[str, str] = {
    "01": "Make public statement",
    "02": "Appeal or request action",
    "03": "Express intent to cooperate",
    "04": "Consult or hold diplomatic contact",
    "05": "Engage in diplomatic cooperation",
    "06": "Engage in material cooperation",
    "07": "Provide aid",
    "08": "Yield or make concession",
    "09": "Investigate",
    "10": "Demand",
    "11": "Disapprove or criticize",
    "12": "Reject",
    "13": "Threaten",
    "14": "Protest",
    "15": "Exhibit military or police posture",
    "16": "Reduce relations",
    "17": "Coerce",
    "18": "Assault",
    "19": "Fight or use military force",
    "20": "Use unconventional mass violence",
}

CAMEO_CODE_DESCRIPTIONS: dict[str, str] = {
    # 01: Make Public Statement
    "010": "Make a public statement",
    "011": "Decline to comment",
    "012": "Make a pessimistic comment",
    "013": "Make an optimistic comment",
    "014": "Consider a policy option",
    "015": "Acknowledge or claim responsibility",
    "016": "Deny responsibility",
    "017": "Engage in symbolic act",
    "018": "Make an empathetic comment",
    "019": "Express accord",
    # 02: Appeal
    "020": "Make an appeal or request",
    "021": "Appeal for material cooperation",
    "022": "Appeal for diplomatic cooperation",
    "023": "Appeal for aid",
    "024": "Appeal for political reform",
    "025": "Appeal to yield",
    "026": "Appeal to others to meet or negotiate",
    "027": "Appeal to others to settle dispute",
    "028": "Appeal to engage in or accept mediation",
    # 03: Express Intent to Cooperate
    "030": "Express intent to cooperate",
    "031": "Express intent to engage in material cooperation",
    "032": "Express intent to provide diplomatic cooperation",
    "033": "Express intent to provide aid",
    "034": "Express intent to institute political reform",
    "035": "Express intent to yield",
    "036": "Express intent to meet or negotiate",
    "037": "Express intent to settle dispute",
    "038": "Express intent to accept mediation",
    "039": "Express intent to mediate",
    # 04: Consult
    "040": "Consult or hold talks",
    "041": "Discuss by telephone",
    "042": "Make a diplomatic visit",
    "043": "Host a diplomatic visit",
    "044": "Meet at a third location",
    "045": "Mediate",
    "046": "Engage in negotiation",
    # 05: Engage in Diplomatic Cooperation
    "050": "Engage in diplomatic cooperation",
    "051": "Praise or endorse",
    "052": "Defend verbally",
    "053": "Rally support on behalf of",
    "054": "Grant diplomatic recognition",
    "055": "Apologize",
    "056": "Forgive",
    "057": "Sign formal agreement",
    # 06: Engage in Material Cooperation
    "060": "Engage in material cooperation",
    "061": "Cooperate economically",
    "062": "Cooperate militarily",
    "063": "Engage in judicial cooperation",
    "064": "Share intelligence or information",
    # 07: Provide Aid
    "070": "Provide aid",
    "071": "Provide economic aid",
    "072": "Provide military aid",
    "073": "Provide humanitarian aid",
    "074": "Provide military protection or peacekeeping",
    "075": "Grant asylum",
    # 08: Yield
    "080": "Yield or make concession",
    "081": "Ease administrative sanctions",
    "082": "Ease political dissent restrictions",
    "083": "Accede to requests or demands for political reform",
    "084": "Return or release detainees or property",
    "085": "Ease economic sanctions, boycott, or embargo",
    "086": "Allow international involvement",
    "087": "De-escalate military engagement",
    # 09: Investigate
    "090": "Investigate",
    "091": "Investigate crime or corruption",
    "092": "Investigate human rights abuses",
    "093": "Investigate military action",
    "094": "Investigate war crimes",
    # 10: Demand
    "100": "Make a demand",
    "101": "Demand material cooperation",
    "102": "Demand diplomatic cooperation",
    "103": "Demand aid",
    "104": "Demand political reform",
    "105": "Demand compliance or concession",
    "106": "Demand meeting or negotiation",
    "107": "Demand settlement of dispute",
    "108": "Demand mediation",
    # 11: Disapprove
    "110": "Express disapproval",
    "111": "Criticize or denounce",
    "112": "Accuse",
    "113": "Rally opposition against",
    "114": "Complain officially",
    "115": "Bring lawsuit against",
    "116": "Find guilty or liable legally",
    # 12: Reject
    "120": "Reject proposal or request",
    "121": "Reject material cooperation",
    "122": "Reject request or demand for material aid",
    "123": "Reject request or demand for political reform",
    "124": "Refuse to yield",
    "125": "Reject proposal to meet, discuss, or negotiate",
    "126": "Reject mediation",
    "127": "Reject plan or agreement to settle dispute",
    "128": "Defy norms or law",
    "129": "Veto",
    # 13: Threaten
    "130": "Issue threat",
    "131": "Threaten non-force action",
    "132": "Threaten with administrative sanctions",
    "133": "Threaten political dissent or protest",
    "134": "Threaten to halt negotiations",
    "135": "Threaten to halt mediation",
    "136": "Threaten to halt international involvement",
    "137": "Threaten with violent repression",
    "138": "Threaten with military force",
    "139": "Give ultimatum",
    # 14: Protest
    "140": "Engage in political protest",
    "141": "Demonstrate or rally",
    "142": "Conduct hunger strike",
    "143": "Conduct strike or boycott",
    "144": "Obstruct passage or block",
    "145": "Protest violently or riot",
    # 15: Exhibit Force Posture
    "150": "Demonstrate military or police power",
    "151": "Increase police alert status",
    "152": "Increase military alert status",
    "153": "Mobilize or increase police power",
    "154": "Mobilize or increase armed forces",
    "155": "Mobilize or increase cyber-forces",
    # 16: Reduce Relations
    "160": "Reduce diplomatic or bilateral relations",
    "161": "Reduce or break diplomatic relations",
    "162": "Reduce or stop material aid",
    "163": "Impose embargo, boycott, or sanctions",
    "164": "Halt negotiations",
    "165": "Halt mediation",
    "166": "Expel or withdraw",
    # 17: Coerce
    "170": "Use coercion",
    "171": "Seize or damage property",
    "172": "Impose administrative sanctions",
    "173": "Arrest, detain, or charge with legal action",
    "174": "Expel or deport individuals",
    "175": "Use tactics of violent repression",
    "176": "Attack cybernetically",
    # 18: Assault
    "180": "Use unconventional violence",
    "181": "Abduct, hijack, or take hostage",
    "182": "Physically assault",
    "183": "Conduct suicide, car, or other non-military bombing",
    "184": "Use as human shield",
    "185": "Attempt to assassinate",
    "186": "Assassinate",
    # 19: Fight
    "190": "Use conventional military force",
    "191": "Impose blockade or restrict movement",
    "192": "Occupy territory",
    "193": "Fight with small arms and light weapons",
    "194": "Fight with artillery and tanks",
    "195": "Employ aerial weapons",
    "196": "Violate ceasefire",
    # 20: Use Unconventional Mass Violence
    "200": "Use unconventional mass violence",
    "201": "Engage in mass expulsion",
    "202": "Engage in mass killings",
    "203": "Engage in ethnic cleansing",
    "204": "Use weapons of mass destruction",
}

_SYNTHETIC_GDELT_TITLE_RE = re.compile(
    r"^(?:GDELT Geopolitical Event #\d+|Bilateral event between |Geopolitical event involving )",
    re.IGNORECASE,
)
_SYNTHETIC_GDELT_CONTENT_RE = re.compile(
    r"^(?:CAMEO classification:|Recorded international event involving |Event involving primary actor )",
    re.IGNORECASE,
)
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_PRESERVE_ACRONYMS = frozenset({
    "UN", "US", "USA", "UK", "EU", "NATO", "IMF", "WHO", "WTO", "OPEC",
    "ASEAN", "BRICS", "AU", "IAEA", "IDF", "CIA", "FBI", "ISIS", "ISIL",
    "UAE", "DRC", "PRK", "ROK", "NGO",
})


def describe_cameo(code: Any) -> dict[str, Any]:
    """
    Resolve a CAMEO event code into a human-readable description without guessing.
    Returns dict with: code, description, root_code, root_description, match_level.
    """
    raw = str(code or "").strip()
    if not raw or not raw.isdigit() or len(raw) < 2 or len(raw) > 4:
        return {
            "code": raw,
            "description": None,
            "root_code": None,
            "root_description": None,
            "match_level": "unknown",
        }

    root_code = raw[:2]
    root_desc = CAMEO_ROOT_DESCRIPTIONS.get(root_code)
    if root_desc is None:
        return {
            "code": raw,
            "description": None,
            "root_code": None,
            "root_description": None,
            "match_level": "unknown",
        }

    if raw in CAMEO_CODE_DESCRIPTIONS:
        return {
            "code": raw,
            "description": CAMEO_CODE_DESCRIPTIONS[raw],
            "root_code": root_code,
            "root_description": root_desc,
            "match_level": "exact",
        }

    if len(raw) == 4 and raw[:3] in CAMEO_CODE_DESCRIPTIONS:
        return {
            "code": raw,
            "description": CAMEO_CODE_DESCRIPTIONS[raw[:3]],
            "root_code": root_code,
            "root_description": root_desc,
            "match_level": "exact",
        }

    return {
        "code": raw,
        "description": root_desc,
        "root_code": root_code,
        "root_description": root_desc,
        "match_level": "root_fallback",
    }


def _clean_text(value: Any, max_len: int = 320) -> str:
    if not value:
        return ""
    text = html.unescape(str(value))
    text = _HTML_TAG_RE.sub(" ", text)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > max_len:
        text = text[: max_len - 1].rstrip(" ,;:-") + "…"
    return text


def _format_actor_name(raw_actor: Any) -> str:
    s = re.sub(r"\s+", " ", str(raw_actor or "").strip())
    if not s:
        return ""
    if s.isupper():
        tokens = []
        for tok in s.split(" "):
            clean_tok = tok.strip(".,;:-()")
            if clean_tok in _PRESERVE_ACRONYMS:
                tokens.append(tok)
            else:
                tokens.append(tok.capitalize())
        return " ".join(tokens)
    return s


def _clean_publisher_name(source_name: Any, source_type: str, source_domain: str) -> str:
    name = re.sub(r"\s+", " ", str(source_name or "").strip())
    if source_type == "RSS" and name:
        name = re.sub(r"\s+RSS$", "", name, flags=re.IGNORECASE).strip()
    if name:
        return name
    if source_domain:
        return source_domain
    return ""


_TRACKING_PARAM_EXACT = frozenset({
    "fbclid", "gclid", "mc_cid", "mc_eid", "ref", "ocid", "ns_mchannel", "ns_source", "ns_campaign",
})


def _strip_tracking_params(url: str) -> str:
    if not url:
        return ""
    try:
        parts = urlsplit(url)
        kept = [
            (k, v)
            for k, v in parse_qsl(parts.query, keep_blank_values=False)
            if not k.lower().startswith(("utm_", "at_")) and k.lower() not in _TRACKING_PARAM_EXACT
        ]
        return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path.rstrip("/") or "/", urlencode(kept), ""))
    except Exception:
        return url


def _is_synthetic_gdelt_title(title: str) -> bool:
    return bool(_SYNTHETIC_GDELT_TITLE_RE.match((title or "").strip()))


def _is_synthetic_gdelt_content(content: str) -> bool:
    return bool(_SYNTHETIC_GDELT_CONTENT_RE.match((content or "").strip()))


def classify_news_record(proc_event: Any) -> dict[str, Any]:
    """
    Inspect a ProcessedEvent + its RawEvent + Source and return a rich,
    epistemically honest classification dictionary.
    """
    raw = getattr(proc_event, "raw_event", None)
    source = getattr(raw, "source", None) if raw is not None else None
    source_type = str(getattr(source, "source_type", "") or "").upper()
    raw_source_name = str(getattr(source, "name", "") or "").strip()

    raw_title = _clean_text(getattr(raw, "title", "") if raw is not None else "", max_len=240)
    raw_content = _clean_text(getattr(raw, "raw_content", "") if raw is not None else "", max_len=360)
    meta = getattr(raw, "metadata", None) if raw is not None else None
    if not isinstance(meta, dict):
        meta = {}

    url_info = extract_source_url(raw)
    article_url = url_info["url"]
    canonical_url = _strip_tracking_params(url_info["canonical_url"] or article_url)
    source_domain = url_info["source_domain"]

    cameo_code = str(getattr(proc_event, "cameo_code", "") or meta.get("event_code") or "").strip()
    cameo_info = describe_cameo(cameo_code)
    cameo_description = cameo_info["description"]

    primary_terr = getattr(proc_event, "primary_territory", None)
    secondary_terr = getattr(proc_event, "secondary_territory", None)
    primary_name = str(getattr(primary_terr, "name", "") or "").strip()
    secondary_name = str(getattr(secondary_terr, "name", "") or "").strip()
    primary_iso3 = str(getattr(primary_terr, "iso3", "") or "").strip()
    secondary_iso3 = str(getattr(secondary_terr, "iso3", "") or "").strip()

    actor1 = _format_actor_name(meta.get("actor1"))
    actor2 = _format_actor_name(meta.get("actor2"))
    actors: list[str] = []
    for a in (actor1, actor2):
        if a and a not in actors:
            actors.append(a)

    territories: list[str] = []
    for t in (primary_name, secondary_name):
        if t and t not in territories:
            territories.append(t)

    action_geo = _clean_text(meta.get("action_geo"), max_len=100)

    is_synthetic_title = _is_synthetic_gdelt_title(raw_title)
    is_gdelt = source_type == "GDELT" or raw_source_name.upper().startswith("GDELT")

    raw_pub_at = getattr(raw, "published_at", None) if raw is not None else None
    raw_ing_at = getattr(raw, "ingested_at", None) if raw is not None else None
    processed_at = getattr(proc_event, "processed_at", None)

    # Determine whether this record is a published news article or a structured event record.
    # Rule: Never treat a structured GDELT event record as a published news article
    # unless an actual article source (valid URL + non-synthetic headline) exists.
    if not is_gdelt and source_type in {"RSS", "NEWS_API"}:
        record_kind = KIND_ARTICLE
    elif is_gdelt and article_url and raw_title and not is_synthetic_title:
        record_kind = KIND_ARTICLE
    else:
        record_kind = KIND_STRUCTURED_EVENT

    publisher_name = _clean_publisher_name(raw_source_name, source_type, source_domain)

    # ---- Branch 1: Published News Article ----
    if record_kind == KIND_ARTICLE:
        meaningful_headline = bool(raw_title and not is_synthetic_title and len(raw_title) >= 8)
        summary = "" if _is_synthetic_gdelt_content(raw_content) else raw_content
        if summary and normalize_title(summary) == normalize_title(raw_title):
            summary = ""
        summary_source = "publisher" if summary else "none"

        if meaningful_headline and publisher_name and article_url:
            quality_tier = TIER_COMPLETE
        elif meaningful_headline and (publisher_name or article_url):
            quality_tier = TIER_PARTIALLY_COMPLETE
        else:
            quality_tier = TIER_INSUFFICIENT

        display_headline = raw_title if meaningful_headline else ""
        published_at = raw_pub_at
        event_occurred_at = None
        attribution_note = (
            ""
            if article_url
            else "Original article URL unavailable in ingested feed record."
        )

    # ---- Branch 2: Structured Geopolitical Event Record (GDELT / Event-only) ----
    else:
        published_at = None
        event_occurred_at = raw_pub_at
        summary_source = "structured_event"

        participants = actors if actors else territories
        if cameo_description and len(participants) >= 2:
            display_headline = f"{cameo_description}: {participants[0]} and {participants[1]}"
        elif cameo_description and len(participants) == 1:
            display_headline = f"{cameo_description} involving {participants[0]}"
        elif cameo_description and action_geo:
            display_headline = f"{cameo_description} ({action_geo})"
        elif participants and not cameo_description:
            joined = " and ".join(participants[:2])
            display_headline = f"Recorded geopolitical event involving {joined}"
        else:
            display_headline = ""

        # Determine quality tier for structured event records
        has_context = bool(actors or territories or action_geo)
        if display_headline and article_url and has_context:
            # Structured event with an actual verifiable source URL
            quality_tier = TIER_PARTIALLY_COMPLETE
        elif display_headline and has_context:
            quality_tier = TIER_EVENT_ONLY
        else:
            quality_tier = TIER_INSUFFICIENT

        # Build concise, strictly data-backed structured event summary
        detail_parts = []
        if actors:
            detail_parts.append(f"Actors: {', '.join(actors)}")
        if territories:
            detail_parts.append(f"Territories: {', '.join(territories)}")
        elif action_geo:
            detail_parts.append(f"Location: {action_geo}")
        if cameo_code:
            if cameo_description:
                detail_parts.append(f"CAMEO {cameo_code} ({cameo_description})")
            else:
                detail_parts.append(f"CAMEO {cameo_code} (unmapped code)")

        if article_url:
            attribution_note = "Structured GDELT event record with linked source URL (not a publisher-written article headline)."
        else:
            attribution_note = "Structured GDELT event record — no linked news article URL available."

        summary = "; ".join(detail_parts) + "." if detail_parts else ""
        if not summary:
            summary_source = "none"

        if is_gdelt and source_domain and article_url:
            publisher_name = f"GDELT 2.0 ({source_domain})"
        elif is_gdelt:
            publisher_name = "GDELT 2.0 Structured Events"

    return {
        "record_kind": record_kind,
        "quality_tier": quality_tier,
        "display_headline": display_headline,
        "summary": summary,
        "summary_source": summary_source,
        "publisher_name": publisher_name or "Source Unavailable",
        "source_type": source_type or "UNKNOWN",
        "article_url": article_url,
        "canonical_url": canonical_url,
        "source_domain": source_domain,
        "url_provenance_status": url_info["url_provenance_status"],
        "attribution_note": attribution_note,
        "cameo_code": cameo_code,
        "cameo_description": cameo_description,
        "cameo_root_description": cameo_info["root_description"],
        "cameo_match_level": cameo_info["match_level"],
        "actors": actors,
        "territories": territories,
        "primary_territory_code": primary_iso3 or None,
        "secondary_territory_code": secondary_iso3 or None,
        "published_at": published_at,
        "event_occurred_at": event_occurred_at,
        "ingested_at": raw_ing_at,
        "processed_at": processed_at,
        # Populated by deduplicate_and_rank_news
        "independence_status": SYNDICATION_UNDETERMINED,
        "independence_note": "",
        "duplicate_count": 1,
    }


def _event_day_str(dt: Any) -> str:
    if dt is None:
        return ""
    try:
        return dt.strftime("%Y-%m-%d")
    except Exception:
        return str(dt)[:10]


def _sort_timestamp(meta: dict[str, Any]) -> float:
    for key in ("published_at", "event_occurred_at", "ingested_at", "processed_at"):
        dt = meta.get(key)
        if dt is not None:
            try:
                return dt.timestamp()
            except Exception:
                pass
    return 0.0


def curate_news_feed(
    proc_events: list[Any],
    *,
    include_insufficient: bool = False,
    record_kind_filter: str | None = None,
    limit: int = 15,
    offset: int = 0,
) -> dict[str, Any]:
    """
    Classify, deduplicate, annotate source independence, and prioritize
    a list of ProcessedEvent instances for the Live News panel.

    Returns:
      {
        "items": [(proc_event, meta_dict), ...],
        "stats": {
            "total_evaluated": int,
            "article_count": int,
            "structured_event_count": int,
            "suppressed_insufficient_count": int,
            "collapsed_duplicate_count": int,
        }
      }
    """
    evaluated: list[tuple[Any, dict[str, Any]]] = []
    suppressed_insufficient = 0

    for pe in proc_events:
        meta = classify_news_record(pe)
        if meta["quality_tier"] == TIER_INSUFFICIENT and not include_insufficient:
            suppressed_insufficient += 1
            continue
        if record_kind_filter and meta["record_kind"] != record_kind_filter:
            continue
        evaluated.append((pe, meta))

    # Sort deterministically by quality tier (COMPLETE -> PARTIALLY_COMPLETE -> EVENT_ONLY -> INSUFFICIENT)
    # and within each tier by most recent timestamp descending.
    evaluated.sort(
        key=lambda pair: (
            _TIER_PRIORITY.get(pair[1]["quality_tier"], 9),
            -_sort_timestamp(pair[1]),
            -(getattr(pair[0], "id", 0) or 0),
        )
    )

    tracker = SyndicationTracker()
    kept_by_url: dict[str, dict[str, Any]] = {}
    kept_by_event_sig: dict[tuple[str, ...], dict[str, Any]] = {}
    curated: list[tuple[Any, dict[str, Any]]] = []
    collapsed_duplicates = 0

    for pe, meta in evaluated:
        canon_url = meta["canonical_url"]
        day_str = _event_day_str(meta["published_at"] or meta["event_occurred_at"])

        # 1. Exact duplicate collapsing for structured event records (same day, CAMEO, actors, territories)
        if meta["record_kind"] == KIND_STRUCTURED_EVENT and not canon_url:
            sig = (
                meta["cameo_code"],
                "|".join(sorted(a.lower() for a in meta["actors"])),
                "|".join(sorted(t.lower() for t in meta["territories"])),
                day_str,
            )
            if sig in kept_by_event_sig:
                kept_by_event_sig[sig]["duplicate_count"] += 1
                collapsed_duplicates += 1
                continue
            kept_by_event_sig[sig] = meta
            meta["independence_status"] = SYNDICATION_UNDETERMINED
            meta["independence_note"] = "Structured event dataset entry; independent media corroboration not established."
            curated.append((pe, meta))
            continue

        # 2. Article / linked-URL deduplication & conservative syndication tracking
        country_pair = tuple(
            sorted(c for c in (meta["primary_territory_code"], meta["secondary_territory_code"]) if c)
        )
        syn = tracker.classify(
            source_key=f"pe:{getattr(pe, 'id', id(pe))}",
            canonical_url=canon_url,
            title=meta["display_headline"],
            excerpt=meta["summary"],
            publisher=meta["publisher_name"],
            published_day=day_str,
            country_pair=country_pair,
        )
        status = syn["syndication_status"]

        if status == SYNDICATION_EXACT_URL and canon_url in kept_by_url:
            kept_by_url[canon_url]["duplicate_count"] += 1
            collapsed_duplicates += 1
            continue

        if canon_url:
            kept_by_url[canon_url] = meta

        if status == SYNDICATION_LIKELY:
            meta["independence_status"] = "LIKELY_SYNDICATED"
            meta["independence_note"] = (
                "Headline closely matches another listed report; likely syndicated or republished rather than independent."
            )
        elif status == SYNDICATION_POSSIBLE_RELATED:
            meta["independence_status"] = "SAME_EVENT_RELATED"
            meta["independence_note"] = (
                "Covers a related topic/event; source independence cannot be assumed from separate URLs."
            )
        else:
            meta["independence_status"] = SYNDICATION_UNDETERMINED
            meta["independence_note"] = ""

        curated.append((pe, meta))

    safe_offset = max(0, int(offset or 0))
    safe_limit = max(1, min(int(limit or 15), 50))
    total_curated = len(curated)
    sliced = curated[safe_offset : safe_offset + safe_limit]
    article_count = sum(1 for _, m in sliced if m["record_kind"] == KIND_ARTICLE)
    structured_count = sum(1 for _, m in sliced if m["record_kind"] == KIND_STRUCTURED_EVENT)

    return {
        "items": sliced,
        "stats": {
            "total_evaluated": len(proc_events),
            "total_curated_count": total_curated,
            "limit": safe_limit,
            "offset": safe_offset,
            "has_more": (safe_offset + len(sliced)) < total_curated,
            "article_count": article_count,
            "structured_event_count": structured_count,
            "suppressed_insufficient_count": suppressed_insufficient,
            "collapsed_duplicate_count": collapsed_duplicates,
        },
    }
