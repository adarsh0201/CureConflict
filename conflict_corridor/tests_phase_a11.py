"""
Phase A11 — Human Evaluation & Evidence Review Workspace Tests (All 20 Invariants).

Uses genuine Django-authenticated users & groups (cleaned up in tearDown) —
zero spoofable client headers.
"""
from __future__ import annotations

import json
import unittest
from datetime import datetime, timezone

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import Client

from conflict_corridor.models import (
    ActorCandidate,
    ActorRelevanceCategory,
    AdjudicationStatus,
    BenchmarkSplit,
    CandidateEntityType,
    ClaimVerificationStatus,
    ConflictInvestigation,
    EvaluationBenchmarkItem,
    EvaluationDimension,
    EvaluationOutcome,
    EvidenceOrigin,
    EvidenceRecord,
    HumanEvaluationAnnotation,
    IdentityResolutionStatus,
    InvestigationClaim,
    RelationshipVerificationStatus,
    VerifiedRelationshipCandidate,
)
from conflict_corridor.services.graph_projection_eligibility import get_human_review_state
from linking.lineage_graph import TemporalLineageGraph

User = get_user_model()


class PhaseA11ReviewWorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.client = Client()
        self.grp_rev, self._created_grp_rev = Group.objects.get_or_create(name="reviewer")
        self.grp_adj, self._created_grp_adj = Group.objects.get_or_create(name="adjudicator")

        self.u_rev1 = User.objects.create_user(username="test_a11_rev1", password="x")
        self.u_rev1.groups.add(self.grp_rev)
        self.u_rev2 = User.objects.create_user(username="test_a11_rev2", password="x")
        self.u_rev2.groups.add(self.grp_rev)
        self.u_adj = User.objects.create_user(username="test_a11_adj", password="x")
        self.u_adj.groups.add(self.grp_adj)
        self.u_admin = User.objects.create_superuser(username="test_a11_admin", email="a@test.local", password="x")

        self.inv = ConflictInvestigation.objects.create(title="Phase A11 Review Test", depth="QUICK")
        self.other_inv = ConflictInvestigation.objects.create(title="Phase A11 Other Inv", depth="QUICK")

        self.ev_mod = EvidenceRecord.objects.create(
            investigation=self.inv,
            evidence_key="ev_a11_mod",
            original_source_id="src_a11_1",
            original_source_type="CURECONFLICT_RSS",
            evidence_origin=EvidenceOrigin.MODERN_EVENT,
            source_title="Modern diplomatic report",
            publisher="OutletA",
            canonical_url="https://outleta.example/a11",
            url_provenance_status="PRESENT",
            excerpt="Country X and Country Y signed a ceasefire monitor agreement.",
            era_classification="MODERN",
            syndication_status="LIKELY_SYNDICATION",
            syndication_cluster_id="cl_a11_wire",
            published_at=datetime(2025, 3, 15, tzinfo=timezone.utc),
        )
        self.ev_hist = EvidenceRecord.objects.create(
            investigation=self.inv,
            evidence_key="ev_a11_hist",
            original_source_id="hist_a11_1962",
            original_source_type="CURECONFLICT_HISTORICAL",
            evidence_origin=EvidenceOrigin.HISTORICAL_EVENT,
            source_title="1962 historical border record",
            publisher="TrackA",
            excerpt="In 1962 a border commission convened.",
            era_classification="HISTORICAL",
            event_occurred_text="1962",
            event_date_precision="YEAR",
            syndication_cluster_id="cl_a11_hist",
        )
        self.claim = InvestigationClaim.objects.create(
            investigation=self.inv,
            claim_key="clm_a11_1",
            subject="Country X",
            predicate="engaged in negotiations",
            object_entity="Country Y",
            claim_text="Country X and Country Y signed a ceasefire monitor agreement.",
            verification_status=ClaimVerificationStatus.SUPPORTED,
            era_classification="MODERN",
            primary_evidence=self.ev_mod,
        )
        self.actor = ActorCandidate.objects.create(
            investigation=self.inv,
            candidate_key="ac_a11_x",
            original_name="Country X",
            normalized_name="Country X",
            entity_type=CandidateEntityType.COUNTRY,
            resolution_status=IdentityResolutionStatus.EXACT_MATCH,
            relevance_category=ActorRelevanceCategory.CORE_PARTICIPANT,
            supporting_claim_ids=[self.claim.id],
            supporting_evidence_ids=[self.ev_mod.id],
        )
        self.actor_y = ActorCandidate.objects.create(
            investigation=self.inv,
            candidate_key="ac_a11_y",
            original_name="Country Y",
            normalized_name="Country Y",
            entity_type=CandidateEntityType.COUNTRY,
            resolution_status=IdentityResolutionStatus.EXACT_MATCH,
            relevance_category=ActorRelevanceCategory.CORE_PARTICIPANT,
            supporting_claim_ids=[self.claim.id],
            supporting_evidence_ids=[self.ev_mod.id],
        )
        self.rel = VerifiedRelationshipCandidate.objects.create(
            investigation=self.inv,
            rel_candidate_key="rc_a11_1",
            source_actor=self.actor,
            target_actor=self.actor_y,
            original_predicate="engaged in negotiations",
            normalized_relationship_type="DIPLOMATIC_NEGOTIATION",
            claim=self.claim,
            original_claim_text=self.claim.claim_text,
            evidence_ids=[self.ev_mod.id],
            verification_status=RelationshipVerificationStatus.VERIFIED,
            era_classification="MODERN",
        )

    def tearDown(self):
        self.inv.delete()
        self.other_inv.delete()
        User.objects.filter(username__startswith="test_a11_").delete()
        if self._created_grp_rev:
            self.grp_rev.delete()
        if self._created_grp_adj:
            self.grp_adj.delete()

    def test_01_dashboard_queue_era_separation_and_syndication_visibility(self):
        r_dash = self.client.get(f"/api/conflict-corridor/review/dashboard/?investigation_id={self.inv.investigation_id}")
        self.assertEqual(r_dash.status_code, 200)
        d = r_dash.json()
        self.assertEqual(d["summary"]["total_eligible_items"], 6)
        self.assertEqual(d["summary"]["benchmark_items_count"], 0)
        self.assertEqual(len(d["dimensions"]), 12)
        for dim_row in d["dimensions"]:
            self.assertEqual(dim_row["metric_status"], "UNLABELLED_AWAITING_HUMAN_REVIEW")
            self.assertIsNone(dim_row["accuracy"])
            self.assertFalse(dim_row["calibration_ready"])

        q_hist = self.client.get(
            f"/api/conflict-corridor/review/queue/?investigation_id={self.inv.investigation_id}&dimension=RETRIEVAL_RELEVANCE&era=HISTORICAL"
        ).json()
        self.assertEqual(q_hist["total"], 1)
        self.assertEqual(q_hist["items"][0]["era"], "HISTORICAL")

        self.client.force_login(self.u_rev1)
        det = self.client.get(
            f"/api/conflict-corridor/review/item/{self.inv.investigation_id}/evidence/{self.ev_mod.id}/?dimension=SOURCE_INDEPENDENCE",
        ).json()
        self.assertEqual(det["what_source_explicitly_says"]["syndication_status"], "LIKELY_SYNDICATION")

    def test_02_blind_independent_review_rbac_adjudication_and_preservation(self):
        lineage_before = TemporalLineageGraph().get_graph_counts()

        # Unauthenticated -> 403
        unauth = self.client.post(
            "/api/conflict-corridor/review/annotate/",
            data=json.dumps({
                "investigation_id": self.inv.investigation_id,
                "record_type": "claim",
                "record_id": self.claim.id,
                "dimension": EvaluationDimension.CLAIM_VERIFICATION,
                "label": EvaluationOutcome.CORRECT,
                "rationale": "Unauthorized attempt",
            }),
            content_type="application/json",
        )
        self.assertEqual(unauth.status_code, 403)

        self.client.force_login(self.u_rev1)
        # Missing rationale -> 400
        no_rat = self.client.post(
            "/api/conflict-corridor/review/annotate/",
            data=json.dumps({
                "investigation_id": self.inv.investigation_id,
                "record_type": "claim",
                "record_id": self.claim.id,
                "dimension": EvaluationDimension.CLAIM_VERIFICATION,
                "label": EvaluationOutcome.CORRECT,
                "rationale": "",
            }),
            content_type="application/json",
        )
        self.assertEqual(no_rat.status_code, 400)

        # Cross-investigation record -> 404
        cross = self.client.post(
            "/api/conflict-corridor/review/annotate/",
            data=json.dumps({
                "investigation_id": self.other_inv.investigation_id,
                "record_type": "claim",
                "record_id": self.claim.id,
                "dimension": EvaluationDimension.CLAIM_VERIFICATION,
                "label": EvaluationOutcome.CORRECT,
                "rationale": "Cross-inv attempt",
            }),
            content_type="application/json",
        )
        self.assertEqual(cross.status_code, 404)

        # Reviewer 1 submits independent review
        r1 = self.client.post(
            "/api/conflict-corridor/review/annotate/",
            data=json.dumps({
                "investigation_id": self.inv.investigation_id,
                "record_type": "claim",
                "record_id": self.claim.id,
                "dimension": EvaluationDimension.CLAIM_VERIFICATION,
                "label": EvaluationOutcome.CORRECT,
                "specific_label": "CORRECTLY_REPRESENTED",
                "rationale": "Claim matches source text.",
            }),
            content_type="application/json",
        )
        self.assertEqual(r1.status_code, 201)
        r1_id = r1.json()["id"]

        # Switch to Reviewer 2: blind isolation hides Reviewer 1's review!
        self.client.force_login(self.u_rev2)
        det_r2_before = self.client.get(
            f"/api/conflict-corridor/review/item/{self.inv.investigation_id}/claim/{self.claim.id}/?dimension=CLAIM_VERIFICATION",
        ).json()
        self.assertTrue(det_r2_before["peer_reviews_hidden_for_blind_isolation"])
        self.assertEqual(det_r2_before["visible_annotation_history"], [])

        # Reviewer 2 CANNOT supersede Reviewer 1's annotation -> 403
        steal = self.client.post(
            "/api/conflict-corridor/review/annotate/",
            data=json.dumps({
                "investigation_id": self.inv.investigation_id,
                "record_type": "claim",
                "record_id": self.claim.id,
                "dimension": EvaluationDimension.CLAIM_VERIFICATION,
                "label": EvaluationOutcome.INCORRECT,
                "rationale": "Trying to overwrite rev_1",
                "supersedes_id": r1_id,
            }),
            content_type="application/json",
        )
        self.assertEqual(steal.status_code, 403)

        # Reviewer 2 submits conflicting independent review -> DISAGREED detected!
        r2 = self.client.post(
            "/api/conflict-corridor/review/annotate/",
            data=json.dumps({
                "investigation_id": self.inv.investigation_id,
                "record_type": "claim",
                "record_id": self.claim.id,
                "dimension": EvaluationDimension.CLAIM_VERIFICATION,
                "label": EvaluationOutcome.INCORRECT,
                "specific_label": "UNSUPPORTED_INFERENCE",
                "rationale": "Syndicated single wire source cannot support SUPPORTED status.",
            }),
            content_type="application/json",
        )
        self.assertEqual(r2.status_code, 201)
        self.assertEqual(r2.json()["adjudication_status"], AdjudicationStatus.DISAGREED)

        # Standard reviewer CANNOT adjudicate -> 403
        adj_forbid = self.client.post(
            "/api/conflict-corridor/review/adjudicate/",
            data=json.dumps({
                "investigation_id": self.inv.investigation_id,
                "record_type": "claim",
                "record_id": self.claim.id,
                "dimension": EvaluationDimension.CLAIM_VERIFICATION,
                "final_label": EvaluationOutcome.INCORRECT,
                "adjudication_rationale": "Reviewer attempting adjudication",
            }),
            content_type="application/json",
        )
        self.assertEqual(adj_forbid.status_code, 403)

        # Authorized adjudicator resolves disagreement
        self.client.force_login(self.u_adj)
        adj_ok = self.client.post(
            "/api/conflict-corridor/review/adjudicate/",
            data=json.dumps({
                "investigation_id": self.inv.investigation_id,
                "record_type": "claim",
                "record_id": self.claim.id,
                "dimension": EvaluationDimension.CLAIM_VERIFICATION,
                "final_label": EvaluationOutcome.INCORRECT,
                "adjudication_rationale": "Confirmed source is LIKELY_SYNDICATION; SUPPORTED was unjustified.",
            }),
            content_type="application/json",
        )
        self.assertEqual(adj_ok.status_code, 201)
        self.assertFalse(adj_ok.json()["is_independent_review"])
        self.assertEqual(HumanEvaluationAnnotation.objects.filter(investigation=self.inv).count(), 3)

        self.claim.refresh_from_db()
        self.assertEqual(self.claim.verification_status, ClaimVerificationStatus.SUPPORTED)
        hum_state = get_human_review_state(self.inv, "claim", self.claim.id)
        self.assertEqual(hum_state["human_review_status"], "HUMAN_REJECTED")
        self.assertEqual(TemporalLineageGraph().get_graph_counts(), lineage_before)

    def test_03_benchmark_sampling_held_out_protection_and_dataset_export(self):
        self.client.force_login(self.u_adj)
        r_samp = self.client.post(
            "/api/conflict-corridor/review/sample-benchmark/",
            data=json.dumps({"investigation_id": self.inv.investigation_id, "dry_run": False}),
            content_type="application/json",
        )
        self.assertEqual(r_samp.status_code, 200)
        self.assertTrue(r_samp.json()["leakage_free"])
        self.assertGreaterEqual(r_samp.json()["created"], 4)

        bm_ho, _ = EvaluationBenchmarkItem.objects.update_or_create(
            investigation=self.inv,
            record_type="relationship",
            record_id=self.rel.id,
            defaults={
                "item_key": f"bm_rel_{self.rel.id}",
                "benchmark_category": "REL_TEST",
                "split": BenchmarkSplit.HELD_OUT_TEST,
            },
        )
        HumanEvaluationAnnotation.objects.create(
            investigation=self.inv,
            benchmark_item=bm_ho,
            record_type="relationship",
            record_id=self.rel.id,
            dimension=EvaluationDimension.RELATIONSHIP_VERIFICATION,
            label=EvaluationOutcome.CORRECT,
            rationale="Held-out test annotation.",
            reviewer_id="test_a11_rev1",
        )

        self.client.force_login(self.u_rev2)
        q_rev = self.client.get(
            f"/api/conflict-corridor/review/queue/?investigation_id={self.inv.investigation_id}&dimension=RELATIONSHIP_VERIFICATION",
        ).json()
        self.assertEqual(q_rev["items"][0]["benchmark_split"], "PROTECTED")

        exp_default = self.client.get("/api/conflict-corridor/review/export/").json()
        self.assertFalse(exp_default["held_out_included"])
        self.assertEqual(exp_default["annotation_count"], 0)

        exp_forbid = self.client.get("/api/conflict-corridor/review/export/?include_held_out=true")
        self.assertEqual(exp_forbid.status_code, 403)

        self.client.force_login(self.u_admin)
        exp_admin = self.client.get("/api/conflict-corridor/review/export/?include_held_out=true")
        self.assertEqual(exp_admin.status_code, 200)
        self.assertTrue(exp_admin.json()["held_out_included"])
        self.assertEqual(exp_admin.json()["annotation_count"], 1)
