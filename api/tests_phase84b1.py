import json
from django.core.management import call_command
from django.test import Client, SimpleTestCase

from entities.continuity_audit import (
    build_global_continuity_audit,
    match_canonical_entity_boundaries,
)
from entities.gis_models import HistoricalBoundary
from entities.models import CanonicalHistoricalEntity
from linking.lineage_graph import TemporalLineageGraph


class Phase84B1AttributionAndGeometryTests(SimpleTestCase):
    """Phase 8.4B1: Safe historical boundary attribution matching and read-only geometry diagnostics."""

    databases = {"default"}

    def setUp(self):
        self.client = Client(HTTP_HOST="localhost")

    def _matched_ids(self, canonical_id: str) -> set[int]:
        ent = CanonicalHistoricalEntity.objects.get(canonical_id=canonical_id)
        return set(
            match_canonical_entity_boundaries(ent, list(ent.aliases.all())).values_list("id", flat=True)
        )

    def test_rus_and_russia_codes_cannot_attach_kyivan_rus_or_russian_empire_to_modern_russia(self):
        rus_ids = self._matched_ids("ENT_RUSSIA")
        # HB#106 (Kyivan Rus, 1000, RUS) and HB#5449/6049/6425 (Russian Empire, 1783-1815, RUSSIA) excluded
        for excluded_id in (106, 5449, 6049, 6425):
            self.assertNotIn(excluded_id, rus_ids)
        # Modern Russia (1994-2012) still matches
        self.assertTrue(
            HistoricalBoundary.objects.filter(id__in=rus_ids, entity_name="Russia", start_year=1994).exists()
        )
        # Runtime API query for RUS @ 1000 must not return Kyivan Rus geometry
        r = self.client.get("/api/dossier/history/?entity=RUS&year=1000")
        self.assertEqual(r.status_code, 200)
        d = json.loads(r.content)
        self.assertEqual(d["geojson"]["features"], [])
        self.assertEqual(d["snapshot_status"], "pre_entity")

    def test_muscovy_code_keeps_grand_duchy_of_moscow_distinct_from_tsardom_of_muscovy(self):
        musc_ids = self._matched_ids("ENT_TSARDOM_OF_MUSCOVY")
        # Grand Duchy of Moscow (1300, 1492, 1500) must not match ENT_TSARDOM_OF_MUSCOVY
        for excluded_id in (623, 774, 2186):
            self.assertNotIn(excluded_id, musc_ids)
        # Genuine Tsardom of Muscovy snapshots (1600-1715) still match
        self.assertTrue(
            HistoricalBoundary.objects.filter(id__in=musc_ids, entity_name="Tsardom of Muscovy", start_year=1600).exists()
        )

    def test_mongols_code_excludes_pre_1206_mongols_from_mongol_empire(self):
        me_ids = self._matched_ids("ENT_MONGOL_EMPIRE")
        # HB#237 ('Mongols', 1100, MONGOLS) must not match ENT_MONGOL_EMPIRE
        self.assertNotIn(237, me_ids)
        # HB#237 still matches ENT_MONGOLS (1100..1206)
        self.assertIn(237, self._matched_ids("ENT_MONGOLS"))

    def test_ainu_code_excludes_okhotsk_culture_from_ainu(self):
        ainu_ids = self._matched_ids("ENT_AINU")
        # HB#11163 ('Okhotsk culture', -8000, AINU) must not match ENT_AINU
        self.assertNotIn(11163, ainu_ids)
        self.assertGreater(len(ainu_ids), 20)

    def test_ethiopia_codes_exclude_prehistoric_farmers_and_italian_occupation(self):
        eth_ids = self._matched_ids("ENT_ETHIOPIA")
        # HB#10546 ('Ethiopian highland farmers', -1500) and HB#8283 ('Ethiopia (Italy)', 1938) excluded
        self.assertNotIn(10546, eth_ids)
        self.assertNotIn(8283, eth_ids)
        # Runtime API Ethiopia @ 1938 must not render 'Ethiopia (Italy)' occupation geometry as exact 1938
        r = self.client.get("/api/dossier/history/?entity=Ethiopia&year=1938")
        self.assertEqual(r.status_code, 200)
        d = json.loads(r.content)
        self.assertNotEqual(d["snapshot_year"], 1938)

    def test_geometry_diagnostics_warning_layer_and_original_rows_unchanged(self):
        # All 11,171 original HistoricalBoundary rows preserved unchanged
        self.assertEqual(HistoricalBoundary.objects.count(), 11171)

        audit = build_global_continuity_audit()
        gd = audit["geometry_diagnostics"]
        counts = gd["counts"]
        self.assertGreaterEqual(counts["zero_area_or_empty"], 1)
        self.assertEqual(counts["invalid_geometries"], 14)
        self.assertGreater(counts["severe_area_reductions"], 0)
        self.assertGreater(counts["suspicious_small_fragments"], 0)
        self.assertGreater(counts["long_running_identical_geometries"], 0)

        # Continuity audit API exposes geometry_diagnostics
        r_api = self.client.get("/api/quality/continuity-audit/")
        self.assertEqual(r_api.status_code, 200)
        d_api = json.loads(r_api.content)
        self.assertIn("geometry_diagnostics", d_api)
        self.assertEqual(d_api["summary"]["geometry_warning_counts"]["invalid_geometries"], 14)

    def test_existing_safeguards_and_seeder_idempotency_preserved(self):
        # Phase 8.3.2 Russian Empire & Roman Republic safeguards intact
        audit = build_global_continuity_audit()
        by_id = {e["canonical_id"]: e for e in audit["entities"]}
        self.assertEqual(by_id["ENT_RUSSIAN_EMPIRE"]["post_dissolution_years"], [])
        self.assertEqual(by_id["ENT_ROMAN_REPUBLIC"]["post_dissolution_years"], [])

        # Runtime temporal protections still enforced
        self.assertEqual(
            json.loads(self.client.get("/api/dossier/history/?entity=India&year=1945").content)["snapshot_status"],
            "pre_entity",
        )
        self.assertEqual(
            json.loads(self.client.get("/api/dossier/history/?entity=Soviet Union&year=1920").content)["snapshot_status"],
            "pre_entity",
        )

        # Seeding remains strictly idempotent
        lg = TemporalLineageGraph()
        lg.connect()
        before = lg.get_graph_counts()
        lg.close()
        call_command("seed_historical_lineage")
        call_command("seed_historical_events")
        lg2 = TemporalLineageGraph()
        lg2.connect()
        after = lg2.get_graph_counts()
        lg2.close()
        self.assertEqual(before, after)
