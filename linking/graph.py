import logging
import math
from datetime import datetime
from django.conf import settings

try:
    from neo4j import GraphDatabase
except ImportError:
    GraphDatabase = None

logger = logging.getLogger(__name__)


class Neo4jKnowledgeGraph:
    """
    Thread-safe Neo4j Knowledge Graph client running alongside PostgreSQL.
    Maps historical wars, geographic/water dependencies, and tech-giant infrastructure
    to compute structural Historical Friction Scores between nations.
    """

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
            logger.warning(f"Neo4j unavailable at {settings.NEO4J_URI}: {exc}")
            self._driver = None
            return None

    def close(self):
        if self._driver is not None:
            self._driver.close()
            self._driver = None

    def init_constraints(self):
        """Create uniqueness constraints and indexes for the geopolitical ontology."""
        driver = self.connect()
        if not driver:
            return False

        queries = [
            "CREATE CONSTRAINT country_iso3 IF NOT EXISTS FOR (c:Country) REQUIRE c.iso3 IS UNIQUE",
            "CREATE CONSTRAINT tech_giant_name IF NOT EXISTS FOR (t:TechGiant) REQUIRE t.name IS UNIQUE",
        ]
        with driver.session() as session:
            for q in queries:
                session.run(q)
        return True

    def seed_structural_ontology(self):
        """
        Seed representative historical wars, resource/water chokepoints,
        and corporate tech infrastructure relationships via Cypher MERGE.
        """
        driver = self.connect()
        if not driver:
            return False

        self.init_constraints()

        cypher_seed = """
        // 1. Sovereign Country Nodes
        MERGE (ind:Country {iso3: 'IND'}) SET ind.name = 'India', ind.region = 'South Asia'
        MERGE (pak:Country {iso3: 'PAK'}) SET pak.name = 'Pakistan', pak.region = 'South Asia'
        MERGE (chn:Country {iso3: 'CHN'}) SET chn.name = 'China', chn.region = 'East Asia'
        MERGE (rus:Country {iso3: 'RUS'}) SET rus.name = 'Russia', rus.region = 'Eastern Europe'
        MERGE (ukr:Country {iso3: 'UKR'}) SET ukr.name = 'Ukraine', ukr.region = 'Eastern Europe'
        MERGE (usa:Country {iso3: 'USA'}) SET usa.name = 'United States', usa.region = 'North America'
        MERGE (isr:Country {iso3: 'ISR'}) SET isr.name = 'Israel', isr.region = 'Middle East'
        MERGE (pse:Country {iso3: 'PSE'}) SET pse.name = 'Palestine', pse.region = 'Middle East'

        // 2. Historical Wars (directed/undirected conflict history)
        MERGE (ind)-[w1:FOUGHT_WAR {year: 1947}]->(pak)
        SET w1.name = 'First Kashmir War', w1.casualties = 3000, w1.intensity = 0.70

        MERGE (ind)-[w2:FOUGHT_WAR {year: 1965}]->(pak)
        SET w2.name = 'Indo-Pakistani War of 1965', w2.casualties = 6800, w2.intensity = 0.80

        MERGE (ind)-[w3:FOUGHT_WAR {year: 1971}]->(pak)
        SET w3.name = 'Indo-Pakistani War of 1971', w3.casualties = 12000, w3.intensity = 0.90

        MERGE (ind)-[w4:FOUGHT_WAR {year: 1999}]->(pak)
        SET w4.name = 'Kargil Conflict', w4.casualties = 1200, w4.intensity = 0.65

        MERGE (chn)-[w5:FOUGHT_WAR {year: 1962}]->(ind)
        SET w5.name = 'Sino-Indian War', w5.casualties = 2100, w5.intensity = 0.75

        MERGE (rus)-[w6:FOUGHT_WAR {year: 2022}]->(ukr)
        SET w6.name = 'Russo-Ukrainian War', w6.casualties = 150000, w6.intensity = 0.98

        MERGE (isr)-[w7:FOUGHT_WAR {year: 1967}]->(pse)
        SET w7.name = 'Six-Day War / Territorial Conflict', w7.casualties = 18000, w7.intensity = 0.90

        // 3. Geographic & Resource Dependencies
        MERGE (ind)-[r1:CONTROLS_WATER_FOR {river_basin: 'Indus River System'}]->(pak)
        SET r1.dependency_pct = 0.80, r1.criticality = 0.85

        MERGE (chn)-[r2:CONTROLS_WATER_FOR {river_basin: 'Yarlung Tsangpo / Brahmaputra'}]->(ind)
        SET r2.dependency_pct = 0.45, r2.criticality = 0.65

        MERGE (rus)-[r3:CONTROLS_CHOKEPOINT_FOR {chokepoint: 'Kerch Strait / Black Sea Access'}]->(ukr)
        SET r3.trade_share = 0.70, r3.criticality = 0.90

        // 4. Corporate / Tech Giant Infrastructure Influence
        MERGE (aws:TechGiant {name: 'Amazon Web Services'}) SET aws.sector = 'Cloud Infrastructure', aws.hq = 'USA'
        MERGE (google:TechGiant {name: 'Google Cloud'}) SET google.sector = 'AI & Cloud', google.hq = 'USA'
        MERGE (huawei:TechGiant {name: 'Huawei'}) SET huawei.sector = 'Telecom & 5G', huawei.hq = 'CHN'

        MERGE (aws)-[:OWNS_INFRASTRUCTURE_IN {type: 'Hyperscale Regions', criticality: 0.75}]->(ind)
        MERGE (google)-[:OWNS_INFRASTRUCTURE_IN {type: 'Subsea Cables & Cloud', criticality: 0.70}]->(ind)
        MERGE (huawei)-[:OWNS_INFRASTRUCTURE_IN {type: '5G Backbone & Telecom', criticality: 0.80}]->(pak)
        MERGE (aws)-[:OWNS_INFRASTRUCTURE_IN {type: 'Defense Cloud', criticality: 0.85}]->(isr)
        """

        with driver.session() as session:
            session.run(cypher_seed)
        return True


