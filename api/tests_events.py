import json
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import Client, SimpleTestCase
from entities.models import CanonicalHistoricalEntity
from events.models import HistoricalEvent, HistoricalEventEntityLink


class HistoricalEventIntelligenceTests(SimpleTestCase):
    """Phase 7 verification: HistoricalEvent registry, spatial correlation, and APIs."""

    databases = {"default"}

    def setUp(self):
        self.client = Client(HTTP_HOST="localhost")

    def test_event_date_validation_and_duplicate_prevention(self):
        bad = HistoricalEvent(
            event_code="TEST_BAD_DATES",
            name="Invalid Date Event",
            category="WAR",
            start_year=1800,
            end_year=1700,
            description="Invalid chronological span",
        )
        with self.assertRaises(ValidationError):
            bad.clean()

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                HistoricalEvent.objects.create(
                    event_code="WD_Q131580",
                    name="Duplicate Fall of Constantinople",
                    category="BATTLE",
                    start_year=1453,
                    description="Duplicate event_code test",
                )

    def test_event_search_filters_and_spatial_bbox(self):
        r_ent = self.client.get("/api/historical-events/?entity=OTTOMAN EMP.")
        self.assertEqual(r_ent.status_code, 200)
        d_ent = json.loads(r_ent.content)
        self.assertGreaterEqual(d_ent["count"], 2)

        r_cat = self.client.get("/api/historical-events/?category=ECONOMIC_CRISIS")
        self.assertEqual(r_cat.status_code, 200)
        self.assertEqual(json.loads(r_cat.content)["results"][0]["name"], "Assignat Hyperinflation Crisis")

        # PostGIS bbox around South Asia
        r_geo = self.client.get("/api/historical-events/?bbox=65,5,95,38")
        self.assertEqual(r_geo.status_code, 200)
        names = {e["name"] for e in json.loads(r_geo.content)["results"]}
        self.assertIn("First Battle of Panipat", names)
        self.assertIn("Indian Independence Act 1947", names)

    def test_event_detail_provenance_and_404(self):
        r = self.client.get("/api/historical-events/WD_Q193243/")
        self.assertEqual(r.status_code, 200)
        d = json.loads(r.content)
        self.assertEqual(d["name"], "Treaty of Lausanne")
        self.assertEqual(d["source"]["primary_dataset"], "wikidata")
        self.assertEqual(d["verification_status"], "verified")

        r404 = self.client.get("/api/historical-events/NON_EXISTENT_999/")
        self.assertEqual(r404.status_code, 404)

    def test_spatial_correlation_and_association_types(self):
        geo_links = HistoricalEventEntityLink.objects.filter(association_type="geographically_correlated")
        self.assertGreater(geo_links.count(), 0)
        self.assertIn("does not imply causation", geo_links.first().notes.lower())

        # Verify unverified/missing source can be represented explicitly without auto-verifying
        ev = HistoricalEvent(
            event_code="TEST_UNVERIFIED",
            name="Unverified Local Skirmish",
            category="BATTLE",
            start_year=1650,
            description="Test record without source",
            primary_source=None,
            verification_status="unverified",
        )
        self.assertEqual(ev.verification_status, "unverified")
        self.assertIsNone(ev.primary_source)

    def test_territorial_change_correlated_events(self):
        r = self.client.get("/api/dossier/territorial-change/?entity=France&start_year=1600&end_year=1812&include_geojson=0")
        self.assertEqual(r.status_code, 200)
        d = json.loads(r.content)
        ev_names = {e["event_name"] for e in d["correlated_events"]}
        self.assertIn("Peace of Westphalia", ev_names)
        self.assertIn("French Revolution", ev_names)

    def test_correlation_engine_and_pagination(self):
        from events.correlation import correlate_event_with_boundaries

        r_corr = self.client.get("/api/historical-events/WD_Q150995/correlation/")
        self.assertEqual(r_corr.status_code, 200)
        dc = json.loads(r_corr.content)
        self.assertIn(dc["spatial_relationship"], {"exact", "approximate", "unavailable"})
        self.assertIn("does not prove", dc["causation_disclaimer"].lower())
        if dc["snapshot_used"]:
            self.assertNotEqual(dc["snapshot_used"]["entity_name"], "Unknown Territory")

        no_coord_ev = HistoricalEvent(
            event_code="TEST_NO_COORDS",
            name="Unlocated Event",
            category="DIPLOMATIC",
            start_year=1650,
            description="No coords",
            location_geom=None,
        )
        res_nc = correlate_event_with_boundaries(no_coord_ev)
        self.assertEqual(res_nc["spatial_relationship"], "unavailable")
        self.assertIsNone(res_nc["coordinates"])

        r_pg = self.client.get("/api/historical-events/?page=1&page_size=5")
        self.assertEqual(r_pg.status_code, 200)
        dp = json.loads(r_pg.content)
        self.assertEqual(dp["count"], 5)
        self.assertGreaterEqual(dp["total"], 43)
        self.assertEqual(dp["results"][0]["date_precision"], "year")
        self.assertTrue(bool(dp["results"][0]["historical_period"]))
