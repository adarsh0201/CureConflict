from __future__ import annotations

from collections import Counter
from urllib.parse import urlparse

from entities.cshapes_comparison import CSHAPES_LICENSING_AND_PROVENANCE
from entities.gis_models import CShapes2Feature, CShapesCanonicalCrosswalk


EVIDENCE_ASSESSMENT_OUTCOMES = (
    "evidence_sufficient",
    "evidence_partially_sufficient",
    "evidence_conflicting",
    "evidence_unavailable",
    "identity_mismatch",
    "temporal_mismatch",
)

EVIDENCE_CATEGORIES = (
    "primary_statutory",
    "primary_archival",
    "secondary_scholarly",
    "dataset_derived",
    "unsupported",
)


def is_generic_homepage_url(url: str) -> bool:
    """Return True if url is an institutional homepage (root path '/' or empty) rather than a direct document URL."""
    val = (url or "").strip()
    if not val or val == "evidence_unavailable":
        return False
    parsed = urlparse(val)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return True
    path = (parsed.path or "").strip("/")
    return len(path) == 0 and not parsed.query


# Phase 8.5C.2 strictly audited documentary references for all 24 pending CShapes crosswalk proposals.
# Rule: Institutional homepages CANNOT qualify as exact documentary references or primary_statutory.
# Read-only assessment: never approves, rejects, or modifies database records.
EVIDENCE_AUDIT_REGISTRY = {
    (200, "ENT_UNITED_KINGDOM"): {
        "source_title": "Union with Scotland Act 1706 (6 Ann c. 11)",
        "url_or_doc_id": "https://www.legislation.gov.uk/aep/Ann/6/11",
        "issuing_authority": "Parliament of England / UK National Archives",
        "provision": "Articles of Union (effective 1 May 1707)",
        "publication_date": "1707-03-06",
        "audited_category": "primary_statutory",
        "establishes": "Continuous statutory existence of the United Kingdom across CShapes 1886–2019 coverage.",
        "does_not_establish": "Overseas British colonial territories (excluded from CShapes GW:200 GeoJSON) or 1922 Irish Free State border text (separate Act).",
        "confidence": "high",
        "assessment": "evidence_sufficient",
        "revised_dates_needed": False,
        "questions": ["Confirm metropolitan-only scope is clearly labeled."],
    },
    (220, "ENT_FRANCE"): {
        "source_title": "No direct French constitutional document URL verified in registry",
        "url_or_doc_id": "evidence_unavailable",
        "issuing_authority": "N/A",
        "provision": "N/A (currently backed only by CShapes 2.0 GW:220)",
        "publication_date": "N/A",
        "audited_category": "dataset_derived",
        "establishes": "Dataset-level GW:220 coding for metropolitan France (1886–2019).",
        "does_not_establish": "Primary constitutional corroboration across Third/Fourth/Fifth Republics or 1940–1944 Vichy/German occupation.",
        "confidence": "moderate",
        "assessment": "evidence_unavailable",
        "revised_dates_needed": False,
        "questions": ["Verify direct Légifrance URLs for 1875/1946/1958 constitutions and decide 1940–1944 occupation handling."],
    },
    (230, "ENT_SPAIN"): {
        "source_title": "No direct Spanish constitutional document URL verified in registry",
        "url_or_doc_id": "evidence_unavailable",
        "issuing_authority": "N/A",
        "provision": "N/A (currently backed only by CShapes 2.0 GW:230)",
        "publication_date": "N/A",
        "audited_category": "dataset_derived",
        "establishes": "Dataset-level GW:230 coding for metropolitan Spain (1886–2019).",
        "does_not_establish": "Primary corroboration across Restoration, Second Republic (1931), Francoist Spain (1939), and 1978 Constitution.",
        "confidence": "moderate",
        "assessment": "evidence_unavailable",
        "revised_dates_needed": False,
        "questions": ["Verify direct BOE constitutional document URLs before approval."],
    },
    (235, "ENT_PORTUGAL"): {
        "source_title": "No direct Portuguese constitutional document URL verified in registry",
        "url_or_doc_id": "evidence_unavailable",
        "issuing_authority": "N/A",
        "provision": "N/A (currently backed only by CShapes 2.0 GW:235)",
        "publication_date": "N/A",
        "audited_category": "dataset_derived",
        "establishes": "Dataset-level GW:235 coding for metropolitan Portugal (1886–2019).",
        "does_not_establish": "Primary corroboration across Kingdom (to 1910), First Republic, Estado Novo, and 1974 transition.",
        "confidence": "moderate",
        "assessment": "evidence_unavailable",
        "revised_dates_needed": False,
        "questions": ["Verify direct Diário da República constitutional URLs before approval."],
    },
    (255, "ENT_GERMAN_EMPIRE"): {
        "source_title": "Verfassung des Deutschen Reiches (16 April 1871) — direct archival document URL not yet verified (homepage rejected)",
        "url_or_doc_id": "evidence_unavailable",
        "issuing_authority": "Deutsches Reich (RGBl. 1871 Nr. 16)",
        "provision": "Reichsverfassung 1871; Nov 1918 revolution/abdication",
        "publication_date": "1871-04-16",
        "audited_category": "secondary_scholarly",
        "establishes": "Historical existence of the German Empire (1871–1918), excluding Weimar (1918–1933) and Nazi Germany (1933–1945).",
        "does_not_establish": "Direct primary archival URL (previous Bundesarchiv homepage rejected); CShapes first interval ends 1919-06-27 (Versailles).",
        "confidence": "moderate",
        "assessment": "evidence_partially_sufficient",
        "revised_dates_needed": False,
        "questions": ["Attach direct RGBl. 1871 document URL; decide 1918-11-09 vs 1919-06-27 end date."],
    },
    (260, "ENT_WEST_GERMANY"): {
        "source_title": "Grundgesetz für die Bundesrepublik Deutschland (Art. 145) & Einigungsvertrag (BGBl. 1990 II S. 885)",
        "url_or_doc_id": "https://www.gesetze-im-internet.de/gg/art_145.html",
        "issuing_authority": "Parlamentarischer Rat / Federal Ministry of Justice (BMJ)",
        "provision": "Grundgesetz Art. 145(2) (promulgated 23 May 1949, entered into force 24 May 1949); Einigungsvertrag Art. 1 (https://www.gesetze-im-internet.de/einigvtr/)",
        "publication_date": "1949-05-23 / 1990-08-31",
        "audited_category": "primary_statutory",
        "establishes": "Basic Law promulgated 23 May 1949, entered into force 24 May 1949; reunification effective 3 Oct 1990.",
        "does_not_establish": "Whether 1949-05-23 (promulgation), 1949-05-24 (entry into force), or 1949-09-21 (US State Dept / CShapes institutional milestone) should be chosen.",
        "confidence": "high",
        "assessment": "evidence_partially_sufficient",
        "revised_dates_needed": True,
        "questions": ["Human decision required: 1949-05-23 (promulgation) vs 1949-05-24 (Art. 145(2) entry into force) vs 1949-09-21 (CShapes institutional start)."],
    },
    (265, "ENT_EAST_GERMANY"): {
        "source_title": "Gesetz über die Verfassung der Deutschen Demokratischen Republik vom 7. Oktober 1949 & Einigungsvertrag (1990)",
        "url_or_doc_id": "https://www.documentarchiv.de/ddr/verfddr49_ges.html",
        "issuing_authority": "Provisorische Volkskammer der DDR / BMJ Einigungsvertrag",
        "provision": "Art. 1 (GDR Constitution effective 7 Oct 1949); Einigungsvertrag (https://www.gesetze-im-internet.de/einigvtr/, accession 3 Oct 1990)",
        "publication_date": "1949-10-07",
        "audited_category": "primary_statutory",
        "establishes": "GDR formally established 7 Oct 1949 and acceded 3 Oct 1990; 1945–1949 was Soviet occupation zone (must not be backdated).",
        "does_not_establish": "Why CShapes GW:265 transitions on 1949-10-05 (2-day dataset coding convention before 7 Oct 1949).",
        "confidence": "high",
        "assessment": "evidence_sufficient",
        "revised_dates_needed": False,
        "questions": ["Confirm 1949-10-07..1990-10-02 date-bounded interval (do not backdate to 1949-10-05)."],
    },
    (300, "ENT_AUSTRIA_HUNGARY"): {
        "source_title": "Austro-Hungarian Compromise (Ausgleich 1867, RGBl. 1867) — direct ALEX document URL not yet verified (homepage rejected)",
        "url_or_doc_id": "evidence_unavailable",
        "issuing_authority": "Austrian Reichsrat / Hungarian Diet (RGBl. 1867)",
        "provision": "RGBl. Nr. 146/1867 (Delegationsgesetz) & December Constitution; Nov 1918 dissolution",
        "publication_date": "1867-12-21",
        "audited_category": "secondary_scholarly",
        "establishes": "Dual Monarchy existed 1867–1918 (within CShapes 1886–1918).",
        "does_not_establish": "Direct ALEX page URL (previous root homepage alex.onb.ac.at rejected).",
        "confidence": "moderate",
        "assessment": "evidence_partially_sufficient",
        "revised_dates_needed": False,
        "questions": ["Attach direct ÖNB ALEX scan URL for RGBl. Nr. 146/1867 before upgrading to primary_statutory."],
    },
    (315, "ENT_CZECHOSLOVAKIA"): {
        "source_title": "Constitutional Act No. 542/1992 Coll. — direct statutory document URL not yet verified (psp.cz homepage rejected)",
        "url_or_doc_id": "evidence_unavailable",
        "issuing_authority": "Federal Assembly of the CSFR",
        "provision": "Constitutional Act No. 542/1992 Coll. (dissolution 31 Dec 1992)",
        "publication_date": "1992-11-25",
        "audited_category": "secondary_scholarly",
        "establishes": "Dissolution on 31 Dec 1992.",
        "does_not_establish": "Direct statutory URL (previous psp.cz homepage rejected); does not resolve 1939–1945 WWII dismemberment or 1918-10-28 vs 1918-11-11 start.",
        "confidence": "moderate",
        "assessment": "evidence_partially_sufficient",
        "revised_dates_needed": True,
        "questions": ["Attach direct statutory URL; decide whether 1939–1945 WWII dismemberment must be excluded."],
    },
    (316, "ENT_CZECH_REPUBLIC"): {
        "source_title": "Constitutional Act No. 542/1992 Coll. — direct statutory document URL not yet verified (psp.cz homepage rejected)",
        "url_or_doc_id": "evidence_unavailable",
        "issuing_authority": "Federal Assembly of the CSFR",
        "provision": "Constitutional Act No. 542/1992 Coll., Art. 1 (effective 1 Jan 1993)",
        "publication_date": "1992-11-25",
        "audited_category": "secondary_scholarly",
        "establishes": "Czech Republic established 1 Jan 1993.",
        "does_not_establish": "Direct statutory URL (previous psp.cz homepage rejected).",
        "confidence": "moderate",
        "assessment": "evidence_partially_sufficient",
        "revised_dates_needed": False,
        "questions": ["Attach direct official Czech Collection of Laws URL for 542/1992 Sb."],
    },
    (317, "ENT_SLOVAKIA"): {
        "source_title": "Constitutional Act No. 542/1992 Coll. — direct statutory document URL not yet verified (psp.cz homepage rejected)",
        "url_or_doc_id": "evidence_unavailable",
        "issuing_authority": "Federal Assembly of the CSFR",
        "provision": "Constitutional Act No. 542/1992 Coll., Art. 1 (effective 1 Jan 1993)",
        "publication_date": "1992-11-25",
        "audited_category": "secondary_scholarly",
        "establishes": "Slovak Republic established 1 Jan 1993.",
        "does_not_establish": "Direct statutory URL (previous psp.cz homepage rejected).",
        "confidence": "moderate",
        "assessment": "evidence_partially_sufficient",
        "revised_dates_needed": False,
        "questions": ["Attach direct official Collection of Laws URL for 542/1992 Coll."],
    },
    (365, "ENT_RUSSIAN_EMPIRE"): {
        "source_title": "Abdication of Nicholas II (15 Mar 1917) vs Provisional Government & Russian Republic (14 Sep 1917) — no primary URL verified",
        "url_or_doc_id": "evidence_unavailable",
        "issuing_authority": "Imperial Chancellery / Russian Provisional Government",
        "provision": "Abdication Manifesto (15 Mar 1917); Proclamation of Russian Republic (14 Sep 1917); Oct Revolution (7 Nov 1917)",
        "publication_date": "1917",
        "audited_category": "secondary_scholarly",
        "establishes": "Russian Empire collapsed during 1917 prior to 1917–1922 Civil War.",
        "does_not_establish": "Whether 1917-03-15 (abdication), 1917-09-14 (Provisional Government proclamation of Russian Republic), or 1917-11-07 is the canonical end date.",
        "confidence": "moderate",
        "assessment": "evidence_partially_sufficient",
        "revised_dates_needed": True,
        "questions": ["Human decision required: 1917-03-15 (abdication) vs 1917-09-14 (Russian Republic proclamation) vs 1917-11-07."],
    },
    (365, "ENT_SOVIET_UNION"): {
        "source_title": "Treaty on the Creation of the USSR (30 Dec 1922), Alma-Ata Declaration (21 Dec 1991), Supreme Soviet Declaration 142-N (26 Dec 1991) — no direct archival URL verified",
        "url_or_doc_id": "evidence_unavailable",
        "issuing_authority": "First All-Union Congress of Soviets / Council of Republics of the Supreme Soviet",
        "provision": "30 Dec 1922 Treaty; 21 Dec 1991 Alma-Ata Declaration (CShapes split); 26 Dec 1991 formal dissolution",
        "publication_date": "1922-12-30 / 1991-12-26",
        "audited_category": "secondary_scholarly",
        "establishes": "USSR existed 30 Dec 1922 to Dec 1991, distinct from 1917–1922 RSFSR/Civil War and post-1991 RF.",
        "does_not_establish": "Direct archival URL in registry; 5-day offset between CShapes split (1991-12-21) and formal dissolution (1991-12-26).",
        "confidence": "moderate",
        "assessment": "evidence_partially_sufficient",
        "revised_dates_needed": True,
        "questions": ["Attach direct archival treaty URLs; confirm 1991-12-21 vs 1991-12-26 end date."],
    },
    (365, "ENT_RUSSIA"): {
        "source_title": "Belovezha Accords (8 Dec 1991) & Alma-Ata Protocol (21 Dec 1991) — no direct archival URL verified",
        "url_or_doc_id": "evidence_unavailable",
        "issuing_authority": "CIS Founding States / UN Security Council",
        "provision": "Alma-Ata Protocol (21 Dec 1991); UNGA Res. 68/262 (27 Mar 2014 on Crimea)",
        "publication_date": "1991-12-21",
        "audited_category": "secondary_scholarly",
        "establishes": "Russian Federation continuator state from Dec 1991.",
        "does_not_establish": "International sovereignty over Crimea (CShapes includes disputed 2014-03-18 boundary change; CShapes is not a sovereignty authority).",
        "confidence": "moderate",
        "assessment": "evidence_conflicting",
        "revised_dates_needed": True,
        "questions": ["Decide whether to cap mapping at 2014-03-17 due to disputed Crimea boundary in CShapes."],
    },
    (530, "ENT_ETHIOPIA"): {
        "source_title": "No direct Ethiopian constitutional/treaty URL verified in registry",
        "url_or_doc_id": "evidence_unavailable",
        "issuing_authority": "N/A",
        "provision": "N/A (currently backed only by CShapes 2.0 GW:530)",
        "publication_date": "N/A",
        "audited_category": "dataset_derived",
        "establishes": "Dataset-level GW:530 polygon series (1886–2019).",
        "does_not_establish": "Continuous sovereignty during 1936–1941 Italian East Africa occupation.",
        "confidence": "low",
        "assessment": "evidence_conflicting",
        "revised_dates_needed": True,
        "questions": ["Address 1936–1941 Italian occupation interruption and add primary sources."],
    },
    (630, "ENT_PERSIA"): {
        "source_title": "No defensible historical source for a 1914 endpoint (historical-basemaps snapshot artifact)",
        "url_or_doc_id": "evidence_unavailable",
        "issuing_authority": "N/A",
        "provision": "Qajar dynasty ended Dec 1925 (Reza Shah Pahlavi); international name Iran adopted Mar 1935",
        "publication_date": "N/A",
        "audited_category": "unsupported",
        "establishes": "Nothing for a 1914-12-31 end date.",
        "does_not_establish": "Whether ENT_PERSIA represents Qajar Persia, Pahlavi Iran, or a broad geographic polity.",
        "confidence": "low",
        "assessment": "temporal_mismatch",
        "revised_dates_needed": True,
        "questions": ["1914 endpoint has zero historical basis; requires canonical entity review before any replacement date."],
    },
    (640, "ENT_OTTOMAN_EMPIRE"): {
        "source_title": "Grand National Assembly Decree No. 308 (1 Nov 1922) & Treaty of Lausanne (24 Jul 1923) — direct LNTS document URL not yet verified (homepage rejected)",
        "url_or_doc_id": "evidence_unavailable",
        "issuing_authority": "Grand National Assembly of Turkey / Allied Powers",
        "provision": "Abolition of Ottoman Sultanate (1 Nov 1922); Treaty of Lausanne (LNTS Vol. 28, No. 701)",
        "publication_date": "1922-11-01 / 1923-07-24",
        "audited_category": "secondary_scholarly",
        "establishes": "End of Ottoman Empire in Nov 1922 / Lausanne 1923.",
        "does_not_establish": "Resolution of 1920–1922 overlap with ENT_OTTOMAN_SULTANATE under shared GW:640.",
        "confidence": "moderate",
        "assessment": "evidence_conflicting",
        "revised_dates_needed": False,
        "questions": ["Resolve whether ENT_OTTOMAN_SULTANATE is a distinct political identity or duplicate representation before approving either."],
    },
    (640, "ENT_OTTOMAN_SULTANATE"): {
        "source_title": "Istanbul Sultanate vs Ankara Grand National Assembly (1920–1922) — no direct primary document URL verified",
        "url_or_doc_id": "evidence_unavailable",
        "issuing_authority": "Ottoman Imperial Government / Ankara GNA",
        "provision": "Dual-government period (Apr 1920 – Nov 1922)",
        "publication_date": "1920–1922",
        "audited_category": "secondary_scholarly",
        "establishes": "Competing Istanbul and Ankara governments existed 1920–1922.",
        "does_not_establish": "That CShapes GW:640 (Anatolian extent) represents the Istanbul Sultanate separately from Ankara GNA.",
        "confidence": "low",
        "assessment": "evidence_conflicting",
        "revised_dates_needed": False,
        "questions": ["Do not approve overlapping mapping; adjudicate whether ENT_OTTOMAN_SULTANATE is a distinct polity or duplicate."],
    },
    (640, "ENT_TURKEY"): {
        "source_title": "Treaty of Lausanne (24 Jul 1923, LNTS Vol. 28, No. 701) & Proclamation of the Republic of Turkey (29 Oct 1923) — direct LNTS PDF URL not yet verified (homepage rejected)",
        "url_or_doc_id": "evidence_unavailable",
        "issuing_authority": "Grand National Assembly of Turkey / League of Nations",
        "provision": "Treaty of Lausanne (1923); Constitutional amendment of 29 Oct 1923",
        "publication_date": "1923-07-24 / 1923-10-29",
        "audited_category": "secondary_scholarly",
        "establishes": "Republic of Turkey proclaimed 29 Oct 1923 following Lausanne.",
        "does_not_establish": "Direct treaty PDF URL (previous treaties.un.org homepage rejected); 1939 Hatay annexation omitted in CShapes; 15-day offset vs CShapes 1923-10-14.",
        "confidence": "high",
        "assessment": "evidence_partially_sufficient",
        "revised_dates_needed": False,
        "questions": ["Attach direct UNTS/LNTS Vol. 28 No. 701 URL; document 1939 Hatay omission."],
    },
    (710, "ENT_QING_DYNASTY"): {
        "source_title": "Imperial Edict of Abdication of the Xuantong Emperor (12 Feb 1912) — no direct archival URL verified",
        "url_or_doc_id": "evidence_unavailable",
        "issuing_authority": "Imperial Court of the Great Qing",
        "provision": "Abdication Edict (12 Feb 1912)",
        "publication_date": "1912-02-12",
        "audited_category": "secondary_scholarly",
        "establishes": "Qing Dynasty ended 12 Feb 1912 (excluding RoC & PRC).",
        "does_not_establish": "Direct archival URL; CShapes GW:710 keeps a single interval 1899-01-01..1912-12-31 past Feb 1912.",
        "confidence": "moderate",
        "assessment": "evidence_partially_sufficient",
        "revised_dates_needed": False,
        "questions": ["Attach direct archival citation for 12 Feb 1912 abdication."],
    },
    (750, "ENT_DOMINION_OF_INDIA"): {
        "source_title": "Indian Independence Act 1947 (10 & 11 Geo. 6 c. 30)",
        "url_or_doc_id": "https://www.legislation.gov.uk/ukpga/Geo6/10-11/30",
        "issuing_authority": "Parliament of the United Kingdom",
        "provision": "Section 1 (Setting up of the Independent Dominions, appointed day 15 Aug 1947)",
        "publication_date": "1947-07-18",
        "audited_category": "primary_statutory",
        "establishes": "Statutory creation of the Dominion of India on 15 Aug 1947, strictly distinct from pre-1947 British India (incl. Burma until 1937).",
        "does_not_establish": "Princely-state integration dates during 1947–1950.",
        "confidence": "high",
        "assessment": "evidence_sufficient",
        "revised_dates_needed": False,
        "questions": ["Keep pre-1947-08-15 GW:750 strictly excluded."],
    },
    (750, "ENT_INDIA"): {
        "source_title": "Constitution of India (commencement 26 Jan 1950, Article 394)",
        "url_or_doc_id": "https://www.india.gov.in/explore-india/facts-of-india/republic-day",
        "issuing_authority": "Constituent Assembly of India / Government of India",
        "provision": "Article 394 (commencement of the Constitution on 26 Jan 1950)",
        "publication_date": "1950-01-26",
        "audited_category": "primary_statutory",
        "establishes": "Republic of India commenced 26 Jan 1950, succeeding the Dominion of India.",
        "does_not_establish": "Phase 8.5C stored DB citation still points to uk-parliament-archives (requires citation correction in a future authorized pass).",
        "confidence": "high",
        "assessment": "evidence_sufficient",
        "revised_dates_needed": False,
        "questions": ["Update stored DB evidence_references from uk-parliament-archives to Government of India source when approved."],
    },
    (770, "ENT_DOMINION_OF_PAKISTAN"): {
        "source_title": "Indian Independence Act 1947 (10 & 11 Geo. 6 c. 30)",
        "url_or_doc_id": "https://www.legislation.gov.uk/ukpga/Geo6/10-11/30",
        "issuing_authority": "Parliament of the United Kingdom",
        "provision": "Section 1 (Dominion of Pakistan appointed day 15 Aug 1947)",
        "publication_date": "1947-07-18",
        "audited_category": "primary_statutory",
        "establishes": "Statutory creation of the Dominion of Pakistan on 15 Aug 1947.",
        "does_not_establish": "1956-03-22 end date (requires primary 1956 Constitution of Pakistan URL, not UK Parliament Act).",
        "confidence": "high",
        "assessment": "evidence_partially_sufficient",
        "revised_dates_needed": False,
        "questions": ["Verify direct primary URL for 1956 Constitution of Pakistan for the 1956-03-22 end date."],
    },
    (770, "ENT_PAKISTAN"): {
        "source_title": "Constitution of the Islamic Republic of Pakistan (23 Mar 1956) — direct primary text URL not yet verified",
        "url_or_doc_id": "evidence_unavailable",
        "issuing_authority": "Constituent Assembly of Pakistan",
        "provision": "Constitution of Pakistan 1956 (23 Mar 1956); 1971 Bangladesh separation (16 Dec 1971)",
        "publication_date": "1956-03-23",
        "audited_category": "secondary_scholarly",
        "establishes": "Islamic Republic of Pakistan established 23 Mar 1956; East Pakistan separated 16 Dec 1971.",
        "does_not_establish": "Direct primary constitutional URL (Phase 8.5C uk-parliament-archives citation was imprecise).",
        "confidence": "moderate",
        "assessment": "evidence_partially_sufficient",
        "revised_dates_needed": False,
        "questions": ["Verify direct National Assembly of Pakistan 1956 Constitution URL before upgrading from secondary_scholarly."],
    },
}


