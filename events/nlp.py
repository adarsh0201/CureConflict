import re

from entities.models import Territory

# Try loading spaCy model, fall back gracefully if missing
nlp = None
try:
    import spacy
    try:
        nlp = spacy.load("en_core_web_sm")
    except Exception:
        nlp = None
except ImportError:
    nlp = None


def extract_entities(text):
    """
    Extract named entities from event text.

    Returns a list of dictionaries containing:
    - text
    - label
    - start
    - end
    """
    if not text:
        return []

    if nlp is not None:
        doc = nlp(text)
        return [
            {
                "text": entity.text,
                "label": entity.label_,
                "start": entity.start_char,
                "end": entity.end_char,
            }
            for entity in doc.ents
        ]

    # Fallback when spaCy is not installed or model is unavailable
    entities = []

    # 1. Match database territories
    try:
        territories = list(Territory.objects.all())
    except Exception:
        territories = []

    for t in territories:
        # Full name matches case-insensitively
        if t.name:
            for match in re.finditer(rf"\b{re.escape(t.name)}\b", text, re.IGNORECASE):
                entities.append({
                    "text": match.group(),
                    "label": "GPE",
                    "start": match.start(),
                    "end": match.end(),
                })
        # ISO codes (ISO-2 like 'IN', ISO-3 like 'IND') must match case-sensitively
        # to prevent common English words like 'in' or 'us' from false-matching.
        for iso in [t.iso2, t.iso3]:
            if iso:
                for match in re.finditer(rf"\b{re.escape(iso)}\b", text):
                    entities.append({
                        "text": match.group(),
                        "label": "GPE",
                        "start": match.start(),
                        "end": match.end(),
                    })

    # 2. Extract capitalized words/phrases as potential entities
    for match in re.finditer(r"\b[A-Z][a-z]+(?:\s+[A-Z][a-z]+)*\b", text):
        if not any(e["start"] == match.start() for e in entities):
            entities.append({
                "text": match.group(),
                "label": "ORG",
                "start": match.start(),
                "end": match.end(),
            })

    return entities


def find_territory(entity_text):
    """
    Try to match an extracted country/entity name
    to a Territory in the database.
    """
    if not entity_text:
        return None

    name = entity_text.strip()

    # First try exact name
    territory = Territory.objects.filter(name__iexact=name).first()
    if territory:
        return territory

    # Try ISO-2 code
    territory = Territory.objects.filter(iso2__iexact=name).first()
    if territory:
        return territory

    # Try ISO-3 code
    territory = Territory.objects.filter(iso3__iexact=name).first()
    return territory


def extract_territories(text):
    """
    Extract country/territory entities from text
    and map them to Territory database objects.

    Returns a list of Territory objects.
    """
    if not text:
        return []

    territories = []

    # 1. Direct database territory matching against text (fast & reliable)
    try:
        all_territories = list(Territory.objects.all())
    except Exception:
        all_territories = []

    for t in all_territories:
        matched = False
        if t.name and re.search(rf"\b{re.escape(t.name)}\b", text, re.IGNORECASE):
            matched = True
        elif t.iso3 and re.search(rf"\b{re.escape(t.iso3)}\b", text):
            matched = True
        elif t.iso2 and re.search(rf"\b{re.escape(t.iso2)}\b", text):
            matched = True

        if matched and t not in territories:
            territories.append(t)

    # 2. Also resolve entities from spaCy if active
    if nlp is not None:
        entities = extract_entities(text)
        for entity in entities:
            if entity["label"] not in {"GPE", "LOC"}:
                continue
            territory = find_territory(entity["text"])
            if territory and territory not in territories:
                territories.append(territory)

    return territories