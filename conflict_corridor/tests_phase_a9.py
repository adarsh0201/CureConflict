"""
Phase A9 — Controlled, Evidence-Provenance-Aware Neo4j Graph Projection Tests.

Includes BOTH deterministic eligibility/security unit tests AND real live Neo4j
integration tests (preview, execute, idempotency, concurrency conflict, human
rejection + reconciliation, reference-aware rollback, shared-element protection,
and strict historical lineage isolation: 47 nodes / 159 relationships).
"""
from __future__ import annotations

import json
import unittest
from datetime import datetime, timezone

from django.conf import settings
from django.test import Client

from conflict_corridor.models import (
    ActorCandidate,
    ActorRelevanceCategory,
    CandidateEntityType,
    ClaimModality,
    ClaimVerificationStatus,
    ConflictInvestigation,
    EvaluationDimension,
    EvaluationOutcome,
    EvidenceOrigin,
    EvidenceRecord,
    GraphProjectionLedgerEntry,
    GraphProjectionRun,
    HumanEvaluationAnnotation,
    IdentityResolutionStatus,
    InvestigationClaim,
    ProjectionEligibilityStatus,
    ProjectionRunStatus,
    RelationshipVerificationStatus,
    VerifiedRelationshipCandidate,
)
from conflict_corridor.services.graph_projection_eligibility import (
    evaluate_investigation_projection_eligibility,
    map_relationship_verification_status,
)
from conflict_corridor.services.neo4j_projection import (
    execute_investigation_projection,
    preview_investigation_projection,
    reconcile_investigation_projection,
    rollback_investigation_projection,
)
from linking.lineage_graph import TemporalLineageGraph


def _neo4j_count_for_inv(inv_id: str) -> tuple[int, int]:
    from neo4j import GraphDatabase

    drv = GraphDatabase.driver(settings.NEO4J_URI, auth=(settings.NEO4J_USER, settings.NEO4J_PASSWORD))
    try:
        with drv.session() as s:
            n_cnt = s.run(
                "MATCH (n {investigation_id: $inv_id}) WHERE n:InvestigationProjection OR n:InvestigationActor OR n:InvestigationClaim OR n:InvestigationEvidence OR n:InvestigationRelationship RETURN count(n) AS c",
                inv_id=inv_id,
            ).single()["c"]
            r_cnt = s.run(
                "MATCH ()-[r {investigation_id: $inv_id}]->() WHERE type(r) IN ['HAS_ACTOR','HAS_CLAIM','HAS_EVIDENCE','HAS_RELATIONSHIP','SOURCE_ACTOR','TARGET_ACTOR','DERIVED_FROM_CLAIM','SUPPORTED_BY'] RETURN count(r) AS c",
                inv_id=inv_id,
            ).single()["c"]
            return int(n_cnt), int(r_cnt)
    finally:
        drv.close()


