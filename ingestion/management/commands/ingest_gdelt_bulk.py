import csv
import io
import tempfile
import zipfile
from datetime import datetime, timedelta, timezone as dt_timezone

import requests
from django.core.management.base import BaseCommand
from django.db import connection, transaction
from django.utils import timezone

from ingestion.models import GdeltEvent


def iter_gdelt_archive_rows(archive_url: str):
    """
    Memory-efficient generator that streams a GDELT 2.0 ZIP archive to a spooled
    temporary file (max 16 MB in RAM before spilling to disk) and yields parsed
    event tuples one row at a time without loading the CSV into memory.
    """
    with requests.get(archive_url, stream=True, timeout=60) as resp:
        resp.raise_for_status()
        with tempfile.SpooledTemporaryFile(max_size=16 * 1024 * 1024) as tmp:
            for chunk in resp.iter_content(chunk_size=65536):
                if chunk:
                    tmp.write(chunk)
            tmp.seek(0)

            with zipfile.ZipFile(tmp) as zf:
                for fname in zf.namelist():
                    if not fname.endswith(".CSV"):
                        continue
                    with zf.open(fname) as csv_bytes:
                        text_stream = io.TextIOWrapper(csv_bytes, encoding="utf-8", errors="replace")
                        reader = csv.reader(text_stream, delimiter="\t")
                        for row in reader:
                            if len(row) < 35:
                                continue

                            global_id = row[0].strip()
                            raw_date = row[1].strip()
                            if not global_id or len(raw_date) != 8:
                                continue

                            try:
                                event_date = datetime.strptime(raw_date, "%Y%m%d").date()
                            except ValueError:
                                continue

                            def _to_int(val):
                                try:
                                    return int(val) if val else None
                                except ValueError:
                                    return None

                            def _to_float(val):
                                try:
                                    return float(val) if val else None
                                except ValueError:
                                    return None

                            yield (
                                global_id[:64],
                                event_date,
                                (row[5] or "")[:16],       # actor1_code
                                (row[6] or "")[:128],      # actor1_name
                                (row[7] or "")[:8],        # actor1_country
                                (row[15] or "")[:16],      # actor2_code
                                (row[16] or "")[:128],     # actor2_name
                                (row[17] or "")[:8],       # actor2_country
                                (row[26] or "")[:16],      # cameo_code
                                _to_int(row[29]),          # quad_class
                                _to_float(row[30]),        # goldstein_score
                                _to_float(row[34]),        # avg_tone
                                (row[60] if len(row) > 60 else (row[57] if len(row) > 57 else ""))[:512],
                            )


def chunked_generator(iterable, chunk_size: int):
    """Yield lists of at most chunk_size items from any generator."""
    batch = []
    for item in iterable:
        batch.append(item)
        if len(batch) >= chunk_size:
            yield batch
            batch = []
    if batch:
        yield batch


