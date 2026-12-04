import json
import re
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from linking.lineage_graph import TemporalLineageGraph


YEAR_PATTERN = re.compile(r"(?:^|[_-])(bc)?(\d{1,4})(?:$|[_-])", re.IGNORECASE)


def _extract_year_from_filename(path: Path) -> int | None:
    match = YEAR_PATTERN.search(path.stem)
    if not match:
        return None
    year = int(match.group(2))
    return -year if match.group(1) else year


def _extract_feature_metadata(props: dict, fallback_year: int | None, default_end_year: int | None):
    name = (
        props.get("NAME")
        or props.get("ADMIN")
        or props.get("CNTRY_NAME")
        or props.get("SUBJECTO")
        or props.get("name")
        or props.get("entity_name")
        or "Unknown Territory"
    )
    name = str(name).strip()[:160]

    raw_iso = (
        props.get("ISO_A3")
        or props.get("ISO3")
        or props.get("iso3")
        or props.get("ABBREVN")
        or ""
    )
    iso3 = str(raw_iso).strip().upper()[:16]
    if not iso3 or iso3 == "-99":
        # Deterministic fallback code for historical empires lacking modern ISO3
        slug = re.sub(r"[^A-Z0-9]+", "", name.upper())[:8] or "HIST"
        iso3 = f"X_{slug}"[:16]

    cow_raw = props.get("GWCODE") or props.get("COWCODE") or props.get("cow_code")
    cow_code = int(cow_raw) if isinstance(cow_raw, (int, float)) or (isinstance(cow_raw, str) and cow_raw.isdigit()) else None

    start_year = props.get("start_year") or props.get("GWSYEAR") or fallback_year
    if start_year is None:
        raise ValueError(f"Could not determine start_year for feature '{name}'")
    start_year = int(start_year)

    end_year = props.get("end_year") or props.get("GWEYEAR") or default_end_year
    end_year = int(end_year) if end_year is not None else None

    return {
        "entity_name": name,
        "iso3": iso3,
        "cow_code": cow_code,
        "start_year": start_year,
        "end_year": end_year,
    }


def _strip_z_coords(coords):
    """Recursively strip Z/M dimensions so coordinates are strictly 2D [lon, lat]."""
    if isinstance(coords, (list, tuple)):
        if coords and isinstance(coords[0], (int, float)):
            return [coords[0], coords[1]]
        return [_strip_z_coords(c) for c in coords]
    return coords


def _strip_z_from_geometry(geometry_dict: dict) -> dict:
    cleaned = dict(geometry_dict)
    if "coordinates" in cleaned and cleaned["coordinates"] is not None:
        cleaned["coordinates"] = _strip_z_coords(cleaned["coordinates"])
    if "geometries" in cleaned and isinstance(cleaned["geometries"], list):
        cleaned["geometries"] = [_strip_z_from_geometry(g) for g in cleaned["geometries"]]
    return cleaned


def _to_multipolygon(geometry_dict: dict):
    from django.contrib.gis.geos import GEOSGeometry, GeometryCollection, MultiPolygon, Polygon

    geom_2d_dict = _strip_z_from_geometry(geometry_dict)
    geom = GEOSGeometry(json.dumps(geom_2d_dict), srid=4326)
    if isinstance(geom, Polygon):
        return MultiPolygon(geom, srid=4326)
    if isinstance(geom, MultiPolygon):
        return geom
    if isinstance(geom, GeometryCollection):
        polys = []
        for g in geom:
            if isinstance(g, Polygon):
                polys.append(g)
            elif isinstance(g, MultiPolygon):
                polys.extend(list(g))
        if polys:
            return MultiPolygon(polys, srid=4326)
    raise ValueError(f"Unsupported geometry type '{geom.geom_type}'; expected Polygon or MultiPolygon.")


