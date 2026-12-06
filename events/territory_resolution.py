import re
from django.db import transaction
from django.db.models import Q
from entities.models import Territory
from events.models import ProcessedEvent, TerritoryResolutionAudit

NON_TERRITORIAL_ENTITIES = frozenset({
    "un", "united nations", "nato", "eu", "european union", "asean", "opec",
    "who", "world health organization", "imf", "world bank", "g7", "g20", "brics",
    "african union", "arab league", "icrc", "red cross", "unesco", "unicef",
    "europa league", "uefa", "fifa", "hamas", "hezbollah",
})

# Ambiguous names that must NEVER be force-assigned without disambiguating qualifier
AMBIGUOUS_TERRITORY_NAMES = {
    "korea": ["KOR", "PRK"],
    "congo": ["COG", "COD"],
    "guinea": ["GIN", "GNB", "GNQ", "PNG"],
    "jersey": ["JEY", "USA-NJ"],
    "georgia": ["GEO", "USA-GA"],
}

# Curated unambiguous geopolitical aliases & demonyms -> ISO3
TERRITORY_ALIASES_ISO3 = {
    "united states": "USA", "u.s.": "USA", "u.s": "USA", "us": "USA", "usa": "USA", "american": "USA", "americans": "USA", "washington": "USA",
    "united kingdom": "GBR", "u.k.": "GBR", "uk": "GBR", "britain": "GBR", "great britain": "GBR", "british": "GBR", "england": "GBR", "scotland": "GBR",
    "russia": "RUS", "russian": "RUS", "russians": "RUS", "moscow": "RUS", "russian federation": "RUS",
    "china": "CHN", "chinese": "CHN", "beijing": "CHN", "prc": "CHN",
    "india": "IND", "indian": "IND", "indians": "IND", "new delhi": "IND",
    "pakistan": "PAK", "pakistani": "PAK", "islamabad": "PAK",
    "ukraine": "UKR", "ukrainian": "UKR", "ukrainians": "UKR", "kyiv": "UKR", "kiev": "UKR",
    "israel": "ISR", "israeli": "ISR", "israelis": "ISR",
    "palestine": "PSE", "palestinian": "PSE", "palestinians": "PSE", "gaza": "PSE", "gaza strip": "PSE", "west bank": "PSE",
    "iran": "IRN", "iranian": "IRN", "iranians": "IRN", "tehran": "IRN",
    "turkey": "TUR", "turkish": "TUR", "türkiye": "TUR", "ankara": "TUR",
    "taiwan": "TWN", "taiwanese": "TWN",
    "south korea": "KOR", "republic of korea": "KOR", "south korean": "KOR",
    "north korea": "PRK", "dprk": "PRK", "north korean": "PRK",
    "vietnam": "VNM", "viet nam": "VNM", "vietnamese": "VNM",
    "philippines": "PHL", "philippine": "PHL", "filipino": "PHL",
    "switzerland": "CHE", "swiss": "CHE",
    "venezuela": "VEN", "venezuelan": "VEN",
    "syria": "SYR", "syrian": "SYR", "damascus": "SYR",
    "lebanon": "LBN", "lebanese": "LBN", "beirut": "LBN",
    "indonesia": "IDN", "indonesian": "IDN",
    "afghanistan": "AFG", "afghan": "AFG", "kabul": "AFG",
    "uzbekistan": "UZB", "uzbek": "UZB",
    "haiti": "HTI", "haitian": "HTI",
    "ghana": "GHA", "ghanaian": "GHA",
    "australia": "AUS", "australian": "AUS",
    "canada": "CAN", "canadian": "CAN",
    "france": "FRA", "french": "FRA", "paris": "FRA",
    "germany": "DEU", "german": "DEU", "berlin": "DEU",
    "japan": "JPN", "japanese": "JPN", "tokyo": "JPN",
    "saudi arabia": "SAU", "saudi": "SAU",
    "egypt": "EGY", "egyptian": "EGY", "cairo": "EGY",
    "iraq": "IRQ", "iraqi": "IRQ", "baghdad": "IRQ",
    "myanmar": "MMR", "burma": "MMR",
    "south africa": "ZAF", "south african": "ZAF",
    "brazil": "BRA", "brazilian": "BRA",
    "mexico": "MEX", "mexican": "MEX",
    "spain": "ESP", "spanish": "ESP",
    "italy": "ITA", "italian": "ITA",
    "poland": "POL", "polish": "POL",
    "belarus": "BLR", "belarusian": "BLR",
    "azerbaijan": "AZE", "azerbaijani": "AZE",
    "armenia": "ARM", "armenian": "ARM",
    "nigeria": "NGA", "nigerian": "NGA",
    "ethiopia": "ETH", "ethiopian": "ETH",
    "sudan": "SDN", "sudanese": "SDN",
    "south sudan": "SSD",
    "hong kong": "HKG",
    "el salvador": "SLV", "salvadoran": "SLV",
    "dr congo": "COD", "democratic republic of the congo": "COD",
    "republic of the congo": "COG",
    "papua new guinea": "PNG",
    "bangladesh": "BGD", "bangladeshi": "BGD",
    "thailand": "THA", "thai": "THA",
    "yemen": "YEM", "yemeni": "YEM",
    "libya": "LBY", "libyan": "LBY",
    "somalia": "SOM", "somali": "SOM",
    "kenya": "KEN", "kenyan": "KEN",
    "netherlands": "NLD", "dutch": "NLD",
    "sweden": "SWE", "swedish": "SWE",
    "norway": "NOR", "norwegian": "NOR",
    "finland": "FIN", "finnish": "FIN",
    "greece": "GRC", "greek": "GRC",
    "portugal": "PRT", "portuguese": "PRT",
    "argentina": "ARG", "argentine": "ARG",
    "colombia": "COL", "colombian": "COL",
    "chile": "CHL", "chilean": "CHL",
    "peru": "PER", "peruvian": "PER",
    "singapore": "SGP",
    "malaysia": "MYS", "malaysian": "MYS",
    "new zealand": "NZL",
    "ireland": "IRL", "irish": "IRL",
}


