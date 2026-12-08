import logging
from django.conf import settings

try:
    from neo4j import GraphDatabase
except ImportError:
    GraphDatabase = None

logger = logging.getLogger(__name__)


class TemporalLineageGraph:
    """
    Neo4j Temporal Political Lineage Graph.

    Models historical polities (`HistoricalEntity`) and modern sovereign nations
    (`ModernState`) connected by directed temporal transition edges:
      - [:EVOLVED_INTO {year, event_name, transition_type}]
      - [:FRACTURED_INTO {year, event_name, territory_share}]
      - [:CONQUERED_BY {year, event_name, treaty}]
    """

    VALID_RELATIONSHIPS = frozenset({
        "EVOLVED_INTO",
        "SUCCEEDED_BY",
        "FRACTURED_INTO",
        "UNIFIED_INTO",
        "CONQUERED_BY",
        "ANNEXED_BY",
        "DISSOLVED_INTO",
        "RENAMED_AS",
    })

    def __init__(self):
        self._driver = None

    def connect(self):
        if self._driver is not None:
            return self._driver
        if GraphDatabase is None:
            logger.warning("neo4j Python driver is not installed.")
            return None
        try:
            self._driver = GraphDatabase.driver(
                settings.NEO4J_URI,
                auth=(settings.NEO4J_USER, settings.NEO4J_PASSWORD),
            )
            self._driver.verify_connectivity()
            return self._driver
        except Exception as exc:
            logger.warning("Neo4j unavailable at %s: %s", settings.NEO4J_URI, exc)
            self._driver = None
            return None

    def close(self):
        if self._driver is not None:
            self._driver.close()
            self._driver = None

    def init_constraints(self):
        """Create uniqueness constraints and temporal lookup indexes."""
        driver = self.connect()
        if not driver:
            return False

        statements = [
            "CREATE CONSTRAINT historical_entity_id IF NOT EXISTS FOR (h:HistoricalEntity) REQUIRE h.entity_id IS UNIQUE",
            "CREATE CONSTRAINT modern_state_iso3 IF NOT EXISTS FOR (m:ModernState) REQUIRE m.iso3 IS UNIQUE",
            "CREATE INDEX historical_entity_name IF NOT EXISTS FOR (h:HistoricalEntity) ON (h.name)",
            "CREATE INDEX historical_entity_years IF NOT EXISTS FOR (h:HistoricalEntity) ON (h.start_year, h.end_year)",
        ]
        with driver.session() as session:
            for stmt in statements:
                session.run(stmt)
        return True

    def upsert_historical_entity(
        self,
        *,
        entity_id: str,
        name: str,
        iso3: str,
        start_year: int,
        end_year: int | None = None,
        source_dataset: str = "historical-basemaps",
        postgis_boundary_id: int | None = None,
    ) -> bool:
        """Create or update a HistoricalEntity node linked to its PostGIS boundary row."""
        driver = self.connect()
        if not driver:
            return False

        cypher = """
        MERGE (h:HistoricalEntity {entity_id: $entity_id})
        SET h.name = $name,
            h.iso3 = $iso3,
            h.start_year = $start_year,
            h.end_year = $end_year,
            h.source_dataset = $source_dataset,
            h.postgis_boundary_id = $postgis_boundary_id,
            h.updated_at = datetime()
        """
        with driver.session() as session:
            session.run(
                cypher,
                entity_id=entity_id,
                name=name,
                iso3=iso3,
                start_year=start_year,
                end_year=end_year,
                source_dataset=source_dataset,
                postgis_boundary_id=postgis_boundary_id,
            )
        return True

    def upsert_modern_state(self, *, iso3: str, name: str, founded_year: int | None = None) -> bool:
        """Create or update a ModernState node."""
        driver = self.connect()
        if not driver:
            return False

        cypher = """
        MERGE (m:ModernState {iso3: $iso3})
        SET m.name = $name,
            m.founded_year = COALESCE($founded_year, m.founded_year),
            m.updated_at = datetime()
        """
        with driver.session() as session:
            session.run(cypher, iso3=iso3.upper(), name=name, founded_year=founded_year)
        return True

    def link_lineage(
        self,
        *,
        from_label: str,
        from_key: str,
        from_value: str,
        rel_type: str,
        to_label: str,
        to_key: str,
        to_value: str,
        year: int,
        properties: dict | None = None,
    ) -> bool:
        """
        Create a temporal lineage edge (:EVOLVED_INTO | :FRACTURED_INTO | :CONQUERED_BY)
        between HistoricalEntity and/or ModernState nodes.
        """
        if rel_type not in self.VALID_RELATIONSHIPS:
            raise ValueError(f"Unsupported relationship type: {rel_type}")
        if from_label not in {"HistoricalEntity", "ModernState"} or to_label not in {
            "HistoricalEntity",
            "ModernState",
        }:
            raise ValueError("Labels must be HistoricalEntity or ModernState")
        if from_key not in {"entity_id", "iso3"} or to_key not in {"entity_id", "iso3"}:
            raise ValueError("Keys must be entity_id or iso3")

        driver = self.connect()
        if not driver:
            return False

        props = dict(properties or {})
        props["year"] = int(year)
        props["source_entity_id"] = str(from_value)
        props["target_entity_id"] = str(to_value)
        props["relationship_type"] = rel_type
        props.setdefault("valid_period", str(year))
        props.setdefault("explanation", props.get("event_name", ""))
        props.setdefault("source_reference", "Historical Atlas Curated Lineage")
        props.setdefault("verification_status", "verified")
        props.setdefault("confidence_score", 0.95)

        cypher = f"""
        MATCH (src:{from_label} {{{from_key}: $from_value}})
        MATCH (dst:{to_label} {{{to_key}: $to_value}})
        MERGE (src)-[r:{rel_type} {{year: $year}}]->(dst)
        SET r += $props
        """
        with driver.session() as session:
            session.run(
                cypher,
                from_value=from_value,
                to_value=to_value,
                year=int(year),
                props=props,
            )
        return True

    def seed_sample_lineage(self) -> bool:
        """Seed representative historical political lineage transitions via Cypher."""
        driver = self.connect()
        if not driver:
            return False

        self.init_constraints()

        cypher = """
        // Historical Entities
        MERGE (raj:HistoricalEntity {entity_id: 'IND_RAJ_1858'})
        SET raj.name = 'British Raj', raj.iso3 = 'XBR', raj.start_year = 1858, raj.end_year = 1947

        MERGE (rus_emp:HistoricalEntity {entity_id: 'RUS_EMP_1721'})
        SET rus_emp.name = 'Russian Empire', rus_emp.iso3 = 'XRE', rus_emp.start_year = 1721, rus_emp.end_year = 1917

        MERGE (ussr:HistoricalEntity {entity_id: 'SUN_1922'})
        SET ussr.name = 'Soviet Union', ussr.iso3 = 'SUN', ussr.start_year = 1922, ussr.end_year = 1991

        MERGE (sikh:HistoricalEntity {entity_id: 'SIKH_EMP_1799'})
        SET sikh.name = 'Sikh Empire', sikh.iso3 = 'XSK', sikh.start_year = 1799, sikh.end_year = 1849

        // Modern States
        MERGE (ind:ModernState {iso3: 'IND'}) SET ind.name = 'India', ind.founded_year = 1947
        MERGE (pak:ModernState {iso3: 'PAK'}) SET pak.name = 'Pakistan', pak.founded_year = 1947
        MERGE (rus:ModernState {iso3: 'RUS'}) SET rus.name = 'Russia', rus.founded_year = 1991
        MERGE (ukr:ModernState {iso3: 'UKR'}) SET ukr.name = 'Ukraine', ukr.founded_year = 1991

        // Temporal Lineage Edges
        MERGE (sikh)-[c1:CONQUERED_BY {year: 1849}]->(raj)
        SET c1.event_name = 'Second Anglo-Sikh War', c1.treaty = 'Treaty of Lahore'

        MERGE (raj)-[e1:EVOLVED_INTO {year: 1947}]->(ind)
        SET e1.event_name = 'Indian Independence Act', e1.transition_type = 'decolonization'

        MERGE (raj)-[f1:FRACTURED_INTO {year: 1947}]->(pak)
        SET f1.event_name = 'Partition of India', f1.territory_share = 0.23

        MERGE (rus_emp)-[e2:EVOLVED_INTO {year: 1922}]->(ussr)
        SET e2.event_name = 'Treaty on the Creation of the USSR', e2.transition_type = 'revolution'

        MERGE (ussr)-[e3:EVOLVED_INTO {year: 1991}]->(rus)
        SET e3.event_name = 'Dissolution of the Soviet Union', e3.transition_type = 'successor_state'

        MERGE (ussr)-[f2:FRACTURED_INTO {year: 1991}]->(ukr)
        SET f2.event_name = 'Dissolution of the Soviet Union', f2.territory_share = 0.027
        """
        with driver.session() as session:
            session.run(cypher)
        return True

    def get_state_lineage(self, iso3: str) -> list[dict]:
        """
        Traverse up to 6 historical hops leading into a ModernState, ordered chronologically.
        """
        driver = self.connect()
        if not driver:
            return []

        rel_union = "|".join(sorted(self.VALID_RELATIONSHIPS))
        cypher = f"""
        MATCH path = (origin:HistoricalEntity)-[rels:{rel_union}*1..6]->(m:ModernState {{iso3: $iso3}})
        UNWIND rels AS r
        WITH startNode(r) AS src, r, endNode(r) AS dst
        RETURN DISTINCT
            COALESCE(src.entity_id, src.iso3) AS from_id,
            src.name AS from_name,
            type(r) AS relationship,
            r.year AS year,
            r.valid_period AS valid_period,
            r.event_name AS event_name,
            r.explanation AS explanation,
            r.source_reference AS source_reference,
            r.verification_status AS verification_status,
            r.confidence_score AS confidence_score,
            COALESCE(dst.entity_id, dst.iso3) AS to_id,
            dst.name AS to_name
        ORDER BY r.year ASC
        """
        with driver.session() as session:
            result = session.run(cypher, iso3=iso3.upper())
            return [dict(record) for record in result]

    def get_entity_lineage(self, identifier: str) -> dict:
        """
        Query direct predecessors, direct successors, and multi-hop evolution edges
        for any HistoricalEntity or ModernState matched by entity_id, iso3, or name.
        """
        empty = {"node": None, "predecessors": [], "successors": [], "timeline": []}
        driver = self.connect()
        if not driver or not identifier:
            return empty

        ident = str(identifier).strip()
        rel_union = "|".join(sorted(self.VALID_RELATIONSHIPS))

        with driver.session() as session:
            node_rec = session.run(
                """
                MATCH (n)
                WHERE (n:HistoricalEntity OR n:ModernState)
                  AND (n.entity_id = $ident OR toUpper(COALESCE(n.iso3, '')) = toUpper($ident) OR toLower(COALESCE(n.name, '')) = toLower($ident))
                RETURN COALESCE(n.entity_id, n.iso3) AS id,
                       n.name AS name,
                       n.iso3 AS iso3,
                       properties(n)['classification'] AS classification,
                       n.start_year AS start_year,
                       properties(n)['end_year'] AS end_year,
                       labels(n) AS labels
                LIMIT 1
                """,
                ident=ident,
            ).single()
            if not node_rec:
                return empty

            node_info = dict(node_rec)
            node_name = node_info["name"]

            def _fetch_edges(cypher_q):
                rows = session.run(cypher_q, ident=ident, node_name=node_name)
                return [dict(r) for r in rows]

            edge_proj = """
                COALESCE(src.entity_id, src.iso3) AS from_id,
                src.name AS from_name,
                type(r) AS relationship,
                r.year AS year,
                r.valid_period AS valid_period,
                r.event_name AS event_name,
                r.explanation AS explanation,
                r.source_reference AS source_reference,
                COALESCE(r.verification_status, 'verified') AS verification_status,
                COALESCE(r.confidence_score, 0.9) AS confidence_score,
                COALESCE(dst.entity_id, dst.iso3) AS to_id,
                dst.name AS to_name
            """

            predecessors = _fetch_edges(f"""
                MATCH (src)-[r:{rel_union}]->(dst)
                WHERE (dst.entity_id = $ident OR toLower(COALESCE(dst.name, '')) = toLower($node_name))
                RETURN DISTINCT {edge_proj}
                ORDER BY r.year ASC
            """)
            successors = _fetch_edges(f"""
                MATCH (src)-[r:{rel_union}]->(dst)
                WHERE (src.entity_id = $ident OR toLower(COALESCE(src.name, '')) = toLower($node_name))
                RETURN DISTINCT {edge_proj}
                ORDER BY r.year ASC
            """)
            timeline = _fetch_edges(f"""
                MATCH p = (a)-[rels:{rel_union}*1..4]-(b)
                WHERE (a.entity_id = $ident OR toLower(COALESCE(a.name, '')) = toLower($node_name))
                UNWIND rels AS r
                WITH startNode(r) AS src, r, endNode(r) AS dst
                RETURN DISTINCT {edge_proj}
                ORDER BY r.year ASC
            """)

            return {
                "node": node_info,
                "predecessors": predecessors,
                "successors": successors,
                "timeline": timeline,
            }

    def get_graph_counts(self) -> dict:
        """
        Return Neo4j historical lineage & core geopolitical node/relationship counts,
        strictly excluding isolated ConflictInvestigation graph namespaces
        (:Investigation, :ConflictActor, :ConflictEvent, :InvestigationSource).
        """
        driver = self.connect()
        if not driver:
            return {"nodes": 0, "relationships": 0}
        with driver.session() as session:
            n_cnt = session.run(
                "MATCH (n) WHERE n:HistoricalEntity OR n:ModernState RETURN count(n) AS c"
            ).single()["c"]
            r_cnt = session.run(
                """
                MATCH (a)-[r]->(b)
                WHERE (a:HistoricalEntity OR a:HistoricalEvent OR a:ModernState OR a:Country OR a:TechGiant)
                  AND (b:HistoricalEntity OR b:HistoricalEvent OR b:ModernState OR b:Country OR b:TechGiant)
                RETURN count(r) AS c
                """
            ).single()["c"]
            return {"nodes": int(n_cnt), "relationships": int(r_cnt)}
