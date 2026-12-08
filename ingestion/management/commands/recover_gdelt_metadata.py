"""
Phase N1.1 — Idempotent Historical GDELT 2.0 Metadata Recovery & Data Quality Metrics.

Recovers authoritative SOURCEURL (column 60), actor country codes, and ActionGeo
metadata for historical GDELT RawEvent records imported before the Phase N1 column
index correction, matching strictly by GLOBALEVENTID against official GDELT 2.0
15-minute export archives.

Safety guarantees:
- Dry-run by default (--apply is required to persist updates).
- Never deletes any records.
- Never invents URLs, headlines, publishers, or descriptions.
- Never overwrites better existing metadata with weaker or blank values.
- Preserves original external_id, published_at, ingested_at, and CAMEO codes.
- Records enrichment_source, enriched_at, and enrichment_version in RawEvent.metadata.
- Fully idempotent across repeated runs.
"""
from __future__ import annotations

import csv
import io
import json
import zipfile
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone as dt_timezone
from typing import Any

import requests
from django.core.management.base import BaseCommand
from django.utils import timezone

from api.news_quality import classify_news_record, curate_news_feed
from events.models import ProcessedEvent
from ingestion.models import RawEvent

ENRICHMENT_VERSION = "n1.1-gdelt-v2-col60-recovery"
GDELT_V2_BASE = "http://data.gdeltproject.org/gdeltv2/"


def compute_data_quality_metrics() -> dict[str, Any]:
    """Compute measurable Phase N1.1 data quality metrics across all ProcessedEvents."""
    qs = list(
        ProcessedEvent.objects.select_related(
            "raw_event", "raw_event__source", "primary_territory", "secondary_territory"
        ).all()
    )

    tier_counts: Counter[str] = Counter()
    kind_counts: Counter[str] = Counter()
    cameo_match_levels: Counter[str] = Counter()

    art_total = art_with_url = art_meaningful_title = art_with_pub = art_with_desc = 0
    ev_total = ev_with_url = 0

    for pe in qs:
        m = classify_news_record(pe)
        tier_counts[m["quality_tier"]] += 1
        kind_counts[m["record_kind"]] += 1
        if m["cameo_code"]:
            cameo_match_levels[m["cameo_match_level"]] += 1

        if m["record_kind"] == "ARTICLE":
            art_total += 1
            if m["article_url"]:
                art_with_url += 1
            if m["display_headline"]:
                art_meaningful_title += 1
            if m["publisher_name"] and m["publisher_name"] != "Source Unavailable":
                art_with_pub += 1
            if m["summary"]:
                art_with_desc += 1
        else:
            ev_total += 1
            if m["article_url"]:
                ev_with_url += 1

    rss_pes = [
        pe for pe in qs
        if getattr(getattr(pe.raw_event, "source", None), "source_type", "") == "RSS"
    ]
    rss_curated = curate_news_feed(rss_pes, include_insufficient=True, limit=max(len(rss_pes), 1))
    rss_synd = sum(1 for _, m in rss_curated["items"] if m["independence_status"] == "LIKELY_SYNDICATED")
    rss_related = sum(1 for _, m in rss_curated["items"] if m["independence_status"] == "SAME_EVENT_RELATED")

    raw_gdelt_total = RawEvent.objects.filter(source__source_type="GDELT").count()
    raw_gdelt_with_url = RawEvent.objects.filter(source__source_type="GDELT").exclude(url="").count()

    return {
        "processed_total": len(qs),
        "raw_gdelt_total": raw_gdelt_total,
        "raw_gdelt_with_url": raw_gdelt_with_url,
        "raw_gdelt_with_url_pct": round(100.0 * raw_gdelt_with_url / raw_gdelt_total, 2) if raw_gdelt_total else 0.0,
        "record_kinds": dict(kind_counts),
        "quality_tiers": {
            "COMPLETE": tier_counts.get("COMPLETE", 0),
            "PARTIALLY_COMPLETE": tier_counts.get("PARTIALLY_COMPLETE", 0),
            "EVENT_ONLY": tier_counts.get("EVENT_ONLY", 0),
            "INSUFFICIENT": tier_counts.get("INSUFFICIENT", 0),
        },
        "cameo_match_levels": dict(cameo_match_levels),
        "articles_total": art_total,
        "articles_usable_url_pct": round(100.0 * art_with_url / art_total, 2) if art_total else 0.0,
        "articles_meaningful_headline_pct": round(100.0 * art_meaningful_title / art_total, 2) if art_total else 0.0,
        "articles_publisher_attribution_pct": round(100.0 * art_with_pub / art_total, 2) if art_total else 0.0,
        "articles_description_pct": round(100.0 * art_with_desc / art_total, 2) if art_total else 0.0,
        "structured_events_total": ev_total,
        "structured_events_with_url": ev_with_url,
        "structured_events_with_url_pct": round(100.0 * ev_with_url / ev_total, 2) if ev_total else 0.0,
        "rss_exact_url_duplicates_collapsed": rss_curated["stats"]["collapsed_duplicate_count"],
        "rss_likely_syndicated": rss_synd,
        "rss_same_event_related": rss_related,
    }


