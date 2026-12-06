from datetime import timedelta
import math
from django.db.models import Q
from django.db.models.functions import Coalesce
from entities.models import Territory, TerritoryPair
from events.models import ProcessedEvent

FEATURE_METHODOLOGY_VERSION = "trackb-features-v1.0"
UNRESOLVED_HANDLING_NOTE = (
    "Unresolved and ambiguous ProcessedEvent records (requires_human_review=True or NULL territory) "
    "are excluded from territory/pair-specific feature windows and never force-assigned. "
    "Partially resolved events (single territory) are included in territory-level extraction "
    "but excluded from bilateral TerritoryPair extraction."
)
TARGET_PROXY_DISCLOSURE = (
    "Target is an event-based negative-Goldstein escalation proxy (observed GDELT/RSS conflict-intensity proxy), "
    "NOT a verified ground-truth conflict onset or war outcome. Subject to media volume, reporting delay, and source mix."
)


def _obs_timestamp(pe: ProcessedEvent):
    return pe.raw_event.published_at if (pe.raw_event_id and pe.raw_event.published_at) else pe.processed_at


def _summarize_window(events: list[ProcessedEvent], window_start, cutoff_at) -> dict:
    """Summarize a list of ProcessedEvents strictly within [window_start, cutoff_at)."""
    filtered = []
    for pe in events:
        ts = _obs_timestamp(pe)
        if ts is not None and window_start <= ts < cutoff_at:
            filtered.append((pe, ts))

    n = len(filtered)
    if n == 0:
        return {
            "window_start": window_start.isoformat(),
            "cutoff_at": cutoff_at.isoformat(),
            "observation_status": "missing_observations",
            "event_count": 0,
            "active_observation_days": 0,
            "category_proportions": None,
            "goldstein_mean": None,
            "goldstein_std": None,
            "negative_goldstein_prop": None,
            "sentiment_mean": None,
            "sentiment_std": None,
            "source_distribution": {},
            "primary_attribution_coverage": None,
            "secondary_attribution_coverage": None,
        }

    days = {ts.date() for _, ts in filtered}
    cats = {"MILITARY": 0, "POLITICS": 0, "DIPLOMACY": 0, "OTHER": 0}
    g_vals = []
    s_vals = []
    src_dist = {}
    pri_cov = 0
    sec_cov = 0

    for pe, _ in filtered:
        c = pe.category if pe.category in ("MILITARY", "POLITICS", "DIPLOMACY") else "OTHER"
        cats[c] += 1
        if pe.goldstein_score is not None:
            g_vals.append(float(pe.goldstein_score))
        if pe.sentiment_score is not None:
            s_vals.append(float(pe.sentiment_score))
        st = pe.raw_event.source.source_type if (pe.raw_event_id and pe.raw_event.source_id) else "UNKNOWN"
        src_dist[st] = src_dist.get(st, 0) + 1
        if pe.primary_territory_id is not None:
            pri_cov += 1
        if pe.secondary_territory_id is not None:
            sec_cov += 1

    def _mean_std(vals):
        if not vals:
            return None, None
        m = sum(vals) / len(vals)
        var = sum((v - m) ** 2 for v in vals) / len(vals)
        return round(m, 4), round(math.sqrt(var), 4)

    g_mean, g_std = _mean_std(g_vals)
    s_mean, s_std = _mean_std(s_vals)
    neg_g_prop = round(sum(1 for g in g_vals if g <= -3.0) / len(g_vals), 4) if g_vals else None

    return {
        "window_start": window_start.isoformat(),
        "cutoff_at": cutoff_at.isoformat(),
        "observation_status": "observed",
        "event_count": n,
        "active_observation_days": len(days),
        "category_proportions": {k.lower(): round(v / n, 4) for k, v in cats.items()},
        "goldstein_mean": g_mean,
        "goldstein_std": g_std,
        "negative_goldstein_prop": neg_g_prop,
        "sentiment_mean": s_mean,
        "sentiment_std": s_std,
        "source_distribution": src_dist,
        "primary_attribution_coverage": round(pri_cov / n, 4),
        "secondary_attribution_coverage": round(sec_cov / n, 4),
    }


def extract_territory_features(territory: Territory, cutoff_at, preloaded_events: list[ProcessedEvent] | None = None) -> dict:
    """
    Extract trailing 7-day and 14-day Track B features for a single Territory strictly before cutoff_at.
    """
    if preloaded_events is None:
        w14_start = cutoff_at - timedelta(days=14)
        preloaded_events = list(
            ProcessedEvent.objects.select_related("raw_event", "raw_event__source")
            .annotate(obs_ts=Coalesce("raw_event__published_at", "processed_at"))
            .filter(Q(primary_territory=territory) | Q(secondary_territory=territory))
            .filter(obs_ts__gte=w14_start, obs_ts__lt=cutoff_at)
        )

    w7 = _summarize_window(preloaded_events, cutoff_at - timedelta(days=7), cutoff_at)
    w14 = _summarize_window(preloaded_events, cutoff_at - timedelta(days=14), cutoff_at)
    return {
        "scope_type": "territory",
        "scope_identifier": territory.iso3,
        "cutoff_at": cutoff_at.isoformat(),
        "feature_methodology_version": FEATURE_METHODOLOGY_VERSION,
        "unresolved_handling": UNRESOLVED_HANDLING_NOTE,
        "window_7d": w7,
        "window_14d": w14,
    }


