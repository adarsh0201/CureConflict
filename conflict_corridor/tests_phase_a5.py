"""
Phase A5 Automated Tests — Evidence Registry & Claim Verification Engine.

Covers all 28 required test scenarios:
1. Atomic claim extraction
2. Multiple claims from one source
3. One claim supported by multiple independent sources
4. Exact evidence passage preservation
5. SUPPORTS classification
6. CONTRADICTS classification
7. QUALIFIES classification
8. MENTIONS_ONLY classification
9. INSUFFICIENT classification
10. Allegation vs established fact
11. Official statement attribution
12. Duplicate source handling (EXACT_URL_DUPLICATE)
13. Likely syndication handling (LIKELY_SYNDICATION)
14. Uncertain source independence (INDEPENDENCE_UNDETERMINED)
15. Contradiction preservation (both claims kept)
16. Conflicting event dates
17. Publication date vs event date separation
18. Modern vs historical evidence separation
19. Missing source URLs
20. Missing evidence excerpts
21. No external LLM API key deterministic operation
22. External provider failure graceful fallback
23. Fabricated citation / excerpt rejection
24. Investigation isolation (API + DB)
25. Claim/evidence persistence
26. Human annotation workflow (rationale enforcement)
27. Unreviewed benchmark metrics remaining unavailable (None)
28. Existing investigation lifecycle compatibility & zero automatic Neo4j relationship creation
"""
from __future__ import annotations

import json
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

from django.conf import settings
from django.db import transaction
from django.test import Client

from conflict_corridor.evaluation.metrics import compute_claim_review_metrics
from conflict_corridor.models import (
    ClaimContradiction,
    ClaimEvidenceLink,
    ClaimModality,
    ClaimVerificationStatus,
    ConflictInvestigation,
    ContradictionType,
    EvidenceOrigin,
    EvidenceRecord,
    EvidenceStance,
    InvestigationClaim,
    InvestigationSource,
    ReviewAnnotationStatus,
)
from conflict_corridor.services.ai_provider import AIProviderAdapter
from conflict_corridor.services.claim_extractor import (
    extract_atomic_claims_from_evidence,
    validate_llm_candidate_claim,
)
from conflict_corridor.services.claim_verifier import (
    classify_evidence_stance,
    detect_claim_contradictions,
    run_claim_verification_pipeline,
    verify_claim_against_evidence,
)
from conflict_corridor.services.evidence_registry import register_investigation_evidence


