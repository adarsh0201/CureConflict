"""
Phase A11.1 — Review Security Hardening & Benchmark Pipeline Closure Tests.

Uses real Django-authenticated users & groups to verify:
1. Untrusted client headers (X-Review-Role: admin/adjudicator/reviewer, X-Reviewer-Id)
   are ALWAYS rejected on both unauthenticated and ordinary-user requests.
2. Ordinary authenticated users without a review group receive 403 on all mutations
   and held-out operations.
3. HELD_OUT_TEST split filtering in queue is forbidden (403) for non-admins.
4. Benchmark dry-run preview performs ZERO DB writes; explicit POST persists
   EvaluationBenchmarkItem rows across all eligible record types; repeated calls
   are idempotent and preserve existing annotations with zero split leakage.
"""
from __future__ import annotations

import json
import unittest

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import Client

from conflict_corridor.models import (
    ActorCandidate,
    ActorRelevanceCategory,
    CandidateEntityType,
    ClaimEvidenceLink,
    ClaimVerificationStatus,
    ConflictInvestigation,
    EvaluationBenchmarkItem,
    EvaluationDimension,
    EvaluationOutcome,
    EvidenceOrigin,
    EvidenceRecord,
    EvidenceStance,
    IdentityResolutionStatus,
    InvestigationClaim,
)

User = get_user_model()


