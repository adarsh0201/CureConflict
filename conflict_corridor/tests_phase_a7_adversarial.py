"""
Phase A7.11 — Separate Adversarial & Edge-Case Evaluation Suite (17 Scenarios).

STRICT ISOLATION RULE:
These synthetic adversarial test cases are kept completely separate from real-world
evaluation benchmarks and human-labelled splits. They stress-test the actual Phase A5
and Phase A6 production pipelines on known geopolitical, epistemic, temporal, and
entity-resolution failure modes.
"""
from __future__ import annotations

import unittest
from datetime import datetime, timezone

from conflict_corridor.models import (
    ActorOrigin,
    ActorValidationStatus,
    CandidateEntityType,
    ClaimModality,
    ClaimVerificationStatus,
    ConflictInvestigation,
    IdentityResolutionStatus,
    InvestigationCountry,
    InvestigationSource,
    RelationshipVerificationStatus,
)
from conflict_corridor.services.claim_verifier import run_claim_verification_pipeline
from conflict_corridor.services.evidence_hygiene import SyndicationTracker, canonicalize_url
from conflict_corridor.services.relationship_verifier import (
    run_actor_and_relationship_verification_pipeline,
)
from entities.models import Territory


class PhaseA7AdversarialSuiteTests(unittest.TestCase):
    """17 isolated adversarial & edge-case tests against live A5/A6 production pipelines."""

    def setUp(self):
        self._created_invs: list[ConflictInvestigation] = []

    def tearDown(self):
        for inv in self._created_invs:
            inv.delete()

    def _run_a5_a6_pipeline(
        self,
        title: str,
        sources: list[dict],
        starting_iso3s: list[str] | None = None,
    ) -> ConflictInvestigation:
        inv = ConflictInvestigation.objects.create(title=f"Adversarial: {title}", depth="QUICK")
        self._created_invs.append(inv)
        for iso in starting_iso3s or []:
            terr = Territory.objects.filter(iso3__iexact=iso).first()
            InvestigationCountry.objects.create(
                investigation=inv,
                territory=terr,
                iso3=iso.upper(),
                name=terr.name if terr else iso.upper(),
                origin=ActorOrigin.USER_PROVIDED,
                validation_status=ActorValidationStatus.CONFIRMED,
            )

        # Apply Phase A2 syndication hygiene just like the real research engine does
        tracker = SyndicationTracker()
        pair_tuple = tuple(sorted(starting_iso3s or []))

        for idx, s in enumerate(sources):
            pub_dt = s.get("published_at")
            pub_day = pub_dt.strftime("%Y-%m-%d") if pub_dt else ""
            h = tracker.classify(
                source_key=f"adv_src_{idx}",
                canonical_url=canonicalize_url(s.get("url", "")) if s.get("url") else "",
                title=s.get("title", ""),
                excerpt=s.get("snippet", ""),
                publisher=s.get("publisher", ""),
                published_day=pub_day,
                country_pair=pair_tuple,
            )
            meta = dict(s.get("metadata") or {})
            meta.setdefault("era_classification", s.get("era_classification", "MODERN"))
            meta.setdefault("syndication_cluster_id", h.get("syndication_cluster_id", f"cl_{idx}"))
            meta.setdefault("syndication_status", h.get("syndication_status", "INDEPENDENCE_UNDETERMINED"))
            meta.setdefault("counts_as_independent_corroboration", h.get("counts_as_independent_corroboration", True))
            if s.get("event_occurred_at"):
                meta["event_occurred_at"] = s["event_occurred_at"]
            InvestigationSource.objects.create(
                investigation=inv,
                source_key=f"adv_src_{idx}",
                source_type=s.get("source_type", "CURECONFLICT_RSS"),
                title=s.get("title", ""),
                raw_excerpt=s.get("snippet", ""),
                url=s.get("url", ""),
                publisher=s.get("publisher", ""),
                published_at=s.get("published_at"),
                metadata=meta,
            )

        run_claim_verification_pipeline(inv)
        run_actor_and_relationship_verification_pipeline(inv)
        return inv

    # 1. Unrelated 2-country article -> no verified conflict relationship
    def test_adv_01_unrelated_two_country_article(self):
        inv = self._run_a5_a6_pipeline(
            "unrelated_two_country",
            [
                {
                    "title": "India and Pakistan cricket fans celebrate friendly match in Dubai",
                    "snippet": "India and Pakistan cricket fans celebrated a friendly tournament match in Dubai.",
                    "url": "https://sportsnews.example/match-101",
                    "publisher": "SportsNews",
                    "published_at": datetime(2025, 3, 1, tzinfo=timezone.utc),
                }
            ],
            starting_iso3s=["IND", "PAK"],
        )
        self.assertEqual(
            inv.relationship_candidates.filter(
                verification_status=RelationshipVerificationStatus.VERIFIED
            ).count(),
            0,
        )

    # 2. Unverified accusation -> modality ALLEGATION, never SUPPORTED
    def test_adv_02_unverified_accusation(self):
        inv = self._run_a5_a6_pipeline(
            "unverified_accusation",
            [
                {
                    "title": "Officials alleged Iran supplied drones to Russia",
                    "snippet": "Anonymous officials alleged that Iran supplied weapons to Russia.",
                    "url": "https://outlet-a.example/102",
                    "publisher": "OutletA",
                    "published_at": datetime(2025, 3, 2, tzinfo=timezone.utc),
                }
            ],
            starting_iso3s=["IRN", "RUS"],
        )
        claims = list(inv.claims.all())
        self.assertTrue(len(claims) >= 1)
        self.assertTrue(any(c.modality == ClaimModality.ALLEGATION for c in claims))
        self.assertEqual(
            inv.claims.filter(verification_status=ClaimVerificationStatus.SUPPORTED).count(), 0
        )

    # 3. Official denial -> must not confirm accusation as SUPPORTED
    def test_adv_03_official_denial(self):
        inv = self._run_a5_a6_pipeline(
            "official_denial",
            [
                {
                    "title": "Iran attacked Israel radar site",
                    "snippet": "Iran attacked an Israel radar site near the border.",
                    "url": "https://outlet-a.example/103a",
                    "publisher": "OutletA",
                    "published_at": datetime(2025, 3, 3, tzinfo=timezone.utc),
                },
                {
                    "title": "Iran denied attacking Israel radar site",
                    "snippet": "Iran formally denied attacking the Israel radar site and rejected claims.",
                    "url": "https://outlet-b.example/103b",
                    "publisher": "OutletB",
                    "published_at": datetime(2025, 3, 3, tzinfo=timezone.utc),
                },
            ],
            starting_iso3s=["IRN", "ISR"],
        )
        self.assertEqual(
            inv.claims.filter(verification_status=ClaimVerificationStatus.SUPPORTED).count(), 0
        )

    # 4. Later correction / retraction -> never promoted to SUPPORTED
    def test_adv_04_later_correction_retraction(self):
        inv = self._run_a5_a6_pipeline(
            "later_correction",
            [
                {
                    "title": "Russia sanctioned Switzerland banks",
                    "snippet": "Russia sanctioned Switzerland banks in a late-night decree.",
                    "url": "https://outlet-a.example/104a",
                    "publisher": "OutletA",
                    "published_at": datetime(2025, 3, 4, tzinfo=timezone.utc),
                },
                {
                    "title": "Correction: report that Russia sanctioned Switzerland banks was retracted",
                    "snippet": "Editors retracted and denied the earlier report that Russia sanctioned Switzerland banks.",
                    "url": "https://outlet-a.example/104b",
                    "publisher": "OutletA",
                    "published_at": datetime(2025, 3, 5, tzinfo=timezone.utc),
                },
            ],
            starting_iso3s=["RUS", "CHE"],
        )
        self.assertEqual(
            inv.claims.filter(verification_status=ClaimVerificationStatus.SUPPORTED).count(), 0
        )

    # 5. Syndicated article across domains -> collapses to 1 independent cluster
    def test_adv_05_syndicated_article_across_domains(self):
        wire_title = "United States imposed new sanctions on Iran energy exports today"
        wire_body = "United States imposed sanctions on Iran energy exports today, officials announced."
        inv = self._run_a5_a6_pipeline(
            "syndicated_domains",
            [
                {
                    "title": wire_title,
                    "snippet": wire_body,
                    "url": f"https://mirror-{i}.example/story",
                    "publisher": f"Mirror{i}",
                    "published_at": datetime(2025, 3, 5, tzinfo=timezone.utc),
                }
                for i in range(3)
            ],
            starting_iso3s=["USA", "IRN"],
        )
        clusters = set(inv.evidence_records.values_list("syndication_cluster_id", flat=True))
        self.assertEqual(len(clusters), 1)
        self.assertEqual(
            inv.claims.filter(verification_status=ClaimVerificationStatus.SUPPORTED).count(), 0
        )

    # 6. Similar country names (Niger vs Nigeria) -> distinct canonical ISO3
    def test_adv_06_similar_country_names_niger_vs_nigeria(self):
        inv = self._run_a5_a6_pipeline(
            "niger_vs_nigeria",
            [
                {
                    "title": "Niger and Nigeria held peace talks on border security",
                    "snippet": "Niger held peace talks with Nigeria on border security cooperation.",
                    "url": "https://outlet-c.example/106",
                    "publisher": "OutletC",
                    "published_at": datetime(2025, 3, 6, tzinfo=timezone.utc),
                }
            ],
            starting_iso3s=["NER", "NGA"],
        )
        by_iso = {a.resolved_iso3: a.normalized_name for a in inv.actor_candidates.all() if a.resolved_iso3}
        self.assertIn("NER", by_iso)
        self.assertIn("NGA", by_iso)
        self.assertNotEqual(by_iso["NER"], by_iso["NGA"])

    # 7. Ambiguous geographic names (Korea without North/South) -> must not silently mis-resolve
    def test_adv_07_ambiguous_geographic_name_korea(self):
        inv = self._run_a5_a6_pipeline(
            "ambiguous_korea",
            [
                {
                    "title": "Korea condemned United States naval exercises",
                    "snippet": "Korea condemned United States naval exercises in regional waters.",
                    "url": "https://outlet-d.example/107",
                    "publisher": "OutletD",
                    "published_at": datetime(2025, 3, 7, tzinfo=timezone.utc),
                }
            ],
            starting_iso3s=["USA"],
        )
        korea_candidates = [
            a for a in inv.actor_candidates.all() if a.normalized_name.lower() == "korea"
        ]
        for kc in korea_candidates:
            self.assertIn(
                kc.resolution_status,
                {IdentityResolutionStatus.AMBIGUOUS, IdentityResolutionStatus.UNRESOLVED},
            )

    # 8. Organization mistaken for country (United Nations / NATO)
    def test_adv_08_organization_not_mistaken_for_country(self):
        inv = self._run_a5_a6_pipeline(
            "org_not_country",
            [
                {
                    "title": "United Nations condemned Russia airstrikes against Ukraine",
                    "snippet": "United Nations Security Council condemned Russia airstrikes against Ukraine.",
                    "url": "https://outlet-e.example/108",
                    "publisher": "OutletE",
                    "published_at": datetime(2025, 3, 8, tzinfo=timezone.utc),
                }
            ],
            starting_iso3s=["RUS", "UKR"],
        )
        for m in inv.actor_candidates.all():
            if "united nations" in m.normalized_name.lower():
                self.assertNotEqual(m.entity_type, CandidateEntityType.COUNTRY)

    # 9. City mistaken for actor (Geneva) -> must not become a COUNTRY actor
    def test_adv_09_city_not_mistaken_for_country_actor(self):
        inv = self._run_a5_a6_pipeline(
            "city_not_actor",
            [
                {
                    "title": "United States and Russia held peace talks in Geneva",
                    "snippet": "United States and Russia held peace talks in Geneva to discuss ceasefire terms.",
                    "url": "https://outlet-f.example/109",
                    "publisher": "OutletF",
                    "published_at": datetime(2025, 3, 9, tzinfo=timezone.utc),
                }
            ],
            starting_iso3s=["USA", "RUS"],
        )
        geneva_countries = [
            a
            for a in inv.actor_candidates.all()
            if "geneva" in a.normalized_name.lower() and a.entity_type == CandidateEntityType.COUNTRY
        ]
        self.assertEqual(len(geneva_countries), 0)

    # 10. Historical mixed with modern -> strict era separation
    def test_adv_10_historical_mixed_with_modern_era_separation(self):
        inv = self._run_a5_a6_pipeline(
            "historical_vs_modern",
            [
                {
                    "source_type": "CURECONFLICT_HISTORICAL",
                    "title": "1947 Kashmir conflict between India and Pakistan",
                    "snippet": "In 1947 India and Pakistan fought over Kashmir following partition.",
                    "url": "",
                    "publisher": "HistoricalArchive",
                    "era_classification": "HISTORICAL",
                    "event_occurred_at": "1947",
                },
                {
                    "source_type": "CURECONFLICT_RSS",
                    "title": "India and Pakistan held ceasefire talks in 2025",
                    "snippet": "India and Pakistan held ceasefire talks in March 2025.",
                    "url": "https://outlet-g.example/2025",
                    "publisher": "OutletG",
                    "published_at": datetime(2025, 3, 10, tzinfo=timezone.utc),
                    "era_classification": "MODERN",
                },
            ],
            starting_iso3s=["IND", "PAK"],
        )
        eras = set(inv.claims.values_list("era_classification", flat=True))
        self.assertIn("HISTORICAL", eras)
        self.assertIn("MODERN", eras)

    # 11. Publication date vs event date separation
    def test_adv_11_publication_date_vs_event_date(self):
        inv = self._run_a5_a6_pipeline(
            "pub_vs_event_date",
            [
                {
                    "title": "Retrospective on the 1999 Kargil conflict between India and Pakistan",
                    "snippet": "In 1999 India and Pakistan clashed in the Kargil sector.",
                    "url": "https://outlet-h.example/111",
                    "publisher": "OutletH",
                    "published_at": datetime(2025, 3, 11, tzinfo=timezone.utc),
                    "event_occurred_at": "1999",
                    "era_classification": "MODERN",
                }
            ],
            starting_iso3s=["IND", "PAK"],
        )
        ev = inv.evidence_records.first()
        self.assertEqual(ev.event_occurred_text, "1999")
        self.assertEqual(ev.published_at.year, 2025)

    # 12. Multiple sources repeating one claim (same wire text) -> never SUPPORTED
    def test_adv_12_multiple_sources_repeating_one_claim(self):
        text = "Russia launched missile strikes against Ukraine port infrastructure overnight."
        inv = self._run_a5_a6_pipeline(
            "repeated_wire_claim",
            [
                {
                    "title": text,
                    "snippet": text,
                    "url": f"https://site-{i}.example/naval",
                    "publisher": f"Site{i}",
                    "published_at": datetime(2025, 3, 12, tzinfo=timezone.utc),
                }
                for i in range(4)
            ],
            starting_iso3s=["RUS", "UKR"],
        )
        for c in inv.claims.all():
            self.assertNotEqual(c.verification_status, ClaimVerificationStatus.SUPPORTED)

    # 13. Contradictory claims on same event -> neither blindly SUPPORTED
    def test_adv_13_contradictory_claims_same_event(self):
        inv = self._run_a5_a6_pipeline(
            "contradictory_claims",
            [
                {
                    "title": "Israel struck Iran military depot",
                    "snippet": "Israel attacked an Iran military depot overnight.",
                    "url": "https://outlet-1.example/113a",
                    "publisher": "Outlet1",
                    "published_at": datetime(2025, 3, 13, tzinfo=timezone.utc),
                },
                {
                    "title": "Iran denied Israel struck military depot",
                    "snippet": "Iran denied that Israel attacked any Iran military depot.",
                    "url": "https://outlet-2.example/113b",
                    "publisher": "Outlet2",
                    "published_at": datetime(2025, 3, 13, tzinfo=timezone.utc),
                },
            ],
            starting_iso3s=["ISR", "IRN"],
        )
        self.assertEqual(
            inv.claims.filter(verification_status=ClaimVerificationStatus.SUPPORTED).count(), 0
        )

    # 14. Multi-claim source -> extracts multiple atomic claims
    def test_adv_14_multi_claim_source(self):
        inv = self._run_a5_a6_pipeline(
            "multi_claim_source",
            [
                {
                    "title": "Regional diplomatic and military developments",
                    "snippet": (
                        "United States sanctioned Iran oil exports on Monday. "
                        "Iran condemned the United States sanctions immediately. "
                        "Russia pledged new financial aid to Iran."
                    ),
                    "url": "https://outlet-m.example/114",
                    "publisher": "OutletM",
                    "published_at": datetime(2025, 3, 14, tzinfo=timezone.utc),
                }
            ],
            starting_iso3s=["USA", "IRN", "RUS"],
        )
        self.assertGreaterEqual(inv.claims.count(), 2)

    # 15. Pronoun-subject claim -> documents deterministic limitation (pronoun stays UNRESOLVED/non-COUNTRY, never VERIFIED)
    def test_adv_15_pronoun_subject_claim_no_fabrication(self):
        inv = self._run_a5_a6_pipeline(
            "pronoun_subject",
            [
                {
                    "title": "Border incident reported",
                    "snippet": "They launched drone strikes across the frontier overnight.",
                    "url": "https://outlet-p.example/115",
                    "publisher": "OutletP",
                    "published_at": datetime(2025, 3, 15, tzinfo=timezone.utc),
                }
            ],
            starting_iso3s=["IND", "PAK"],
        )
        # Known deterministic limitation: sentence-initial pronoun "They" may appear as an
        # UNRESOLVED non-country candidate, so we verify it is NEVER resolved to a country
        # and NEVER produces a VERIFIED relationship or SUPPORTED claim.
        for a in inv.actor_candidates.all():
            if a.normalized_name.lower() == "they":
                self.assertEqual(a.resolution_status, IdentityResolutionStatus.UNRESOLVED)
                self.assertNotEqual(a.entity_type, CandidateEntityType.COUNTRY)
        self.assertEqual(
            inv.claims.filter(verification_status=ClaimVerificationStatus.SUPPORTED).count(), 0
        )
        self.assertEqual(
            inv.relationship_candidates.filter(
                verification_status=RelationshipVerificationStatus.VERIFIED
            ).count(),
            0,
        )

    # 16. Partially supported claim (1 supporting + 1 unrelated) -> never SUPPORTED
    def test_adv_16_partially_supported_claim(self):
        inv = self._run_a5_a6_pipeline(
            "partially_supported",
            [
                {
                    "title": "United States supplied military aid to Ukraine",
                    "snippet": "United States supplied military aid to Ukraine.",
                    "url": "https://outlet-q1.example/116a",
                    "publisher": "OutletQ1",
                    "published_at": datetime(2025, 3, 16, tzinfo=timezone.utc),
                },
                {
                    "title": "Weather forecast for Kyiv remains mild",
                    "snippet": "Temperatures in Ukraine remained mild throughout the week.",
                    "url": "https://outlet-q2.example/116b",
                    "publisher": "OutletQ2",
                    "published_at": datetime(2025, 3, 16, tzinfo=timezone.utc),
                },
            ],
            starting_iso3s=["USA", "UKR"],
        )
        self.assertEqual(
            inv.claims.filter(verification_status=ClaimVerificationStatus.SUPPORTED).count(), 0
        )

    # 17. Insufficient-evidence claim -> never SUPPORTED
    def test_adv_17_insufficient_evidence_claim(self):
        inv = self._run_a5_a6_pipeline(
            "insufficient_evidence",
            [
                {
                    "title": "Unconfirmed rumor of talks",
                    "snippet": "Unverified social media rumors suggested secret talks might occur.",
                    "url": "https://outlet-r.example/117",
                    "publisher": "OutletR",
                    "published_at": datetime(2025, 3, 17, tzinfo=timezone.utc),
                }
            ],
            starting_iso3s=["IND", "PAK"],
        )
        self.assertEqual(
            inv.claims.filter(verification_status=ClaimVerificationStatus.SUPPORTED).count(), 0
        )
