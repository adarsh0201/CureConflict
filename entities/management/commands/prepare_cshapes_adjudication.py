from __future__ import annotations

import datetime
from django.core.management.base import BaseCommand
from django.db import transaction

from entities.gis_models import CShapesCanonicalCrosswalk, CShapesCrosswalkAdjudicationLog


PROPOSAL_SPECS = {
    # (gwcode, canonical_id): {...} — all remain review_status='pending_review'; NEVER auto-approved
    (265, "ENT_EAST_GERMANY"): {
        "from": datetime.date(1949, 10, 7),
        "to": datetime.date(1990, 10, 2),
        "quality": "primary_statutory",
        "interpretation": "German Democratic Republic (East Germany) established 7 Oct 1949; acceded to FRG on 3 Oct 1990.",
        "continuity": "Territorial footprint (109,255 km²) matches the 1945–1949 Soviet Occupation Zone, but political sovereignty as GDR began only on 7 Oct 1949.",
        "contradictions": "CShapes GW:265 begins 1945-05-08 (occupation zone) and transitions 1949-10-05 (2 days before 7 Oct 1949 proclamation); 1945-05-08..1949-10-06 must be excluded.",
        "evidence": [
            {"tier": "primary_statutory", "source": "gesetze-im-internet-gg-einigvtr", "ref": "GDR Constitution (7 Oct 1949); Einigungsvertrag (31 Aug 1990, effective 3 Oct 1990)"},
            {"tier": "dataset_derived", "source": "cshapes-2.0", "ref": "GW:265 intervals 1945-05-08..1949-10-04 and 1949-10-05..1990-10-02"},
        ],
    },
    (260, "ENT_WEST_GERMANY"): {
        "from": datetime.date(1949, 5, 23),
        "to": datetime.date(1990, 10, 2),
        "quality": "primary_statutory",
        "interpretation": "Federal Republic of Germany (West Germany) from Basic Law (23 May 1949) to reunification (3 Oct 1990).",
        "continuity": "CShapes GW:260 continues past 1990-10-03 as reunified Germany (356,917 km²); political continuity of FRG differs from pre-1990 West German territorial scope.",
        "contradictions": "CShapes GW:260 begins 1945-05-08 (Western occupation zones) and splits on 1949-09-21 (first federal government) rather than 1949-05-23 (Basic Law).",
        "evidence": [
            {"tier": "primary_statutory", "source": "gesetze-im-internet-gg-einigvtr", "ref": "Grundgesetz (23 May 1949); Einigungsvertrag (effective 3 Oct 1990)"},
            {"tier": "dataset_derived", "source": "cshapes-2.0", "ref": "GW:260 intervals 1945-05-08..1949-09-20, 1949-09-21..1990-10-02, 1990-10-03..2019-12-31"},
        ],
    },
    (255, "ENT_GERMAN_EMPIRE"): {
        "from": datetime.date(1886, 1, 1),
        "to": datetime.date(1918, 11, 9),
        "quality": "primary_statutory",
        "interpretation": "German Empire within CShapes coverage (1886–1918), ending with the 9 Nov 1918 revolution/abdication.",
        "continuity": "CShapes GW:255 retains a single code through 1945-05-07 across Weimar Republic (1918–1933) and Nazi Germany (1933–1945); territorial continuity does not imply regime continuity.",
        "contradictions": "CShapes GW:255 first interval runs until 1919-06-27 (Treaty of Versailles), overlapping early Weimar Republic (Nov 1918–Jun 1919).",
        "evidence": [
            {"tier": "primary_statutory", "source": "bundesarchiv-verfassungen", "ref": "Verfassung des Deutschen Reiches (16 Apr 1871); Nov 1918 abdication"},
            {"tier": "dataset_derived", "source": "cshapes-2.0", "ref": "GW:255 1886-01-01..1919-06-27"},
        ],
    },
    (750, "ENT_DOMINION_OF_INDIA"): {
        "from": datetime.date(1947, 8, 15),
        "to": datetime.date(1950, 1, 25),
        "quality": "primary_statutory",
        "interpretation": "Independent Dominion of India under the Indian Independence Act 1947 prior to entry into force of the 1950 Constitution.",
        "continuity": "Distinct from British India (pre-15 Aug 1947) and Republic of India (26 Jan 1950+); princely-state integration altered borders during 1947–1950.",
        "contradictions": "CShapes GW:750 begins 1886-01-01 (including British India and Burma until 1937-03-31); pre-1947-08-15 must never map to Dominion or Republic of India.",
        "evidence": [
            {"tier": "primary_statutory", "source": "uk-parliament-archives", "ref": "Indian Independence Act 1947 (10 & 11 Geo. 6 c. 30)"},
            {"tier": "dataset_derived", "source": "cshapes-2.0", "ref": "GW:750 India (1886-01-01..2019-12-31)"},
        ],
    },
    (750, "ENT_INDIA"): {
        "from": datetime.date(1950, 1, 26),
        "to": datetime.date(2019, 12, 31),
        "quality": "primary_statutory",
        "interpretation": "Republic of India from entry into force of the Constitution of India (26 Jan 1950) through CShapes coverage end (31 Dec 2019).",
        "continuity": "Politically succeeds the Dominion of India (1947–1950); strictly excludes British Raj (pre-1947) and Dominion (1947–1950) periods.",
        "contradictions": "CShapes GW:750 conflates British India, Dominion of India, and Republic of India under one code.",
        "evidence": [
            {"tier": "primary_statutory", "source": "uk-parliament-archives", "ref": "Constitution of India (26 Jan 1950); Indian Independence Act 1947"},
            {"tier": "dataset_derived", "source": "cshapes-2.0", "ref": "GW:750 India"},
        ],
    },
    (770, "ENT_DOMINION_OF_PAKISTAN"): {
        "from": datetime.date(1947, 8, 15),
        "to": datetime.date(1956, 3, 22),
        "quality": "primary_statutory",
        "interpretation": "Dominion of Pakistan created on 15 Aug 1947 until proclamation of the Islamic Republic on 23 Mar 1956.",
        "continuity": "Included East Pakistan (Bengal) during 1947–1956; shared GW:770 code does not equate Dominion and Republican constitutional identities.",
        "contradictions": "CShapes GW:770 has no split on 1956-03-23 (interval runs 1949-01-05..1959-09-30).",
        "evidence": [
            {"tier": "primary_statutory", "source": "uk-parliament-archives", "ref": "Indian Independence Act 1947 (10 & 11 Geo. 6 c. 30)"},
            {"tier": "dataset_derived", "source": "cshapes-2.0", "ref": "GW:770 Pakistan (1947-08-15..2019-12-31)"},
        ],
    },
    (770, "ENT_PAKISTAN"): {
        "from": datetime.date(1956, 3, 23),
        "to": datetime.date(2019, 12, 31),
        "quality": "primary_statutory",
        "interpretation": "Islamic Republic of Pakistan from the 1956 Constitution (23 Mar 1956) through CShapes coverage end.",
        "continuity": "Territorial extent changed significantly on 16 Dec 1971 (independence of Bangladesh); CShapes captures this split on 1971-12-16.",
        "contradictions": "CShapes GW:770 spans both Dominion (1947–1956) and Republic (1956+).",
        "evidence": [
            {"tier": "primary_statutory", "source": "uk-parliament-archives", "ref": "Constitution of Pakistan (23 Mar 1956)"},
            {"tier": "dataset_derived", "source": "cshapes-2.0", "ref": "GW:770 Pakistan"},
        ],
    },
    (365, "ENT_RUSSIAN_EMPIRE"): {
        "from": datetime.date(1886, 1, 1),
        "to": datetime.date(1917, 3, 15),
        "quality": "secondary_scholarly",
        "interpretation": "Russian Empire within CShapes coverage (1886 to abdication of Nicholas II on 15 Mar 1917).",
        "continuity": "Distinct from Russian Provisional Government (Mar–Nov 1917), RSFSR (1917–1922), USSR (1922–1991), and Russian Federation (1991+).",
        "contradictions": "CShapes GW:365 uses one continuous code ('Russia (Soviet Union)') across all 1886–2019 regimes; 1914-04-17..1917-12-05 extends past March 1917 abdication.",
        "evidence": [
            {"tier": "secondary_scholarly", "source": "historical-basemaps", "ref": "Imperial Russian abdication (15 Mar 1917); Russian Revolution (1917)"},
            {"tier": "dataset_derived", "source": "cshapes-2.0", "ref": "GW:365 1886-01-01..1917-12-05"},
        ],
    },
    (365, "ENT_SOVIET_UNION"): {
        "from": datetime.date(1922, 12, 30),
        "to": datetime.date(1991, 12, 26),
        "quality": "primary_statutory",
        "interpretation": "Union of Soviet Socialist Republics from Treaty on the Creation of the USSR (30 Dec 1922) to formal dissolution (26 Dec 1991).",
        "continuity": "Strictly excludes 1917–1922 RSFSR/Civil War interregnum and post-1991 Russian Federation.",
        "contradictions": "CShapes GW:365 transitions to post-Soviet borders on 1991-12-21 (Alma-Ata Protocol) rather than 1991-12-26.",
        "evidence": [
            {"tier": "primary_statutory", "source": "loc-archives", "ref": "Treaty on the Creation of the USSR (30 Dec 1922); Belovezha Accords / Alma-Ata Protocol (Dec 1991)"},
            {"tier": "dataset_derived", "source": "cshapes-2.0", "ref": "GW:365 1921-03-18..1991-12-20"},
        ],
    },
    (365, "ENT_RUSSIA"): {
        "from": datetime.date(1991, 12, 26),
        "to": datetime.date(2019, 12, 31),
        "quality": "primary_statutory",
        "interpretation": "Russian Federation from USSR dissolution (Dec 1991) through CShapes coverage end (31 Dec 2019).",
        "continuity": "Continuator state of USSR in international law, but territorially distinct from the 15-republic USSR.",
        "contradictions": "CShapes GW:365 includes a 2014-03-18 boundary change reflecting disputed annexation of Crimea (not internationally recognized); requires disputed-border caveat.",
        "evidence": [
            {"tier": "primary_statutory", "source": "loc-archives", "ref": "Belovezha Accords & Alma-Ata Protocol (Dec 1991)"},
            {"tier": "dataset_derived", "source": "cshapes-2.0", "ref": "GW:365 1991-12-21..2014-03-17 and 2014-03-18..2019-12-31"},
        ],
    },
    (640, "ENT_OTTOMAN_EMPIRE"): {
        "from": datetime.date(1886, 1, 1),
        "to": datetime.date(1922, 11, 1),
        "quality": "secondary_scholarly",
        "interpretation": "Ottoman Empire within CShapes coverage until abolition of the Sultanate (1 Nov 1922).",
        "continuity": "Shared GW:640 code with Republic of Turkey does not imply identical sovereignty or territorial scope.",
        "contradictions": "Overlaps ENT_OTTOMAN_SULTANATE (1920–1922); CShapes split occurs on 1923-10-14 rather than 1922-11-01.",
        "evidence": [
            {"tier": "secondary_scholarly", "source": "un-treaty-series", "ref": "Abolition of Ottoman Sultanate (1 Nov 1922); Treaty of Lausanne (24 Jul 1923)"},
            {"tier": "dataset_derived", "source": "cshapes-2.0", "ref": "GW:640 1886-01-01..1923-10-13"},
        ],
    },
    (640, "ENT_OTTOMAN_SULTANATE"): {
        "from": datetime.date(1920, 4, 26),
        "to": datetime.date(1922, 11, 1),
        "quality": "conflicting",
        "interpretation": "Late-stage rump Ottoman Sultanate (1920–1922) overlapping Grand National Assembly in Ankara.",
        "continuity": "Dual-government period (Istanbul Sultanate vs Ankara GNA); CShapes polygon reflects Anatolian extent rather than Istanbul-only jurisdiction.",
        "contradictions": "Competing governments in 1920–1922; should remain pending_review pending primary archival clarification.",
        "evidence": [
            {"tier": "secondary_scholarly", "source": "un-treaty-series", "ref": "Treaty of Sèvres (1920); Abolition of Sultanate (1 Nov 1922)"},
            {"tier": "dataset_derived", "source": "cshapes-2.0", "ref": "GW:640 1920-04-26..1923-10-13"},
        ],
    },
    (640, "ENT_TURKEY"): {
        "from": datetime.date(1923, 10, 29),
        "to": datetime.date(2019, 12, 31),
        "quality": "primary_statutory",
        "interpretation": "Republic of Turkey from proclamation (29 Oct 1923) through CShapes coverage end.",
        "continuity": "Territorial footprint in CShapes is constant from 1923-10-14..2019-12-31 (779,964 km²); note 1939 Hatay accession is not separately split in CShapes GW:640.",
        "contradictions": "CShapes transition date 1923-10-14 precedes 29 Oct 1923 proclamation by 15 days.",
        "evidence": [
            {"tier": "primary_statutory", "source": "un-treaty-series", "ref": "Treaty of Lausanne (24 Jul 1923); Proclamation of the Republic of Turkey (29 Oct 1923)"},
            {"tier": "dataset_derived", "source": "cshapes-2.0", "ref": "GW:640 1923-10-14..2019-12-31"},
        ],
    },
    (710, "ENT_QING_DYNASTY"): {
        "from": datetime.date(1886, 1, 1),
        "to": datetime.date(1912, 2, 12),
        "quality": "secondary_scholarly",
        "interpretation": "Qing Dynasty within CShapes coverage until imperial abdication on 12 Feb 1912.",
        "continuity": "Strictly excludes Republic of China (1912–1949) and People's Republic of China (1949+).",
        "contradictions": "CShapes GW:710 keeps a single interval 1899-01-01..1912-12-31 across the Feb 1912 abdication.",
        "evidence": [
            {"tier": "secondary_scholarly", "source": "historical-basemaps", "ref": "Imperial Edict of Abdication (12 Feb 1912); Cambridge History of China Vol. 9"},
            {"tier": "dataset_derived", "source": "cshapes-2.0", "ref": "GW:710 1886-01-01..1912-12-31"},
        ],
    },
    (630, "ENT_PERSIA"): {
        "from": datetime.date(1886, 1, 1),
        "to": datetime.date(1914, 12, 31),
        "quality": "conflicting",
        "interpretation": "Provisional ENT_PERSIA (400–1914) overlaps Qajar Persia within CShapes GW:630 (1886–2019).",
        "continuity": "CShapes GW:630 has a single constant geometry (1886–2019) across Qajar, Pahlavi (1925–1979), and Islamic Republic (1979+).",
        "contradictions": "ENT_PERSIA itself is provisional (caution) with an artificial 1914 end_year; retain pending_review until Persian/Iranian canonical regimes are modeled.",
        "evidence": [
            {"tier": "dataset_derived", "source": "cshapes-2.0", "ref": "GW:630 Iran (Persia) 1886-01-01..2019-12-31"},
        ],
    },
    (300, "ENT_AUSTRIA_HUNGARY"): {
        "from": datetime.date(1886, 1, 1),
        "to": datetime.date(1918, 11, 2),
        "quality": "primary_statutory",
        "interpretation": "Austro-Hungarian Dual Monarchy within CShapes coverage until Nov 1918 dissolution.",
        "continuity": "CShapes coverage starts 1886-01-01 (19 years after the 1867 Compromise).",
        "contradictions": "None within 1886–1918; canonical entity remains provisional pending full Central European review.",
        "evidence": [
            {"tier": "primary_statutory", "source": "alex-onb-rgbl", "ref": "Austro-Hungarian Compromise (1867); Nov 1918 dissolution"},
            {"tier": "dataset_derived", "source": "cshapes-2.0", "ref": "GW:300 1886-01-01..1918-11-02"},
        ],
    },
    (315, "ENT_CZECHOSLOVAKIA"): {
        "from": datetime.date(1918, 11, 11),
        "to": datetime.date(1992, 12, 31),
        "quality": "primary_statutory",
        "interpretation": "Czechoslovakia from 1918 establishment to peaceful dissolution on 31 Dec 1992.",
        "continuity": "Note 1939–1945 WWII dismemberment / Protectorate interruption; CShapes coding continuity requires WWII caveat.",
        "contradictions": "WWII 1939–1945 discontinuity between First/Second Republic and post-war Czechoslovakia.",
        "evidence": [
            {"tier": "primary_statutory", "source": "czech-parliament-542-1992", "ref": "Constitutional Act No. 542/1992 Coll. (dissolution 31 Dec 1992)"},
            {"tier": "dataset_derived", "source": "cshapes-2.0", "ref": "GW:315 1918-11-11..1992-12-31"},
        ],
    },
    (316, "ENT_CZECH_REPUBLIC"): {
        "from": datetime.date(1993, 1, 1),
        "to": datetime.date(2019, 12, 31),
        "quality": "primary_statutory",
        "interpretation": "Czech Republic from 1 Jan 1993 establishment through CShapes coverage end.",
        "continuity": "Direct constitutional alignment with Constitutional Act No. 542/1992 Coll.",
        "contradictions": "None within 1993–2019; canonical entity remains provisional pending approval.",
        "evidence": [
            {"tier": "primary_statutory", "source": "czech-parliament-542-1992", "ref": "Constitutional Act No. 542/1992 Coll."},
            {"tier": "dataset_derived", "source": "cshapes-2.0", "ref": "GW:316 1993-01-01..2019-12-31"},
        ],
    },
    (317, "ENT_SLOVAKIA"): {
        "from": datetime.date(1993, 1, 1),
        "to": datetime.date(2019, 12, 31),
        "quality": "primary_statutory",
        "interpretation": "Slovak Republic from 1 Jan 1993 establishment through CShapes coverage end.",
        "continuity": "Direct constitutional alignment with Constitutional Act No. 542/1992 Coll.",
        "contradictions": "None within 1993–2019; canonical entity remains provisional pending approval.",
        "evidence": [
            {"tier": "primary_statutory", "source": "czech-parliament-542-1992", "ref": "Constitutional Act No. 542/1992 Coll."},
            {"tier": "dataset_derived", "source": "cshapes-2.0", "ref": "GW:317 1993-01-01..2019-12-31"},
        ],
    },
    (530, "ENT_ETHIOPIA"): {
        "from": datetime.date(1886, 1, 1),
        "to": datetime.date(2019, 12, 31),
        "quality": "secondary_scholarly",
        "interpretation": "Ethiopian state within CShapes coverage, subject to the 1936–1941 Italian occupation interruption.",
        "continuity": "Territorial continuity across Empire (to 1974), Derg (1974–1991), and Federal Republic (1991+); Eritrea seceded 1993.",
        "contradictions": "1936–1941 Italian East Africa occupation requires explicit occupation caveat; never auto-approve.",
        "evidence": [
            {"tier": "dataset_derived", "source": "cshapes-2.0", "ref": "GW:530 Ethiopia 1886-01-01..2019-12-31"},
        ],
    },
    (200, "ENT_UNITED_KINGDOM"): {
        "from": datetime.date(1886, 1, 1),
        "to": datetime.date(2019, 12, 31),
        "quality": "primary_statutory",
        "interpretation": "United Kingdom (metropolitan) within CShapes coverage; excludes overseas colonial territories.",
        "continuity": "Irish Free State separation (1922) alters metropolitan territory; political continuity preserved.",
        "contradictions": "CShapes GeoJSON excludes dependent colonies; colonial extent differs from imperial definitions.",
        "evidence": [
            {"tier": "primary_statutory", "source": "uk-parliament-archives", "ref": "Acts of Union 1707 / 1800; Anglo-Irish Treaty 1921"},
            {"tier": "dataset_derived", "source": "cshapes-2.0", "ref": "GW:200 1886-01-01..2019-12-31"},
        ],
    },
    (220, "ENT_FRANCE"): {
        "from": datetime.date(1886, 1, 1),
        "to": datetime.date(2019, 12, 31),
        "quality": "secondary_scholarly",
        "interpretation": "Metropolitan France within CShapes coverage (Third, Fourth, Fifth Republics; excludes WWII occupation caveat).",
        "continuity": "Alsace-Lorraine changes (1918–1919) and WWII 1940–1944 occupation; excludes overseas empire.",
        "contradictions": "1940–1944 Vichy / German occupation period requires explicit caveat.",
        "evidence": [
            {"tier": "dataset_derived", "source": "cshapes-2.0", "ref": "GW:220 1886-01-01..2019-12-31"},
        ],
    },
    (230, "ENT_SPAIN"): {
        "from": datetime.date(1886, 1, 1),
        "to": datetime.date(2019, 12, 31),
        "quality": "secondary_scholarly",
        "interpretation": "Metropolitan Spain within CShapes coverage (Restoration, Second Republic, Francoist Spain, Constitutional Monarchy).",
        "continuity": "Metropolitan territory continuous; overseas colonies excluded.",
        "contradictions": "Regime transitions (1931, 1939, 1978) share a single GW code.",
        "evidence": [
            {"tier": "dataset_derived", "source": "cshapes-2.0", "ref": "GW:230 1886-01-01..2019-12-31"},
        ],
    },
    (235, "ENT_PORTUGAL"): {
        "from": datetime.date(1886, 1, 1),
        "to": datetime.date(2019, 12, 31),
        "quality": "secondary_scholarly",
        "interpretation": "Metropolitan Portugal within CShapes coverage (Kingdom to 1910, First Republic, Estado Novo, Third Republic).",
        "continuity": "Metropolitan territory continuous; overseas colonial empire excluded.",
        "contradictions": "Regime transitions (1910, 1926, 1974) share a single GW code.",
        "evidence": [
            {"tier": "dataset_derived", "source": "cshapes-2.0", "ref": "GW:235 1886-01-01..2019-12-31"},
        ],
    },
}