def _build_consistency_audit(pending_rows: list[CShapesCanonicalCrosswalk]) -> dict:
    """Section 5: Proposal consistency audit (dates vs canonical/CShapes, overlaps, gaps, regime crossings)."""
    overlapping_mappings = []
    succession_gaps = []
    cshapes_boundary_offsets = []
    regime_crossings = [
        {"gwcode": 220, "entity": "ENT_FRANCE", "issue": "Proposed 1886–2019 crosses 1940–1944 WWII Vichy/German occupation."},
        {"gwcode": 315, "entity": "ENT_CZECHOSLOVAKIA", "issue": "Proposed 1918–1992 crosses 1939–1945 WWII dismemberment / Protectorate."},
        {"gwcode": 530, "entity": "ENT_ETHIOPIA", "issue": "Proposed 1886–2019 crosses 1936–1941 Italian East Africa occupation."},
        {"gwcode": 230, "entity": "ENT_SPAIN", "issue": "Proposed 1886–2019 crosses 1931 Second Republic, 1939 Francoist regime, 1978 Constitution."},
        {"gwcode": 235, "entity": "ENT_PORTUGAL", "issue": "Proposed 1886–2019 crosses 1910 Republic, 1926/1933 Estado Novo, 1974 Revolution."},
        {"gwcode": 365, "entity": "ENT_RUSSIA", "issue": "Proposed 1991–2019 crosses CShapes 2014-03-18 disputed Crimea boundary change."},
    ]

    by_gw: dict[int, list[CShapesCanonicalCrosswalk]] = {}
    for cw in pending_rows:
        by_gw.setdefault(cw.cshapes_gwcode, []).append(cw)

    for gw, rows in sorted(by_gw.items()):
        dated = [r for r in rows if r.proposed_valid_from and r.proposed_valid_to]
        dated.sort(key=lambda r: (r.proposed_valid_from, r.proposed_valid_to))
        for a, b in zip(dated, dated[1:]):
            if a.proposed_valid_to >= b.proposed_valid_from:
                overlapping_mappings.append({
                    "gwcode": gw,
                    "entity_a": a.candidate_entity.canonical_id,
                    "interval_a": [a.proposed_valid_from.isoformat(), a.proposed_valid_to.isoformat()],
                    "entity_b": b.candidate_entity.canonical_id,
                    "interval_b": [b.proposed_valid_from.isoformat(), b.proposed_valid_to.isoformat()],
                })
            elif (b.proposed_valid_from - a.proposed_valid_to).days > 1:
                succession_gaps.append({
                    "gwcode": gw,
                    "from_entity": a.candidate_entity.canonical_id,
                    "to_entity": b.candidate_entity.canonical_id,
                    "gap_start": a.proposed_valid_to.isoformat(),
                    "gap_end": b.proposed_valid_from.isoformat(),
                    "gap_days": (b.proposed_valid_from - a.proposed_valid_to).days - 1,
                })

    # Known CShapes transition-date offsets vs proposed statutory dates
    cshapes_boundary_offsets = [
        {"proposal_id": "CW#19", "gwcode": 265, "proposed_start": "1949-10-07", "cshapes_split": "1949-10-05", "offset_days": 2, "note": "GDR founding 7 Oct 1949 vs CShapes 5 Oct 1949."},
        {"proposal_id": "CW#18", "gwcode": 260, "proposed_start": "1949-05-23", "cshapes_split": "1949-09-21", "offset_days": 121, "note": "Basic Law promulgation 23 May (entry 24 May) vs CShapes 21 Sep 1949."},
        {"proposal_id": "CW#17", "gwcode": 255, "proposed_end": "1918-11-09", "cshapes_split": "1919-06-27", "offset_days": 230, "note": "Nov 1918 abdication vs Versailles 27 Jun 1919."},
        {"proposal_id": "CW#2", "gwcode": 365, "proposed_end": "1991-12-26", "cshapes_split": "1991-12-21", "offset_days": 5, "note": "Supreme Soviet dissolution 26 Dec vs Alma-Ata 21 Dec 1991."},
        {"proposal_id": "CW#6", "gwcode": 640, "proposed_start": "1923-10-29", "cshapes_split": "1923-10-14", "offset_days": 15, "note": "Republic proclamation 29 Oct vs CShapes 14 Oct 1923."},
    ]

    return {
        "overlapping_mappings": overlapping_mappings,
        "succession_gaps": succession_gaps,
        "cshapes_boundary_offsets": cshapes_boundary_offsets,
        "regime_crossings": regime_crossings,
    }