class Command(BaseCommand):
    help = (
        "Stream and bulk-ingest 365 days of GDELT 2.0 events into the monthly "
        "partitioned PostgreSQL table using COPY FROM with constant O(1) memory."
    )

    def add_arguments(self, parser):
        parser.add_argument("--days", type=int, default=365, help="Lookback window in days (default: 365).")
        parser.add_argument("--chunk-size", type=int, default=10000, help="Rows per COPY batch (default: 10000).")
        parser.add_argument(
            "--daily-snapshot",
            action="store_true",
            default=True,
            help="Ingest one representative 15-min export per day (00:00 UTC) for fast 365-day backfill.",
        )

    def handle(self, *args, **options):
        days = options["days"]
        chunk_size = options["chunk_size"]
        daily_snapshot = options["daily_snapshot"]

        end_dt = timezone.now()
        start_dt = end_dt - timedelta(days=days)

        self.stdout.write(
            self.style.NOTICE(f"=== GDELT 365-Day Partitioned Bulk Ingestion ({start_dt.date()} to {end_dt.date()}) ===")
        )

        urls = self._get_archive_urls(start_dt, end_dt, daily_snapshot=daily_snapshot)
        self.stdout.write(f"Located {len(urls)} GDELT archive(s) to stream.")

        total_inserted = 0
        is_postgres = connection.vendor == "postgresql"

        for idx, url in enumerate(urls, start=1):
            self.stdout.write(f"[{idx}/{len(urls)}] Streaming {url.rsplit('/', 1)[-1]}...")
            try:
                row_gen = iter_gdelt_archive_rows(url)
                for batch in chunked_generator(row_gen, chunk_size):
                    if is_postgres:
                        inserted = self._copy_batch_postgres(batch)
                    else:
                        inserted = self._bulk_create_fallback(batch)
                    total_inserted += inserted
            except Exception as exc:
                self.stdout.write(self.style.WARNING(f"  Skipped archive due to error: {exc}"))

        self.stdout.write(
            self.style.SUCCESS(f"\nBulk ingestion complete! Total new GDELT rows written: {total_inserted:,}")
        )

    def _get_archive_urls(self, start_dt, end_dt, daily_snapshot=True):
        master_url = "http://data.gdeltproject.org/gdeltv2/masterfilelist.txt"
        resp = requests.get(master_url, timeout=90)
        resp.raise_for_status()

        urls = []
        seen_dates = set()
        for line in resp.text.splitlines():
            parts = line.split()
            if len(parts) < 3 or not parts[2].endswith(".export.CSV.zip"):
                continue
            url = parts[2]
            fname = url.rsplit("/", 1)[-1]
            try:
                file_dt = datetime.strptime(fname[:14], "%Y%m%d%H%M%S").replace(tzinfo=dt_timezone.utc)
            except ValueError:
                continue

            if start_dt <= file_dt <= end_dt:
                day_key = file_dt.date()
                if daily_snapshot:
                    if day_key in seen_dates:
                        continue
                    seen_dates.add(day_key)
                urls.append(url)
        return urls

    def _copy_batch_postgres(self, batch: list) -> int:
        """
        Ultra-fast PostgreSQL COPY FROM STDIN into a session TEMP table,
        followed by INSERT ... ON CONFLICT DO NOTHING into the partitioned table.
        """
        with transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    CREATE TEMP TABLE IF NOT EXISTS tmp_gdelt_stage (
                        global_event_id VARCHAR(64),
                        event_date DATE,
                        actor1_code VARCHAR(16),
                        actor1_name VARCHAR(128),
                        actor1_country VARCHAR(8),
                        actor2_code VARCHAR(16),
                        actor2_name VARCHAR(128),
                        actor2_country VARCHAR(8),
                        cameo_code VARCHAR(16),
                        quad_class SMALLINT,
                        goldstein_score DOUBLE PRECISION,
                        avg_tone DOUBLE PRECISION,
                        source_url TEXT
                    ) ON COMMIT DELETE ROWS;
                    """
                )
                # psycopg3 native binary/text row writer handles None -> NULL and escaping safely
                with cursor.copy("COPY tmp_gdelt_stage FROM STDIN") as copy:
                    for row in batch:
                        copy.write_row(row)

                cursor.execute(
                    """
                    INSERT INTO ingestion_gdelt_partitioned (
                        global_event_id, event_date, actor1_code, actor1_name, actor1_country,
                        actor2_code, actor2_name, actor2_country, cameo_code, quad_class,
                        goldstein_score, avg_tone, source_url
                    )
                    SELECT
                        global_event_id, event_date, actor1_code, actor1_name, actor1_country,
                        actor2_code, actor2_name, actor2_country, cameo_code, quad_class,
                        goldstein_score, avg_tone, source_url
                    FROM tmp_gdelt_stage
                    ON CONFLICT (global_event_id, event_date) DO NOTHING;
                    """
                )
                return cursor.rowcount

    def _bulk_create_fallback(self, batch: list) -> int:
        objs = [
            GdeltEvent(
                global_event_id=r[0],
                event_date=r[1],
                actor1_code=r[2],
                actor1_name=r[3],
                actor1_country=r[4],
                actor2_code=r[5],
                actor2_name=r[6],
                actor2_country=r[7],
                cameo_code=r[8],
                quad_class=r[9],
                goldstein_score=r[10],
                avg_tone=r[11],
                source_url=r[12],
            )
            for r in batch
        ]
        created = GdeltEvent.objects.bulk_create(objs, batch_size=2000, ignore_conflicts=True)
        return len(created)