def calculate_historical_friction_score(iso_a: str, iso_b: str, current_year: int = None) -> dict:
    """
    Traverse the Neo4j Knowledge Graph between two nations (iso_a, iso_b) to compute
    a structural Historical Friction Score (0.0 to 1.0, and 0-100 index) based on:
      1. Past wars (with exponential time-decay and casualty severity)
      2. Upstream water & geographic chokepoint asymmetry
      3. Competing tech-giant infrastructure leverage
    """
    year_now = current_year or datetime.utcnow().year
    a = iso_a.strip().upper()
    b = iso_b.strip().upper()

    kg = Neo4jKnowledgeGraph()
    driver = kg.connect()

    if not driver:
        return {
            "pair": f"{a}-{b}",
            "historical_friction_score": 0.0,
            "friction_index": 0,
            "neo4j_connected": False,
            "breakdown": {"note": "Neo4j instance not reachable; structural graph score unavailable."},
        }

    query = """
    MATCH (a:Country {iso3: $iso_a}), (b:Country {iso3: $iso_b})
    OPTIONAL MATCH (a)-[w:FOUGHT_WAR]-(b)
    WITH a, b, collect(DISTINCT {year: w.year, name: w.name, casualties: w.casualties, intensity: w.intensity}) AS wars
    OPTIONAL MATCH (a)-[res:CONTROLS_WATER_FOR|CONTROLS_CHOKEPOINT_FOR]-(b)
    WITH a, b, wars, collect(DISTINCT {type: type(res), criticality: res.criticality, basin: coalesce(res.river_basin, res.chokepoint)}) AS resources
    OPTIONAL MATCH (t1:TechGiant)-[inf1:OWNS_INFRASTRUCTURE_IN]->(a)
    OPTIONAL MATCH (t2:TechGiant)-[inf2:OWNS_INFRASTRUCTURE_IN]->(b)
    RETURN wars, resources,
           count(DISTINCT t1) AS tech_count_a,
           count(DISTINCT t2) AS tech_count_b,
           collect(DISTINCT t1.hq) AS hq_a,
           collect(DISTINCT t2.hq) AS hq_b
    """

    with driver.session() as session:
        record = session.run(query, iso_a=a, iso_b=b).single()

    kg.close()

    if not record:
        return {
            "pair": f"{a}-{b}",
            "historical_friction_score": 0.0,
            "friction_index": 0,
            "neo4j_connected": True,
            "breakdown": {"wars": [], "resources": []},
        }

    # 1. War History Component (Exponential Time Decay: half-life ~ 55 years)
    wars = [w for w in record["wars"] if w.get("year") is not None]
    war_score = 0.0
    for w in wars:
        years_ago = max(0, year_now - int(w["year"]))
        decay = math.exp(-years_ago / 80.0)
        intensity = float(w.get("intensity") or 0.5)
        casualty_factor = min(1.0, math.log10(max(10, int(w.get("casualties") or 100))) / 5.5)
        war_score += decay * intensity * (0.6 + 0.4 * casualty_factor)
    war_component = min(1.0, war_score / 1.8)

    # 2. Resource & Geographic Chokepoint Asymmetry
    resources = [r for r in record["resources"] if r.get("type") is not None]
    resource_component = min(1.0, sum(float(r.get("criticality") or 0.5) for r in resources))

    # 3. Divergent Corporate / Tech Infrastructure Alignment
    hq_a = set(h for h in (record["hq_a"] or []) if h)
    hq_b = set(h for h in (record["hq_b"] or []) if h)
    tech_divergence = 0.25 if (hq_a and hq_b and hq_a.isdisjoint(hq_b)) else 0.05

    # Weighted Structural Friction Score [0.0, 1.0]
    raw_score = (0.55 * war_component) + (0.35 * resource_component) + (0.10 * tech_divergence)
    normalized_score = round(max(0.0, min(1.0, raw_score)), 4)

    return {
        "pair": f"{a}-{b}",
        "historical_friction_score": normalized_score,
        "friction_index": int(round(normalized_score * 100)),
        "neo4j_connected": True,
        "breakdown": {
            "war_component": round(war_component, 3),
            "resource_component": round(resource_component, 3),
            "tech_divergence": round(tech_divergence, 3),
            "wars_count": len(wars),
            "resources": resources,
        },
    }


