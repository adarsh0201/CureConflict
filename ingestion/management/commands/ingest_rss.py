import xml.etree.ElementTree as ET
from datetime import timezone as dt_timezone
from email.utils import parsedate_to_datetime
import logging

try:
    import feedparser
except ImportError:
    feedparser = None

import requests
from django.core.management.base import BaseCommand
from django.utils import timezone

from ingestion.models import Source, RawEvent
from events.tasks import process_raw_event

logger = logging.getLogger(__name__)

DEFAULT_RSS_FEEDS = [
    {
        "name": "BBC World News RSS",
        "url": "https://feeds.bbci.co.uk/news/world/rss.xml",
    },
    {
        "name": "Al Jazeera English RSS",
        "url": "https://www.aljazeera.com/xml/rss/all.xml",
    },
]


class Command(BaseCommand):
    help = "Ingest live news articles from RSS feeds, deduplicate, and run the NLP pipeline."

    def add_arguments(self, parser):
        parser.add_argument(
            "--url",
            type=str,
            default=None,
            help="Optional custom RSS feed URL to ingest.",
        )
        parser.add_argument(
            "--sync",
            action="store_true",
            help="Force synchronous NLP processing without Celery queue.",
        )

    def handle(self, *args, **options):
        custom_url = options.get("url")
        force_sync = options.get("sync", False)

        feeds = (
            [{"name": "Custom RSS Feed", "url": custom_url}]
            if custom_url
            else DEFAULT_RSS_FEEDS
        )

        total_fetched = 0
        total_created = 0
        total_skipped = 0
        total_processed = 0
        total_failures = 0
        latest_pub = None
        errors = []

        for feed_info in feeds:
            feed_name = feed_info["name"]
            feed_url = feed_info["url"]

            self.stdout.write(self.style.NOTICE(f"\n--- Fetching RSS Feed: {feed_name} ---"))
            self.stdout.write(f"URL: {feed_url}")

            source, _ = Source.objects.get_or_create(
                name=feed_name,
                defaults={
                    "source_type": Source.SourceType.RSS,
                    "base_url": feed_url,
                    "is_active": True,
                    "config": {"feed_url": feed_url},
                },
            )

            try:
                entries = self._fetch_entries(feed_url)
            except Exception as exc:
                total_failures += 1
                errors.append(f"{feed_name}: {exc}")
                continue
            if not entries:
                total_failures += 1
                errors.append(f"{feed_name}: 0 entries retrieved")
                continue

            total_fetched += len(entries)
            self.stdout.write(f"Retrieved {len(entries)} items from feed.")

            for entry in entries:
                external_id = entry.get("external_id")
                if not external_id:
                    continue

                if RawEvent.objects.filter(source=source, external_id=external_id).exists():
                    total_skipped += 1
                    continue

                pub_at = entry.get("published_at") or timezone.now()
                if pub_at.tzinfo is None:
                    pub_at = pub_at.replace(tzinfo=dt_timezone.utc)
                else:
                    pub_at = pub_at.astimezone(dt_timezone.utc)
                if latest_pub is None or pub_at > latest_pub:
                    latest_pub = pub_at

                raw_event = RawEvent.objects.create(
                    source=source,
                    external_id=external_id,
                    url=entry.get("url", ""),
                    title=entry.get("title", ""),
                    raw_content=entry.get("summary", ""),
                    published_at=pub_at,
                    status=RawEvent.ProcessingStatus.PENDING,
                    metadata={
                        "feed_url": feed_url,
                        "author": entry.get("author", ""),
                    },
                )
                total_created += 1

                # Trigger NLP Enrichment Pipeline
                processed = self._trigger_nlp(raw_event, force_sync)
                if processed:
                    total_processed += 1

        self.last_run_stats = {
            "fetched": total_fetched,
            "created": total_created,
            "duplicates": total_skipped,
            "processed": total_processed,
            "failures": total_failures,
            "error_details": "; ".join(errors)[:1000],
            "latest_published_at": latest_pub,
        }

        self.stdout.write(
            self.style.SUCCESS(
                f"\n=== RSS Ingestion Summary ==="
                f"\nCreated: {total_created}"
                f"\nSkipped (Duplicates): {total_skipped}"
                f"\nProcessed by NLP Pipeline: {total_processed}"
            )
        )

    def _fetch_entries(self, feed_url: str):
        entries = []
        if feedparser is not None:
            try:
                feed = feedparser.parse(feed_url)
                for entry in feed.entries:
                    pub_date = timezone.now()
                    if entry.get("published_parsed"):
                        pub_date = timezone.datetime(
                            *entry.published_parsed[:6],
                            tzinfo=dt_timezone.utc,
                        )
                    entries.append({
                        "external_id": entry.get("id") or entry.get("link", ""),
                        "url": entry.get("link", ""),
                        "title": entry.get("title", ""),
                        "summary": entry.get("summary", ""),
                        "published_at": pub_date,
                        "author": entry.get("author", ""),
                    })
                return entries
            except Exception as e:
                self.stdout.write(self.style.WARNING(f"feedparser parse note: {e}"))

        # Standard Library Fallback
        headers = {"User-Agent": "CureConflict-RSS-Pipeline/1.0"}
        try:
            resp = requests.get(feed_url, headers=headers, timeout=15)
            root = ET.fromstring(resp.content)
            for item in root.findall(".//item"):
                title = item.findtext("title", "")
                link = item.findtext("link", "")
                guid = item.findtext("guid", "") or link
                desc = item.findtext("description", "")
                pub_str = item.findtext("pubDate", "")
                pub_date = timezone.now()
                if pub_str:
                    try:
                        pub_date = parsedate_to_datetime(pub_str)
                        if pub_date.tzinfo is None:
                            pub_date = pub_date.replace(tzinfo=dt_timezone.utc)
                        else:
                            pub_date = pub_date.astimezone(dt_timezone.utc)
                    except Exception:
                        pass
                entries.append({
                    "external_id": guid,
                    "url": link,
                    "title": title,
                    "summary": desc,
                    "published_at": pub_date,
                    "author": item.findtext("author", "") or item.findtext("{http://purl.org/dc/elements/1.1/}creator", ""),
                })
        except Exception as e:
            self.stdout.write(self.style.ERROR(f"Error fetching feed via requests/XML: {e}"))

        return entries

    def _trigger_nlp(self, raw_event, force_sync: bool) -> bool:
        if force_sync:
            try:
                process_raw_event(raw_event.id)
                return True
            except Exception as err:
                self.stdout.write(self.style.WARNING(f"Sync NLP processing warning for #{raw_event.id}: {err}"))
                return False

        try:
            # Try queuing with Celery
            process_raw_event.delay(raw_event.id)
            return True
        except Exception:
            # Fallback to direct synchronous execution if Celery broker is unavailable
            try:
                process_raw_event(raw_event.id)
                return True
            except Exception as err:
                self.stdout.write(self.style.WARNING(f"NLP processing warning for #{raw_event.id}: {err}"))
                return False