def build_territory_lookup() -> dict:
    """Build in-memory lookup indexes for Territory objects (zero N+1 queries)."""
    by_iso3 = {}
    by_iso2 = {}
    by_name = {}
    for t in Territory.objects.all():
        if t.iso3:
            by_iso3[t.iso3.upper()] = t
        if t.iso2:
            by_iso2[t.iso2.upper()] = t
        if t.name:
            by_name[t.name.strip().lower()] = t
    return {"by_iso3": by_iso3, "by_iso2": by_iso2, "by_name": by_name}


def resolve_territory_reference(
    raw_name: str,
    label: str | None = None,
    is_structured_country: bool = False,
    lookup: dict | None = None,
) -> dict:
    """
    Resolve a single entity string to a Territory without forcing ambiguous matches.
    Returns dict with keys: status ('resolved'|'ambiguous'|'non_territorial'|'unresolved'),
    territory (Territory|None), confidence, method, matched_alias, candidates.
    """
    if lookup is None:
        lookup = build_territory_lookup()

    cleaned = re.sub(r"['’]s$", "", (raw_name or "").strip())
    low = cleaned.lower()
    if not low or len(low) < 2:
        return {"status": "unresolved", "territory": None, "confidence": "none", "method": "none", "matched_alias": "", "candidates": []}

    if low in NON_TERRITORIAL_ENTITIES:
        return {"status": "non_territorial", "territory": None, "confidence": "high", "method": "non_territorial_filter", "matched_alias": cleaned, "candidates": []}

    if label == "PERSON" and low in {"jordan", "chad", "georgia"}:
        return {"status": "ambiguous", "territory": None, "confidence": "low", "method": "person_label_ambiguity", "matched_alias": cleaned, "candidates": [cleaned]}

    if low in AMBIGUOUS_TERRITORY_NAMES and not (is_structured_country and low == "georgia"):
        return {
            "status": "ambiguous",
            "territory": None,
            "confidence": "low",
            "method": "ambiguous_name_guard",
            "matched_alias": cleaned,
            "candidates": AMBIGUOUS_TERRITORY_NAMES[low],
        }

    # 1. Exact Territory.name
    t_exact = lookup["by_name"].get(low)
    if t_exact:
        return {
            "status": "resolved",
            "territory": t_exact,
            "confidence": "high",
            "method": "exact_territory_name",
            "matched_alias": cleaned,
            "candidates": [],
        }

    # 2. Exact ISO3 / ISO2 (case-sensitive for ISO2 to avoid 'in'/'us' false positives unless structured)
    if cleaned.isupper() or is_structured_country:
        t_iso3 = lookup["by_iso3"].get(cleaned.upper())
        if t_iso3:
            return {
                "status": "resolved",
                "territory": t_iso3,
                "confidence": "high",
                "method": "exact_iso3",
                "matched_alias": cleaned,
                "candidates": [],
            }
        if len(cleaned) == 2 and (cleaned.isupper() or is_structured_country):
            t_iso2 = lookup["by_iso2"].get(cleaned.upper())
            if t_iso2:
                return {
                    "status": "resolved",
                    "territory": t_iso2,
                    "confidence": "moderate",
                    "method": "exact_iso2",
                    "matched_alias": cleaned,
                    "candidates": [],
                }

    # 3. Curated geopolitical alias / demonym
    iso3 = TERRITORY_ALIASES_ISO3.get(low)
    if iso3 and iso3 in lookup["by_iso3"]:
        conf = "moderate" if label == "NORP" else "high"
        return {
            "status": "resolved",
            "territory": lookup["by_iso3"][iso3],
            "confidence": conf,
            "method": "curated_alias_demonym",
            "matched_alias": cleaned,
            "candidates": [],
        }

    return {"status": "unresolved", "territory": None, "confidence": "none", "method": "none", "matched_alias": "", "candidates": []}


