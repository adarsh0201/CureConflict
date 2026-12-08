import csv
import io
import zipfile
from datetime import datetime, timezone as dt_timezone, timedelta

import requests
from django.core.management.base import BaseCommand
from django.utils import timezone

from ingestion.models import Source, RawEvent
from events.tasks import process_raw_event


class Command(BaseCommand):
    help = "Ingest live conflict events from GDELT 2.0, deduplicate, and run the NLP pipeline."

    def add_arguments(self, parser):
        parser.add_argument(
            "--latest",
            action="store_true",
            default=True,
            help="Ingest the most recent 15-minute GDELT 2.0 update file (default: True).",
        )
        parser.add_argument(
            "--days",
            type=int,
            default=0,
            help="Number of historical days to ingest from master archive (if > 0).",
        )
        parser.add_argument(
            "--max-events",
            type=int,
            default=100,
            help="Maximum number of GDELT events to ingest per run (default: 100).",
        )
        parser.add_argument(
            "--sync",
            action="store_true",
            help="Force synchronous NLP processing without Celery queue.",
        )

    def handle(self, *args, **options):
        days = options.get("days", 0)
        max_events = options.get("max_events", 100)
        force_sync = options.get("sync", False)

        self.stdout.write(self.style.NOTICE("=== Starting GDELT 2.0 Ingestion Pipeline ==="))

        source, _ = Source.objects.get_or_create(
            name="GDELT 2.0 Events",
            defaults={
                "source_type": Source.SourceType.GDELT,
                "base_url": "http://data.gdeltproject.org/gdeltv2/",
                "is_active": True,
                "config": {"format": "tab-delimited-v2"},
            },
        )

        event_urls = []

        if days > 0:
            # Query historical archives from master file list
            event_urls = self._fetch_master_archives(days)
        else:
            # Fetch latest 15-minute update (fastest, lightweight)
            event_urls = self._fetch_latest_update()

        if not event_urls:
            self.stdout.write(self.style.WARNING("No GDELT export archives located."))
            self.last_run_stats = {
                "fetched": 0,
                "created": 0,
                "duplicates": 0,
                "processed": 0,
                "failures": 1,
                "error_details": "Could not fetch GDELT export archive list.",
                "latest_published_at": None,
            }
            return

        total_fetched = 0
        total_created = 0
        total_skipped = 0
        total_processed = 0
        total_failures = 0
        latest_pub = None
        errors = []

        for archive_url in event_urls:
            if total_created >= max_events:
                break

            self.stdout.write(f"Downloading GDELT batch: {archive_url}")
            try:
                resp = requests.get(archive_url, timeout=45)
                resp.raise_for_status()

                with zipfile.ZipFile(io.BytesIO(resp.content)) as zf:
                    for fname in zf.namelist():
                        if not fname.endswith(".CSV"):
                            continue

                        with zf.open(fname) as csv_file:
                            reader = csv.reader(
                                io.TextIOWrapper(csv_file, encoding="utf-8", errors="replace"),
                                delimiter="\t",
                            )

                            for row in reader:
                                if len(row) < 31:
                                    continue

                                if total_created >= max_events:
                                    break

                                global_event_id = row[0].strip()
                                if not global_event_id:
                                    continue

                                if RawEvent.objects.filter(source=source, external_id=global_event_id).exists():
                                    total_skipped += 1
                                    continue

                                # Extract GDELT 2.0 fields (61 tab-delimited columns, 0-indexed 0..60)
                                # row[1]: Date (YYYYMMDD)
                                # row[6]: Actor1Name, row[7]: Actor1CountryCode
                                # row[16]: Actor2Name, row[17]: Actor2CountryCode
                                # row[26]: EventCode (CAMEO)
                                # row[30]: GoldsteinScale (-10.0 to +10.0)
                                # row[52]: ActionGeo_FullName, row[53]: ActionGeo_CountryCode
                                # row[60]: SOURCEURL (GDELT 2.0); row[57] fallback for GDELT 1.0
                                raw_date = row[1]
                                actor1 = row[6].strip() if len(row) > 6 else ""
                                actor1_country = row[7].strip() if len(row) > 7 else ""
                                actor2 = row[16].strip() if len(row) > 16 else ""
                                actor2_country = row[17].strip() if len(row) > 17 else ""
                                cameo_code = row[26].strip() if len(row) > 26 else ""
                                action_geo = row[52].strip() if len(row) > 52 else ""
                                action_geo_country = row[53].strip() if len(row) > 53 else ""

                                goldstein = None
                                try:
                                    goldstein = float(row[30]) if len(row) > 30 and row[30] else None
                                except ValueError:
                                    goldstein = None

                                source_url = ""
                                for col_idx in (60, 57, 53):
                                    if len(row) > col_idx:
                                        candidate = row[col_idx].strip()
                                        if candidate.startswith(("http://", "https://")):
                                            source_url = candidate
                                            break

                                try:
                                    event_date = datetime.strptime(raw_date, "%Y%m%d").replace(tzinfo=dt_timezone.utc)
                                except Exception:
                                    event_date = timezone.now()

                                # Synthesize descriptive structured-event text for NLP
                                if actor1 and actor2:
                                    title = f"Bilateral event between {actor1} and {actor2} [CAMEO: {cameo_code}]"
                                    content = f"Recorded international event involving {actor1} and {actor2}. CAMEO taxonomy classification: {cameo_code}. Goldstein score: {goldstein}."
                                elif actor1:
                                    title = f"Geopolitical event involving {actor1} [CAMEO: {cameo_code}]"
                                    content = f"Event involving primary actor {actor1}. CAMEO taxonomy classification: {cameo_code}. Goldstein score: {goldstein}."
                                elif actor2:
                                    title = f"Geopolitical event involving {actor2} [CAMEO: {cameo_code}]"
                                    content = f"Event involving secondary actor {actor2}. CAMEO taxonomy classification: {cameo_code}. Goldstein score: {goldstein}."
                                else:
                                    title = f"GDELT Geopolitical Event #{global_event_id} [CAMEO: {cameo_code}]"
                                    content = f"CAMEO classification: {cameo_code}. Goldstein score: {goldstein}."

                                raw_event = RawEvent.objects.create(
                                    source=source,
                                    external_id=global_event_id,
                                    url=source_url,
                                    title=title,
                                    raw_content=content,
                                    published_at=event_date,
                                    status=RawEvent.ProcessingStatus.PENDING,
                                    metadata={
                                        "event_code": cameo_code,
                                        "goldstein_score": goldstein,
                                        "actor1": actor1,
                                        "actor1_country": actor1_country,
                                        "actor2": actor2,
                                        "actor2_country": actor2_country,
                                        "action_geo": action_geo,
                                        "action_geo_country": action_geo_country,
                                        "source_url": source_url,
                                    },
                                )
                                total_created += 1

                                # Trigger NLP Pipeline
                                if self._trigger_nlp(raw_event, force_sync):
                                    total_processed += 1

            except Exception as e:
                total_failures += 1
                errors.append(str(e))
                self.stdout.write(self.style.ERROR(f"Batch processing error: {e}"))

        self.last_run_stats = {
            "fetched": total_fetched or (total_created + total_skipped),
            "created": total_created,
            "duplicates": total_skipped,
            "processed": total_processed,
            "failures": total_failures,
            "error_details": "; ".join(errors)[:1000],
            "latest_published_at": latest_pub,
        }

        self.stdout.write(
            self.style.SUCCESS(
                f"\n=== GDELT Ingestion Summary ==="
                f"\nCreated: {total_created}"
                f"\nSkipped (Duplicates): {total_skipped}"
                f"\nProcessed by NLP Pipeline: {total_processed}"
            )
        )

    def _fetch_latest_update(self):
        last_update_url = "http://data.gdeltproject.org/gdeltv2/lastupdate.txt"
        try:
            resp = requests.get(last_update_url, timeout=20)
            resp.raise_for_status()
            urls = []
            for line in resp.text.strip().splitlines():
                parts = line.split()
                if len(parts) >= 3 and parts[2].endswith(".export.CSV.zip"):
                    urls.append(parts[2])
            return urls
        except Exception as e:
            self.stdout.write(self.style.WARNING(f"Could not reach lastupdate.txt ({e})."))
            return []

    def _fetch_master_archives(self, days: int):
        master_url = "http://data.gdeltproject.org/gdeltv2/masterfilelist.txt"
        end_date = timezone.now()
        start_date = end_date - timedelta(days=days)
        try:
            resp = requests.get(master_url, timeout=60)
            resp.raise_for_status()
            urls = []
            for line in resp.text.strip().splitlines():
                parts = line.split()
                if len(parts) >= 3 and parts[2].endswith(".export.CSV.zip"):
                    url = parts[2]
                    filename = url.rsplit("/", 1)[-1]
                    try:
                        file_dt = datetime.strptime(filename[:14], "%Y%m%d%H%M%S").replace(tzinfo=dt_timezone.utc)
                        if start_date <= file_dt <= end_date:
                            urls.append(url)
                    except ValueError:
                        continue
            return urls
        except Exception as e:
            self.stdout.write(self.style.ERROR(f"Failed to fetch masterfilelist: {e}"))
            return []

    def _trigger_nlp(self, raw_event, force_sync: bool) -> bool:
        if force_sync:
            try:
                process_raw_event(raw_event.id)
                return True
            except Exception as e:
                return False

        try:
            process_raw_event.delay(raw_event.id)
            return True
        except Exception:
            try:
                process_raw_event(raw_event.id)
                return True
            except Exception:
                return False