def build_cshapes_evidence_audit() -> dict:
    """
    Phase 8.5C.1 / 8.5C.2: Strictly read-only documentary evidence audit & proposal consistency
    review for all 24 pending CShapes crosswalk proposals. Never approves, rejects, or mutates DB.
    """
    pending = list(
        CShapesCanonicalCrosswalk.objects.filter(review_status="pending_review")
        .select_related("candidate_entity")
        .order_by("cshapes_gwcode", "candidate_entity__canonical_id")
    )

    items = []
    assessment_counts: Counter = Counter()
    category_counts: Counter = Counter()
    revised_dates_list = []
    insufficient_list = []
    conflicting_or_unsupported = []

    for cw in pending:
        cid = cw.candidate_entity.canonical_id if cw.candidate_entity else None
        key = (cw.cshapes_gwcode, cid)
        meta = EVIDENCE_AUDIT_REGISTRY.get(key)
        feature_ids = list(
            CShapes2Feature.objects.filter(gwcode=cw.cshapes_gwcode)
            .order_by("start_date")
            .values_list("source_feature_id", flat=True)
        )

        if not meta:
            assessment = "evidence_unavailable"
            audited_cat = "unsupported"
            url_val = "evidence_unavailable"
            entry = {
                "proposal_id": f"CW#{cw.id}",
                "cshapes_gwcode": cw.cshapes_gwcode,
                "cshapes_name": cw.cshapes_name,
                "cshapes_feature_ids": feature_ids,
                "canonical_entity_id": cid,
                "canonical_entity_name": cw.candidate_entity.primary_name if cw.candidate_entity else None,
                "proposed_valid_from": cw.proposed_valid_from.isoformat() if cw.proposed_valid_from else None,
                "proposed_valid_to": cw.proposed_valid_to.isoformat() if cw.proposed_valid_to else None,
                "stored_evidence_quality": cw.evidence_quality,
                "audited_evidence_category": audited_cat,
                "exact_evidence_source_title": "evidence_unavailable",
                "exact_url_or_doc_id": url_val,
                "issuing_authority": "N/A",
                "relevant_provision": "N/A",
                "source_publication_date": "N/A",
                "establishes": "None",
                "does_not_establish": "No verified evidence record available.",
                "political_identity_justification": cw.political_identity_interpretation,
                "territorial_continuity_justification": cw.territorial_continuity_note,
                "contradictory_evidence": cw.contradictory_evidence,
                "confidence": "low",
                "outstanding_questions": ["Evidence record missing."],
                "evidence_assessment": assessment,
                "revised_dates_needed": False,
                "human_adjudication_decision": None,
                "approval_status": cw.review_status,
            }
        else:
            assessment = meta["assessment"]
            audited_cat = meta["audited_category"]
            url_val = meta["url_or_doc_id"]
            # Strict Phase 8.5C.2 guard: generic homepages & unavailable URLs cannot be primary_statutory
            if url_val == "evidence_unavailable" or is_generic_homepage_url(url_val):
                url_val = "evidence_unavailable"
                if audited_cat == "primary_statutory":
                    audited_cat = "secondary_scholarly"

            entry = {
                "proposal_id": f"CW#{cw.id}",
                "cshapes_gwcode": cw.cshapes_gwcode,
                "cshapes_name": cw.cshapes_name,
                "cshapes_feature_ids": feature_ids,
                "canonical_entity_id": cid,
                "canonical_entity_name": cw.candidate_entity.primary_name if cw.candidate_entity else None,
                "proposed_valid_from": cw.proposed_valid_from.isoformat() if cw.proposed_valid_from else None,
                "proposed_valid_to": cw.proposed_valid_to.isoformat() if cw.proposed_valid_to else None,
                "stored_evidence_quality": cw.evidence_quality,
                "audited_evidence_category": audited_cat,
                "exact_evidence_source_title": meta["source_title"],
                "exact_url_or_doc_id": url_val,
                "issuing_authority": meta["issuing_authority"],
                "relevant_provision": meta["provision"],
                "source_publication_date": meta["publication_date"],
                "establishes": meta["establishes"],
                "does_not_establish": meta["does_not_establish"],
                "political_identity_justification": cw.political_identity_interpretation,
                "territorial_continuity_justification": cw.territorial_continuity_note,
                "contradictory_evidence": cw.contradictory_evidence,
                "confidence": meta["confidence"],
                "outstanding_questions": meta["questions"],
                "evidence_assessment": assessment,
                "revised_dates_needed": meta["revised_dates_needed"],
                "human_adjudication_decision": None,
                "approval_status": cw.review_status,
            }

        assessment_counts[assessment] += 1
        category_counts[audited_cat] += 1
        if entry["revised_dates_needed"]:
            revised_dates_list.append(entry["proposal_id"])
        if assessment in ("evidence_unavailable", "temporal_mismatch"):
            insufficient_list.append(entry["proposal_id"])
        if assessment in ("evidence_conflicting", "temporal_mismatch") or audited_cat == "unsupported":
            conflicting_or_unsupported.append(entry["proposal_id"])
        items.append(entry)

    return {
        "licensing_and_provenance": CSHAPES_LICENSING_AND_PROVENANCE,
        "read_only_notice": (
            "Phase 8.5C.2 documentary evidence audit & consistency review (read-only). "
            "Generic institutional homepages are rejected as exact documentary references. "
            "No crosswalk proposals have been approved, rejected, or modified."
        ),
        "summary": {
            "total_pending_audited": len(items),
            "approved_date_bounded": CShapesCanonicalCrosswalk.objects.filter(review_status="approved_date_bounded").count(),
            "approved_full_period": CShapesCanonicalCrosswalk.objects.filter(review_status="approved_full_period").count(),
            "by_evidence_assessment": {k: assessment_counts.get(k, 0) for k in EVIDENCE_ASSESSMENT_OUTCOMES},
            "by_audited_evidence_category": {k: category_counts.get(k, 0) for k in EVIDENCE_CATEGORIES},
            "exact_direct_url_count": sum(1 for p in items if p["exact_url_or_doc_id"] != "evidence_unavailable"),
            "evidence_unavailable_url_count": sum(1 for p in items if p["exact_url_or_doc_id"] == "evidence_unavailable"),
            "proposals_requiring_revised_dates": revised_dates_list,
            "proposals_with_insufficient_evidence": insufficient_list,
            "proposals_with_conflicting_or_unsupported_claims": conflicting_or_unsupported,
        },
        "consistency_audit": _build_consistency_audit(pending),
        "proposals": items,
    }