class PhaseA9Neo4jProjectionTests(unittest.TestCase):
    def setUp(self):
        self.client = Client()
        self.inv = ConflictInvestigation.objects.create(
            title="Phase A9 Controlled Projection Test",
            depth="QUICK",
        )
        self.other_inv = ConflictInvestigation.objects.create(
            title="Phase A9 Other Investigation",
            depth="QUICK",
        )
        self.ev1 = EvidenceRecord.objects.create(
            investigation=self.inv,
            evidence_key="ev_a9_1",
            original_source_id="src_a9_1",
            original_source_type="CURECONFLICT_RSS",
            evidence_origin=EvidenceOrigin.MODERN_EVENT,
            source_title="Independent source 1",
            publisher="Outlet1",
            canonical_url="https://outlet1.example/a9-1",
            url_provenance_status="PRESENT",
            excerpt="Country Alpha signed a defense pact with Country Beta.",
            era_classification="MODERN",
            syndication_cluster_id="cl_a9_1",
            published_at=datetime(2025, 3, 1, tzinfo=timezone.utc),
        )
        self.ev2 = EvidenceRecord.objects.create(
            investigation=self.inv,
            evidence_key="ev_a9_2",
            original_source_id="src_a9_2",
            original_source_type="CURECONFLICT_RSS",
            evidence_origin=EvidenceOrigin.MODERN_EVENT,
            source_title="Independent source 2",
            publisher="Outlet2",
            canonical_url="https://outlet2.example/a9-2",
            url_provenance_status="PRESENT",
            excerpt="Country Alpha and Country Beta finalized defense pact.",
            era_classification="MODERN",
            syndication_cluster_id="cl_a9_2",
            published_at=datetime(2025, 3, 2, tzinfo=timezone.utc),
        )
        self.claim_verified = InvestigationClaim.objects.create(
            investigation=self.inv,
            claim_key="clm_a9_ver",
            subject="Country Alpha",
            predicate="engaged in negotiations",
            object_entity="Country Beta",
            claim_text="Country Alpha signed a defense pact with Country Beta.",
            verification_status=ClaimVerificationStatus.SUPPORTED,
            era_classification="MODERN",
            primary_evidence=self.ev1,
        )
        self.claim_alleged = InvestigationClaim.objects.create(
            investigation=self.inv,
            claim_key="clm_a9_alg",
            subject="Country Alpha",
            predicate="accused",
            object_entity="Country Beta",
            claim_text="Officials alleged Country Alpha supplied arms to Country Beta.",
            modality=ClaimModality.ALLEGATION,
            attribution="Unnamed Officials",
            verification_status=ClaimVerificationStatus.UNVERIFIED,
            era_classification="MODERN",
            primary_evidence=self.ev1,
        )
        self.actor_a = ActorCandidate.objects.create(
            investigation=self.inv,
            candidate_key="ac_a9_alpha",
            original_name="Country Alpha",
            normalized_name="Country Alpha",
            entity_type=CandidateEntityType.COUNTRY,
            is_starting_country=True,
            resolution_status=IdentityResolutionStatus.EXACT_MATCH,
            relevance_category=ActorRelevanceCategory.CORE_PARTICIPANT,
            supporting_claim_ids=[self.claim_verified.id],
            supporting_evidence_ids=[self.ev1.id, self.ev2.id],
        )
        self.actor_b = ActorCandidate.objects.create(
            investigation=self.inv,
            candidate_key="ac_a9_beta",
            original_name="Country Beta",
            normalized_name="Country Beta",
            entity_type=CandidateEntityType.COUNTRY,
            is_starting_country=True,
            resolution_status=IdentityResolutionStatus.EXACT_MATCH,
            relevance_category=ActorRelevanceCategory.CORE_PARTICIPANT,
            supporting_claim_ids=[self.claim_verified.id],
            supporting_evidence_ids=[self.ev1.id, self.ev2.id],
        )
        self.actor_ambig = ActorCandidate.objects.create(
            investigation=self.inv,
            candidate_key="ac_a9_ambig",
            original_name="Korea",
            normalized_name="Korea",
            entity_type=CandidateEntityType.OTHER,
            is_starting_country=False,
            resolution_status=IdentityResolutionStatus.AMBIGUOUS,
            relevance_category=ActorRelevanceCategory.UNVERIFIED_CANDIDATE,
            supporting_claim_ids=[self.claim_alleged.id],
            supporting_evidence_ids=[self.ev1.id],
        )
        self.rel_verified = VerifiedRelationshipCandidate.objects.create(
            investigation=self.inv,
            rel_candidate_key="rc_a9_ver",
            source_actor=self.actor_a,
            target_actor=self.actor_b,
            original_predicate="engaged in negotiations",
            normalized_relationship_type="DIPLOMATIC_NEGOTIATION",
            direction="DIRECTED",
            claim=self.claim_verified,
            original_claim_text=self.claim_verified.claim_text,
            evidence_ids=[self.ev1.id, self.ev2.id],
            verification_status=RelationshipVerificationStatus.VERIFIED,
            era_classification="MODERN",
            independent_cluster_count=2,
            supporting_cluster_count=2,
        )
        self.rel_alleged = VerifiedRelationshipCandidate.objects.create(
            investigation=self.inv,
            rel_candidate_key="rc_a9_alg",
            source_actor=self.actor_a,
            target_actor=self.actor_b,
            original_predicate="accused",
            normalized_relationship_type="ALLEGATION_DIRECTED_AT",
            direction="DIRECTED",
            claim=self.claim_alleged,
            original_claim_text=self.claim_alleged.claim_text,
            evidence_ids=[self.ev1.id],
            attribution="Unnamed Officials",
            modality=ClaimModality.ALLEGATION,
            verification_status=RelationshipVerificationStatus.ALLEGED,
            era_classification="MODERN",
        )
        self.rel_missing_ev = VerifiedRelationshipCandidate.objects.create(
            investigation=self.inv,
            rel_candidate_key="rc_a9_noev",
            source_actor=self.actor_a,
            target_actor=self.actor_b,
            original_predicate="sanctioned",
            normalized_relationship_type="SANCTIONS_OR_RESTRICTION",
            direction="DIRECTED",
            claim=self.claim_verified,
            original_claim_text="Missing evidence test",
            evidence_ids=[],  # Missing evidence -> MUST BE BLOCKED
            verification_status=RelationshipVerificationStatus.VERIFIED,
            era_classification="MODERN",
        )
        self.rel_unverified = VerifiedRelationshipCandidate.objects.create(
            investigation=self.inv,
            rel_candidate_key="rc_a9_unv",
            source_actor=self.actor_a,
            target_actor=self.actor_b,
            original_predicate="warned",
            normalized_relationship_type="DIPLOMATIC_WARNING",
            direction="DIRECTED",
            claim=self.claim_verified,
            original_claim_text="Unverified relationship",
            evidence_ids=[self.ev1.id],
            verification_status=RelationshipVerificationStatus.UNVERIFIED,
            era_classification="MODERN",
        )
        self.rel_ambig_endpoint = VerifiedRelationshipCandidate.objects.create(
            investigation=self.inv,
            rel_candidate_key="rc_a9_ambig",
            source_actor=self.actor_a,
            target_actor=self.actor_ambig,
            original_predicate="condemned",
            normalized_relationship_type="DIPLOMATIC_CRITICISM",
            direction="DIRECTED",
            claim=self.claim_alleged,
            original_claim_text="Ambiguous endpoint",
            evidence_ids=[self.ev1.id],
            verification_status=RelationshipVerificationStatus.VERIFIED,
            era_classification="MODERN",
        )

    def tearDown(self):
        # Cleanly roll back any test projections from live Neo4j before deleting PG records
        for run in self.inv.projection_runs.filter(status__in=[ProjectionRunStatus.COMPLETED, ProjectionRunStatus.PARTIAL_FAILURE]):
            rollback_investigation_projection(self.inv, run.projection_id, reason="Test teardown cleanup")
        self.inv.delete()
        self.other_inv.delete()

    # 1. Centralized status mapping (including unknown -> BLOCKED, historical separation)
    def test_01_centralized_status_mapping(self):
        self.assertEqual(
            map_relationship_verification_status("VERIFIED", "MODERN"),
            (ProjectionEligibilityStatus.ELIGIBLE, "PIPELINE_VERIFIED_RELATIONSHIP"),
        )
        self.assertEqual(
            map_relationship_verification_status("PARTIALLY_SUPPORTED", "MODERN"),
            (ProjectionEligibilityStatus.ELIGIBLE_AS_PROVISIONAL, "PROVISIONAL_RELATIONSHIP"),
        )
        self.assertEqual(
            map_relationship_verification_status("ALLEGED", "MODERN"),
            (ProjectionEligibilityStatus.ELIGIBLE_AS_ALLEGATION, "ATTRIBUTED_ALLEGATION"),
        )
        self.assertEqual(
            map_relationship_verification_status("DISPUTED", "MODERN"),
            (ProjectionEligibilityStatus.ELIGIBLE_AS_DISPUTED, "DISPUTED_RELATIONSHIP"),
        )
        self.assertEqual(
            map_relationship_verification_status("HISTORICALLY_DOCUMENTED", "HISTORICAL"),
            (ProjectionEligibilityStatus.ELIGIBLE_AS_HISTORICAL, "HISTORICAL_RELATIONSHIP"),
        )
        self.assertEqual(
            map_relationship_verification_status("VERIFIED", "HISTORICAL"),
            (ProjectionEligibilityStatus.ELIGIBLE_AS_HISTORICAL, "HISTORICAL_RELATIONSHIP"),
        )
        for blocked_st in ("UNVERIFIED", "INSUFFICIENT_EVIDENCE", "REJECTED", "UNKNOWN_MYSTERY_STATUS", ""):
            self.assertEqual(
                map_relationship_verification_status(blocked_st, "MODERN"),
                (ProjectionEligibilityStatus.BLOCKED, "NONE"),
                msg=blocked_st,
            )

    # 2. Eligibility engine blocks ambiguous actors, missing evidence, unverified rels, and preserves NOT_REVIEWED
    def test_02_eligibility_gates_and_human_review_separation(self):
        res = evaluate_investigation_projection_eligibility(self.inv)
        s = res["summary"]
        self.assertEqual(s["actors_eligible"], 2)
        self.assertEqual(s["actors_blocked"], 1)  # actor_ambig blocked!
        self.assertEqual(s["relationships_eligible_verified"], 1)
        self.assertEqual(s["relationships_allegation"], 1)
        self.assertEqual(s["relationships_blocked"], 3)  # missing_ev, unverified, ambig_endpoint

        ver_dec = next(d for d in res["relationship_decisions"] if d["postgres_record_id"] == self.rel_verified.id)
        self.assertEqual(ver_dec["pipeline_verification_status"], RelationshipVerificationStatus.VERIFIED)
        self.assertEqual(ver_dec["human_review_status"], "NOT_REVIEWED")
        self.assertEqual(ver_dec["human_validation_count"], 0)
        self.assertEqual(ver_dec["projection_eligibility_status"], ProjectionEligibilityStatus.ELIGIBLE)

    # 3. Preview performs ZERO Neo4j writes
    def test_03_preview_dry_run_zero_neo4j_writes(self):
        prev = preview_investigation_projection(self.inv)
        self.assertTrue(prev["is_dry_run"])
        self.assertEqual(prev["neo4j_writes"], 0)
        n_cnt, r_cnt = _neo4j_count_for_inv(self.inv.investigation_id)
        self.assertEqual((n_cnt, r_cnt), (0, 0))

    # 4. LIVE Neo4j integration: execute, idempotency, concurrency conflict, human rejection + reconciliation, rollback & lineage protection
    def test_04_live_neo4j_execute_idempotent_reconcile_rollback_and_lineage_protection(self):
        lineage_before = TemporalLineageGraph().get_graph_counts()
        self.assertEqual(lineage_before, {"nodes": 47, "relationships": 159})

        # A. Execute live projection v1
        exec1 = execute_investigation_projection(self.inv, triggered_by="test_suite")
        self.assertEqual(exec1["status"], ProjectionRunStatus.COMPLETED)
        self.assertGreater(exec1["projected_nodes"], 0)
        self.assertGreater(exec1["projected_relationships"], 0)
        n1, r1 = _neo4j_count_for_inv(self.inv.investigation_id)
        self.assertEqual(n1, exec1["projected_nodes"])
        self.assertEqual(r1, exec1["projected_relationships"])

        # B. Repeated projection v2 is idempotent in Neo4j (zero duplicate nodes or rels!)
        exec2 = execute_investigation_projection(self.inv, triggered_by="test_suite")
        self.assertEqual(exec2["status"], ProjectionRunStatus.COMPLETED)
        n2, r2 = _neo4j_count_for_inv(self.inv.investigation_id)
        self.assertEqual((n2, r2), (n1, r1))

        # C. Optimistic concurrency mismatch rejected cleanly
        conflict = execute_investigation_projection(self.inv, expected_latest_version=0)
        self.assertEqual(conflict["status"], "VERSION_CONFLICT")

        # D. Shared-element protection: rolling back v1 while v2 is still active preserves shared nodes/rels!
        rb1 = rollback_investigation_projection(self.inv, exec1["projection_id"], reason="Rollback v1 only")
        self.assertEqual(rb1["status"], ProjectionRunStatus.ROLLED_BACK)
        self.assertGreater(rb1["preserved_shared_elements"], 0)
        self.assertEqual(rb1["deleted_nodes"], 0)
        n_after_rb1, r_after_rb1 = _neo4j_count_for_inv(self.inv.investigation_id)
        self.assertEqual((n_after_rb1, r_after_rb1), (n2, r2))

        # E. Human rejection triggers controlled reconciliation removing rejected rel from Neo4j while preserving PG!
        HumanEvaluationAnnotation.objects.create(
            investigation=self.inv,
            record_type="relationship",
            record_id=self.rel_alleged.id,
            dimension=EvaluationDimension.RELATIONSHIP_VERIFICATION,
            label=EvaluationOutcome.INCORRECT,
            rationale="Human reviewer rejected allegation as misattributed.",
            reviewer_id="rev_a9",
        )
        rec = reconcile_investigation_projection(self.inv, triggered_by="test_reconcile")
        self.assertTrue(rec["reconciled"])
        self.assertGreaterEqual(rec["removed_blocked_elements"], 1)
        # PostgreSQL record and A6 status remain intact!
        self.rel_alleged.refresh_from_db()
        self.assertEqual(self.rel_alleged.verification_status, RelationshipVerificationStatus.ALLEGED)

        # F. Roll back remaining active runs (v2 and reconciled v3) -> Neo4j count drops to exactly 0!
        for run in self.inv.projection_runs.filter(status=ProjectionRunStatus.COMPLETED):
            rollback_investigation_projection(self.inv, run.projection_id, reason="Final clean rollback")
        n_end, r_end = _neo4j_count_for_inv(self.inv.investigation_id)
        self.assertEqual((n_end, r_end), (0, 0))

        # G. Historical lineage untouched (exact 47 nodes / 159 relationships)
        lineage_after = TemporalLineageGraph().get_graph_counts()
        self.assertEqual(lineage_after, {"nodes": 47, "relationships": 159})

    # 5. Security & API permissions: GET cannot mutate, unauthorized POST -> 403, arbitrary Cypher -> 400, cross-inv -> 404
    def test_05_security_authorization_cypher_rejection_and_isolation(self):
        inv_id = self.inv.investigation_id
        # GET on execute/rollback -> 405 Method Not Allowed
        self.assertEqual(self.client.get(f"/api/conflict-corridor/investigations/{inv_id}/projection/execute/").status_code, 405)
        self.assertEqual(self.client.get(f"/api/conflict-corridor/investigations/{inv_id}/projection/rollback/").status_code, 405)

        # Unauthorized POST -> 403 Forbidden
        self.assertEqual(
            self.client.post(
                f"/api/conflict-corridor/investigations/{inv_id}/projection/execute/",
                data=json.dumps({}),
                content_type="application/json",
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(
                f"/api/conflict-corridor/investigations/{inv_id}/projection/rollback/",
                data=json.dumps({"projection_id": "FAKE"}),
                content_type="application/json",
            ).status_code,
            403,
        )

        # Arbitrary Cypher rejected with 400 even with operator header
        res_cypher = self.client.post(
            f"/api/conflict-corridor/investigations/{inv_id}/projection/execute/",
            data=json.dumps({"cypher": "MATCH (n) DETACH DELETE n"}),
            content_type="application/json",
            HTTP_X_PROJECTION_OPERATOR="authorized_operator",
        )
        self.assertEqual(res_cypher.status_code, 400)

        # Read-only preview & provenance endpoints work without mutation
        r_prev = self.client.get(f"/api/conflict-corridor/investigations/{inv_id}/projection/preview/")
        self.assertEqual(r_prev.status_code, 200)
        self.assertEqual(r_prev.json()["neo4j_writes"], 0)

        r_prov = self.client.get(
            f"/api/conflict-corridor/investigations/{inv_id}/projection/provenance/relationship/{self.rel_verified.id}/"
        )
        self.assertEqual(r_prov.status_code, 200)
        self.assertEqual(r_prov.json()["human_review_status"], "NOT_REVIEWED")

        # Cross-investigation isolation -> 404
        r_cross = self.client.get(
            f"/api/conflict-corridor/investigations/{self.other_inv.investigation_id}/projection/provenance/relationship/{self.rel_verified.id}/"
        )
        self.assertEqual(r_cross.status_code, 404)