def extract_gdelt_v2_fields(row: list[str]) -> dict[str, str]:
    """Parse authoritative metadata fields from a 61-column GDELT 2.0 export row."""
    source_url = ""
    for col_idx in (60, 57, 53):
        if len(row) > col_idx:
            candidate = row[col_idx].strip()
            if candidate.startswith(("http://", "https://")):
                source_url = candidate[:1000]
                break

    return {
        "external_id": row[0].strip() if len(row) > 0 else "",
        "actor1": row[6].strip() if len(row) > 6 else "",
        "actor1_country": row[7].strip() if len(row) > 7 else "",
        "actor2": row[16].strip() if len(row) > 16 else "",
        "actor2_country": row[17].strip() if len(row) > 17 else "",
        "event_code": row[26].strip() if len(row) > 26 else "",
        "action_geo": row[52].strip() if len(row) > 52 else "",
        "action_geo_country": row[53].strip() if len(row) > 53 else "",
        "source_url": source_url,
    }


def apply_non_destructive_enrichment(
    raw_event: RawEvent,
    recovered: dict[str, str],
    archive_url: str,
    enriched_at_iso: str,
) -> tuple[bool, list[str]]:
    """
    Merge recovered GDELT fields into raw_event in-memory without overwriting
    stronger existing values. Returns (changed: bool, fields_updated: list[str]).
    Does NOT call raw_event.save().
    """
    changed = False
    updated_fields: list[str] = []

    meta = dict(raw_event.metadata) if isinstance(raw_event.metadata, dict) else {}

    # 1. URL: only populate if currently missing and recovered URL is valid HTTP(S)
    rec_url = recovered.get("source_url", "")
    if not (raw_event.url or "").strip() and rec_url.startswith(("http://", "https://")):
        raw_event.url = rec_url
        meta["source_url"] = rec_url
        changed = True
        updated_fields.append("url")
    elif not (meta.get("source_url") or "").strip() and (raw_event.url or "").strip():
        meta["source_url"] = raw_event.url.strip()
        changed = True
        updated_fields.append("metadata.source_url")

    # 2. Actor & geographic metadata: fill only blank keys (never overwrite existing non-empty values)
    for key in ("actor1", "actor1_country", "actor2", "actor2_country", "action_geo", "action_geo_country"):
        rec_val = (recovered.get(key) or "").strip()
        existing_val = (meta.get(key) or "").strip()
        if not existing_val and rec_val:
            meta[key] = rec_val
            changed = True
            updated_fields.append(f"metadata.{key}")

    # 3. Title improvement: only replace generic "GDELT Geopolitical Event #<id>" if actor2/actor1 exists
    if raw_event.title.startswith("GDELT Geopolitical Event #"):
        a1 = (meta.get("actor1") or "").strip()
        a2 = (meta.get("actor2") or "").strip()
        code = (meta.get("event_code") or recovered.get("event_code") or "").strip()
        if a1 and a2:
            raw_event.title = f"Bilateral event between {a1} and {a2} [CAMEO: {code}]"
            changed = True
            updated_fields.append("title")
        elif a1:
            raw_event.title = f"Geopolitical event involving {a1} [CAMEO: {code}]"
            changed = True
            updated_fields.append("title")
        elif a2:
            raw_event.title = f"Geopolitical event involving {a2} [CAMEO: {code}]"
            changed = True
            updated_fields.append("title")

    if changed:
        meta["enrichment_source"] = archive_url
        meta["enriched_at"] = enriched_at_iso
        meta["enrichment_version"] = ENRICHMENT_VERSION
        raw_event.metadata = meta

    return changed, updated_fields


