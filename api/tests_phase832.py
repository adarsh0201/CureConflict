from django.core.management import call_command
from django.test import Client, SimpleTestCase

from api.views import _resolve_canonical_registry_record
from entities.continuity_audit import build_global_continuity_audit
from entities.data_quality import audit_lineage_verification, resolve_lineage_source
from entities.gis_models import HistoricalBoundary
from entities.models import (
    CanonicalHistoricalEntity,
    HistoricalEntityAlias,
    HistoricalSource,
    LineageVerificationRecord,
)
from events.models import HistoricalEvent, HistoricalEventEntityLink
from linking.lineage_graph import TemporalLineageGraph


class Phase832CorrectionTests(SimpleTestCase):
    """Focused tests for Phase 8.3.2 Issues 1-4."""

    databases = {"default"}

    def setUp(self):
        self.client = Client(HTTP_HOST="localhost")

    def test_issue1_russian_empire_alias_collision_resolved(self):
        # RUSSIA must resolve to ENT_RUSSIA, not ENT_RUSSIAN_EMPIRE
        rec, err = _resolve_canonical_registry_record("RUSSIA")
        self.assertIsNone(err)
        self.assertIsNotNone(rec)
        self.assertEqual(rec.canonical_id, "ENT_RUSSIA")

        self.assertFalse(
            HistoricalEntityAlias.objects.filter(
                entity__canonical_id="ENT_RUSSIAN_EMPIRE", dataset_code="RUSSIA"
            ).exists()
        )
        self.assertTrue(
            HistoricalEntityAlias.objects.filter(
                entity__canonical_id="ENT_RUSSIAN_EMPIRE", dataset_code="RUSSIAN EMPIRE"
            ).exists()
        )

        # Repeated seeding must not recreate the collision
        call_command("seed_historical_lineage")
        call_command("seed_historical_lineage")
        self.assertFalse(
            HistoricalEntityAlias.objects.filter(
                entity__canonical_id="ENT_RUSSIAN_EMPIRE", dataset_code="RUSSIA"
            ).exists()
        )

        # Continuity audit confirms 0 post-dissolution snapshots for ENT_RUSSIAN_EMPIRE
        audit = build_global_continuity_audit()
        by_id = {e["canonical_id"]: e for e in audit["entities"]}
        self.assertEqual(by_id["ENT_RUSSIAN_EMPIRE"]["post_dissolution_years"], [])

    def test_issue2_resolve_lineage_source_unit_cases_and_audit_preservation(self):
        sources_by_key = {s.dataset_key: s for s in HistoricalSource.objects.all()}
        un_src = sources_by_key["un-treaty-series"]
        uk_src = sources_by_key["uk-parliament-archives"]

        # 1. Correct source_reference resolution
        self.assertEqual(
            resolve_lineage_source("Treaty of Lausanne (1923); un-treaty-series", None, sources_by_key),
            un_src,
        )
        # 2. Preservation of existing valid source when source_reference is missing
        self.assertEqual(resolve_lineage_source("", uk_src, sources_by_key), uk_src)
        # 3. Preservation of existing valid source when source_reference is unknown
        self.assertEqual(
            resolve_lineage_source("Unregistered Archival Monograph (1905)", uk_src, sources_by_key),
            uk_src,
        )
        # 4. Unknown source_reference with no existing source does NOT silently fall back to historical-basemaps
        self.assertIsNone(
            resolve_lineage_source("Unregistered Archival Monograph (1905)", None, sources_by_key)
        )
        # 5. Missing source_reference with no existing source returns None
        self.assertIsNone(resolve_lineage_source("", None, sources_by_key))

        # 6. Repeated audit_lineage_verification preserves un-treaty-series and partially_verified
        audit_lineage_verification()
        audit_lineage_verification()
        lvr = LineageVerificationRecord.objects.get(
            source_entity_id="ENT_OTTOMAN_SULTANATE",
            target_entity_id="ENT_TURKEY",
            relationship_type="DISSOLVED_INTO",
            transition_year=1923,
        )
        self.assertIsNotNone(lvr.source)
        self.assertEqual(lvr.source.dataset_key, "un-treaty-series")
        self.assertEqual(lvr.verification_status, "partially_verified")

    def test_issue3_roman_republic_rome_code_collision_resolved(self):
        self.assertFalse(
            HistoricalEntityAlias.objects.filter(
                entity__canonical_id="ENT_ROMAN_REPUBLIC", dataset_code="ROME"
            ).exists()
        )
        # All original HistoricalBoundary rows preserved unchanged
        for ename, yr in (
            ("Bosporian Kingdom", -1),
            ("Judea", -1),
            ("Odrysian Kingdom", -1),
            ("Rome (Diocletianus)", 300),
            ("Roman Republic", -400),
            ("Rome", -500),
        ):
            self.assertTrue(
                HistoricalBoundary.objects.filter(entity_name=ename, start_year=yr, iso3="ROME").exists()
            )

        # Continuity audit confirms 0 post-dissolution snapshots and all 6 valid Republic snapshots (-500..-100)
        audit = build_global_continuity_audit()
        by_id = {e["canonical_id"]: e for e in audit["entities"]}
        self.assertEqual(by_id["ENT_ROMAN_REPUBLIC"]["post_dissolution_years"], [])
        self.assertEqual(by_id["ENT_ROMAN_REPUBLIC"]["valid_snapshot_count"], 6)

    def test_issue4_event_seeder_idempotency(self):
        before_events = HistoricalEvent.objects.count()
        before_links = HistoricalEventEntityLink.objects.count()
        lg = TemporalLineageGraph()
        lg.connect()
        before_neo = lg.get_graph_counts()
        lg.close()

        call_command("seed_historical_events")
        call_command("seed_historical_events")

        self.assertEqual(HistoricalEvent.objects.count(), before_events)
        self.assertEqual(HistoricalEvent.objects.count(), 43)
        self.assertEqual(HistoricalEventEntityLink.objects.count(), before_links)

        lg2 = TemporalLineageGraph()
        lg2.connect()
        after_neo = lg2.get_graph_counts()
        lg2.close()
        self.assertEqual(before_neo, after_neo)
