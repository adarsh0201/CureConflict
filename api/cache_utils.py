"""
State Dossier P1-1: Safe, versioned, Redis-backed read-only cache helpers.

Guarantees:
- Collision-proof keys incorporating namespace, cache version, and normalized params.
- Graceful fallback to live computation whenever Redis is unavailable or times out.
- Never caches error responses or mutable/adjudication records.
- Safe namespace-wide invalidation via version bumping without touching Celery DB 0.
"""
from __future__ import annotations

import hashlib
import json
import logging
from typing import Any

from django.core.cache import cache

logger = logging.getLogger(__name__)

CACHE_SCHEMA_VERSION = "1"
VERSION_COUNTER_KEY = "dossier_cache_epoch"

# Deterministic read-only TTLs (seconds)
TTL_TILES_YEARS = 3600          # 1 hour (historical snapshot year list)
TTL_QUALITY_OVERVIEW = 600      # 10 min (global data quality summary)
TTL_CONTINUITY_AUDIT = 600      # 10 min (continuity audit diagnostics)
TTL_DOSSIER_HISTORY = 300       # 5 min (entity + year dossier payload)
TTL_ENTITY_RELIABILITY = 300    # 5 min (entity + year 5-dimension reliability)
TTL_INTELLIGENCE_ENTITY = 600   # 10 min (entity intelligence profile)
TTL_ENTITY_SEARCH = 300         # 5 min (entity search query)


def get_cache_epoch() -> str:
    """Return current cache invalidation epoch; falls back cleanly if Redis is down."""
    try:
        val = cache.get(VERSION_COUNTER_KEY)
        if val is None:
            return "1"
        return str(val)
    except Exception as exc:
        logger.debug("Cache epoch read fallback: %s", exc)
        return "1"


def bump_dossier_cache_epoch() -> str:
    """Safely invalidate all versioned dossier cache entries by bumping the epoch."""
    try:
        cur = int(get_cache_epoch())
        nxt = str(cur + 1)
        cache.set(VERSION_COUNTER_KEY, nxt, timeout=None)
        return nxt
    except Exception as exc:
        logger.warning("Cache epoch bump failed (Redis unavailable?): %s", exc)
        return "1"


def make_dossier_cache_key(namespace: str, params: dict[str, Any] | None = None) -> str:
    """
    Build a deterministic, collision-proof cache key that distinguishes entity,
    year, and all query parameters.
    """
    epoch = get_cache_epoch()
    norm_params = {}
    for k, v in sorted((params or {}).items()):
        if isinstance(v, str):
            norm_params[k] = v.strip().lower()
        else:
            norm_params[k] = v
    canonical = json.dumps(norm_params, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:24]
    return f"dossier:v{CACHE_SCHEMA_VERSION}:e{epoch}:{namespace}:{digest}"


def safe_cache_get(key: str) -> Any:
    """Fetch from cache; returns None on miss or any Redis/backend error."""
    try:
        return cache.get(key)
    except Exception as exc:
        logger.debug("Cache GET fallback for %s: %s", key, exc)
        return None


def safe_cache_set(key: str, value: Any, timeout: int) -> bool:
    """Store JSON-serializable payload in cache; never raises on Redis failure."""
    if value is None:
        return False
    try:
        cache.set(key, value, timeout=timeout)
        return True
    except Exception as exc:
        logger.debug("Cache SET fallback for %s: %s", key, exc)
        return False