class Command(BaseCommand):
    help = (
        "Recover authoritative SOURCEURL and actor/location metadata for historical "
        "GDELT 2.0 RawEvent records. Safe dry-run by default; pass --apply to persist."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--apply",
            action="store_true",
            default=False,
            help="Persist recovered metadata to PostgreSQL (default is --dry-run).",
        )
        parser.add_argument(
            "--metrics-only",
            action="store_true",
            default=False,
            help="Only compute and print current data quality metrics without scanning archives.",
        )
        parser.add_argument(
            "--limit-buckets",
            type=int,
            default=0,
            help="Optional cap on number of 15-minute buckets to process (0 = all).",
        )
        parser.add_argument(
            "--timeout",
            type=int,
            default=25,
            help="HTTP timeout in seconds per GDELT archive download (default: 25).",
        )

    def handle(self, *args, **options):
        apply_changes = bool(options.get("apply", False))
        metrics_only = bool(options.get("metrics_only", False))
        limit_buckets = int(options.get("limit_buckets", 0) or 0)
        timeout = int(options.get("timeout", 25) or 25)

        if metrics_only:
            metrics = compute_data_quality_metrics()
            self.stdout.write(json.dumps(metrics, indent=2))
            return

        mode_label = "APPLY (PERSISTING UPDATES)" if apply_changes else "DRY-RUN (NO DB WRITES)"
        self.stdout.write(self.style.NOTICE(f"=== GDELT 2.0 Historical Metadata Recovery [{mode_label}] ==="))

        # Identify candidate historical GDELT rows missing URL or action_geo metadata
        all_gdelt = list(
            RawEvent.objects.filter(source__source_type="GDELT").only(
                "id", "external_id", "url", "title", "ingested_at", "metadata"
            )
        )

        already_sufficient = 0
        candidates: list[RawEvent] = []
        for row in all_gdelt:
            meta = row.metadata if isinstance(row.metadata, dict) else {}
            has_url = bool((row.url or "").strip())
            has_enrichment = bool(meta.get("enrichment_version")) or bool((meta.get("action_geo") or "").strip())
            if has_url and has_enrichment:
                already_sufficient += 1
            else:
                candidates.append(row)

        # Group candidates into 15-minute UTC ingestion buckets
        buckets: dict[datetime, list[RawEvent]] = defaultdict(list)
        for row in candidates:
            dt = row.ingested_at.astimezone(dt_timezone.utc)
            floored = dt.replace(minute=(dt.minute // 15) * 15, second=0, microsecond=0)
            buckets[floored].append(row)

        sorted_buckets = sorted(buckets.items(), key=lambda item: item[0])
        if limit_buckets > 0:
            sorted_buckets = sorted_buckets[:limit_buckets]

        all_target_ids = {r.external_id for _, rows in sorted_buckets for r in rows}
        archive_cache: dict[str, dict[str, dict[str, str]]] = {}
        enriched_at_iso = timezone.now().astimezone(dt_timezone.utc).isoformat()

        stats = {
            "mode": "apply" if apply_changes else "dry_run",
            "total_gdelt_rows": len(all_gdelt),
            "already_sufficient_unchanged": already_sufficient,
            "candidates_evaluated": sum(len(rows) for _, rows in sorted_buckets),
            "buckets_processed": len(sorted_buckets),
            "archives_fetched": 0,
            "archives_failed": 0,
            "matched_in_gdelt_archives": 0,
            "recoverable_with_url": 0,
            "recoverable_metadata_only": 0,
            "unmatched_unrecoverable": 0,
            "records_updated": 0,
            "titles_improved": 0,
        }

        # Pre-fetch primary (offset 0) archives concurrently using a bounded worker pool
        primary_urls = sorted({
            f"{GDELT_V2_BASE}{bucket_dt.strftime('%Y%m%d%H%M00')}.export.CSV.zip"
            for bucket_dt, _ in sorted_buckets
        })

        def _fetch_one(url: str) -> tuple[str, dict[str, dict[str, str]] | None]:
            return url, self._download_and_index_archive(url, all_target_ids, timeout)

        if primary_urls:
            with ThreadPoolExecutor(max_workers=8) as pool:
                for url, parsed in pool.map(_fetch_one, primary_urls):
                    if parsed is None:
                        stats["archives_failed"] += 1
                        archive_cache[url] = {}
                    else:
                        stats["archives_fetched"] += 1
                        archive_cache[url] = parsed

        # Identify buckets that still have unmatched IDs after offset 0, then fetch fallback offsets (-15, -30, +15) concurrently
        fallback_urls: set[str] = set()
        for bucket_dt, rows in sorted_buckets:
            primary_url = f"{GDELT_V2_BASE}{bucket_dt.strftime('%Y%m%d%H%M00')}.export.CSV.zip"
            indexed0 = archive_cache.get(primary_url, {})
            if any(r.external_id not in indexed0 for r in rows):
                for offset_min in (-15, -30, 15):
                    ts = (bucket_dt + timedelta(minutes=offset_min)).strftime("%Y%m%d%H%M00")
                    cand_url = f"{GDELT_V2_BASE}{ts}.export.CSV.zip"
                    if cand_url not in archive_cache:
                        fallback_urls.add(cand_url)

        if fallback_urls:
            with ThreadPoolExecutor(max_workers=8) as pool:
                for url, parsed in pool.map(_fetch_one, sorted(fallback_urls)):
                    if parsed is None:
                        stats["archives_failed"] += 1
                        archive_cache[url] = {}
                    else:
                        stats["archives_fetched"] += 1
                        archive_cache[url] = parsed

        to_bulk_update: list[RawEvent] = []

        for bucket_dt, rows in sorted_buckets:
            remaining: dict[str, RawEvent] = {r.external_id: r for r in rows}

            for offset_min in (0, -15, -30, 15):
                if not remaining:
                    break
                probe_dt = bucket_dt + timedelta(minutes=offset_min)
                ts = probe_dt.strftime("%Y%m%d%H%M00")
                archive_url = f"{GDELT_V2_BASE}{ts}.export.CSV.zip"
                indexed = archive_cache.get(archive_url, {})
                matched_ids = [eid for eid in list(remaining.keys()) if eid in indexed]
                for eid in matched_ids:
                    raw_obj = remaining.pop(eid)
                    recovered = indexed[eid]
                    stats["matched_in_gdelt_archives"] += 1

                    changed, updated_fields = apply_non_destructive_enrichment(
                        raw_obj, recovered, archive_url, enriched_at_iso
                    )
                    if "url" in updated_fields:
                        stats["recoverable_with_url"] += 1
                    elif changed:
                        stats["recoverable_metadata_only"] += 1
                    if "title" in updated_fields:
                        stats["titles_improved"] += 1

                    if changed and apply_changes:
                        to_bulk_update.append(raw_obj)
                        stats["records_updated"] += 1

            stats["unmatched_unrecoverable"] += len(remaining)

        if apply_changes and to_bulk_update:
            RawEvent.objects.bulk_update(to_bulk_update, ["url", "title", "metadata"], batch_size=500)

        self.last_recovery_stats = stats
        self.stdout.write(json.dumps(stats, indent=2))

    def _download_and_index_archive(
        self, archive_url: str, target_ids: set[str], timeout: int
    ) -> dict[str, dict[str, str]] | None:
        try:
            resp = requests.get(archive_url, timeout=timeout)
            if resp.status_code != 200:
                return None
            matched: dict[str, dict[str, str]] = {}
            with zipfile.ZipFile(io.BytesIO(resp.content)) as zf:
                for fn in zf.namelist():
                    if not fn.endswith(".CSV"):
                        continue
                    with zf.open(fn) as csv_file:
                        reader = csv.reader(
                            io.TextIOWrapper(csv_file, encoding="utf-8", errors="replace"),
                            delimiter="\t",
                        )
                        for row in reader:
                            if not row:
                                continue
                            eid = row[0].strip()
                            if eid in target_ids:
                                matched[eid] = extract_gdelt_v2_fields(row)
            return matched
        except Exception:
            return None