def resolve_processed_event_territories(
    pe: ProcessedEvent,
    lookup: dict | None = None,
    apply: bool = True,
) -> TerritoryResolutionAudit:
    """
    Auditably resolve primary_territory and secondary_territory for a ProcessedEvent.
    Preserves primary vs secondary semantics, ambiguous/non-territorial states,
    and previous assignments for reversibility.
    """
    if lookup is None:
        lookup = build_territory_lookup()

    existing_audit = TerritoryResolutionAudit.objects.filter(processed_event=pe).first()
    prev_pri = existing_audit.previous_primary_territory if existing_audit else pe.primary_territory
    prev_sec = existing_audit.previous_secondary_territory if existing_audit else pe.secondary_territory

    raw = pe.raw_event
    meta = raw.metadata or {}
    src_type = raw.source.source_type if raw.source_id else ""

    pri_t = pe.primary_territory
    sec_t = pe.secondary_territory
    matched_pri = ""
    matched_sec = ""
    method = "existing_assignment" if (pri_t or sec_t) else "none"
    confidence = "high" if (pri_t or sec_t) else "none"
    candidates = []
    saw_ambiguous = False
    saw_non_territorial = False

    # Case 1: GDELT structured actor1 / actor2 metadata (preserves primary vs secondary role)
    if src_type == "GDELT" and ("actor1" in meta or "actor2" in meta):
        a1 = (meta.get("actor1") or "").strip()
        a2 = (meta.get("actor2") or "").strip()
        r1 = resolve_territory_reference(a1, is_structured_country=True, lookup=lookup) if a1 else None
        r2 = resolve_territory_reference(a2, is_structured_country=True, lookup=lookup) if a2 else None

        if r1:
            if r1["status"] == "resolved" and pri_t is None:
                pri_t = r1["territory"]
                matched_pri = r1["matched_alias"]
                method = "gdelt_actor_metadata"
                confidence = r1["confidence"]
            elif r1["status"] == "ambiguous":
                saw_ambiguous = True
                candidates.append({"role": "actor1", "text": a1, "candidates": r1["candidates"]})
            elif r1["status"] == "non_territorial":
                saw_non_territorial = True
        if r2:
            if r2["status"] == "resolved" and sec_t is None:
                sec_t = r2["territory"]
                matched_sec = r2["matched_alias"]
                if method == "none":
                    method = "gdelt_actor_metadata"
                    confidence = r2["confidence"]
            elif r2["status"] == "ambiguous":
                saw_ambiguous = True
                candidates.append({"role": "actor2", "text": a2, "candidates": r2["candidates"]})
            elif r2["status"] == "non_territorial":
                saw_non_territorial = True

    # Case 2: NER entities_detected (for RSS/text or when metadata yielded no resolution)
    if pri_t is None and sec_t is None and (pe.entities_detected or []):
        resolved_seq = []
        seen_ids = set()
        for ent in pe.entities_detected:
            txt = (ent.get("text") or "").strip()
            lbl = ent.get("label") or ""
            if lbl not in {"GPE", "LOC", "NORP", "ORG"}:
                continue
            r = resolve_territory_reference(txt, label=lbl, is_structured_country=False, lookup=lookup)
            if r["status"] == "resolved" and r["territory"].id not in seen_ids:
                seen_ids.add(r["territory"].id)
                resolved_seq.append((r["territory"], r["matched_alias"], r["confidence"], r["method"]))
            elif r["status"] == "ambiguous":
                saw_ambiguous = True
                candidates.append({"role": lbl, "text": txt, "candidates": r["candidates"]})
            elif r["status"] == "non_territorial":
                saw_non_territorial = True

        if len(resolved_seq) >= 1:
            pri_t, matched_pri, confidence, method = resolved_seq[0]
        if len(resolved_seq) >= 2:
            sec_t, matched_sec, _, _ = resolved_seq[1]

    # Determine final resolution status
    if pri_t and sec_t:
        status = "resolved"
    elif pri_t or sec_t:
        status = "partially_resolved" if not saw_ambiguous else "ambiguous"
    elif saw_ambiguous:
        status = "ambiguous"
    elif saw_non_territorial:
        status = "not_applicable"
    else:
        status = "unresolved"

    requires_review = status == "ambiguous" or confidence == "low"

    if apply:
        update_fields = []
        if pe.primary_territory_id != (pri_t.id if pri_t else None):
            pe.primary_territory = pri_t
            update_fields.append("primary_territory")
        if pe.secondary_territory_id != (sec_t.id if sec_t else None):
            pe.secondary_territory = sec_t
            update_fields.append("secondary_territory")
        if update_fields:
            pe.save(update_fields=update_fields)

    audit, _ = TerritoryResolutionAudit.objects.update_or_create(
        processed_event=pe,
        defaults={
            "resolution_status": status,
            "resolution_method": method,
            "resolution_confidence": confidence,
            "matched_primary_alias": matched_pri[:160],
            "matched_secondary_alias": matched_sec[:160],
            "requires_human_review": requires_review,
            "provenance": {
                "source_type": src_type,
                "had_metadata_actors": bool(meta.get("actor1") or meta.get("actor2")),
                "entities_detected_count": len(pe.entities_detected or []),
            },
            "candidate_matches": candidates,
            "previous_primary_territory": prev_pri,
            "previous_secondary_territory": prev_sec,
        },
    )
    return audit


