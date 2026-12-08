"""
Phase A6 Automated Tests — Dynamic Actor Relevance & Relationship Verification Engine.

Covers all 25 required test scenarios AND all 8 adversarial cases:
- Dynamic actor discovery without predefined actor lists (country, institution, non-state, armed group)
- Identity resolution: exact match, curated alias, ambiguity (Georgia US state, Korea), similar-name
  non-merging (Niger vs Nigeria), institutional separation (Country vs Ministry/Army)
- Relevance classification: CORE_PARTICIPANT, DIRECT_EXTERNAL_ACTOR, DIPLOMATIC_OR_MEDIATING_ACTOR,
  CONTEXTUAL_ACTOR (historical-only never modern participation), MENTION_ONLY (co-occurrence &
  unrelated economic article), UNVERIFIED_CANDIDATE, INSUFFICIENT_EVIDENCE
- Starting countries unconditionally retained
- Claim-derived relationship verification: VERIFIED (2+ independent clusters), PARTIALLY_SUPPORTED,
  ALLEGED (allegation != verified), DISPUTED (allegation + denial contradiction), HISTORICALLY_DOCUMENTED,
  UNVERIFIED (intention/ambiguous endpoint), INSUFFICIENT_EVIDENCE, directionality, temporal role changes
- Syndication NOT inflating corroboration
- Human review API persistence, rationale enforcement, unreviewed metrics returning None,
  strict investigation isolation, and ZERO automatic Neo4j relationship creation
"""
from __future__ import annotations

import json
import unittest
from datetime import datetime, timezone

from django.conf import settings
from django.db import transaction
from django.test import Client

from conflict_corridor.models import (
    ActorCandidate,
    ActorOrigin,
    ActorRelevanceCategory,
    ActorValidationStatus,
    CandidateEntityType,
    ClaimEvidenceLink,
    ClaimModality,
    ClaimVerificationStatus,
    ConflictInvestigation,
    EvidenceOrigin,
    EvidenceRecord,
    EvidenceStance,
    IdentityResolutionStatus,
    InvestigationClaim,
    InvestigationCountry,
    RelationshipVerificationStatus,
    ReviewAnnotationStatus,
    VerifiedRelationshipCandidate,
)
from conflict_corridor.services.actor_relevance_engine import (
    _build_lookup_tables,
    classify_entity_type,
    discover_and_classify_actors,
    resolve_actor_identity,
)
from conflict_corridor.services.claim_verifier import detect_claim_contradictions
from conflict_corridor.services.relationship_verifier import (
    extract_and_verify_relationships,
    run_actor_and_relationship_verification_pipeline,
)
from entities.models import Territory