def extract_pair_window_features(pair: TerritoryPair, cutoff_at, preloaded_events: list[ProcessedEvent] | None = None) -> dict:
    """
    Extract trailing 7-day and 14-day Track B features for a bilateral TerritoryPair strictly before cutoff_at.
    Excludes partially resolved (single-territory) events so they never masquerade as bilateral evidence.
    """
    if preloaded_events is None:
        w14_start = cutoff_at - timedelta(days=14)
        preloaded_events = list(
            ProcessedEvent.objects.select_related("raw_event", "raw_event__source")
            .annotate(obs_ts=Coalesce("raw_event__published_at", "processed_at"))
            .filter(
                Q(primary_territory=pair.territory_a, secondary_territory=pair.territory_b)
                | Q(primary_territory=pair.territory_b, secondary_territory=pair.territory_a)
            )
            .filter(obs_ts__gte=w14_start, obs_ts__lt=cutoff_at)
        )
    else:
        pair_ids = {pair.territory_a_id, pair.territory_b_id}
        preloaded_events = [
            pe for pe in preloaded_events
            if pe.primary_territory_id in pair_ids
            and pe.secondary_territory_id in pair_ids
            and pe.primary_territory_id != pe.secondary_territory_id
        ]

    w7 = _summarize_window(preloaded_events, cutoff_at - timedelta(days=7), cutoff_at)
    w14 = _summarize_window(preloaded_events, cutoff_at - timedelta(days=14), cutoff_at)
    return {
        "scope_type": "territory_pair",
        "scope_identifier": f"{pair.territory_a.iso3}-{pair.territory_b.iso3}",
        "cutoff_at": cutoff_at.isoformat(),
        "feature_methodology_version": FEATURE_METHODOLOGY_VERSION,
        "unresolved_handling": UNRESOLVED_HANDLING_NOTE,
        "window_7d": w7,
        "window_14d": w14,
    }


def compute_escalation_proxy_label(
    events: list[ProcessedEvent],
    cutoff_at,
    horizon_days: int = 7,
) -> dict:
    """
    Define the 7-day forward escalation-proxy target strictly in [cutoff_at, cutoff_at + horizon_days).
    Returns label=1 if negative-Goldstein escalation proxy threshold is met
    (>= 2 events with goldstein_score <= -3.0, OR mean_goldstein <= -2.5 with >= 1 MILITARY event),
    label=0 if events were observed without meeting threshold,
    and label=None if zero events were observed in the target window (never treated as 0).
    """
    target_end = cutoff_at + timedelta(days=horizon_days)
    target_events = []
    for pe in events:
        ts = _obs_timestamp(pe)
        if ts is not None and cutoff_at <= ts < target_end:
            target_events.append(pe)

    if not target_events:
        return {
            "label": None,
            "status": "missing_target_observations",
            "target_window_start": cutoff_at.isoformat(),
            "target_window_end": target_end.isoformat(),
            "target_event_count": 0,
            "disclosure": TARGET_PROXY_DISCLOSURE,
        }

    g_vals = [float(pe.goldstein_score) for pe in target_events if pe.goldstein_score is not None]
    neg_g_cnt = sum(1 for g in g_vals if g <= -3.0)
    g_mean = (sum(g_vals) / len(g_vals)) if g_vals else None
    mil_cnt = sum(1 for pe in target_events if pe.category == "MILITARY")

    is_escalated = (neg_g_cnt >= 2) or (g_mean is not None and g_mean <= -2.5 and mil_cnt >= 1)
    return {
        "label": 1 if is_escalated else 0,
        "status": "observed",
        "target_window_start": cutoff_at.isoformat(),
        "target_window_end": target_end.isoformat(),
        "target_event_count": len(target_events),
        "negative_goldstein_count": neg_g_cnt,
        "military_count": mil_cnt,
        "disclosure": TARGET_PROXY_DISCLOSURE,
    }


def feature_dict_to_vector(feat: dict) -> list[float] | None:
    """Convert observed 7d/14d feature dict to numeric vector; returns None if 14d observations are missing."""
    w7 = feat["window_7d"]
    w14 = feat["window_14d"]
    if w14["event_count"] == 0:
        return None
    c7 = w7["category_proportions"] or {"military": 0.0, "politics": 0.0, "diplomacy": 0.0}
    c14 = w14["category_proportions"] or {"military": 0.0, "politics": 0.0, "diplomacy": 0.0}
    return [
        float(w7["event_count"]),
        float(w14["event_count"]),
        float(c7["military"]),
        float(c14["military"]),
        float(w14["goldstein_mean"] if w14["goldstein_mean"] is not None else 0.0),
        float(w14["goldstein_std"] if w14["goldstein_std"] is not None else 0.0),
        float(w14["negative_goldstein_prop"] if w14["negative_goldstein_prop"] is not None else 0.0),
        float(w14["sentiment_mean"] if w14["sentiment_mean"] is not None else 0.0),
    ]