def revert_territory_resolution(pe: ProcessedEvent) -> bool:
    """Revert a ProcessedEvent's territories to their pre-audit values."""
    audit = TerritoryResolutionAudit.objects.filter(processed_event=pe).first()
    if not audit:
        return False
    pe.primary_territory = audit.previous_primary_territory
    pe.secondary_territory = audit.previous_secondary_territory
    pe.save(update_fields=["primary_territory", "secondary_territory"])
    return True


def backfill_processed_events(batch_size: int = 250) -> dict:
    """
    Idempotently resolve missing territories across ProcessedEvent records in safe batches.
    Returns before/after counts and status breakdown.
    """
    lookup = build_territory_lookup()
    before_pri_null = ProcessedEvent.objects.filter(primary_territory__isnull=True).count()
    before_sec_null = ProcessedEvent.objects.filter(secondary_territory__isnull=True).count()
    before_both_null = ProcessedEvent.objects.filter(primary_territory__isnull=True, secondary_territory__isnull=True).count()

    qs = (
        ProcessedEvent.objects.select_related("raw_event", "raw_event__source", "primary_territory", "secondary_territory")
        .filter(Q(primary_territory__isnull=True) | Q(secondary_territory__isnull=True) | Q(resolution_audit__isnull=True))
        .order_by("id")
    )
    ids = list(qs.values_list("id", flat=True))
    status_counts = {"resolved": 0, "partially_resolved": 0, "ambiguous": 0, "unresolved": 0, "not_applicable": 0}

    for i in range(0, len(ids), batch_size):
        chunk_ids = ids[i : i + batch_size]
        with transaction.atomic():
            chunk = ProcessedEvent.objects.select_related(
                "raw_event", "raw_event__source", "primary_territory", "secondary_territory"
            ).filter(id__in=chunk_ids)
            for pe in chunk:
                audit = resolve_processed_event_territories(pe, lookup=lookup, apply=True)
                status_counts[audit.resolution_status] = status_counts.get(audit.resolution_status, 0) + 1

    after_pri_null = ProcessedEvent.objects.filter(primary_territory__isnull=True).count()
    after_sec_null = ProcessedEvent.objects.filter(secondary_territory__isnull=True).count()
    after_both_null = ProcessedEvent.objects.filter(primary_territory__isnull=True, secondary_territory__isnull=True).count()

    return {
        "processed_count": len(ids),
        "before": {
            "primary_null": before_pri_null,
            "secondary_null": before_sec_null,
            "both_null": before_both_null,
        },
        "after": {
            "primary_null": after_pri_null,
            "secondary_null": after_sec_null,
            "both_null": after_both_null,
        },
        "status_breakdown": status_counts,
    }
