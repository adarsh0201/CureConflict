"""
Stage B/C — Actor Discovery, Controlled Relationship Extraction & Evidence Registry.

Key integrity rules:
- Starting countries are USER_PROVIDED + CONFIRMED.
- Additional countries & non-state/institutional actors are AI_DISCOVERED and
  classified into CONFIRMED / CANDIDATE / AMBIGUOUS / REJECTED based on real
  source support (never fabricated).
- Relationships strictly use the controlled RelationshipType vocabulary.
- Every actor & relationship is backed by structured InvestigationFinding rows
  in the Evidence Registry before Neo4j ingestion.
- Contradictory/disputed claims are preserved explicitly rather than flattened.
"""
from __future__ import annotations

import logging
import re
from collections import defaultdict
from typing import Any

from conflict_corridor.models import (
    ActorOrigin,
    ActorType,
    ActorValidationStatus,
    ConfidenceLevel,
    ConflictInvestigation,
    FindingValidationStatus,
    InvestigationActor,
    InvestigationCountry,
    InvestigationEvent,
    InvestigationFinding,
    InvestigationRelationship,
    RelationshipType,
)
from conflict_corridor.services.ai_provider import make_stable_key
from entities.models import Territory

logger = logging.getLogger(__name__)

_SPACY_NLP = None


def _get_spacy_nlp():
    global _SPACY_NLP
    if _SPACY_NLP is False:
        return None
    if _SPACY_NLP is None:
        try:
            import spacy

            _SPACY_NLP = spacy.load("en_core_web_sm")
        except Exception as exc:
            logger.warning("spaCy en_core_web_sm unavailable: %s", exc)
            _SPACY_NLP = False
            return None
    return _SPACY_NLP


_KNOWN_ENTITIES: dict[str, tuple[str, str]] = {
    "nato": ("NATO", ActorType.ALLIANCE),
    "north atlantic treaty organization": ("NATO", ActorType.ALLIANCE),
    "united nations": ("United Nations", ActorType.IGO),
    "un security council": ("UN Security Council", ActorType.IGO),
    "european union": ("European Union", ActorType.IGO),
    "eu": ("European Union", ActorType.IGO),
    "g7": ("G7", ActorType.IGO),
    "brics": ("BRICS", ActorType.IGO),
    "osce": ("OSCE", ActorType.IGO),
    "iaea": ("IAEA", ActorType.IGO),
    "wagner": ("Wagner Group", ActorType.ARMED_GROUP),
    "wagner group": ("Wagner Group", ActorType.ARMED_GROUP),
    "hamas": ("Hamas", ActorType.ARMED_GROUP),
    "hezbollah": ("Hezbollah", ActorType.ARMED_GROUP),
    "houthis": ("Houthi Movement", ActorType.ARMED_GROUP),
    "taliban": ("Taliban", ActorType.ARMED_GROUP),
    "isis": ("ISIS", ActorType.ARMED_GROUP),
    "pentagon": ("US Department of Defense (Pentagon)", ActorType.MILITARY_ORG),
    "idf": ("Israel Defense Forces (IDF)", ActorType.MILITARY_ORG),
    "pla": ("People's Liberation Army (PLA)", ActorType.MILITARY_ORG),
    "kremlin": ("Kremlin (Russian Presidency)", ActorType.GOVERNMENT),
    "white house": ("White House (US Executive)", ActorType.GOVERNMENT),
}

_NOISE_ENTITIES = frozenset({
    "reuters", "bbc", "bbc news", "al jazeera", "associated press", "ap", "afp",
    "cnn", "the guardian", "new york times", "washington post", "gdelt",
    "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday",
    "january", "february", "march", "april", "may", "june", "july", "august",
    "september", "october", "november", "december",
})

_HOSTILE_RELS = frozenset({
    RelationshipType.FOUGHT_AGAINST,
    RelationshipType.SANCTIONED,
    RelationshipType.CONDEMNED,
    RelationshipType.OCCUPIED_OR_CONTESTED,
    RelationshipType.DISPUTED_TERRITORY_WITH,
})

