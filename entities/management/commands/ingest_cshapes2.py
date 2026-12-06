from __future__ import annotations

import datetime
import hashlib
import json
from pathlib import Path

from django.contrib.gis.geos import GEOSGeometry, MultiPolygon, Polygon
from django.core.management.base import BaseCommand
from django.db import connection, transaction
from django.utils import timezone

from entities.gis_models import CShapes2Feature, CShapesCanonicalCrosswalk
from entities.models import CanonicalHistoricalEntity, HistoricalSource


DEFAULT_GEOJSON_PATH = Path("/app/data/historical_geojson/CShapes_2.0.geojson")

# Explicit, evidence-based candidate crosswalk rules (review_status='pending_review'; never auto-assigned)
CANDIDATE_RULES = [
    # (gwcode, canonical_id, classification, rationale)
    (365, "ENT_RUSSIAN_EMPIRE", "ambiguous", "GW:365 'Russia (Soviet Union)' spans 1886–2019 across Imperial Russia (1886–1917), USSR (1922–1991), and Russian Federation (1991–2019); requires date-bounded disambiguation."),
    (365, "ENT_SOVIET_UNION", "ambiguous", "GW:365 'Russia (Soviet Union)' spans 1886–2019; overlaps ENT_SOVIET_UNION (1922–1991) only within 1922–1991 interval."),
    (365, "ENT_RUSSIA", "ambiguous", "GW:365 'Russia (Soviet Union)' spans 1886–2019; overlaps ENT_RUSSIA (1991–present) only from 1991-12-21 onward."),
    (640, "ENT_OTTOMAN_EMPIRE", "ambiguous", "GW:640 'Turkey (Ottoman Empire)' spans 1886–2019; overlaps ENT_OTTOMAN_EMPIRE (1299–1922) prior to 1922/1923."),
    (640, "ENT_OTTOMAN_SULTANATE", "ambiguous", "GW:640 'Turkey (Ottoman Empire)' overlaps ENT_OTTOMAN_SULTANATE (1920–1922) within 1920–1922."),
    (640, "ENT_TURKEY", "ambiguous", "GW:640 'Turkey (Ottoman Empire)' spans 1886–2019; corresponds to ENT_TURKEY (1923–present) from 1923-10-14 onward."),
    (220, "ENT_FRANCE", "exact", "GW:220 'France' (1886–2019) matches ENT_FRANCE within CShapes coverage."),
    (200, "ENT_UNITED_KINGDOM", "exact", "GW:200 'United Kingdom' (1886–2019) matches ENT_UNITED_KINGDOM within CShapes coverage."),
    (230, "ENT_SPAIN", "exact", "GW:230 'Spain' (1886–2019) matches ENT_SPAIN within CShapes coverage."),
    (235, "ENT_PORTUGAL", "exact", "GW:235 'Portugal' (1886–2019) matches ENT_PORTUGAL within CShapes coverage."),
    (530, "ENT_ETHIOPIA", "plausible", "GW:530 'Ethiopia' matches ENT_ETHIOPIA (1270–present), subject to 1936–1941 Italian occupation interval."),
    (750, "ENT_INDIA", "plausible", "GW:750 'India' starts 1947-08-15 (Dominion period 1947–1950 + Republic 1950–2019); requires Dominion vs Republic disambiguation."),
    (750, "ENT_DOMINION_OF_INDIA", "plausible", "GW:750 'India' 1947-08-15 to 1950-01-25 corresponds temporally to ENT_DOMINION_OF_INDIA (1947–1950)."),
    (770, "ENT_PAKISTAN", "plausible", "GW:770 'Pakistan' starts 1947-08-15 (Dominion 1947–1956 + Islamic Republic 1956–2019); requires Dominion vs Republic disambiguation."),
    (770, "ENT_DOMINION_OF_PAKISTAN", "plausible", "GW:770 'Pakistan' 1947-08-15 to 1956-03-22 corresponds temporally to ENT_DOMINION_OF_PAKISTAN (1947–1956)."),
    (300, "ENT_AUSTRIA_HUNGARY", "exact", "GW:300 'Austria-Hungary' (1886–1918) matches ENT_AUSTRIA_HUNGARY (1867–1918) within 1886–1918."),
    (255, "ENT_GERMAN_EMPIRE", "ambiguous", "GW:255 'Germany (Prussia)' spans 1886–1945 (German Empire 1886–1918, Weimar 1918–1933, Nazi Germany 1933–1945)."),
    (260, "ENT_WEST_GERMANY", "ambiguous", "GW:260 'German Federal Republic' spans 1949–2019 (West Germany 1949–1990 + reunified Germany 1990–2019)."),
    (265, "ENT_EAST_GERMANY", "exact", "GW:265 'German Democratic Republic' (1949–1990) matches ENT_EAST_GERMANY (1949–1990)."),
    (315, "ENT_CZECHOSLOVAKIA", "exact", "GW:315 'Czechoslovakia' (1918–1992) matches ENT_CZECHOSLOVAKIA (1918–1992)."),
    (316, "ENT_CZECH_REPUBLIC", "exact", "GW:316 'Czech Republic' (1993–2019) matches ENT_CZECH_REPUBLIC (1993–present)."),
    (317, "ENT_SLOVAKIA", "exact", "GW:317 'Slovakia' (1993–2019) matches ENT_SLOVAKIA (1993–present)."),
    (710, "ENT_QING_DYNASTY", "ambiguous", "GW:710 'China' spans 1886–2019 across Qing Dynasty (to 1912), Republic of China, and PRC."),
    (630, "ENT_PERSIA", "ambiguous", "GW:630 'Iran (Persia)' spans 1886–2019; overlaps provisional ENT_PERSIA (400–1914)."),
]


