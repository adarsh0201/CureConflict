from datetime import timedelta
from django.test import SimpleTestCase
from django.utils import timezone
from entities.models import Territory, TerritoryPair
from events.models import ProcessedEvent, TerritoryResolutionAudit
from events.tasks import process_raw_event
from events.territory_resolution import (
    backfill_processed_events,
    build_territory_lookup,
    resolve_processed_event_territories,
    resolve_territory_reference,
    revert_territory_resolution,
)
from ingestion.models import RawEvent, Source
from prediction.economic_ml import _build_training_panel, predict_economic_risk_xgb, train_economic_fallout_models
from prediction.tasks import (
    evaluate_pair_eligibility,
    evaluate_territory_eligibility,
    extract_pair_features,
    generate_walk_forward_dataset,
    train_and_forecast_risk,
)


class Phase91TrackBRemediationTests(SimpleTestCase):
    """Phase 9.1: Territory resolution, pending/duplicate handling, synthetic isolation, and eligibility gates."""

    databases = {"default"}

    def test_exact_alias_ambiguous_and_non_territorial_resolution(self):
        lookup = build_territory_lookup()

        # Exact & curated alias/demonym resolution
        r_usa = resolve_territory_reference("U.S.", lookup=lookup)
        self.assertEqual(r_usa["status"], "resolved")
        self.assertEqual(r_usa["territory"].iso3, "USA")

        r_rus = resolve_territory_reference("Russian", label="NORP", lookup=lookup)
        self.assertEqual(r_rus["status"], "resolved")
        self.assertEqual(r_rus["territory"].iso3, "RUS")
        self.assertEqual(r_rus["confidence"], "moderate")

        r_pse = resolve_territory_reference("Gaza Strip", label="GPE", lookup=lookup)
        self.assertEqual(r_pse["status"], "resolved")
        self.assertEqual(r_pse["territory"].iso3, "PSE")

        # Ambiguous names must NOT be force-assigned
        for amb in ["Korea", "Congo", "Georgia", "Guinea"]:
            r_amb = resolve_territory_reference(amb, label="GPE", lookup=lookup)
            self.assertEqual(r_amb["status"], "ambiguous", f"Expected ambiguous for {amb}")
            self.assertIsNone(r_amb["territory"])

        r_per = resolve_territory_reference("Jordan", label="PERSON", lookup=lookup)
        self.assertEqual(r_per["status"], "ambiguous")
        self.assertIsNone(r_per["territory"])

        # Non-territorial entities
        for nt in ["United Nations", "NATO", "UEFA"]:
            r_nt = resolve_territory_reference(nt, label="ORG", lookup=lookup)
            self.assertEqual(r_nt["status"], "non_territorial")
            self.assertIsNone(r_nt["territory"])

    def test_primary_secondary_multiple_entities_and_reversibility(self):
        src = Source.objects.first()
        now = timezone.now()
        raw = RawEvent.objects.create(
            source=src,
            external_id="TEST_P91_MULTI_01",
            url="",
            title="France and Germany hold talks with NATO",
            raw_content="Diplomats from France and Germany met at NATO.",
            published_at=now,
            status=RawEvent.ProcessingStatus.PROCESSED,
            metadata={"actor1": "", "actor2": ""},
        )
        pe = ProcessedEvent.objects.create(
            raw_event=raw,
            entities_detected=[
                {"text": "France", "label": "GPE"},
                {"text": "Germany", "label": "GPE"},
                {"text": "NATO", "label": "ORG"},
            ],
        )
        try:
            audit = resolve_processed_event_territories(pe, apply=True)
            pe.refresh_from_db()
            self.assertEqual(pe.primary_territory.iso3, "FRA")
            self.assertEqual(pe.secondary_territory.iso3, "DEU")
            self.assertEqual(audit.resolution_status, "resolved")
            self.assertEqual(audit.entities_detected_count if hasattr(audit, "entities_detected_count") else audit.provenance["entities_detected_count"], 3)
            # Original entities_detected preserved
            self.assertEqual(len(pe.entities_detected), 3)

            # Reversibility restores previous NULL values
            reverted = revert_territory_resolution(pe)
            self.assertTrue(reverted)
            pe.refresh_from_db()
            self.assertIsNone(pe.primary_territory)
            self.assertIsNone(pe.secondary_territory)

            # GDELT actor2-only preserves secondary role without inventing primary
            gdelt_src = Source.objects.filter(source_type="GDELT").first() or src
            raw.source = gdelt_src
            raw.metadata = {"actor1": "", "actor2": "UNITED STATES"}
            raw.save()
            pe.entities_detected = []
            pe.save()
            audit2 = resolve_processed_event_territories(pe, apply=True)
            pe.refresh_from_db()
            self.assertIsNone(pe.primary_territory)
            self.assertEqual(pe.secondary_territory.iso3, "USA")
            self.assertEqual(audit2.resolution_status, "partially_resolved")
        finally:
            raw.delete()

    def test_duplicate_prevention_and_pending_processing(self):
        src = Source.objects.filter(source_type="RSS").first() or Source.objects.first()
        now = timezone.now()
        url = "https://example.com/test-p91-dup-check"
        r1 = RawEvent.objects.create(
            source=src,
            external_id="TEST_P91_R1",
            url=url,
            title="Poland signs trade accord with Ukraine",
            raw_content="Poland and Ukraine signed a bilateral agreement.",
            published_at=now,
            status=RawEvent.ProcessingStatus.PENDING,
        )
        r2 = RawEvent.objects.create(
            source=src,
            external_id="TEST_P91_R2",
            url=url,
            title="Poland signs trade accord with Ukraine",
            raw_content="Duplicate URL item.",
            published_at=now,
            status=RawEvent.ProcessingStatus.PENDING,
        )
        try:
            res1 = process_raw_event(r1.id)
            self.assertTrue(res1.get("created"))
            r1.refresh_from_db()
            self.assertEqual(r1.status, RawEvent.ProcessingStatus.PROCESSED)
            self.assertEqual(r1.published_at, now)

            # Duplicate URL must be skipped cleanly without creating a second ProcessedEvent
            res2 = process_raw_event(r2.id)
            self.assertTrue(res2.get("skipped_duplicate"))
            r2.refresh_from_db()
            self.assertEqual(r2.status, RawEvent.ProcessingStatus.IGNORED)
            self.assertFalse(ProcessedEvent.objects.filter(raw_event=r2).exists())
        finally:
            r1.delete()
            r2.delete()

    def test_idempotent_backfill_and_synthetic_isolation(self):
        # Backfill on already-resolved DB must be idempotent
        res = backfill_processed_events(batch_size=100)
        self.assertEqual(res["before"]["primary_null"], res["after"]["primary_null"])
        self.assertEqual(res["before"]["secondary_null"], res["after"]["secondary_null"])

        # Synthetic generators must raise unless allow_synthetic=True
        with self.assertRaises(RuntimeError):
            generate_walk_forward_dataset()
        with self.assertRaises(RuntimeError):
            _build_training_panel()

        # Production scoring blocked / returns insufficient_data
        risk_res = train_and_forecast_risk(forecast_window_days=90, allow_synthetic=False)
        self.assertTrue(risk_res["production_blocked"])
        self.assertFalse(risk_res["is_synthetic"])
        self.assertEqual(risk_res["count"], 0)

        econ_res = train_economic_fallout_models(allow_synthetic=False)
        self.assertTrue(econ_res["production_blocked"])

        econ_pred = predict_economic_risk_xgb("IND", 50.0)
        self.assertEqual(econ_pred["status"], "insufficient_data")

        pair = TerritoryPair.objects.first()
        if pair:
            self.assertIsNone(extract_pair_features(pair, allow_priors=False))
            elig = evaluate_pair_eligibility(pair, window_days=90)
            self.assertIn("distinct_observation_days", elig)
            self.assertIn("resolved_event_count", elig)

    def test_30_distinct_observation_days_gate(self):
        # Deterministic controlled fixture verifying <30d, ==30d, >30d, ingestion gaps,
        # and incomplete attribution without depending on live production ingestion duration.
        base_now = timezone.now().replace(hour=12, minute=0, second=0, microsecond=0)
        src = Source.objects.create(name="TEST_P91_GATE_SRC", source_type="RSS")
        Territory.objects.filter(iso3="ZZT").delete()
        t_fix = Territory.objects.create(iso3="ZZT", iso2="Z1", name="Testland Gate Fixture", region="Test")
        created_raws = []
        created_procs = []

        def _add_event(day_offset: int, attributed: bool = True):
            ts = base_now - timedelta(days=day_offset)
            raw = RawEvent.objects.create(
                source=src,
                external_id=f"p91_gate_{len(created_raws)}_{day_offset}_{attributed}",
                title=f"Deterministic fixture event {day_offset}",
                published_at=ts,
            )
            proc = ProcessedEvent.objects.create(
                raw_event=raw,
                primary_territory=t_fix if attributed else None,
                secondary_territory=None,
            )
            created_raws.append(raw.pk)
            created_procs.append(proc.pk)

        try:
            # 1. Ingestion gaps: 25 distinct days spread across a 50-day calendar span (every 2nd day) -> ineligible
            for i in range(25):
                _add_event(day_offset=i * 2, attributed=True)
            elig_gap = evaluate_territory_eligibility(t_fix)
            self.assertEqual(elig_gap["territory_iso3"], "ZZT")
            self.assertEqual(elig_gap["distinct_observation_days"], 25)
            self.assertFalse(elig_gap["eligible"])
            self.assertEqual(elig_gap["status"], "insufficient_data")

            # 2. Incomplete attribution: 5 unattributed events on new days must NOT count toward ZZT
            for d in (1, 3, 5, 7, 9):
                _add_event(day_offset=d, attributed=False)
            elig_unattr = evaluate_territory_eligibility(t_fix)
            self.assertEqual(elig_unattr["distinct_observation_days"], 25)
            self.assertEqual(elig_unattr["resolved_event_count"], 25)
            self.assertFalse(elig_unattr["eligible"])

            # 3. Less than 30 days (29 distinct attributed days) -> still ineligible
            for d in (1, 3, 5, 7):
                _add_event(day_offset=d, attributed=True)
            elig_29 = evaluate_territory_eligibility(t_fix)
            self.assertEqual(elig_29["distinct_observation_days"], 29)
            self.assertFalse(elig_29["eligible"])
            self.assertEqual(elig_29["status"], "insufficient_data")

            # 4. Exactly 30 distinct attributed days -> eligible
            _add_event(day_offset=9, attributed=True)
            elig_30 = evaluate_territory_eligibility(t_fix)
            self.assertEqual(elig_30["distinct_observation_days"], 30)
            self.assertTrue(elig_30["eligible"])
            self.assertEqual(elig_30["status"], "eligible")

            # 5. More than 30 distinct attributed days (33 days) -> eligible
            for d in (11, 13, 15):
                _add_event(day_offset=d, attributed=True)
            elig_33 = evaluate_territory_eligibility(t_fix)
            self.assertEqual(elig_33["distinct_observation_days"], 33)
            self.assertTrue(elig_33["eligible"])
            self.assertEqual(elig_33["status"], "eligible")
        finally:
            ProcessedEvent.objects.filter(pk__in=created_procs).delete()
            RawEvent.objects.filter(pk__in=created_raws).delete()
            t_fix.delete()
            src.delete()