class Command(BaseCommand):
    help = "Phase 8.5C: Idempotently populate evidence-based, date-bounded CShapes crosswalk proposals (never auto-approves)."

    def handle(self, *args, **options):
        updated = 0
        logs_created = 0

        with transaction.atomic():
            for (gwcode, cid), spec in PROPOSAL_SPECS.items():
                cw = CShapesCanonicalCrosswalk.objects.select_related("candidate_entity").filter(
                    cshapes_gwcode=gwcode,
                    candidate_entity__canonical_id=cid,
                ).first()
                if not cw:
                    continue

                prev_status = cw.review_status
                # Never auto-approve: preserve pending_review unless already explicitly reviewed by a human
                new_status = prev_status if prev_status in ("approved_date_bounded", "approved_full_period", "rejected", "superseded") else "pending_review"

                already_logged = CShapesCrosswalkAdjudicationLog.objects.filter(
                    crosswalk=cw,
                    new_status=new_status,
                    proposed_valid_from=spec["from"],
                    proposed_valid_to=spec["to"],
                    reviewer_identity="system:phase85c-proposal",
                ).exists()

                cw.proposed_valid_from = spec["from"]
                cw.proposed_valid_to = spec["to"]
                cw.evidence_quality = spec["quality"]
                cw.political_identity_interpretation = spec["interpretation"]
                cw.territorial_continuity_note = spec["continuity"]
                cw.contradictory_evidence = spec["contradictions"]
                cw.evidence_references = spec["evidence"]
                cw.review_status = new_status
                cw.review_rationale = (
                    f"Proposed date-bounded interval {spec['from']}..{spec['to']} awaiting explicit human approval."
                )
                cw.reviewer_identity = cw.reviewer_identity or "system:phase85c-proposal"
                cw.save()
                updated += 1

                if not already_logged:
                    CShapesCrosswalkAdjudicationLog.objects.create(
                        crosswalk=cw,
                        previous_status=prev_status,
                        new_status=new_status,
                        proposed_valid_from=spec["from"],
                        proposed_valid_to=spec["to"],
                        evidence_quality=spec["quality"],
                        evidence_references=spec["evidence"],
                        rationale=cw.review_rationale,
                        reviewer_identity="system:phase85c-proposal",
                    )
                    logs_created += 1

        self.stdout.write(
            self.style.SUCCESS(
                f"Phase 8.5C proposals synced: {updated} candidates updated (0 auto-approved), "
                f"{logs_created} new immutable audit log entries (total logs={CShapesCrosswalkAdjudicationLog.objects.count()})."
            )
        )