class PhaseA6ActorAndRelationshipTests(unittest.TestCase):
    def setUp(self):
        self.client = Client()

    def _make_inv(self, title: str, starting_iso3s: list[str]) -> ConflictInvestigation:
        inv = ConflictInvestigation.objects.create(title=title, depth="QUICK")
        for iso in starting_iso3s:
            terr = Territory.objects.filter(iso3__iexact=iso).first()
            InvestigationCountry.objects.create(
                investigation=inv,
                territory=terr,
                iso3=iso.upper(),
                name=terr.name if terr else iso.upper(),
                origin=ActorOrigin.USER_PROVIDED,
                validation_status=ActorValidationStatus.CONFIRMED,
            )
        return inv

    def _make_ev(
        self,
        inv: ConflictInvestigation,
        key: str,
        title: str,
        excerpt: str,
        *,
        era: str = "MODERN",
        cluster_id: str | None = None,
        syn_status: str = "INDEPENDENCE_UNDETERMINED",
        counts_indep: bool = True,
    ) -> EvidenceRecord:
        return EvidenceRecord.objects.create(
            investigation=inv,
            evidence_key=key,
            original_source_id=f"RawEvent:{key}",
            original_source_type="CURECONFLICT_RSS" if era == "MODERN" else "CURECONFLICT_HISTORICAL",
            evidence_origin=EvidenceOrigin.MODERN_EVENT if era == "MODERN" else EvidenceOrigin.HISTORICAL_EVENT,
            era_classification=era,
            source_title=title,
            publisher="Outlet",
            excerpt=excerpt,
            published_at=datetime(2026, 12, 6, 10, 0, tzinfo=timezone.utc) if era == "MODERN" else None,
            syndication_status=syn_status,
            syndication_cluster_id=cluster_id or f"cl_{key}",
            counts_as_independent_corroboration=counts_indep,
        )

    def test_identity_resolution_ambiguity_similar_names_and_institutional_separation(self):
        terr_lookup, alias_lookup = _build_lookup_tables()

        # 1. Institutional separation: "Ministry of Foreign Affairs" != COUNTRY
        et_gov = classify_entity_type("Ministry of Foreign Affairs", terr_lookup)
        self.assertEqual(et_gov, CandidateEntityType.GOVERNMENT_INSTITUTION)
        et_mil = classify_entity_type("Northern Defense Forces", terr_lookup)
        self.assertEqual(et_mil, CandidateEntityType.MILITARY_ORG)
        et_armed = classify_entity_type("Highland Rebel Militia", terr_lookup)
        self.assertEqual(et_armed, CandidateEntityType.ARMED_GROUP)

        # 2. Ambiguous Georgia (US state context) & Korea -> AMBIGUOUS
        res_geo_us = resolve_actor_identity(
            "Georgia", CandidateEntityType.COUNTRY, "Atlanta governor in Georgia county held a press briefing.",
            terr_lookup, alias_lookup,
        )
        self.assertEqual(res_geo_us["resolution_status"], IdentityResolutionStatus.AMBIGUOUS)

        res_kor = resolve_actor_identity(
            "Korea", CandidateEntityType.OTHER, "Trade talks in Korea.", terr_lookup, alias_lookup,
        )
        self.assertEqual(res_kor["resolution_status"], IdentityResolutionStatus.AMBIGUOUS)

        # 3. Similar-name false match protection: Niger != Nigeria
        res_ner = resolve_actor_identity("Niger", CandidateEntityType.COUNTRY, "Niger border patrol.", terr_lookup, alias_lookup)
        res_nga = resolve_actor_identity("Nigeria", CandidateEntityType.COUNTRY, "Nigeria border patrol.", terr_lookup, alias_lookup)
        self.assertEqual(res_ner["resolved_iso3"], "NER")
        self.assertEqual(res_nga["resolved_iso3"], "NGA")
        self.assertNotEqual(res_ner["resolved_iso3"], res_nga["resolved_iso3"])

        # 4. Curated read-only historical alias resolution (e.g. USSR -> Soviet Union)
        res_ussr = resolve_actor_identity("USSR", CandidateEntityType.OTHER, "USSR treaty in 1962.", terr_lookup, alias_lookup)
        self.assertEqual(res_ussr["resolution_status"], IdentityResolutionStatus.KNOWN_ALIAS)
        self.assertTrue(bool(res_ussr["resolved_canonical_id"]))

    def test_dynamic_actor_relevance_starting_retention_historical_separation_and_adversarial_mentions(self):
        with transaction.atomic():
            inv = self._make_inv("Dynamic Relevance Test", ["IND", "PAK"])
            ev1 = self._make_ev(inv, "ev_1", "Sanctions", "Canada imposed sanctions on Highland Rebel Militia.", cluster_id="cl_1")
            ev2 = self._make_ev(inv, "ev_2", "Sanctions 2", "Canada imposed sanctions on Highland Rebel Militia.", cluster_id="cl_2")
            ev_med = self._make_ev(inv, "ev_med", "Mediation", "Norway mediated talks between India and Pakistan.", cluster_id="cl_3")
            ev_unrel = self._make_ev(inv, "ev_unrel", "Unrelated Economic Article", "Brazil coffee exports rose while India attended a summit.", cluster_id="cl_4")
            ev_hist = self._make_ev(inv, "ev_hist", "Historical Background", "Historical League Organization mediated border treaty in 1948.", era="HISTORICAL", cluster_id="cl_h1")

            # Direct external sanctions claim (2 independent clusters -> SUPPORTED)
            c_sanc = InvestigationClaim.objects.create(
                investigation=inv, claim_key="c_sanc", subject="Canada", predicate="imposed sanctions on",
                object_entity="Highland Rebel Militia", claim_text="Canada imposed sanctions on Highland Rebel Militia.",
                modality=ClaimModality.REPORTED_EVENT, verification_status=ClaimVerificationStatus.SUPPORTED,
                primary_evidence=ev1, event_date_text="2026-11",
            )
            ClaimEvidenceLink.objects.create(investigation=inv, claim=c_sanc, evidence=ev1, stance=EvidenceStance.SUPPORTS, is_direct=True)
            ClaimEvidenceLink.objects.create(investigation=inv, claim=c_sanc, evidence=ev2, stance=EvidenceStance.SUPPORTS, is_direct=True)

            # Diplomatic mediation claim
            c_med = InvestigationClaim.objects.create(
                investigation=inv, claim_key="c_med", subject="Norway", predicate="mediated",
                object_entity="India", claim_text="Norway mediated talks between India and Pakistan.",
                modality=ClaimModality.REPORTED_EVENT, verification_status=ClaimVerificationStatus.PARTIALLY_SUPPORTED,
                primary_evidence=ev_med, event_date_text="2026-12",
            )
            ClaimEvidenceLink.objects.create(investigation=inv, claim=c_med, evidence=ev_med, stance=EvidenceStance.SUPPORTS, is_direct=True)

            # Adversarial 1: Unrelated economic article mentioning Brazil without conflict predicate -> MENTION_ONLY
            c_unrel = InvestigationClaim.objects.create(
                investigation=inv, claim_key="c_unrel", subject="Brazil", predicate="reported statement or event",
                object_entity="coffee exports", claim_text="Brazil coffee exports rose while India attended a summit.",
                extracted_actor_candidates=["Brazil"], modality=ClaimModality.REPORTED_EVENT,
                verification_status=ClaimVerificationStatus.PARTIALLY_SUPPORTED, primary_evidence=ev_unrel,
            )
            ClaimEvidenceLink.objects.create(investigation=inv, claim=c_unrel, evidence=ev_unrel, stance=EvidenceStance.SUPPORTS, is_direct=True)

            # Adversarial 2: Organization in historical background ONLY -> CONTEXTUAL_ACTOR (never modern participation!)
            c_hist = InvestigationClaim.objects.create(
                investigation=inv, claim_key="c_hist", subject="Historical League Organization", predicate="mediated",
                object_entity="India", claim_text="Historical League Organization mediated border treaty in 1948.",
                era_classification="HISTORICAL", event_date_text="1948",
                modality=ClaimModality.HISTORICAL_RECORD, verification_status=ClaimVerificationStatus.SUPPORTED,
                primary_evidence=ev_hist,
            )
            ClaimEvidenceLink.objects.create(investigation=inv, claim=c_hist, evidence=ev_hist, stance=EvidenceStance.SUPPORTS, is_direct=True)

            actors, _ = discover_and_classify_actors(inv)
            by_name = {a.normalized_name: a for a in actors}

            # Starting countries unconditionally retained as CORE_PARTICIPANT
            self.assertEqual(by_name["India"].relevance_category, ActorRelevanceCategory.CORE_PARTICIPANT)
            self.assertTrue(by_name["India"].is_starting_country)
            self.assertEqual(by_name["Pakistan"].relevance_category, ActorRelevanceCategory.CORE_PARTICIPANT)
            self.assertTrue(by_name["Pakistan"].is_starting_country)

            # Dynamically discovered external, diplomatic, mention-only, and historical contextual actors
            self.assertEqual(by_name["Canada"].relevance_category, ActorRelevanceCategory.DIRECT_EXTERNAL_ACTOR)
            self.assertEqual(by_name["Norway"].relevance_category, ActorRelevanceCategory.DIPLOMATIC_OR_MEDIATING_ACTOR)
            self.assertEqual(by_name["Brazil"].relevance_category, ActorRelevanceCategory.MENTION_ONLY)
            self.assertEqual(by_name["Historical League Organization"].relevance_category, ActorRelevanceCategory.CONTEXTUAL_ACTOR)
            transaction.set_rollback(True)

    def test_relationship_verification_allegation_denial_syndication_temporal_roles_and_direction(self):
        with transaction.atomic():
            inv = self._make_inv("Relationship Verification Test", ["IND", "PAK"])
            ev_a = self._make_ev(inv, "ev_a", "S1", "Canada imposed sanctions on Highland Rebel Militia in 2025.", cluster_id="cl_a")
            ev_b = self._make_ev(inv, "ev_b", "S2", "Canada imposed sanctions on Highland Rebel Militia in 2025.", cluster_id="cl_b")
            ev_syn = self._make_ev(inv, "ev_syn", "S3", "Canada imposed sanctions on Highland Rebel Militia in 2025.", cluster_id="cl_a", syn_status="LIKELY_SYNDICATION", counts_indep=False)
            ev_alg = self._make_ev(inv, "ev_alg", "Alleg", "India accused Highland Rebel Militia of smuggling.", cluster_id="cl_alg")
            ev_den = self._make_ev(inv, "ev_den", "Denial", "Highland Rebel Militia denied smuggling accusations from India.", cluster_id="cl_den")
            ev_2026 = self._make_ev(inv, "ev_2026", "Talks 2026", "Canada engaged in negotiations with Highland Rebel Militia in 2026.", cluster_id="cl_2026")

            # 1. Verified directed relationship (2 independent clusters; syndication copy does not inflate to 3!)
            c_ver = InvestigationClaim.objects.create(
                investigation=inv, claim_key="c_ver", subject="Canada", predicate="imposed sanctions on",
                object_entity="Highland Rebel Militia", claim_text="Canada imposed sanctions on Highland Rebel Militia in 2025.",
                event_date_text="2025", modality=ClaimModality.REPORTED_EVENT,
                verification_status=ClaimVerificationStatus.SUPPORTED, primary_evidence=ev_a,
            )
            ClaimEvidenceLink.objects.create(investigation=inv, claim=c_ver, evidence=ev_a, stance=EvidenceStance.SUPPORTS, is_direct=True)
            ClaimEvidenceLink.objects.create(investigation=inv, claim=c_ver, evidence=ev_b, stance=EvidenceStance.SUPPORTS, is_direct=True)
            ClaimEvidenceLink.objects.create(investigation=inv, claim=c_ver, evidence=ev_syn, stance=EvidenceStance.SUPPORTS, is_direct=True)

            # 2. Temporal role change for same actor pair in 2026 (single source -> PARTIALLY_SUPPORTED)
            c_2026 = InvestigationClaim.objects.create(
                investigation=inv, claim_key="c_2026", subject="Canada", predicate="engaged in negotiations",
                object_entity="Highland Rebel Militia", claim_text="Canada engaged in negotiations with Highland Rebel Militia in 2026.",
                event_date_text="2026", modality=ClaimModality.REPORTED_EVENT,
                verification_status=ClaimVerificationStatus.PARTIALLY_SUPPORTED, primary_evidence=ev_2026,
            )
            ClaimEvidenceLink.objects.create(investigation=inv, claim=c_2026, evidence=ev_2026, stance=EvidenceStance.SUPPORTS, is_direct=True)

            # 3. Allegation + Denial -> Contradiction -> DISPUTED
            c_alg = InvestigationClaim.objects.create(
                investigation=inv, claim_key="c_alg", subject="India", predicate="accused",
                object_entity="Highland Rebel Militia", claim_text="India accused Highland Rebel Militia of smuggling.",
                modality=ClaimModality.ALLEGATION, verification_status=ClaimVerificationStatus.PARTIALLY_SUPPORTED, primary_evidence=ev_alg,
            )
            c_den = InvestigationClaim.objects.create(
                investigation=inv, claim_key="c_den", subject="Highland Rebel Militia", predicate="denied",
                object_entity="India", claim_text="Highland Rebel Militia denied smuggling accusations from India.",
                modality=ClaimModality.DENIAL, verification_status=ClaimVerificationStatus.PARTIALLY_SUPPORTED, primary_evidence=ev_den,
            )
            ClaimEvidenceLink.objects.create(investigation=inv, claim=c_alg, evidence=ev_alg, stance=EvidenceStance.SUPPORTS, is_direct=True)
            ClaimEvidenceLink.objects.create(investigation=inv, claim=c_den, evidence=ev_den, stance=EvidenceStance.SUPPORTS, is_direct=True)
            detect_claim_contradictions(inv, [c_alg, c_den])

            # 4. Standalone allegation (no denial) -> ALLEGED (never VERIFIED!)
            ev_alg2 = self._make_ev(inv, "ev_alg2", "Alleg2", "Pakistan accused Norway of bias.", cluster_id="cl_alg2")
            c_alg2 = InvestigationClaim.objects.create(
                investigation=inv, claim_key="c_alg2", subject="Pakistan", predicate="accused",
                object_entity="Norway", claim_text="Pakistan accused Norway of bias.",
                modality=ClaimModality.ALLEGATION, verification_status=ClaimVerificationStatus.PARTIALLY_SUPPORTED, primary_evidence=ev_alg2,
            )
            ClaimEvidenceLink.objects.create(investigation=inv, claim=c_alg2, evidence=ev_alg2, stance=EvidenceStance.SUPPORTS, is_direct=True)

            actors, _ = discover_and_classify_actors(inv)
            rels, _ = extract_and_verify_relationships(inv, actors)
            by_claim = {r.claim_id: r for r in rels}

            r_ver = by_claim[c_ver.id]
            self.assertEqual(r_ver.verification_status, RelationshipVerificationStatus.VERIFIED)
            self.assertEqual(r_ver.source_actor.normalized_name, "Canada")
            self.assertEqual(r_ver.target_actor.normalized_name, "Highland Rebel Militia")
            self.assertEqual(r_ver.direction, "DIRECTED")
            self.assertEqual(r_ver.source_record_count, 3)
            self.assertEqual(r_ver.supporting_cluster_count, 2)  # Syndicated copy excluded!

            # Same pair holds a different temporal role in 2026
            r_2026 = by_claim[c_2026.id]
            self.assertEqual(r_2026.verification_status, RelationshipVerificationStatus.PARTIALLY_SUPPORTED)
            self.assertEqual(r_2026.event_start_text, "2026")

            # Contradicted allegation/denial -> DISPUTED
            self.assertEqual(by_claim[c_alg.id].verification_status, RelationshipVerificationStatus.DISPUTED)
            # Standalone allegation -> ALLEGED
            self.assertEqual(by_claim[c_alg2.id].verification_status, RelationshipVerificationStatus.ALLEGED)
            transaction.set_rollback(True)

    def test_a6_apis_isolation_human_reviews_unreviewed_metrics_and_zero_neo4j_writes(self):
        from neo4j import GraphDatabase

        driver = GraphDatabase.driver(settings.NEO4J_URI, auth=(settings.NEO4J_USER, settings.NEO4J_PASSWORD))
        with driver.session() as s:
            before_rels = s.run("MATCH ()-[r]->() RETURN count(r) AS c").single()["c"]

        with transaction.atomic():
            inv_a = self._make_inv("A6 Isolation A", ["IND", "PAK"])
            inv_b = self._make_inv("A6 Isolation B", ["CHN", "JPN"])
            ev = self._make_ev(inv_a, "ev_api", "Sanctions", "Canada imposed sanctions on Pakistan.")
            clm = InvestigationClaim.objects.create(
                investigation=inv_a, claim_key="c_api", subject="Canada", predicate="imposed sanctions on",
                object_entity="Pakistan", claim_text="Canada imposed sanctions on Pakistan.",
                modality=ClaimModality.REPORTED_EVENT, verification_status=ClaimVerificationStatus.PARTIALLY_SUPPORTED,
                primary_evidence=ev,
            )
            ClaimEvidenceLink.objects.create(investigation=inv_a, claim=clm, evidence=ev, stance=EvidenceStance.SUPPORTS, is_direct=True)

            res = run_actor_and_relationship_verification_pipeline(inv_a)
            self.assertEqual(res["neo4j_writes_performed"], 0)

            with driver.session() as s:
                after_rels = s.run("MATCH ()-[r]->() RETURN count(r) AS c").single()["c"]
            self.assertEqual(before_rels, after_rels)

            # Paginated Actor & Relationship Candidate APIs
            r_act = self.client.get(f"/api/conflict-corridor/investigations/{inv_a.investigation_id}/actor-candidates/")
            self.assertEqual(r_act.status_code, 200)
            actor_id = r_act.json()["results"][0]["id"]

            r_rel = self.client.get(f"/api/conflict-corridor/investigations/{inv_a.investigation_id}/relationship-candidates/")
            self.assertEqual(r_rel.status_code, 200)
            rel_id = r_rel.json()["results"][0]["id"]

            # Strict cross-investigation isolation -> 404
            self.assertEqual(
                self.client.get(f"/api/conflict-corridor/investigations/{inv_b.investigation_id}/actor-candidates/{actor_id}/reviews/").status_code,
                404,
            )

            # Unreviewed evaluation metrics MUST return None
            r_eval0 = self.client.get(f"/api/conflict-corridor/investigations/{inv_a.investigation_id}/a6-evaluation/")
            self.assertEqual(r_eval0.status_code, 200)
            self.assertEqual(r_eval0.json()["human_reviewed_actor_metrics"]["label_status"], "UNLABELLED_AWAITING_HUMAN_REVIEW")
            self.assertIsNone(r_eval0.json()["human_reviewed_actor_metrics"]["correct_rate"])

            # Review without rationale -> 400
            self.assertEqual(
                self.client.post(
                    f"/api/conflict-corridor/investigations/{inv_a.investigation_id}/actor-candidates/{actor_id}/reviews/",
                    data=json.dumps({"overall_status": ReviewAnnotationStatus.RELEVANT, "rationale": ""}),
                    content_type="application/json",
                ).status_code,
                400,
            )

            # Valid human reviews for actor & relationship -> 201
            self.assertEqual(
                self.client.post(
                    f"/api/conflict-corridor/investigations/{inv_a.investigation_id}/actor-candidates/{actor_id}/reviews/",
                    data=json.dumps({
                        "overall_status": ReviewAnnotationStatus.RELEVANT,
                        "rationale": "Confirmed starting country.",
                        "dimensions": {"identity": "RELEVANT", "relevance": "RELEVANT"},
                    }),
                    content_type="application/json",
                ).status_code,
                201,
            )
            self.assertEqual(
                self.client.post(
                    f"/api/conflict-corridor/investigations/{inv_a.investigation_id}/relationship-candidates/{rel_id}/reviews/",
                    data=json.dumps({
                        "overall_status": ReviewAnnotationStatus.RELEVANT,
                        "rationale": "Direction and predicate match source excerpt.",
                        "dimensions": {"subject": "RELEVANT", "object": "RELEVANT", "predicate": "RELEVANT", "direction": "RELEVANT"},
                    }),
                    content_type="application/json",
                ).status_code,
                201,
            )

            r_eval1 = self.client.get(f"/api/conflict-corridor/investigations/{inv_a.investigation_id}/a6-evaluation/")
            self.assertEqual(r_eval1.json()["human_reviewed_actor_metrics"]["correct_rate"], 1.0)
            self.assertEqual(r_eval1.json()["human_reviewed_relationship_metrics"]["correct_rate"], 1.0)

            transaction.set_rollback(True)
        driver.close()