_COOPERATIVE_RELS = frozenset({
    RelationshipType.PROVIDED_MILITARY_SUPPORT_TO,
    RelationshipType.PROVIDED_FINANCIAL_SUPPORT_TO,
    RelationshipType.PROVIDED_DIPLOMATIC_SUPPORT_TO,
    RelationshipType.NEGOTIATED_WITH,
    RelationshipType.MEDIATED_FOR,
    RelationshipType.ALLIED_WITH,
    RelationshipType.COOPERATED_WITH,
})

_DISPUTE_CUES = re.compile(
    r"\b(denied|denies|disputed|disputes|alleged|alleges|claims|unverified|rejected\s+claim|contradict|accused)\b",
    re.IGNORECASE,
)


def _slug_actor_key(prefix: str, name: str) -> str:
    clean = re.sub(r"[^a-z0-9]+", "_", (name or "").strip().lower()).strip("_")
    return f"{prefix}:{clean[:72]}" if clean else make_stable_key(prefix, name)


def _classify_relationship_from_event(rec: dict[str, Any]) -> tuple[str, str]:
    """
    Map CAMEO root code + sanitized headline/excerpt into the controlled
    RelationshipType vocabulary. Returns (relationship_type, rationale).
    """
    text = f"{rec.get('title', '')} {rec.get('excerpt', '')}".lower()
    cameo = str(rec.get("cameo_code") or "").strip()
    root = cameo[:2] if len(cameo) >= 2 and cameo[:2].isdigit() else ""

    # Keyword-first checks for high-precision geopolitical actions
    if any(k in text for k in ("sanction", "embargo", "asset freeze", "tariff")):
        return RelationshipType.SANCTIONED, "Sanctions/economic restriction cue in source text"
    if any(k in text for k in ("military aid", "weapons", "arms supply", "missiles supplied", "artillery shells", "defense package", "troops deployed to support")):
        return RelationshipType.PROVIDED_MILITARY_SUPPORT_TO, "Military aid/arms support cue in source text"
    if any(k in text for k in ("financial aid", "loan package", "economic aid", "funding package", "billion in aid")):
        return RelationshipType.PROVIDED_FINANCIAL_SUPPORT_TO, "Financial/economic support cue in source text"
    if any(k in text for k in ("mediat", "brokered talks", "peace broker", "facilitated ceasefire")):
        return RelationshipType.MEDIATED_FOR, "Mediation cue in source text"
    if any(k in text for k in ("ceasefire", "peace talks", "negotiat", "summit", "bilateral talks", "diplomatic talks")):
        return RelationshipType.NEGOTIATED_WITH, "Diplomatic negotiation cue in source text"
    if any(k in text for k in ("occupied", "annexed", "annexation", "seized territory", "contested region")):
        return RelationshipType.OCCUPIED_OR_CONTESTED, "Territorial occupation/contestation cue in source text"
    if any(k in text for k in ("border clash", "territorial dispute", "border dispute", "disputed border")):
        return RelationshipType.DISPUTED_TERRITORY_WITH, "Territorial dispute cue in source text"
    if any(k in text for k in ("airstrike", "shelling", "missile strike", "drone strike", "offensive", "clashes", "troops fought", "invasion", "battle", "combat")):
        return RelationshipType.FOUGHT_AGAINST, "Armed conflict / strike cue in source text"
    if any(k in text for k in ("condemned", "denounced", "blamed", "accused")):
        return RelationshipType.CONDEMNED, "Diplomatic condemnation cue in source text"
    if any(k in text for k in ("alliance", "mutual defense", "security pact")):
        return RelationshipType.ALLIED_WITH, "Alliance / defense pact cue in source text"

    # CAMEO root fallback
    if root in {"18", "19", "20"}:
        return RelationshipType.FOUGHT_AGAINST, f"CAMEO root {root} (assault/fight/unconventional violence)"
    if root == "16":
        return RelationshipType.SANCTIONED, "CAMEO root 16 (reduce relations / sanctions)"
    if root in {"11", "12", "13"}:
        return RelationshipType.CONDEMNED, f"CAMEO root {root} (disapprove/reject/threaten)"
    if root in {"04", "05"}:
        return RelationshipType.NEGOTIATED_WITH, f"CAMEO root {root} (consult / diplomatic cooperation)"
    if root == "07":
        return RelationshipType.PROVIDED_DIPLOMATIC_SUPPORT_TO, "CAMEO root 07 (provide aid/support)"
    if root in {"06", "08"}:
        return RelationshipType.COOPERATED_WITH, f"CAMEO root {root} (material cooperation / yield)"

    category = (rec.get("category") or "").upper()
    if category == "MILITARY":
        return RelationshipType.FOUGHT_AGAINST, "Categorized MILITARY bilateral event"
    if category == "DIPLOMACY":
        return RelationshipType.NEGOTIATED_WITH, "Categorized DIPLOMACY bilateral event"
    return RelationshipType.COOPERATED_WITH, "Documented bilateral co-occurrence in modern event feed"