def get_country_structural_friction(iso3: str, current_year: int = None) -> dict:
    """
    Query Neo4j for a single country's aggregate Structural Friction Index (0-100)
    across all historical wars, water/chokepoint dependencies, and tech infrastructure.
    """
    code = (iso3 or "").strip().upper()
    year_now = current_year or datetime.utcnow().year

    kg = Neo4jKnowledgeGraph()
    driver = kg.connect()
    if not driver:
        return {"iso3": code, "structural_friction_index": 0, "neo4j_connected": False}

    query = """
    MATCH (c:Country {iso3: $iso3})
    OPTIONAL MATCH (c)-[w:FOUGHT_WAR]-(other:Country)
    WITH c, collect(DISTINCT {year: w.year, casualties: w.casualties, intensity: w.intensity}) AS wars
    OPTIONAL MATCH (c)-[res:CONTROLS_WATER_FOR|CONTROLS_CHOKEPOINT_FOR]-(:Country)
    WITH c, wars, collect(DISTINCT {type: type(res), criticality: res.criticality}) AS resources
    OPTIONAL MATCH (t:TechGiant)-[:OWNS_INFRASTRUCTURE_IN]->(c)
    RETURN wars, resources, count(DISTINCT t) AS tech_count
    """

    try:
        with driver.session() as session:
            record = session.run(query, iso3=code).single()
    finally:
        kg.close()

    if not record:
        return {"iso3": code, "structural_friction_index": 0, "neo4j_connected": True}

    wars = [w for w in record["wars"] if w.get("year") is not None]
    war_score = 0.0
    for w in wars:
        years_ago = max(0, year_now - int(w["year"]))
        decay = math.exp(-years_ago / 80.0)
        intensity = float(w.get("intensity") or 0.5)
        casualty_factor = min(1.0, math.log10(max(10, int(w.get("casualties") or 100))) / 5.5)
        war_score += decay * intensity * (0.6 + 0.4 * casualty_factor)
    war_component = min(1.0, war_score / 1.8)

    resources = [r for r in record["resources"] if r.get("type") is not None]
    resource_component = min(1.0, sum(float(r.get("criticality") or 0.5) for r in resources))
    tech_component = min(1.0, float(record["tech_count"] or 0) * 0.15)

    raw_score = (0.55 * war_component) + (0.35 * resource_component) + (0.10 * tech_component)
    friction_index = int(round(max(0.0, min(1.0, raw_score)) * 100))

    return {
        "iso3": code,
        "structural_friction_index": friction_index,
        "neo4j_connected": True,
        "wars_count": len(wars),
        "resource_dependencies": len(resources),
    }
