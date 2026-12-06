import datetime
import json
from django.core.management import call_command
from django.test import Client, SimpleTestCase

from entities.gis_models import (
    CShapes2Feature,
    CShapesCanonicalCrosswalk,
    CShapesCrosswalkAdjudicationLog,
    HistoricalBoundary,
)
from entities.models import CanonicalHistoricalEntity, HistoricalEntityAlias, HistoricalSource
from linking.lineage_graph import TemporalLineageGraph


class Phase85CCrosswalkAdjudicationTests(SimpleTestCase):
    """Phase 8.5C: Date-bounded CShapes crosswalk adjudication, immutability, and evidence tests."""

    databases = {"default"}

    def setUp(self):
        self.client = Client(HTTP_HOST="localhost")

    def test_date_bounded_validity_and_no_mapping_outside_interval(self):
        # Pending candidates must NEVER evaluate as approved
        gdr = CShapesCanonicalCrosswalk.objects.get(
            cshapes_gwcode=265, candidate_entity__canonical_id="ENT_EAST_GERMANY"
        )
        self.assertEqual(gdr.review_status, "pending_review")
        self.assertEqual(gdr.proposed_valid_from, datetime.date(1949, 10, 7))
        self.assertEqual(gdr.proposed_valid_to, datetime.date(1990, 10, 2))
        self.assertFalse(gdr.is_approved_for_date(datetime.date(1960, 7, 1)))

        # In-memory simulation of approved_date_bounded (never saved to DB)
        gdr.review_status = "approved_date_bounded"
        self.assertFalse(gdr.is_approved_for_date(datetime.date(1948, 7, 1)))   # Soviet occupation zone
        self.assertTrue(gdr.is_approved_for_date(datetime.date(1960, 7, 1)))    # GDR valid
        self.assertFalse(gdr.is_approved_for_date(datetime.date(1990, 10, 3)))  # Post-reunification

        # GW:750 India vs Dominion of India disjoint intervals
        dom_in = CShapesCanonicalCrosswalk.objects.get(
            cshapes_gwcode=750, candidate_entity__canonical_id="ENT_DOMINION_OF_INDIA"
        )
        rep_in = CShapesCanonicalCrosswalk.objects.get(
            cshapes_gwcode=750, candidate_entity__canonical_id="ENT_INDIA"
        )
        self.assertLess(dom_in.proposed_valid_to, rep_in.proposed_valid_from)
        rep_in.review_status = "approved_date_bounded"
        self.assertFalse(rep_in.is_approved_for_date(datetime.date(1938, 7, 1)))  # British India
        self.assertFalse(rep_in.is_approved_for_date(datetime.date(1948, 7, 1)))  # Dominion of India
        self.assertTrue(rep_in.is_approved_for_date(datetime.date(1960, 7, 1)))   # Republic of India

        # GW:770 Pakistan disjoint intervals (1947-1956 vs 1956+)
        dom_pk = CShapesCanonicalCrosswalk.objects.get(
            cshapes_gwcode=770, candidate_entity__canonical_id="ENT_DOMINION_OF_PAKISTAN"
        )
        rep_pk = CShapesCanonicalCrosswalk.objects.get(
            cshapes_gwcode=770, candidate_entity__canonical_id="ENT_PAKISTAN"
        )
        self.assertLess(dom_pk.proposed_valid_to, rep_pk.proposed_valid_from)

        # GW:365 Russia / Soviet Union / Russian Empire disjoint intervals
        re_cw = CShapesCanonicalCrosswalk.objects.get(
            cshapes_gwcode=365, candidate_entity__canonical_id="ENT_RUSSIAN_EMPIRE"
        )
        su_cw = CShapesCanonicalCrosswalk.objects.get(
            cshapes_gwcode=365, candidate_entity__canonical_id="ENT_SOVIET_UNION"
        )
        rf_cw = CShapesCanonicalCrosswalk.objects.get(
            cshapes_gwcode=365, candidate_entity__canonical_id="ENT_RUSSIA"
        )
        self.assertLess(re_cw.proposed_valid_to, su_cw.proposed_valid_from)
        self.assertLessEqual(su_cw.proposed_valid_to, rf_cw.proposed_valid_from)

    def test_audit_trail_immutability_and_idempotent_proposals(self):
        before_logs = CShapesCrosswalkAdjudicationLog.objects.count()
        self.assertGreaterEqual(before_logs, 24)
        call_command("prepare_cshapes_adjudication")
        self.assertEqual(CShapesCrosswalkAdjudicationLog.objects.count(), before_logs)

        # Updating an existing audit log entry must raise ValueError
        first_log = CShapesCrosswalkAdjudicationLog.objects.first()
        first_log.rationale = "tampered"
        with self.assertRaises(ValueError):
            first_log.save()

    def test_review_api_no_auto_approvals_and_strict_immutability(self):
        r = self.client.get("/api/quality/cshapes-adjudication/")
        self.assertEqual(r.status_code, 200)
        d = json.loads(r.content)
        rev = d["adjudication_review"]
        self.assertEqual(rev["total_candidates"], 258)
        self.assertEqual(rev["approved_count"], 0)
        self.assertEqual(rev["proposed_pending_count"], 24)
        self.assertEqual(rev["unresolved_count"], 234)
        self.assertGreaterEqual(rev["adjudication_log_count"], 24)

        # Conflicting evidence explicitly captured
        persia = CShapesCanonicalCrosswalk.objects.get(
            cshapes_gwcode=630, candidate_entity__canonical_id="ENT_PERSIA"
        )
        self.assertEqual(persia.evidence_quality, "conflicting")
        self.assertTrue(bool(persia.contradictory_evidence))

        # No modifications to HistoricalBoundary, entities, aliases, sources, Neo4j, or Track B
        self.assertEqual(CShapes2Feature.objects.count(), 710)
        self.assertEqual(HistoricalBoundary.objects.count(), 11171)
        self.assertEqual(CanonicalHistoricalEntity.objects.count(), 47)
        self.assertEqual(HistoricalEntityAlias.objects.count(), 94)
        self.assertEqual(HistoricalSource.objects.filter(verification_status="verified").count(), 3)
        lg = TemporalLineageGraph(); lg.connect(); neo = lg.get_graph_counts(); lg.close()
        self.assertEqual(neo, {"nodes": 47, "relationships": 159})
        self.assertEqual(self.client.get("/api/prediction/evaluation-status/").status_code, 200)
