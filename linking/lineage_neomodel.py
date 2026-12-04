"""
Neo4j Temporal Political Lineage Ontology using `neomodel`.

Models HistoricalEntity and ModernState nodes connected by:
  - [:EVOLVED_INTO {year, event_name, transition_type}]
  - [:FRACTURED_INTO {year, event_name, territory_share}]
  - [:ANNEXED {year, event_name, treaty}]
"""

from urllib.parse import urlparse
from django.conf import settings
from neomodel import (
    FloatProperty,
    IntegerProperty,
    RelationshipTo,
    StringProperty,
    StructuredNode,
    StructuredRel,
    config as neomodel_config,
)


def configure_neomodel() -> str:
    """Bind neomodel's DATABASE_URL to Django's Neo4j settings."""
    parsed = urlparse(settings.NEO4J_URI)
    scheme = parsed.scheme or "bolt"
    host = parsed.hostname or "localhost"
    port = parsed.port or 7687
    url = f"{scheme}://{settings.NEO4J_USER}:{settings.NEO4J_PASSWORD}@{host}:{port}"
    neomodel_config.DATABASE_URL = url
    return url


class TemporalLineageRel(StructuredRel):
    """Base relationship carrying the year a geopolitical transition occurred."""

    year = IntegerProperty(required=True, index=True)
    event_name = StringProperty()


class EvolvedIntoRel(TemporalLineageRel):
    """Direct state succession / constitutional evolution (e.g. Russian Empire -> USSR)."""

    transition_type = StringProperty(default="succession")


class FracturedIntoRel(TemporalLineageRel):
    """Partition or dissolution into successor polities (e.g. USSR -> Ukraine)."""

    territory_share = FloatProperty()


class AnnexedRel(TemporalLineageRel):
    """Territorial annexation or absorption (e.g. Kingdom of Poland -> Russian Empire)."""

    treaty = StringProperty()


class ModernState(StructuredNode):
    """Contemporary sovereign nation-state anchored by ISO3 code."""

    iso3 = StringProperty(unique_index=True, required=True)
    name = StringProperty(required=True, index=True)
    founded_year = IntegerProperty()


class HistoricalEntity(StructuredNode):
    """
    Historical polity, empire, or predecessor state (1816–present)
    linked to its PostGIS HistoricalBoundary record and temporal lineage edges.
    """

    entity_id = StringProperty(unique_index=True, required=True)
    name = StringProperty(required=True, index=True)
    iso3 = StringProperty(index=True)
    cow_code = IntegerProperty(index=True)
    start_year = IntegerProperty(required=True, index=True)
    end_year = IntegerProperty(index=True)
    source_dataset = StringProperty(default="cshapes-2.0")
    postgis_boundary_id = IntegerProperty(index=True)

    # Directed temporal lineage relationships (can target another HistoricalEntity or ModernState)
    evolved_into_historical = RelationshipTo(
        "HistoricalEntity", "EVOLVED_INTO", model=EvolvedIntoRel
    )
    evolved_into_modern = RelationshipTo(
        ModernState, "EVOLVED_INTO", model=EvolvedIntoRel
    )

    fractured_into_historical = RelationshipTo(
        "HistoricalEntity", "FRACTURED_INTO", model=FracturedIntoRel
    )
    fractured_into_modern = RelationshipTo(
        ModernState, "FRACTURED_INTO", model=FracturedIntoRel
    )

    annexed_historical = RelationshipTo(
        "HistoricalEntity", "ANNEXED", model=AnnexedRel
    )
    annexed_modern = RelationshipTo(
        ModernState, "ANNEXED", model=AnnexedRel
    )