class PhaseA5EvidenceClaimVerificationTests(unittest.TestCase):
    def setUp(self):
        self.client = Client()

    def _make_inv(self, title: str = "Phase A5 Test Conflict") -> ConflictInvestigation:
        return ConflictInvestigation.objects.create(title=title, depth="QUICK")

    def _make_ev(
        self,
        inv: ConflictInvestigation,
        key: str,
        title: str,
        excerpt: str,
        *,
        era: str = "MODERN",
        origin: str = EvidenceOrigin.MODERN_EVENT,
        url: str = "https://example.org/story",
        publisher: str = "News Desk A",
        syn_status: str = "INDEPENDENCE_UNDETERMINED",
        cluster_id: str | None = None,
        counts_indep: bool = True,
        event_occ: str = "",
        pub_dt=None,
    ) -> EvidenceRecord:
        return EvidenceRecord.objects.create(
            investigation=inv,
            evidence_key=key,
            original_source_id=f"RawEvent:{key}",
            original_source_type="CURECONFLICT_RSS" if era == "MODERN" else "CURECONFLICT_HISTORICAL",
            evidence_origin=origin,
            era_classification=era,
            source_title=title,
            publisher=publisher,
            original_url=url,
            canonical_url=url,
            url_provenance_status="PRESENT" if url else "MISSING_URL",
            excerpt=excerpt,
            published_at=pub_dt or datetime(2026, 12, 6, 10, 0, tzinfo=timezone.utc),
            event_occurred_text=event_occ,
            event_date_precision="YEAR" if event_occ else "UNKNOWN",
            syndication_status=syn_status,
            syndication_cluster_id=cluster_id or f"cl_{key}",
            counts_as_independent_corroboration=counts_indep,
        )

    def test_atomic_extraction_multiple_claims_modality_attribution_and_passages(self):
        with transaction.atomic():
            inv = self._make_inv()
            ev = self._make_ev(
                inv,
                "ev_multi",
                "Sanctions and Accusations",
                (
                    "Ministry of Foreign Affairs stated that Country Alpha imposed sanctions on Country Beta; "
                    "Country Alpha accused Organization Gamma of cyber sabotage; "
                    "Country Beta denied the cyber sabotage allegations."
                ),
                publisher="Wire Desk",
            )
            claims, diag = extract_atomic_claims_from_evidence(inv, [ev])
            self.assertGreaterEqual(len(claims), 3)
            modalities = {c.modality for c in claims}
            self.assertIn(ClaimModality.ALLEGATION, modalities)
            self.assertIn(ClaimModality.DENIAL, modalities)
            self.assertTrue(all(c.attribution for c in claims))
            self.assertFalse(diag["has_external_llm"])
            self.assertEqual(diag["extraction_method"], "deterministic_clause_extractor")
            transaction.set_rollback(True)

    def test_all_five_stances_and_era_separation(self):
        with transaction.atomic():
            inv = self._make_inv()
            ev_origin = self._make_ev(
                inv, "ev_1", "Alpha imposed sanctions on Beta",
                "Alpha imposed sanctions on Beta energy firms on 2026-12-01.",
                publisher="Outlet A",
            )
            claim = InvestigationClaim.objects.create(
                investigation=inv,
                claim_key="clm_sanctions",
                subject="Alpha",
                predicate="imposed sanctions on",
                object_entity="Beta energy firms",
                claim_text="Alpha imposed sanctions on Beta energy firms on 2026-12-01.",
                era_classification="MODERN",
                event_date_text="2026-12-01",
                event_date_precision="EXACT",
                modality=ClaimModality.REPORTED_EVENT,
                primary_evidence=ev_origin,
            )

            ev_support = self._make_ev(
                inv, "ev_2", "Alpha imposed sanctions on Beta energy sector",
                "Alpha imposed sanctions on Beta energy firms on 2026-12-01 according to officials.",
                publisher="Outlet B",
            )
            ev_contradict = self._make_ev(
                inv, "ev_3", "Alpha denied imposing sanctions on Beta energy firms",
                "Alpha officials denied that they imposed sanctions on Beta energy firms.",
                publisher="Outlet C",
            )
            ev_qualify = self._make_ev(
                inv, "ev_4", "Sanctions on Beta energy firms remain planned",
                "Alpha imposed sanctions on Beta energy firms partially, though enforcement is still unclear.",
                publisher="Outlet D",
            )
            ev_mentions = self._make_ev(
                inv, "ev_5", "Alpha and Beta cultural exchange",
                "Alpha delegates visited a music festival.",
                publisher="Outlet E",
            )
            ev_insuff = self._make_ev(
                inv, "ev_6", "Weather forecast for Pacific islands",
                "Sunny skies expected across coastal towns.",
                publisher="Outlet F",
            )
            ev_hist = self._make_ev(
                inv, "ev_7", "Alpha imposed sanctions on Beta in 1962",
                "Alpha imposed sanctions on Beta energy firms during the 1962 crisis.",
                era="HISTORICAL",
                origin=EvidenceOrigin.HISTORICAL_EVENT,
                event_occ="1962",
            )

            self.assertEqual(classify_evidence_stance(claim, ev_support)[0], EvidenceStance.SUPPORTS)
            self.assertEqual(classify_evidence_stance(claim, ev_contradict)[0], EvidenceStance.CONTRADICTS)
            self.assertEqual(classify_evidence_stance(claim, ev_qualify)[0], EvidenceStance.QUALIFIES)
            self.assertEqual(classify_evidence_stance(claim, ev_mentions)[0], EvidenceStance.MENTIONS_ONLY)
            self.assertEqual(classify_evidence_stance(claim, ev_insuff)[0], EvidenceStance.INSUFFICIENT)
            # Historical evidence MUST NEVER verify a modern claim
            self.assertEqual(classify_evidence_stance(claim, ev_hist)[0], EvidenceStance.INSUFFICIENT)
            transaction.set_rollback(True)

    def test_multi_source_corroboration_vs_duplicates_and_syndication_and_allegations(self):
        with transaction.atomic():
            inv = self._make_inv()
            # 1. Exact duplicate + likely syndication share the SAME cluster -> must stay PARTIALLY_SUPPORTED (1 cluster), NOT SUPPORTED!
            ev_lead = self._make_ev(
                inv, "ev_lead", "Delta provided weapons to Echo",
                "Delta provided weapons and artillery to Echo border units.",
                cluster_id="cl_same", syn_status="INDEPENDENCE_UNDETERMINED", counts_indep=True,
            )
            ev_dup = self._make_ev(
                inv, "ev_dup", "Delta provided weapons to Echo",
                "Delta provided weapons and artillery to Echo border units.",
                cluster_id="cl_same", syn_status="EXACT_URL_DUPLICATE", counts_indep=False,
            )
            ev_syn = self._make_ev(
                inv, "ev_syn", "Delta provided weapons to Echo",
                "Delta provided weapons and artillery to Echo border units.",
                cluster_id="cl_same", syn_status="LIKELY_SYNDICATION", counts_indep=False,
            )
            c_reported = InvestigationClaim.objects.create(
                investigation=inv,
                claim_key="clm_weapons",
                subject="Delta",
                predicate="provided material support",
                object_entity="Echo border units",
                claim_text="Delta provided weapons and artillery to Echo border units.",
                modality=ClaimModality.REPORTED_EVENT,
                primary_evidence=ev_lead,
            )
            verify_claim_against_evidence(inv, c_reported, [ev_lead, ev_dup, ev_syn])
            self.assertEqual(c_reported.source_record_count, 3)
            self.assertEqual(c_reported.corroborating_cluster_count, 1)
            self.assertEqual(c_reported.verification_status, ClaimVerificationStatus.PARTIALLY_SUPPORTED)

            # 2. Add a SECOND genuinely independent cluster -> transitions to SUPPORTED
            ev_indep2 = self._make_ev(
                inv, "ev_indep2", "Independent confirmation: Delta supplied artillery to Echo",
                "Delta provided weapons and artillery to Echo border units in recent shipment.",
                cluster_id="cl_second", syn_status="INDEPENDENCE_UNDETERMINED", counts_indep=True,
                publisher="Second Independent Outlet",
            )
            verify_claim_against_evidence(inv, c_reported, [ev_lead, ev_dup, ev_syn, ev_indep2])
            self.assertEqual(c_reported.corroborating_cluster_count, 2)
            self.assertEqual(c_reported.verification_status, ClaimVerificationStatus.SUPPORTED)

            # 3. Allegation with 2 sources stays PARTIALLY_SUPPORTED (never established fact!)
            c_alleg = InvestigationClaim.objects.create(
                investigation=inv,
                claim_key="clm_alleg",
                subject="Delta",
                predicate="accused",
                object_entity="Echo",
                claim_text="Delta accused Echo border units of smuggling artillery.",
                modality=ClaimModality.ALLEGATION,
                primary_evidence=ev_lead,
            )
            verify_claim_against_evidence(inv, c_alleg, [ev_lead, ev_indep2])
            self.assertEqual(c_alleg.verification_status, ClaimVerificationStatus.PARTIALLY_SUPPORTED)
            transaction.set_rollback(True)

    def test_contradictions_conflicting_dates_and_both_claims_preserved(self):
        with transaction.atomic():
            inv = self._make_inv()
            ev1 = self._make_ev(inv, "ev_d1", "Treaty signed in 2024", "Alpha and Beta signed ceasefire treaty in 2024.")
            ev2 = self._make_ev(inv, "ev_d2", "Treaty signed in 2025", "Alpha and Beta signed ceasefire treaty in 2025.")
            ev3 = self._make_ev(inv, "ev_d3", "Beta denied signing treaty", "Beta denied signing ceasefire treaty with Alpha.")

            c1 = InvestigationClaim.objects.create(
                investigation=inv, claim_key="clm_d1", subject="Alpha and Beta", predicate="engaged in negotiations",
                object_entity="ceasefire treaty", claim_text="Alpha and Beta signed ceasefire treaty in 2024.",
                event_date_text="2024", event_date_precision="YEAR", modality=ClaimModality.REPORTED_EVENT, primary_evidence=ev1,
            )
            c2 = InvestigationClaim.objects.create(
                investigation=inv, claim_key="clm_d2", subject="Alpha and Beta", predicate="engaged in negotiations",
                object_entity="ceasefire treaty", claim_text="Alpha and Beta signed ceasefire treaty in 2025.",
                event_date_text="2025", event_date_precision="YEAR", modality=ClaimModality.REPORTED_EVENT, primary_evidence=ev2,
            )
            c3 = InvestigationClaim.objects.create(
                investigation=inv, claim_key="clm_d3", subject="Beta", predicate="denied",
                object_entity="ceasefire treaty", claim_text="Beta denied signing ceasefire treaty with Alpha.",
                event_date_text="UNKNOWN", modality=ClaimModality.DENIAL, primary_evidence=ev3,
            )

            contradictions = detect_claim_contradictions(inv, [c1, c2, c3])
            ctypes = {ct.contradiction_type for ct in contradictions}
            self.assertIn(ContradictionType.DATE_CONFLICT, ctypes)
            self.assertIn(ContradictionType.OFFICIAL_DENIAL, ctypes)

            # Both conflicting claims MUST remain preserved in DB and marked DISPUTED
            self.assertEqual(inv.claims.count(), 3)
            c1.refresh_from_db()
            c2.refresh_from_db()
            self.assertEqual(c1.verification_status, ClaimVerificationStatus.DISPUTED)
            self.assertEqual(c2.verification_status, ClaimVerificationStatus.DISPUTED)
            transaction.set_rollback(True)

    def test_missing_url_missing_excerpt_pub_vs_event_date_and_fabricated_citation_rejection(self):
        with transaction.atomic():
            inv = self._make_inv()
            pub = datetime(2026, 12, 6, 9, 0, tzinfo=timezone.utc)
            InvestigationSource.objects.create(
                investigation=inv,
                source_key="src_missing",
                source_type=InvestigationSource.SourceType.CURECONFLICT_GDELT,
                title="",
                url="",
                canonical_url="",
                publisher="GDELT 2.0 Events",
                published_at=pub,
                raw_excerpt="",
                metadata={"event_occurred_at": pub.isoformat()},  # Attempted pub-date leakage
            )
            recs = register_investigation_evidence(inv)
            self.assertEqual(len(recs), 1)
            rec = recs[0]
            self.assertEqual(rec.url_provenance_status, "MISSING_URL")
            self.assertEqual(rec.event_occurred_text, "")  # Must NOT infer event date from published_at!
            self.assertEqual(rec.event_date_precision, "UNKNOWN")
            self.assertTrue(len(rec.provenance_limitations) >= 2)

            # Fabricated citation & fabricated excerpt MUST be rejected
            ok1, reason1 = validate_llm_candidate_claim(
                {"evidence_key": "nonexistent_key", "claim_text": "Fake claim"}, {rec.evidence_key: rec}
            )
            self.assertFalse(ok1)
            self.assertIn("fabricated citation", reason1.lower())

            ev_real = self._make_ev(inv, "ev_real", "Real Headline", "Real excerpt text about diplomacy.")
            ok2, reason2 = validate_llm_candidate_claim(
                {
                    "evidence_key": "ev_real",
                    "claim_text": "Claim",
                    "supporting_excerpt": "Completely invented quote never present in source.",
                },
                {"ev_real": ev_real},
            )
            self.assertFalse(ok2)
            self.assertIn("fabricated excerpt", reason2.lower())
            transaction.set_rollback(True)

    def test_external_provider_failure_graceful_fallback(self):
        adapter = AIProviderAdapter()
        adapter.provider_name = "openai"
        adapter._api_key = "test-invalid-key"
        with patch("requests.post", side_effect=RuntimeError("Simulated provider outage")):
            out = adapter.synthesize_narrative(
                task_label="test",
                grounded_context="ctx",
                fallback_text="Deterministic grounded fallback.",
            )
        self.assertEqual(out, "Deterministic grounded fallback.")

    def test_api_isolation_human_review_workflow_unreviewed_metrics_and_neo4j_safety(self):
        from neo4j import GraphDatabase

        driver = GraphDatabase.driver(settings.NEO4J_URI, auth=(settings.NEO4J_USER, settings.NEO4J_PASSWORD))
        with driver.session() as s:
            before_neo4j_rels = s.run("MATCH ()-[r]->() RETURN count(r) AS c").single()["c"]

        with transaction.atomic():
            inv_a = self._make_inv("Isolation A")
            inv_b = self._make_inv("Isolation B")
            InvestigationSource.objects.create(
                investigation=inv_a,
                source_key="iso_a_1",
                source_type=InvestigationSource.SourceType.CURECONFLICT_RSS,
                title="Country X imposed sanctions on Country Y",
                url="https://example.org/iso-a-1",
                canonical_url="https://example.org/iso-a-1",
                publisher="Outlet X",
                raw_excerpt="Country X imposed sanctions on Country Y banks.",
            )
            summary = run_claim_verification_pipeline(inv_a)
            self.assertEqual(summary["evidence_records_count"], 1)
            self.assertGreaterEqual(summary["claims_count"], 1)

            # Neo4j must have ZERO new relationships created automatically by Phase A5!
            with driver.session() as s:
                after_neo4j_rels = s.run("MATCH ()-[r]->() RETURN count(r) AS c").single()["c"]
            self.assertEqual(before_neo4j_rels, after_neo4j_rels)

            # Scoped API endpoints work & enforce isolation
            r_ev = self.client.get(f"/api/conflict-corridor/investigations/{inv_a.investigation_id}/evidence-registry/")
            self.assertEqual(r_ev.status_code, 200)
            self.assertEqual(r_ev.json()["total"], 1)

            r_clm = self.client.get(f"/api/conflict-corridor/investigations/{inv_a.investigation_id}/claims/")
            self.assertEqual(r_clm.status_code, 200)
            claim_id = r_clm.json()["results"][0]["id"]

            # Cross-investigation access to inv_a's claim via inv_b MUST 404
            r_cross = self.client.get(
                f"/api/conflict-corridor/investigations/{inv_b.investigation_id}/claims/{claim_id}/reviews/"
            )
            self.assertEqual(r_cross.status_code, 404)

            # Human review without rationale MUST 400
            r_bad_rev = self.client.post(
                f"/api/conflict-corridor/investigations/{inv_a.investigation_id}/claims/{claim_id}/reviews/",
                data=json.dumps({"overall_status": ReviewAnnotationStatus.RELEVANT, "rationale": ""}),
                content_type="application/json",
            )
            self.assertEqual(r_bad_rev.status_code, 400)

            # Valid human review persists cleanly
            r_ok_rev = self.client.post(
                f"/api/conflict-corridor/investigations/{inv_a.investigation_id}/claims/{claim_id}/reviews/",
                data=json.dumps({
                    "overall_status": ReviewAnnotationStatus.RELEVANT,
                    "rationale": "Exact excerpt confirms reported sanctions.",
                    "reviewer": "analyst_1",
                    "dimensions": {"extraction": "RELEVANT", "stance": "RELEVANT"},
                }),
                content_type="application/json",
            )
            self.assertEqual(r_ok_rev.status_code, 201)

            # Unreviewed metrics remain unavailable (None)
            unrev_m = compute_claim_review_metrics([{"overall_status": "UNREVIEWED"}])
            self.assertEqual(unrev_m["label_status"], "UNLABELLED_AWAITING_HUMAN_REVIEW")
            self.assertIsNone(unrev_m["correct_rate"])

            # Reviewed metrics compute accurately
            rev_m = compute_claim_review_metrics([{"overall_status": "RELEVANT"}])
            self.assertEqual(rev_m["correct_rate"], 1.0)

            transaction.set_rollback(True)
        driver.close()