def _confidence_from_source_count(source_count: int, is_disputed: bool = False) -> str:
    if is_disputed:
        return ConfidenceLevel.DISPUTED
    if source_count >= 3:
        return ConfidenceLevel.HIGH
    if source_count == 2:
        return ConfidenceLevel.MODERATE
    if source_count == 1:
        return ConfidenceLevel.LOW
    return ConfidenceLevel.UNKNOWN


def discover_and_validate(
    investigation: ConflictInvestigation,
    research_bundle: dict[str, Any],
    provider_name: str,
) -> dict[str, Any]:
    """
    Execute Stages B/C:
    1. Seed USER_PROVIDED starting countries as CONFIRMED actors.
    2. Discover additional countries & non-state/institutional actors from retrieved sources.
    3. Extract controlled-vocabulary relationships backed by InvestigationFinding records.
    4. Detect contradictions/disputes and build InvestigationEvent timeline.
    """
    modern_records = research_bundle.get("modern_records", [])
    historical_records = research_bundle.get("historical_records", [])
    neo4j_lineage_records = research_bundle.get("neo4j_lineage_records", [])
    wiki_records = research_bundle.get("wiki_records", [])

    # Lookup map of Territory by iso3
    territory_by_iso3 = {
        t.iso3.upper(): t for t in Territory.objects.all().only("id", "iso3", "name")
    }

    actor_map: dict[str, InvestigationActor] = {}
    actor_sources: dict[str, set[int]] = defaultdict(set)

    def _upsert_actor(
        *,
        actor_key: str,
        name: str,
        actor_type: str,
        origin: str,
        validation_status: str,
        iso3: str = "",
        canonical_entity_id: str = "",
        description: str = "",
        source_id: int | None = None,
    ) -> InvestigationActor:
        if source_id:
            actor_sources[actor_key].add(source_id)
        existing = actor_map.get(actor_key)
        if existing:
            # Never downgrade USER_PROVIDED to AI_DISCOVERED or CONFIRMED to CANDIDATE
            if existing.origin != ActorOrigin.USER_PROVIDED and origin == ActorOrigin.USER_PROVIDED:
                existing.origin = ActorOrigin.USER_PROVIDED
            if existing.validation_status != ActorValidationStatus.CONFIRMED and validation_status == ActorValidationStatus.CONFIRMED:
                existing.validation_status = ActorValidationStatus.CONFIRMED
            if canonical_entity_id and not existing.canonical_entity_id:
                existing.canonical_entity_id = canonical_entity_id
            existing.evidence_count = len(actor_sources[actor_key])
            existing.save(update_fields=["origin", "validation_status", "canonical_entity_id", "evidence_count"])
            return existing

        obj, _ = InvestigationActor.objects.update_or_create(
            investigation=investigation,
            actor_key=actor_key,
            defaults={
                "name": name[:250],
                "actor_type": actor_type,
                "origin": origin,
                "validation_status": validation_status,
                "iso3": iso3.upper()[:8] if iso3 else "",
                "canonical_entity_id": canonical_entity_id[:120],
                "description": description[:500],
                "evidence_count": len(actor_sources[actor_key]),
            },
        )
        actor_map[actor_key] = obj
        return obj

    # Step 1: Seed USER_PROVIDED starting countries
    starting_iso3s: set[str] = set()
    for c in investigation.countries.filter(origin=ActorOrigin.USER_PROVIDED):
        iso = c.iso3.upper()
        starting_iso3s.add(iso)
        _upsert_actor(
            actor_key=f"country:{iso}",
            name=c.name,
            actor_type=ActorType.COUNTRY,
            origin=ActorOrigin.USER_PROVIDED,
            validation_status=ActorValidationStatus.CONFIRMED,
            iso3=iso,
            description="User-selected starting country for this conflict investigation.",
        )

    # Step 2: Discover co-occurring countries from modern events
    discovered_country_sources: dict[str, set[int]] = defaultdict(set)
    for rec in modern_records:
        sid = rec["source_id"]
        for iso_key, name_key in (("primary_iso3", "primary_name"), ("secondary_iso3", "secondary_name")):
            iso = (rec.get(iso_key) or "").upper()
            if not iso:
                continue
            discovered_country_sources[iso].add(sid)
            if iso in starting_iso3s:
                actor_sources[f"country:{iso}"].add(sid)

    for iso, sids in discovered_country_sources.items():
        if iso in starting_iso3s:
            continue
        terr = territory_by_iso3.get(iso)
        cname = terr.name if terr else iso
        vstatus = ActorValidationStatus.CONFIRMED if len(sids) >= 2 else ActorValidationStatus.CANDIDATE
        InvestigationCountry.objects.update_or_create(
            investigation=investigation,
            iso3=iso,
            defaults={
                "territory": terr,
                "name": cname,
                "origin": ActorOrigin.AI_DISCOVERED,
                "validation_status": vstatus,
                "rationale": f"Co-attributed in {len(sids)} retrieved modern event source(s) involving starting countries.",
                "evidence_count": len(sids),
            },
        )
        _upsert_actor(
            actor_key=f"country:{iso}",
            name=cname,
            actor_type=ActorType.COUNTRY,
            origin=ActorOrigin.AI_DISCOVERED,
            validation_status=vstatus,
            iso3=iso,
            description=f"AI-discovered country co-occurring in {len(sids)} retrieved event record(s).",
        )
        actor_sources[f"country:{iso}"].update(sids)

    # Update starting countries evidence counts
    for c in investigation.countries.filter(origin=ActorOrigin.USER_PROVIDED):
        cnt = len(actor_sources.get(f"country:{c.iso3.upper()}", set()))
        c.evidence_count = cnt
        c.save(update_fields=["evidence_count"])

    # Step 3: Discover non-state / institutional / military / political / public-person actors from retrieved text
    nlp = _get_spacy_nlp()
    text_sources: list[tuple[int, str, list[str]]] = []
    for rec in modern_records:
        linked_isos = [x for x in (rec.get("primary_iso3"), rec.get("secondary_iso3")) if x]
        text_sources.append((rec["source_id"], f"{rec.get('title', '')}. {rec.get('excerpt', '')}", linked_isos))
    for w in wiki_records:
        text_sources.append((w["source_id"], f"{w.get('title', '')}. {w.get('excerpt', '')}", list(starting_iso3s)))

    known_country_names_lower = {t.name.lower() for t in territory_by_iso3.values()}
    entity_mentions: dict[str, dict[str, Any]] = {}

    for sid, text, linked_isos in text_sources[:80]:
        text_lower = text.lower()
        # 3a. Curated geopolitical institutional/armed-group lexicon (strictly if present in text!)
        for pat, (canonical_name, atype) in _KNOWN_ENTITIES.items():
            if re.search(rf"\b{re.escape(pat)}\b", text_lower):
                akey = _slug_actor_key(atype.lower(), canonical_name)
                entry = entity_mentions.setdefault(
                    akey,
                    {"name": canonical_name, "actor_type": atype, "sources": set(), "linked_isos": set()},
                )
                entry["sources"].add(sid)
                entry["linked_isos"].update(linked_isos)

        # 3b. spaCy NER on sanitized text
        if nlp is not None:
            doc = nlp(text[:600])
            for ent in doc.ents:
                if ent.label_ not in {"ORG", "PERSON"}:
                    continue
                clean_name = re.sub(r"\s+", " ", ent.text).strip(" .,:;\"'()[]")
                if len(clean_name) < 3 or len(clean_name) > 60:
                    continue
                low = clean_name.lower()
                if low in _NOISE_ENTITIES or low in known_country_names_lower:
                    continue
                if low in _KNOWN_ENTITIES:
                    continue
                if ent.label_ == "PERSON":
                    # Require at least 2 words for a public person to avoid noisy single first/last names
                    if len(clean_name.split()) < 2:
                        continue
                    atype = ActorType.PUBLIC_PERSON
                else:
                    if any(w in low for w in ("army", "forces", "military", "navy", "air force", "brigade", "command")):
                        atype = ActorType.MILITARY_ORG
                    elif any(w in low for w in ("ministry", "parliament", "senate", "congress", "government", "administration")):
                        atype = ActorType.GOVERNMENT
                    elif any(w in low for w in ("party", "front", "coalition", "bloc")):
                        atype = ActorType.POLITICAL_ORG
                    elif any(w in low for w in ("corp", "inc", "ltd", "energy", "gazprom", "lockheed", "raytheon", "bank")):
                        atype = ActorType.COMPANY
                    else:
                        atype = ActorType.OTHER

                akey = _slug_actor_key(atype.lower(), clean_name)
                entry = entity_mentions.setdefault(
                    akey,
                    {"name": clean_name, "actor_type": atype, "sources": set(), "linked_isos": set()},
                )
                entry["sources"].add(sid)
                entry["linked_isos"].update(linked_isos)

    # Persist discovered non-state actors (top 25 by source frequency to keep graph readable & high-signal)
    sorted_entities = sorted(
        entity_mentions.items(),
        key=lambda kv: (len(kv[1]["sources"]), kv[1]["actor_type"] != ActorType.OTHER),
        reverse=True,
    )[:25]

    for akey, info in sorted_entities:
        scount = len(info["sources"])
        vstatus = ActorValidationStatus.CONFIRMED if scount >= 2 else ActorValidationStatus.CANDIDATE
        _upsert_actor(
            actor_key=akey,
            name=info["name"],
            actor_type=info["actor_type"],
            origin=ActorOrigin.AI_DISCOVERED,
            validation_status=vstatus,
            description=f"Extracted from {scount} retrieved source(s) via grounded NLP.",
        )
        actor_sources[akey].update(info["sources"])

    # Step 4: Register findings & controlled relationships
    finding_rows: list[InvestigationFinding] = []
    pair_rel_buckets: dict[tuple[str, str, str], dict[str, Any]] = {}
    pair_polarities: dict[tuple[str, str], set[str]] = defaultdict(set)

    def _create_finding(
        *,
        finding_key: str,
        claim_type: str,
        statement: str,
        supporting_excerpt: str,
        source_ids: list[int],
        actor_keys: list[str],
        event_date: Any = None,
        date_precision: str = "UNKNOWN",
        is_disputed: bool = False,
        dispute_notes: str = "",
    ) -> InvestigationFinding:
        uniq_sources = sorted({int(s) for s in source_ids if s})
        if is_disputed:
            vstatus = FindingValidationStatus.DISPUTED
            conf = ConfidenceLevel.DISPUTED
        elif len(uniq_sources) >= 2:
            vstatus = FindingValidationStatus.CORROBORATED
            conf = ConfidenceLevel.HIGH if len(uniq_sources) >= 3 else ConfidenceLevel.MODERATE
        elif len(uniq_sources) == 1:
            vstatus = FindingValidationStatus.SUPPORTED
            conf = ConfidenceLevel.LOW
        else:
            vstatus = FindingValidationStatus.INSUFFICIENT_EVIDENCE
            conf = ConfidenceLevel.UNKNOWN

        obj, _ = InvestigationFinding.objects.update_or_create(
            investigation=investigation,
            finding_key=finding_key,
            defaults={
                "claim_type": claim_type,
                "statement": statement[:1000],
                "supporting_excerpt": supporting_excerpt[:800],
                "validation_status": vstatus,
                "confidence": conf,
                "source_ids": uniq_sources,
                "actor_keys": sorted(set(actor_keys)),
                "event_date": event_date,
                "date_precision": date_precision,
                "dispute_notes": dispute_notes[:600],
                "extracted_by": provider_name,
            },
        )
        finding_rows.append(obj)
        return obj

    # 4a. Modern bilateral relationships & timeline events
    for rec in modern_records:
        p_iso = (rec.get("primary_iso3") or "").upper()
        s_iso = (rec.get("secondary_iso3") or "").upper()
        sid = rec["source_id"]
        pub_dt = rec.get("published_at")
        ev_date = pub_dt.date() if pub_dt else None
        ev_year = ev_date.year if ev_date else None
        is_disputed_cue = bool(_DISPUTE_CUES.search(f"{rec.get('title', '')} {rec.get('excerpt', '')}"))

        # Timeline event (skip exact URL duplicates and likely syndicated copies from cluttering timeline)
        if not rec.get("is_duplicate") and rec.get("counts_as_independent_corroboration", True):
            ev_actors = [f"country:{x}" for x in (p_iso, s_iso) if x and f"country:{x}" in actor_map]
            InvestigationEvent.objects.update_or_create(
                investigation=investigation,
                event_key=make_stable_key("mod_ev", rec["processed_event_id"]),
                defaults={
                    "title": rec["title"][:500],
                    "event_date": ev_date,
                    "year": ev_year,
                    "era": "MODERN",
                    "category": rec.get("category") or "OTHER",
                    "summary": rec.get("excerpt", "")[:500],
                    "actor_keys": ev_actors,
                    "source_ids": [sid],
                    "confidence": ConfidenceLevel.DISPUTED if is_disputed_cue else ConfidenceLevel.MODERATE,
                },
            )

        if p_iso and s_iso and p_iso != s_iso:
            src_key = f"country:{p_iso}"
            tgt_key = f"country:{s_iso}"
            if src_key in actor_map and tgt_key in actor_map:
                rel_type, rationale = _classify_relationship_from_event(rec)
                bucket_key = (src_key, tgt_key, rel_type)
                bucket = pair_rel_buckets.setdefault(
                    bucket_key,
                    {
                        "source_ids": set(),
                        "independent_clusters": set(),
                        "excerpts": [],
                        "dates": [],
                        "rationale": rationale,
                        "is_disputed": False,
                        "dispute_notes": [],
                    },
                )
                bucket["source_ids"].add(sid)
                if rec.get("counts_as_independent_corroboration", True):
                    bucket["independent_clusters"].add(rec.get("syndication_cluster_id") or f"src_{sid}")
                if len(bucket["excerpts"]) < 3:
                    bucket["excerpts"].append(rec["title"])
                if ev_date:
                    bucket["dates"].append(ev_date)
                if is_disputed_cue:
                    bucket["is_disputed"] = True
                    bucket["dispute_notes"].append(f"Disputed/alleged phrasing in source #{sid}: {rec['title'][:140]}")

                undirected_pair = tuple(sorted((src_key, tgt_key)))
                if rel_type in _HOSTILE_RELS:
                    pair_polarities[undirected_pair].add("HOSTILE")
                elif rel_type in _COOPERATIVE_RELS:
                    pair_polarities[undirected_pair].add("COOPERATIVE")

    # 4b. Non-state actor links to countries mentioned in same retrieved sources
    for akey, info in sorted_entities:
        if akey not in actor_map:
            continue
        linked_isos = [iso.upper() for iso in info["linked_isos"] if f"country:{iso.upper()}" in actor_map]
        for iso in linked_isos[:3]:
            tgt_key = f"country:{iso}"
            if info["actor_type"] in {ActorType.ALLIANCE, ActorType.IGO}:
                rel_type = RelationshipType.COOPERATED_WITH
                rationale = f"{info['name']} co-occurs with {actor_map[tgt_key].name} in retrieved diplomatic/conflict sources."
            elif info["actor_type"] == ActorType.ARMED_GROUP:
                rel_type = RelationshipType.FOUGHT_AGAINST
                rationale = f"Armed group {info['name']} referenced in conflict reporting involving {actor_map[tgt_key].name}."
            else:
                rel_type = RelationshipType.COOPERATED_WITH
                rationale = f"{info['name']} referenced alongside {actor_map[tgt_key].name} in retrieved reporting."

            bucket = pair_rel_buckets.setdefault(
                (akey, tgt_key, rel_type),
                {
                    "source_ids": set(),
                    "excerpts": [rationale],
                    "dates": [],
                    "rationale": rationale,
                    "is_disputed": False,
                    "dispute_notes": [],
                },
            )
            bucket["source_ids"].update(info["sources"])

    # 4c. Historical context & Neo4j lineage relationships
    for hrec in historical_records:
        sid = hrec["source_id"]
        year = hrec.get("year")
        title = hrec.get("name") or "Historical Event"
        summary = hrec.get("summary") or title
        linked_actors = []
        if hrec.get("territory_iso3") and f"country:{hrec['territory_iso3'].upper()}" in actor_map:
            linked_actors.append(f"country:{hrec['territory_iso3'].upper()}")
        for iso in hrec.get("shared_iso3") or []:
            if f"country:{iso.upper()}" in actor_map:
                linked_actors.append(f"country:{iso.upper()}")

        InvestigationEvent.objects.update_or_create(
            investigation=investigation,
            event_key=make_stable_key("hist_ev", hrec.get("event_id") or title, year),
            defaults={
                "title": title[:500],
                "event_date": None,
                "year": year,
                "era": "HISTORICAL",
                "category": hrec.get("event_type") or "HISTORICAL",
                "summary": summary[:500],
                "actor_keys": sorted(set(linked_actors)),
                "source_ids": [sid],
                "confidence": ConfidenceLevel.HIGH,
            },
        )
        _create_finding(
            finding_key=make_stable_key("f_hist", title, year),
            claim_type=InvestigationFinding.ClaimType.HISTORICAL_CONTEXT,
            statement=f"Historical context ({year or 'undated'}): {title}",
            supporting_excerpt=summary,
            source_ids=[sid],
            actor_keys=linked_actors,
            date_precision="YEAR" if year else "UNKNOWN",
        )

        if len(linked_actors) >= 2:
            a_k, b_k = linked_actors[0], linked_actors[1]
            bucket = pair_rel_buckets.setdefault(
                (a_k, b_k, RelationshipType.LINKED_HISTORICALLY_TO),
                {
                    "source_ids": set(),
                    "excerpts": [],
                    "dates": [],
                    "rationale": "Shared curated historical event in CureConflict Track A.",
                    "is_disputed": False,
                    "dispute_notes": [],
                    "year_hint": year,
                },
            )
            bucket["source_ids"].add(sid)
            bucket["excerpts"].append(f"{year or 'Historical'}: {title}")

    for nrec in neo4j_lineage_records:
        a_iso = (nrec.get("a_iso3") or "").upper()
        b_iso = (nrec.get("b_iso3") or "").upper()
        if a_iso and b_iso and a_iso != b_iso:
            ak = f"country:{a_iso}"
            bk = f"country:{b_iso}"
            if ak in actor_map and bk in actor_map:
                rtype = (
                    RelationshipType.FOUGHT_AGAINST
                    if nrec.get("rel_type") == "FOUGHT_WAR"
                    else RelationshipType.LINKED_HISTORICALLY_TO
                )
                bucket = pair_rel_buckets.setdefault(
                    (ak, bk, rtype),
                    {
                        "source_ids": set(),
                        "excerpts": [],
                        "dates": [],
                        "rationale": f"CureConflict Neo4j read-only lineage edge: {nrec.get('rel_type')}",
                        "is_disputed": False,
                        "dispute_notes": [],
                    },
                )
                bucket["source_ids"].add(nrec["source_id"])
                bucket["excerpts"].append(f"Neo4j {nrec.get('rel_type')}: {nrec.get('a_name')} -> {nrec.get('b_name')}")

    # Step 5: Persist Evidence Findings + Validated Relationships (Gate before Neo4j!)
    contradictions_count = 0
    for (src_key, tgt_key, rel_type), bucket in pair_rel_buckets.items():
        sids = sorted(bucket["source_ids"])
        if not sids:
            continue
        src_actor = actor_map[src_key]
        tgt_actor = actor_map[tgt_key]

        undirected_pair = tuple(sorted((src_key, tgt_key)))
        mixed_polarity = len(pair_polarities.get(undirected_pair, set())) > 1
        is_disputed = bool(bucket["is_disputed"] or mixed_polarity)
        dispute_note = ""
        if mixed_polarity:
            contradictions_count += 1
            dispute_note = (
                f"Competing/mixed signals documented between {src_actor.name} and {tgt_actor.name}: "
                f"sources record both hostile and diplomatic/cooperative interactions."
            )
        if bucket["dispute_notes"]:
            dispute_note = (dispute_note + " " + "; ".join(bucket["dispute_notes"][:2])).strip()

        dates = sorted(bucket["dates"])
        valid_from = dates[0].isoformat() if dates else (str(bucket.get("year_hint")) if bucket.get("year_hint") else "UNKNOWN")
        valid_to = dates[-1].isoformat() if len(dates) > 1 else ("ONGOING_OR_UNKNOWN" if dates else "UNKNOWN")

        summary_text = (
            f"{src_actor.name} [{rel_type}] {tgt_actor.name}: {bucket['rationale']}. "
            f"Backed by {len(sids)} source(s)."
        )
        finding = _create_finding(
            finding_key=make_stable_key("f_rel", src_key, rel_type, tgt_key),
            claim_type=InvestigationFinding.ClaimType.CONTRADICTION if is_disputed else InvestigationFinding.ClaimType.RELATIONSHIP,
            statement=summary_text,
            supporting_excerpt=" | ".join(bucket["excerpts"][:3]),
            source_ids=sids,
            actor_keys=[src_key, tgt_key],
            event_date=dates[-1] if dates else None,
            date_precision="EXACT" if dates else ("YEAR" if bucket.get("year_hint") else "UNKNOWN"),
            is_disputed=is_disputed,
            dispute_notes=dispute_note,
        )

        indep_cnt = len(bucket["independent_clusters"]) if "independent_clusters" in bucket else len(sids)
        conf = _confidence_from_source_count(indep_cnt, is_disputed=is_disputed)
        if is_disputed:
            vstatus = ActorValidationStatus.CANDIDATE
        elif indep_cnt >= 2:
            vstatus = ActorValidationStatus.CONFIRMED
        else:
            vstatus = ActorValidationStatus.CANDIDATE

        InvestigationRelationship.objects.update_or_create(
            investigation=investigation,
            rel_key=make_stable_key("rel", src_key, rel_type, tgt_key),
            defaults={
                "source_actor": src_actor,
                "target_actor": tgt_actor,
                "relationship_type": rel_type,
                "direction": "DIRECTED",
                "validation_status": vstatus,
                "confidence": conf,
                "valid_from": valid_from,
                "valid_to": valid_to,
                "summary": summary_text[:800],
                "finding_ids": [finding.id],
                "source_ids": sids,
                "is_disputed": is_disputed,
                "contradiction_note": dispute_note[:600],
            },
        )

    # Refresh actor evidence_count from final source sets
    for akey, actor in actor_map.items():
        cnt = len(actor_sources.get(akey, set()))
        if actor.evidence_count != cnt:
            actor.evidence_count = cnt
            actor.save(update_fields=["evidence_count"])

    # Create explicit actor-involvement findings for top actors
    for actor in sorted(actor_map.values(), key=lambda a: a.evidence_count, reverse=True)[:15]:
        sids = sorted(actor_sources.get(actor.actor_key, set()))
        _create_finding(
            finding_key=make_stable_key("f_act", actor.actor_key),
            claim_type=InvestigationFinding.ClaimType.ACTOR_INVOLVEMENT,
            statement=f"{actor.name} ({actor.get_actor_type_display()}, {actor.origin}) classified as {actor.validation_status} with {len(sids)} supporting source(s).",
            supporting_excerpt=actor.description,
            source_ids=sids,
            actor_keys=[actor.actor_key],
        )

    return {
        "actors_count": investigation.actors.count(),
        "relationships_count": investigation.relationships.count(),
        "findings_count": investigation.findings.count(),
        "events_count": investigation.events.count(),
        "contradictions_count": contradictions_count,
    }
