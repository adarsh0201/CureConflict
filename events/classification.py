import re

# CAMEO root-code classification mapping
CAMEO_CATEGORY_MAP = {
    "01": "POLITICS",
    "02": "DIPLOMACY",
    "03": "DIPLOMACY",
    "04": "DIPLOMACY",
    "05": "DIPLOMACY",
    "06": "BUSINESS",
    "07": "BUSINESS",
    "08": "DIPLOMACY",
    "09": "DIPLOMACY",
    "10": "DIPLOMACY",
    "11": "DIPLOMACY",
    "12": "POLITICS",
    "13": "POLITICS",
    "14": "POLITICS",
    "15": "POLITICS",
    "16": "MILITARY",
    "17": "MILITARY",
    "18": "MILITARY",
    "19": "MILITARY",
    "20": "MILITARY",
}

# Pre-compiled keyword patterns (case-insensitive, word-boundary safe)
CATEGORY_KEYWORDS = {
    "MILITARY": [
        "forces", "hit", "strike", "strikes", "troops", "war", "missile", "missiles",
        "military", "army", "navy", "airforce", "airstrike", "drone", "drones",
        "attack", "attacks", "bomb", "bombing", "artillery", "combat", "weapon",
        "weapons", "soldier", "soldiers", "invasion", "defense", "defence",
        "nuclear", "shelling", "casualties", "hostilities", "ceasefire", "battle",
    ],
    "DIPLOMACY": [
        "peace", "treaty", "un", "united nations", "summit", "negotiation",
        "negotiations", "diplomat", "diplomats", "diplomatic", "embassy",
        "ambassador", "envoy", "bilateral", "talks", "agreement", "accord",
        "sanction", "sanctions", "alliance", "nato", "foreign minister",
        "dialogue", "mediation", "resolution", "delegation",
    ],
    "POLITICS": [
        "government", "election", "elections", "political", "parliament",
        "right wing", "left wing", "president", "prime minister", "minister",
        "senate", "congress", "vote", "voting", "protest", "protests",
        "policy", "bill", "legislation", "opposition", "campaign", "party",
        "regime", "coup", "referendum", "governor", "lawmakers", "cabinet",
    ],
    "BUSINESS": [
        "inflation", "trade", "tariff", "tariffs", "market", "markets",
        "economy", "economic", "gdp", "bank", "central bank", "currency",
        "oil", "energy", "import", "export", "exports", "investment",
        "stock", "recession", "debt", "finance", "financial", "supply chain",
        "imf", "world bank", "commerce", "industry",
    ],
    "CRIME": [
        "crime", "police", "arrest", "arrested", "court", "trial", "prison",
        "jail", "murder", "smuggling", "narcotics", "drug", "cartel",
        "terror", "terrorism", "terrorist", "investigation", "fraud",
        "corruption", "cyberattack", "hack", "hacker", "kidnap", "kidnapping",
        "assassination", "shooting", "trafficking",
    ],
}

# Compile regexes once at module load for high-throughput classification
_COMPILED_PATTERNS = {
    category: [re.compile(rf"\b{re.escape(kw)}\b", re.IGNORECASE) for kw in keywords]
    for category, keywords in CATEGORY_KEYWORDS.items()
}


def classify_by_keywords(text: str) -> str:
    """
    Score text against geopolitical category keyword patterns and return
    the highest-scoring category, or 'OTHER' if no matches are found.
    """
    if not text or not text.strip():
        return "OTHER"

    scores = {}
    for category, patterns in _COMPILED_PATTERNS.items():
        hits = sum(1 for pat in patterns if pat.search(text))
        if hits > 0:
            scores[category] = hits

    if not scores:
        return "OTHER"

    # Return category with maximum keyword hits (ties broken by dict priority order)
    return max(scores, key=lambda k: scores[k])


def classify_cameo(event_code: str = "", text: str = "") -> str:
    """
    Map an event to a project category using CAMEO root codes first,
    falling back to keyword-based text classification when CAMEO code
    is absent or unmapped (e.g. RSS news feeds).
    """
    if event_code:
        code = str(event_code).strip().zfill(2)
        root_code = code[:2]
        mapped = CAMEO_CATEGORY_MAP.get(root_code)
        if mapped:
            return mapped

    if text:
        return classify_by_keywords(text)

    return "OTHER"


# Alias for clarity in NLP pipeline
classify_event = classify_cameo