class Command(BaseCommand):
    help = (
        "Ingest a directory of historical GeoJSON files (e.g. world_1914.geojson, world_1945.geojson) "
        "into PostGIS (HistoricalBoundary) and Neo4j (HistoricalEntity)."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--dir",
            required=True,
            help="Path to the local directory containing historical .geojson files.",
        )
        parser.add_argument(
            "--dataset",
            default="historical-basemaps",
            help="Source dataset label stored on PostGIS & Neo4j records.",
        )
        parser.add_argument(
            "--default-end-year",
            type=int,
            default=None,
            help="Optional fallback valid_end_year when features lack GWEYEAR/end_year.",
        )
        parser.add_argument(
            "--skip-neo4j",
            action="store_true",
            help="Ingest into PostGIS only without writing HistoricalEntity nodes to Neo4j.",
        )

    def handle(self, *args, **options):
        try:
            from entities.gis_models import HistoricalBoundary
        except Exception as exc:
            raise CommandError(
                f"PostGIS/GDAL is not configured in this environment ({exc}). "
                "Run inside the PostGIS-enabled Docker container or set USE_POSTGIS=True with GDAL installed."
            )

        geojson_dir = Path(options["dir"])
        if not geojson_dir.is_dir():
            raise CommandError(f"Directory does not exist: {geojson_dir}")

        files = sorted(list(geojson_dir.glob("*.geojson")) + list(geojson_dir.glob("*.json")))
        if not files:
            raise CommandError(f"No .geojson or .json files found in {geojson_dir}")

        dataset = options["dataset"]
        default_end_year = options["default_end_year"]
        skip_neo4j = options["skip_neo4j"]

        use_neomodel = False
        graph = None
        if not skip_neo4j:
            try:
                from linking.lineage_neomodel import HistoricalEntity, configure_neomodel

                configure_neomodel()
                # Probe connectivity via HistoricalEntity label query
                HistoricalEntity.nodes.first_or_none()
                use_neomodel = True
            except Exception:
                graph = TemporalLineageGraph()
                if graph.connect():
                    graph.init_constraints()
                else:
                    self.stdout.write(self.style.WARNING("Neo4j unavailable; continuing with PostGIS ingestion only."))
                    graph = None

        total_saved = 0
        total_skipped = 0

        try:
            for file_path in files:
                fallback_year = _extract_year_from_filename(file_path)
                self.stdout.write(f"Processing {file_path.name} (detected year: {fallback_year or 'from properties'})...")

                with file_path.open("r", encoding="utf-8") as fh:
                    payload = json.load(fh)

                features = payload.get("features") or []
                file_saved = 0

                with transaction.atomic():
                    for feature in features:
                        geom_dict = feature.get("geometry")
                        if not geom_dict:
                            total_skipped += 1
                            continue

                        geom_type = (geom_dict.get("type") or "").lower()
                        if geom_type not in {"polygon", "multipolygon", "geometrycollection"}:
                            total_skipped += 1
                            continue

                        try:
                            meta = _extract_feature_metadata(
                                feature.get("properties") or {},
                                fallback_year=fallback_year,
                                default_end_year=default_end_year,
                            )
                            mpoly = _to_multipolygon(geom_dict)
                        except Exception as exc:
                            total_skipped += 1
                            self.stderr.write(f"  Skipped feature in {file_path.name}: {exc}")
                            continue

                        boundary, _ = HistoricalBoundary.objects.update_or_create(
                            entity_name=meta["entity_name"],
                            start_year=meta["start_year"],
                            source_dataset=dataset,
                            defaults={
                                "iso3": meta["iso3"],
                                "cow_code": meta["cow_code"],
                                "end_year": meta["end_year"],
                                "geom": mpoly,
                            },
                        )
                        file_saved += 1
                        total_saved += 1

                        if use_neomodel or graph is not None:
                            slug = re.sub(r"[^A-Z0-9]+", "_", meta["entity_name"].upper()).strip("_")
                            entity_id = f"{meta['iso3']}_{meta['start_year']}_{slug[:24]}"
                            if use_neomodel:
                                HistoricalEntity.create_or_update(
                                    {
                                        "entity_id": entity_id,
                                        "name": meta["entity_name"],
                                        "iso3": meta["iso3"],
                                        "cow_code": meta["cow_code"],
                                        "start_year": meta["start_year"],
                                        "end_year": meta["end_year"],
                                        "source_dataset": dataset,
                                        "postgis_boundary_id": boundary.id,
                                    }
                                )
                            else:
                                graph.upsert_historical_entity(
                                    entity_id=entity_id,
                                    name=meta["entity_name"],
                                    iso3=meta["iso3"],
                                    start_year=meta["start_year"],
                                    end_year=meta["end_year"],
                                    source_dataset=dataset,
                                    postgis_boundary_id=boundary.id,
                                )

                self.stdout.write(self.style.SUCCESS(f"  Saved {file_saved} historical boundaries from {file_path.name}."))
        finally:
            if graph is not None:
                graph.close()

        self.stdout.write(
            self.style.SUCCESS(
                f"Historical boundary ingestion complete: {total_saved} saved, {total_skipped} skipped."
            )
        )
