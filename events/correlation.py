from entities.gis_models import HistoricalBoundary


def correlate_event_with_boundaries(event) -> dict:
    """
    Phase 7E: PostGIS Territorial Correlation Engine.
    Determines which historical boundary snapshot(s) spatially contain an event's
    location_geom at or before event.start_year, excluding 'Unknown Territory'.
    """
    if not event.location_geom:
        return {
            "event_code": event.event_code,
            "event_name": event.name,
            "event_year": event.start_year,
            "coordinates": None,
            "spatial_relationship": "unavailable",
            "snapshot_used": None,
            "snapshot_difference_years": None,
            "occupying_entities": [],
            "methodology": "No geographic coordinates recorded for this event.",
            "causation_disclaimer": "Spatial overlap alone does not prove political control, participation, or causation.",
        }

    qs = (
        HistoricalBoundary.objects.filter(start_year__lte=event.start_year)
        .exclude(entity_name="Unknown Territory")
        .filter(geom__contains=event.location_geom)
        .order_by("-start_year", "entity_name")
    )

    if not qs.exists():
        return {
            "event_code": event.event_code,
            "event_name": event.name,
            "event_year": event.start_year,
            "coordinates": [round(event.location_geom.x, 4), round(event.location_geom.y, 4)],
            "spatial_relationship": "unavailable",
            "snapshot_used": None,
            "snapshot_difference_years": None,
            "occupying_entities": [],
            "methodology": "PostGIS ST_Contains (EPSG:4326) found no preceding named HistoricalBoundary containing this location.",
            "causation_disclaimer": "Spatial overlap alone does not prove political control, participation, or causation.",
        }

    best_year = qs.first().start_year
    diff = abs(event.start_year - best_year)
    same_year_rows = list(qs.filter(start_year=best_year))
    rel_type = "exact" if diff == 0 else "approximate"

    return {
        "event_code": event.event_code,
        "event_name": event.name,
        "event_year": event.start_year,
        "coordinates": [round(event.location_geom.x, 4), round(event.location_geom.y, 4)],
        "spatial_relationship": rel_type,
        "snapshot_used": {
            "id": same_year_rows[0].id,
            "entity_name": same_year_rows[0].entity_name,
            "start_year": best_year,
            "source_dataset": same_year_rows[0].source_dataset,
        },
        "snapshot_difference_years": diff,
        "occupying_entities": [
            {"id": b.id, "entity_name": b.entity_name, "iso3": b.iso3, "start_year": b.start_year}
            for b in same_year_rows
        ],
        "methodology": "PostGIS ST_Contains (EPSG:4326) against closest preceding named HistoricalBoundary snapshot <= event.start_year.",
        "causation_disclaimer": "Spatial overlap alone does not prove political control, participation, or causation.",
    }