class Command(BaseCommand):
    help = "Phase 8.5A: Idempotently ingest CShapes 2.0 GeoJSON into isolated CShapes2Feature staging table and populate candidate crosswalk."

    def add_arguments(self, parser):
        parser.add_argument(
            "--path",
            default=str(DEFAULT_GEOJSON_PATH),
            help="Path to CShapes 2.0 GeoJSON file.",
        )

    def handle(self, *args, **options):
        geojson_path = Path(options["path"])
        if not geojson_path.exists():
            raise FileNotFoundError(f"CShapes 2.0 GeoJSON not found at {geojson_path}")

        raw_bytes = geojson_path.read_bytes()
        checksum = hashlib.sha256(raw_bytes).hexdigest()
        payload = json.loads(raw_bytes.decode("utf-8"))
        features = payload.get("features", [])
        src_obj = HistoricalSource.objects.filter(dataset_key="cshapes-2.0").first()
        retrieved_at = timezone.now()

        created_cnt = 0
        updated_cnt = 0
        seen_ids: dict[str, int] = {}

        with transaction.atomic():
            for idx, ft in enumerate(features):
                props = ft.get("properties") or {}
                gwcode = int(props["gwcode"])
                cntry_name = str(props.get("cntry_name") or "").strip()
                s_date = datetime.date(int(props["gwsyear"]), int(props["gwsmonth"]), int(props["gwsday"]))
                e_date = datetime.date(int(props["gweyear"]), int(props["gwemonth"]), int(props["gweday"]))

                base_id = f"gw:{gwcode}:{s_date.isoformat()}:{e_date.isoformat()}"
                seq = seen_ids.get(base_id, 0)
                seen_ids[base_id] = seq + 1
                feature_id = f"{base_id}:{seq}"

                geos = GEOSGeometry(json.dumps(ft["geometry"]), srid=4326)
                if isinstance(geos, Polygon):
                    mp = MultiPolygon(geos, srid=4326)
                elif isinstance(geos, MultiPolygon):
                    mp = geos
                else:
                    raise ValueError(f"Unsupported geometry type {geos.geom_type} on {feature_id}")

                is_empty = mp.empty
                is_valid = bool(mp.valid)
                valid_reason = "" if is_valid else str(mp.valid_reason)[:250]

                # Preserve explicit political status if provided; otherwise record Gleditsch-Ward independent state
                raw_status = props.get("status")
                pol_status = str(raw_status).strip().lower() if raw_status else "independent_gw_state"

                _, created = CShapes2Feature.objects.update_or_create(
                    source_feature_id=feature_id,
                    defaults={
                        "dataset_version": "CShapes-2.0",
                        "coding_system": "gleditsch-ward",
                        "gwcode": gwcode,
                        "cowcode": props.get("cowcode"),
                        "cntry_name": cntry_name,
                        "start_date": s_date,
                        "end_date": e_date,
                        "political_status": pol_status,
                        "owner": props.get("owner"),
                        "capname": str(props.get("capname") or ""),
                        "caplong": props.get("caplong"),
                        "caplat": props.get("caplat"),
                        "area_source": props.get("area"),
                        "btype": props.get("btype"),
                        "source_crs": "EPSG:4326",
                        "storage_crs": "EPSG:4326",
                        "geom": mp,
                        "geom_is_valid": is_valid,
                        "geom_valid_reason": valid_reason,
                        "geom_is_empty": is_empty,
                        "raw_properties": props,
                        "source": src_obj,
                        "source_checksum": checksum,
                        "retrieved_at": retrieved_at,
                    },
                )
                if created:
                    created_cnt += 1
                else:
                    updated_cnt += 1

        # Compute reproducible EPSG:6933 area and zero-area flags in PostGIS (never modifying geometry)
        with connection.cursor() as cur:
            cur.execute(
                """
                UPDATE entities_cshapes2feature
                SET area_computed_km2 = ROUND((ST_Area(ST_Transform(geom, 6933)) / 1000000.0)::numeric, 2)::double precision,
                    geom_is_zero_area = (ST_Area(ST_Transform(geom, 6933)) <= 0.0)
                """
            )

        # Populate isolated candidate crosswalk review layer (never auto-assigns canonical entities or aliases)
        gw_spans: dict[int, dict] = {}
        for row in CShapes2Feature.objects.values(
            "gwcode", "cntry_name", "political_status", "start_date", "end_date"
        ):
            gw = row["gwcode"]
            if gw not in gw_spans:
                gw_spans[gw] = {
                    "name": row["cntry_name"],
                    "status": row["political_status"],
                    "start": row["start_date"],
                    "end": row["end_date"],
                }
            else:
                if row["start_date"] < gw_spans[gw]["start"]:
                    gw_spans[gw]["start"] = row["start_date"]
                if row["end_date"] > gw_spans[gw]["end"]:
                    gw_spans[gw]["end"] = row["end_date"]

        canon_by_id = {c.canonical_id: c for c in CanonicalHistoricalEntity.objects.all()}
        cw_created = 0
        matched_gws = set()

        with transaction.atomic():
            for gwcode, cid, m_cls, rationale in CANDIDATE_RULES:
                span = gw_spans.get(gwcode)
                ent = canon_by_id.get(cid)
                if not span or not ent:
                    continue
                matched_gws.add(gwcode)
                ent_s = ent.start_year if ent.start_year is not None else -9999
                ent_e = ent.end_year if ent.end_year is not None else 9999
                temp_compat = not (span["end"].year < ent_s or span["start"].year > ent_e)
                status_compat = span["status"] in ("independent", "independent_gw_state")

                _, created = CShapesCanonicalCrosswalk.objects.update_or_create(
                    cshapes_gwcode=gwcode,
                    cshapes_name=span["name"],
                    candidate_entity=ent,
                    defaults={
                        "cshapes_status": span["status"],
                        "cshapes_start_date": span["start"],
                        "cshapes_end_date": span["end"],
                        "match_classification": m_cls,
                        "temporal_compatible": temp_compat,
                        "political_status_compatible": status_compat,
                        "matching_rationale": rationale,
                        "evidence_source": "CShapes-2.0 (Schvitz et al. 2022, CC BY-NC-SA 4.0)",
                        "review_status": "pending_review",
                    },
                )
                if created:
                    cw_created += 1

            # Record all remaining distinct CShapes GW polities explicitly as unresolved candidates
            for gwcode, span in gw_spans.items():
                if gwcode in matched_gws:
                    continue
                _, created = CShapesCanonicalCrosswalk.objects.update_or_create(
                    cshapes_gwcode=gwcode,
                    cshapes_name=span["name"],
                    candidate_entity=None,
                    defaults={
                        "cshapes_status": span["status"],
                        "cshapes_start_date": span["start"],
                        "cshapes_end_date": span["end"],
                        "match_classification": "unresolved",
                        "temporal_compatible": False,
                        "political_status_compatible": span["status"] in ("independent", "independent_gw_state"),
                        "matching_rationale": "No corresponding CureConflict CanonicalHistoricalEntity currently registered; retained as unresolved.",
                        "evidence_source": "CShapes-2.0 (Schvitz et al. 2022, CC BY-NC-SA 4.0)",
                        "review_status": "unresolved",
                    },
                )
                if created:
                    cw_created += 1

        self.stdout.write(
            self.style.SUCCESS(
                f"CShapes 2.0 ingested: {CShapes2Feature.objects.count()} features "
                f"({created_cnt} new, {updated_cnt} updated), SHA256={checksum[:16]}...; "
                f"Crosswalk candidates: {CShapesCanonicalCrosswalk.objects.count()} ({cw_created} new)."
            )
        )