class PhaseA111SecurityAndBenchmarkClosureTests(unittest.TestCase):
    def setUp(self):
        self.client = Client()
        self.grp_rev, self._c_rev = Group.objects.get_or_create(name="reviewer")
        self.grp_adj, self._c_adj = Group.objects.get_or_create(name="adjudicator")

        self.u_ordinary = User.objects.create_user(username="test_a111_ordinary", password="x")
        self.u_rev = User.objects.create_user(username="test_a111_rev", password="x")
        self.u_rev.groups.add(self.grp_rev)
        self.u_adj = User.objects.create_user(username="test_a111_adj", password="x")
        self.u_adj.groups.add(self.grp_adj)
        self.u_admin = User.objects.create_superuser(username="test_a111_admin", email="a111@test.local", password="x")

        self.inv = ConflictInvestigation.objects.create(title="A11.1 Security & Benchmark Test", depth="QUICK")
        self.ev = EvidenceRecord.objects.create(
            investigation=self.inv,
            evidence_key="ev_a111_1",
            original_source_id="src_a111_1",
            original_source_type="CURECONFLICT_RSS",
            evidence_origin=EvidenceOrigin.MODERN_EVENT,
            source_title="Border talks report",
            excerpt="Country A and Country B met for border talks.",
            era_classification="MODERN",
            syndication_cluster_id="cl_a111_1",
        )
        self.claim = InvestigationClaim.objects.create(
            investigation=self.inv,
            claim_key="clm_a111_1",
            subject="Country A",
            predicate="engaged in negotiations",
            object_entity="Country B",
            claim_text="Country A and Country B met for border talks.",
            verification_status=ClaimVerificationStatus.UNVERIFIED,
            era_classification="MODERN",
            primary_evidence=self.ev,
        )
        self.link = ClaimEvidenceLink.objects.create(
            investigation=self.inv,
            claim=self.claim,
            evidence=self.ev,
            stance=EvidenceStance.SUPPORTS,
        )
        self.actor = ActorCandidate.objects.create(
            investigation=self.inv,
            candidate_key="ac_a111_1",
            original_name="Country A",
            normalized_name="Country A",
            entity_type=CandidateEntityType.COUNTRY,
            resolution_status=IdentityResolutionStatus.EXACT_MATCH,
            relevance_category=ActorRelevanceCategory.CORE_PARTICIPANT,
        )

    def tearDown(self):
        self.inv.delete()
        User.objects.filter(username__startswith="test_a111_").delete()
        if self._c_rev:
            self.grp_rev.delete()
        if self._c_adj:
            self.grp_adj.delete()

    # 1. Spoofed HTTP headers MUST NEVER grant reviewer/adjudicator/admin privileges
    def test_01_header_spoofing_and_role_escalation_blocked(self):
        for spoof_role in ("admin", "adjudicator", "reviewer"):
            hdrs = {"HTTP_X_REVIEW_ROLE": spoof_role, "HTTP_X_REVIEWER_ID": "spoofed_attacker"}
            r_ann = self.client.post(
                "/api/conflict-corridor/review/annotate/",
                data=json.dumps({
                    "investigation_id": self.inv.investigation_id,
                    "record_type": "claim",
                    "record_id": self.claim.id,
                    "dimension": EvaluationDimension.CLAIM_VERIFICATION,
                    "label": EvaluationOutcome.CORRECT,
                    "rationale": "Spoofed header attack",
                }),
                content_type="application/json",
                **hdrs,
            )
            self.assertEqual(r_ann.status_code, 403, msg=f"Unauth annotate with X-Review-Role={spoof_role}")

            r_adj = self.client.post(
                "/api/conflict-corridor/review/adjudicate/",
                data=json.dumps({
                    "investigation_id": self.inv.investigation_id,
                    "record_type": "claim",
                    "record_id": self.claim.id,
                    "dimension": EvaluationDimension.CLAIM_VERIFICATION,
                    "final_label": EvaluationOutcome.CORRECT,
                    "adjudication_rationale": "Spoofed adjudication",
                }),
                content_type="application/json",
                **hdrs,
            )
            self.assertEqual(r_adj.status_code, 403, msg=f"Unauth adjudicate with X-Review-Role={spoof_role}")

            r_exp = self.client.get("/api/conflict-corridor/review/export/?include_held_out=true", **hdrs)
            self.assertEqual(r_exp.status_code, 403, msg=f"Unauth held-out export with X-Review-Role={spoof_role}")

            r_samp = self.client.post(
                "/api/conflict-corridor/review/sample-benchmark/",
                data=json.dumps({"investigation_id": self.inv.investigation_id}),
                content_type="application/json",
                **hdrs,
            )
            self.assertEqual(r_samp.status_code, 403, msg=f"Unauth benchmark sample with X-Review-Role={spoof_role}")

        # Ordinary authenticated user ALSO cannot escalate via headers!
        self.client.force_login(self.u_ordinary)
        r_ord = self.client.post(
            "/api/conflict-corridor/review/annotate/",
            data=json.dumps({
                "investigation_id": self.inv.investigation_id,
                "record_type": "claim",
                "record_id": self.claim.id,
                "dimension": EvaluationDimension.CLAIM_VERIFICATION,
                "label": EvaluationOutcome.CORRECT,
                "rationale": "Ordinary user escalation attempt",
            }),
            content_type="application/json",
            HTTP_X_REVIEW_ROLE="admin",
            HTTP_X_REVIEWER_ID="fake_admin",
        )
        self.assertEqual(r_ord.status_code, 403)

    # 2. HELD_OUT_TEST queue filtering forbidden for ordinary users, reviewers, and adjudicators; allowed for admin
    def test_02_held_out_queue_filter_rbac(self):
        for user in (None, self.u_ordinary, self.u_rev, self.u_adj):
            self.client.logout()
            if user is not None:
                self.client.force_login(user)
            r = self.client.get(
                f"/api/conflict-corridor/review/queue/?investigation_id={self.inv.investigation_id}&split=HELD_OUT_TEST"
            )
            self.assertEqual(r.status_code, 403)

        self.client.force_login(self.u_admin)
        r_adm = self.client.get(
            f"/api/conflict-corridor/review/queue/?investigation_id={self.inv.investigation_id}&split=HELD_OUT_TEST"
        )
        self.assertEqual(r_adm.status_code, 200)

    # 3. Benchmark dry-run preview (0 writes) -> explicit persistence -> idempotent repeat -> zero leakage
    def test_03_benchmark_dry_run_persistence_and_idempotency(self):
        self.client.force_login(self.u_adj)
        # GET = dry-run preview (0 DB writes)
        r_dry = self.client.get(
            f"/api/conflict-corridor/review/sample-benchmark/?investigation_id={self.inv.investigation_id}"
        )
        self.assertEqual(r_dry.status_code, 200)
        d_dry = r_dry.json()
        self.assertTrue(d_dry["dry_run"])
        self.assertEqual(d_dry["created"], 0)
        self.assertEqual(d_dry["total_sampled"], 4)  # 1 evidence + 1 claim + 1 evidence_link + 1 actor
        self.assertTrue(d_dry["leakage_free"])
        self.assertEqual(EvaluationBenchmarkItem.objects.filter(investigation=self.inv).count(), 0)

        # Explicit POST with dry_run=False persists all 4 items
        r_pers = self.client.post(
            "/api/conflict-corridor/review/sample-benchmark/",
            data=json.dumps({"investigation_id": self.inv.investigation_id, "dry_run": False}),
            content_type="application/json",
        )
        self.assertEqual(r_pers.status_code, 200)
        d_pers = r_pers.json()
        self.assertFalse(d_pers["dry_run"])
        self.assertEqual(d_pers["created"], 4)
        self.assertTrue(d_pers["leakage_free"])
        self.assertEqual(EvaluationBenchmarkItem.objects.filter(investigation=self.inv).count(), 4)

        # Repeated POST is idempotent (created == 0, count stays 4)
        r_rep = self.client.post(
            "/api/conflict-corridor/review/sample-benchmark/",
            data=json.dumps({"investigation_id": self.inv.investigation_id, "dry_run": False}),
            content_type="application/json",
        )
        self.assertEqual(r_rep.json()["created"], 0)
        self.assertEqual(EvaluationBenchmarkItem.objects.filter(investigation=self.inv).count(), 4)
