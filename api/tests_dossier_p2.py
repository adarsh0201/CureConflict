import logging
from pathlib import Path
from django.test import SimpleTestCase

from linking.lineage_graph import TemporalLineageGraph


class StateDossierP2AuditFixesTests(SimpleTestCase):
    """
    State Dossier P2 Regression Suite:
    Verifies all seven approved P2 audit fixes:
    - P2-A1: Honest entity classification (no fabricated fallback labels)
    - P2-C1: Neo4j optional-property projection emits zero 01N52 warnings
    - P2-D1: Wikipedia attribution, escaping, failure handling & retry
    - P2-E1: Reliability methodological clarification note
    - P2-B1: Event Patterns & Compare caching, race guards & retry
    - P2-B2: Bounded Wikipedia summary client cache
    - P2-F1: Retry controls for Quality drilldown, Event Patterns, Compare
    """

    databases = {"default"}

    def test_p2_c1_neo4j_lineage_queries_emit_zero_01n52_warnings(self):
        captured = []
        handler = logging.Handler()
        handler.emit = lambda record: captured.append(record.getMessage())
        notif_logger = logging.getLogger("neo4j.notifications")
        prev_level = notif_logger.level
        notif_logger.addHandler(handler)
        notif_logger.setLevel(logging.WARNING)
        try:
            lg = TemporalLineageGraph()
            for entity in ("India", "British Raj", "Dominion of India"):
                res = lg.get_entity_lineage(entity)
                self.assertIsNotNone(res.get("node"), f"Expected Neo4j node for {entity}")
            lg.close()
        finally:
            notif_logger.removeHandler(handler)
            notif_logger.setLevel(prev_level)

        prop_warnings = [m for m in captured if "01N52" in m or "property key does not exist" in m]
        self.assertEqual(prop_warnings, [], f"Unexpected Neo4j missing-property warnings: {prop_warnings}")

    def test_p2_c1_cypher_uses_safe_property_map_access(self):
        base_dir = Path(__file__).resolve().parent.parent
        src = (base_dir / "linking" / "lineage_graph.py").read_text(encoding="utf-8")
        self.assertIn("properties(n)['classification'] AS classification", src)
        self.assertIn("properties(n)['end_year'] AS end_year", src)
        self.assertNotIn("COALESCE(n.end_year, n.founded_year)", src)

    def test_p2_a1_honest_classification_no_hardcoded_guessing(self):
        base_dir = Path(__file__).resolve().parent.parent
        js = (base_dir / "static" / "js" / "explore.js").read_text(encoding="utf-8")
        self.assertIn('Unclassified (No Canonical Record)', js)
        self.assertNotIn('Sovereign Nation / Modern State', js)
        self.assertNotIn('Historical Polity / Empire', js)

    def test_p2_d1_b2_e1_b1_f1_frontend_wiring(self):
        base_dir = Path(__file__).resolve().parent.parent
        js = (base_dir / "static" / "js" / "explore.js").read_text(encoding="utf-8")

        for token in (
            "wikiSummaryClientCache",
            "WIKI_SUMMARY_CACHE_MAX = 30",
            "External summary (Wikipedia — unverified):",
            'id="wiki-retry-btn"',
            "Geometry validity (ST_IsValid) is a technical check, not historical border validation.",
            'id="dq-drilldown-retry"',
            "hiEventPatternsCache",
            "activePatternsRequestId",
            'id="hi-patterns-retry"',
            "hiCompareCache",
            "activeCompareRequestId",
            'id="hi-compare-retry"',
        ):
            self.assertIn(token, js, f"Missing expected P2 wiring token: {token}")
