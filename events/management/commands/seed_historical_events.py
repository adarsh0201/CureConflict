from django.contrib.gis.geos import Point
from django.core.management.base import BaseCommand
from django.db import transaction
from entities.data_quality import seed_historical_sources
from entities.gis_models import HistoricalBoundary
from entities.models import CanonicalHistoricalEntity, HistoricalEntityAlias, HistoricalSource
from events.models import HistoricalEvent, HistoricalEventEntityLink
from linking.lineage_graph import TemporalLineageGraph


HISTORICAL_EVENTS_CATALOG = [
    {
        "event_code": "WD_Q131580",
        "wikidata_qid": "Q131580",
        "name": "Fall of Constantinople",
        "category": "BATTLE",
        "start_year": 1453,
        "end_year": 1453,
        "description": "Capture of the Byzantine capital Constantinople by the Ottoman Empire under Mehmed II.",
        "secondary_source_ref": "Encyclopaedia Britannica; Wikidata Q131580",
        "source_url": "https://www.wikidata.org/wiki/Q131580",
        "location_name": "Constantinople (Istanbul)",
        "coords": (28.9784, 41.0082),
        "entities": [("ENT_OTTOMAN_EMPIRE", "belligerent")],
    },
    {
        "event_code": "WD_Q211834",
        "wikidata_qid": "Q211834",
        "name": "Treaty of Karlowitz",
        "category": "TREATY",
        "start_year": 1699,
        "end_year": 1699,
        "description": "Peace treaty concluding the Great Turkish War, marking major Ottoman territorial cessions in Central Europe.",
        "secondary_source_ref": "Encyclopaedia Britannica; Wikidata Q211834",
        "source_url": "https://www.wikidata.org/wiki/Q211834",
        "location_name": "Sremski Karlovci",
        "coords": (19.9333, 45.2000),
        "entities": [("ENT_OTTOMAN_EMPIRE", "signatory")],
    },
    {
        "event_code": "WD_Q193243",
        "wikidata_qid": "Q193243",
        "name": "Treaty of Lausanne",
        "category": "TREATY",
        "start_year": 1923,
        "end_year": 1923,
        "description": "Peace treaty defining the borders of the modern Republic of Turkey following the dissolution of the Ottoman Empire.",
        "secondary_source_ref": "Treaty of Lausanne (1923); Wikidata Q193243",
        "source_url": "https://www.wikidata.org/wiki/Q193243",
        "location_name": "Lausanne",
        "coords": (6.6323, 46.5197),
        "entities": [("ENT_OTTOMAN_SULTANATE", "predecessor"), ("ENT_TURKEY", "successor")],
    },
    {
        "event_code": "WD_Q212089",
        "wikidata_qid": "Q212089",
        "name": "First Battle of Panipat",
        "category": "BATTLE",
        "start_year": 1526,
        "end_year": 1526,
        "description": "Decisive victory by Babur establishing the Mughal Empire in northern India.",
        "secondary_source_ref": "Cambridge History of India; Wikidata Q212089",
        "source_url": "https://www.wikidata.org/wiki/Q212089",
        "location_name": "Panipat",
        "coords": (76.9635, 29.3909),
        "entities": [("ENT_MUGHAL_EMPIRE", "belligerent")],
    },
    {
        "event_code": "WD_Q1125737",
        "wikidata_qid": "Q1125737",
        "name": "Third Anglo-Maratha War",
        "category": "WAR",
        "start_year": 1817,
        "end_year": 1818,
        "description": "Conflict resulting in British East India Company annexation of Maratha Confederacy territories.",
        "secondary_source_ref": "Treaty of Mandasor; Wikidata Q1125737",
        "source_url": "https://www.wikidata.org/wiki/Q1125737",
        "location_name": "Pune / Deccan",
        "coords": (73.8567, 18.5204),
        "entities": [("ENT_MARATHA_CONFEDERACY", "belligerent"), ("ENT_BRITISH_EIC", "belligerent")],
    },
    {
        "event_code": "WD_Q82012",
        "wikidata_qid": "Q82012",
        "name": "Indian Rebellion of 1857",
        "category": "REVOLUTION",
        "start_year": 1857,
        "end_year": 1858,
        "description": "Widespread uprising against British East India Company rule leading to the formal end of the Mughal dynasty.",
        "secondary_source_ref": "Encyclopaedia Britannica; Wikidata Q82012",
        "source_url": "https://www.wikidata.org/wiki/Q82012",
        "location_name": "Delhi",
        "coords": (77.2090, 28.6139),
        "entities": [("ENT_MUGHAL_EMPIRE", "belligerent"), ("ENT_BRITISH_EIC", "belligerent")],
    },
    {
        "event_code": "WD_Q2746159",
        "wikidata_qid": "Q2746159",
        "name": "Government of India Act 1858",
        "category": "POLITICAL_TRANSITION",
        "start_year": 1858,
        "end_year": 1858,
        "description": "Act of the British Parliament transferring Indian territories from the East India Company to the British Crown (British Raj).",
        "secondary_source_ref": "UK Parliament Archives; Wikidata Q2746159",
        "source_url": "https://www.wikidata.org/wiki/Q2746159",
        "location_name": "Westminster, London",
        "coords": (-0.1246, 51.4995),
        "entities": [("ENT_BRITISH_EIC", "predecessor"), ("ENT_BRITISH_RAJ", "successor"), ("ENT_MUGHAL_EMPIRE", "dissolved")],
    },
    {
        "event_code": "WD_Q1656540",
        "wikidata_qid": "Q1656540",
        "name": "Indian Independence Act 1947",
        "category": "INDEPENDENCE",
        "start_year": 1947,
        "end_year": 1947,
        "description": "Legislation partitioning British India into the independent Dominions of India and Pakistan.",
        "secondary_source_ref": "UK Parliament Archives; Wikidata Q1656540",
        "source_url": "https://www.wikidata.org/wiki/Q1656540",
        "location_name": "New Delhi",
        "coords": (77.2090, 28.6139),
        "entities": [("ENT_BRITISH_RAJ", "predecessor"), ("ENT_INDIA", "successor"), ("ENT_PAKISTAN", "successor")],
    },
    {
        "event_code": "WD_Q151616",
        "wikidata_qid": "Q151616",
        "name": "Great Northern War",
        "category": "WAR",
        "start_year": 1700,
        "end_year": 1721,
        "description": "War establishing Tsardom of Muscovy / Russian Empire supremacy in the Baltic region.",
        "secondary_source_ref": "Encyclopaedia Britannica; Wikidata Q151616",
        "source_url": "https://www.wikidata.org/wiki/Q151616",
        "location_name": "Saint Petersburg",
        "coords": (30.3351, 59.9343),
        "entities": [("ENT_TSARDOM_OF_MUSCOVY", "belligerent"), ("ENT_RUSSIAN_EMPIRE", "successor")],
    },
    {
        "event_code": "WD_Q155482",
        "wikidata_qid": "Q155482",
        "name": "Treaty of Nystad",
        "category": "TREATY",
        "start_year": 1721,
        "end_year": 1721,
        "description": "Peace treaty ending the Great Northern War and coinciding with the proclamation of the Russian Empire.",
        "secondary_source_ref": "Encyclopaedia Britannica; Wikidata Q155482",
        "source_url": "https://www.wikidata.org/wiki/Q155482",
        "location_name": "Uusikaupunki (Nystad)",
        "coords": (21.4100, 60.8000),
        "entities": [("ENT_TSARDOM_OF_MUSCOVY", "signatory"), ("ENT_RUSSIAN_EMPIRE", "successor")],
    },
    {
        "event_code": "WD_Q8729",
        "wikidata_qid": "Q8729",
        "name": "Russian Revolution",
        "category": "REVOLUTION",
        "start_year": 1917,
        "end_year": 1917,
        "description": "Political and social revolutions dismantling the Russian Empire and leading to the Soviet Union.",
        "secondary_source_ref": "Encyclopaedia Britannica; Wikidata Q8729",
        "source_url": "https://www.wikidata.org/wiki/Q8729",
        "location_name": "Petrograd (Saint Petersburg)",
        "coords": (30.3351, 59.9343),
        "entities": [("ENT_RUSSIAN_EMPIRE", "dissolved"), ("ENT_SOVIET_UNION", "successor")],
    },
    {
        "event_code": "WD_Q754129",
        "wikidata_qid": "Q754129",
        "name": "Belovezha Accords",
        "category": "DIPLOMATIC",
        "start_year": 1991,
        "end_year": 1991,
        "description": "Agreement declaring the dissolution of the Soviet Union and establishing the Commonwealth of Independent States.",
        "secondary_source_ref": "Belovezha Accords (1991); Wikidata Q754129",
        "source_url": "https://www.wikidata.org/wiki/Q754129",
        "location_name": "Belovezhskaya Pushcha",
        "coords": (23.8167, 52.5833),
        "entities": [("ENT_SOVIET_UNION", "dissolved"), ("ENT_RUSSIA", "signatory")],
    },
    {
        "event_code": "WD_Q150995",
        "wikidata_qid": "Q150995",
        "name": "Peace of Westphalia",
        "category": "TREATY",
        "start_year": 1648,
        "end_year": 1648,
        "description": "Series of peace treaties ending the Thirty Years' War and expanding French borders toward the Rhine.",
        "secondary_source_ref": "Encyclopaedia Britannica; Wikidata Q150995",
        "source_url": "https://www.wikidata.org/wiki/Q150995",
        "location_name": "Münster",
        "coords": (7.6261, 51.9607),
        "entities": [("ENT_FRANCE", "signatory")],
    },
    {
        "event_code": "WD_Q6534",
        "wikidata_qid": "Q6534",
        "name": "French Revolution",
        "category": "REVOLUTION",
        "start_year": 1789,
        "end_year": 1799,
        "description": "Revolutionary transformation of France from absolute monarchy to the First French Republic.",
        "secondary_source_ref": "Encyclopaedia Britannica; Wikidata Q6534",
        "source_url": "https://www.wikidata.org/wiki/Q6534",
        "location_name": "Paris",
        "coords": (2.3522, 48.8566),
        "entities": [("ENT_FRANCE", "primary_actor")],
    },
    {
        "event_code": "WD_Q740748",
        "wikidata_qid": "Q740748",
        "name": "Assignat Hyperinflation Crisis",
        "category": "ECONOMIC_CRISIS",
        "start_year": 1795,
        "end_year": 1796,
        "description": "Severe currency hyperinflation in Revolutionary France following massive issuance of paper assignats.",
        "secondary_source_ref": "Library of Congress / Economic History; Wikidata Q740748",
        "source_url": "https://www.wikidata.org/wiki/Q740748",
        "location_name": "Paris",
        "coords": (2.3522, 48.8566),
        "entities": [("ENT_FRANCE", "affected_state")],
    },
    {
        "event_code": "WD_Q152154",
        "wikidata_qid": "Q152154",
        "name": "Congress of Vienna",
        "category": "DIPLOMATIC",
        "start_year": 1814,
        "end_year": 1815,
        "description": "International diplomatic conference reorganizing European borders after the Napoleonic Wars.",
        "secondary_source_ref": "Encyclopaedia Britannica; Wikidata Q152154",
        "source_url": "https://www.wikidata.org/wiki/Q152154",
        "location_name": "Vienna",
        "coords": (16.3738, 48.2082),
        "entities": [("ENT_FRANCE", "participant")],
    },
    {
        "event_code": "WD_Q153629",
        "wikidata_qid": "Q153629",
        "name": "Treaty of Frankfurt (Alsace-Lorraine Annexation)",
        "category": "ANNEXATION",
        "start_year": 1871,
        "end_year": 1871,
        "description": "Treaty ending the Franco-Prussian War and ceding Alsace-Lorraine from France to the German Empire.",
        "secondary_source_ref": "Encyclopaedia Britannica; Wikidata Q153629",
        "source_url": "https://www.wikidata.org/wiki/Q153629",
        "location_name": "Frankfurt am Main",
        "coords": (8.6821, 50.1109),
        "entities": [("ENT_FRANCE", "ceding_state")],
    },
    {
        "event_code": "WD_Q491112",
        "wikidata_qid": "Q491112",
        "name": "Kurultai of 1206",
        "category": "POLITICAL_TRANSITION",
        "start_year": 1206,
        "end_year": 1206,
        "description": "Assembly proclaiming Temüjin as Genghis Khan and unifying the Mongol steppe confederations.",
        "secondary_source_ref": "Secret History of the Mongols; Wikidata Q491112",
        "source_url": "https://www.wikidata.org/wiki/Q491112",
        "location_name": "Onon River / Karakorum region",
        "coords": (102.8367, 47.1975),
        "entities": [("ENT_MONGOLS", "predecessor"), ("ENT_MONGOL_EMPIRE", "successor")],
    },
    {
        "event_code": "WD_Q1062052",
        "wikidata_qid": "Q1062052",
        "name": "Toluid Civil War",
        "category": "WAR",
        "start_year": 1260,
        "end_year": 1264,
        "description": "Succession war between Kublai Khan and Ariq Böke precipitating the division of the Mongol Empire into the Great Khanate and western khanates.",
        "secondary_source_ref": "Cambridge History of China Vol. 6; Wikidata Q1062052",
        "source_url": "https://www.wikidata.org/wiki/Q1062052",
        "location_name": "Karakorum",
        "coords": (102.8367, 47.1975),
        "entities": [("ENT_MONGOL_EMPIRE", "belligerent"), ("ENT_GREAT_KHANATE", "successor")],
    },
    # Phase 8.1 Expanded Historical Events (24 additional documented events)
    {
        "event_code": "WD_Q193259",
        "wikidata_qid": "Q193259",
        "name": "Battle of Actium",
        "category": "BATTLE",
        "start_year": -31,
        "end_year": -31,
        "description": "Naval battle in which Octavian defeated Mark Antony and Cleopatra, precipitating the transition from Roman Republic to Roman Empire.",
        "secondary_source_ref": "Oxford Classical Dictionary; Wikidata Q193259",
        "source_url": "https://www.wikidata.org/wiki/Q193259",
        "location_name": "Actium, Greece",
        "coords": (20.7667, 38.9531),
        "evidence_verification_status": "partially_corroborated",
        "entities": [("ENT_ROMAN_REPUBLIC", "belligerent"), ("ENT_ROMAN_EMPIRE", "successor")],
    },
    {
        "event_code": "WD_Q180756",
        "wikidata_qid": "Q180756",
        "name": "Edict of Milan",
        "category": "POLITICAL_TRANSITION",
        "start_year": 313,
        "end_year": 313,
        "description": "Imperial proclamation by Constantine I and Licinius establishing religious toleration across the Roman Empire.",
        "secondary_source_ref": "Wikidata Q180756",
        "source_url": "https://www.wikidata.org/wiki/Q180756",
        "location_name": "Milan",
        "coords": (9.1900, 45.4642),
        "evidence_verification_status": "source_recorded",
        "entities": [("ENT_ROMAN_EMPIRE", "primary_actor")],
    },
    {
        "event_code": "WD_Q12544",
        "wikidata_qid": "Q12544",
        "name": "Administrative Division of the Roman Empire (395)",
        "category": "POLITICAL_TRANSITION",
        "start_year": 395,
        "end_year": 395,
        "description": "Permanent division of imperial administration into Western and Eastern Roman Empires upon the death of Theodosius I.",
        "secondary_source_ref": "Oxford History of Byzantium; Wikidata Q12544",
        "source_url": "https://www.wikidata.org/wiki/Q12544",
        "location_name": "Constantinople / Milan",
        "coords": (28.9784, 41.0082),
        "evidence_verification_status": "partially_corroborated",
        "entities": [("ENT_ROMAN_EMPIRE", "predecessor"), ("ENT_WESTERN_ROMAN_EMPIRE", "successor"), ("ENT_BYZANTINE_EMPIRE", "successor")],
    },
    {
        "event_code": "WD_Q43540",
        "wikidata_qid": "Q43540",
        "name": "Deposition of Romulus Augustulus",
        "category": "POLITICAL_TRANSITION",
        "start_year": 476,
        "end_year": 476,
        "description": "Odoacer deposed Western Roman Emperor Romulus Augustulus; traditionally cited as the fall of the Western Roman Empire.",
        "secondary_source_ref": "Oxford Classical Dictionary; Wikidata Q43540",
        "source_url": "https://www.wikidata.org/wiki/Q43540",
        "location_name": "Ravenna",
        "coords": (12.2035, 44.4184),
        "evidence_verification_status": "conflicting_evidence",
        "evidence_notes": "Historiographical dispute: 476 CE is traditionally marked as the end of the Western Roman Empire, whereas contemporary sources note Odoacer governed nominally under Eastern Emperor Zeno.",
        "entities": [("ENT_WESTERN_ROMAN_EMPIRE", "dissolved"), ("ENT_BYZANTINE_EMPIRE", "affected_state")],
    },
    {
        "event_code": "WD_Q213627",
        "wikidata_qid": "Q213627",
        "name": "Nika Riots",
        "category": "REVOLUTION",
        "start_year": 532,
        "end_year": 532,
        "description": "Major urban uprising in Constantinople suppressed by Justinian I.",
        "secondary_source_ref": "Wikidata Q213627",
        "source_url": "https://www.wikidata.org/wiki/Q213627",
        "location_name": "Constantinople",
        "coords": (28.9784, 41.0082),
        "evidence_verification_status": "source_recorded",
        "entities": [("ENT_BYZANTINE_EMPIRE", "affected_state")],
    },
    {
        "event_code": "WD_Q183938",
        "wikidata_qid": "Q183938",
        "name": "Battle of Manzikert",
        "category": "BATTLE",
        "start_year": 1071,
        "end_year": 1071,
        "description": "Seljuk victory over the Byzantine Empire leading to Seljuk expansion across Anatolia.",
        "secondary_source_ref": "Encyclopaedia Britannica; Wikidata Q183938",
        "source_url": "https://www.wikidata.org/wiki/Q183938",
        "location_name": "Malazgirt (Manzikert)",
        "coords": (42.5333, 39.1500),
        "evidence_verification_status": "partially_corroborated",
        "entities": [("ENT_BYZANTINE_EMPIRE", "belligerent")],
    },
    {
        "event_code": "WD_Q51657",
        "wikidata_qid": "Q51657",
        "name": "Sack of Constantinople (Fourth Crusade)",
        "category": "WAR",
        "start_year": 1204,
        "end_year": 1204,
        "description": "Capture and sack of Constantinople by Crusader forces, temporarily partitioning the Byzantine Empire.",
        "secondary_source_ref": "Oxford History of Byzantium; Wikidata Q51657",
        "source_url": "https://www.wikidata.org/wiki/Q51657",
        "location_name": "Constantinople",
        "coords": (28.9784, 41.0082),
        "evidence_verification_status": "partially_corroborated",
        "entities": [("ENT_BYZANTINE_EMPIRE", "belligerent")],
    },
    {
        "event_code": "WD_Q1570987",
        "wikidata_qid": "Q1570987",
        "name": "Treaty of Zamora",
        "category": "TREATY",
        "start_year": 1143,
        "end_year": 1143,
        "description": "Agreement recognizing Afonso Henriques as King of Portugal, foundational to Portuguese sovereignty.",
        "secondary_source_ref": "Portuguese National Archives; Wikidata Q1570987",
        "source_url": "https://www.wikidata.org/wiki/Q1570987",
        "location_name": "Zamora",
        "coords": (-5.7446, 41.5035),
        "evidence_verification_status": "independently_corroborated",
        "entities": [("ENT_PORTUGAL", "signatory")],
    },
    {
        "event_code": "WD_Q653362",
        "wikidata_qid": "Q653362",
        "name": "Battle of Aljubarrota",
        "category": "BATTLE",
        "start_year": 1385,
        "end_year": 1385,
        "description": "Decisive Portuguese victory over Castile securing the House of Aviz and Portuguese independence.",
        "secondary_source_ref": "Encyclopaedia Britannica; Wikidata Q653362",
        "source_url": "https://www.wikidata.org/wiki/Q653362",
        "location_name": "Aljubarrota, Portugal",
        "coords": (-8.9286, 39.5667),
        "evidence_verification_status": "partially_corroborated",
        "entities": [("ENT_PORTUGAL", "belligerent"), ("ENT_CASTILE", "belligerent")],
    },
    {
        "event_code": "WD_Q180823",
        "wikidata_qid": "Q180823",
        "name": "Treaty of Tordesillas",
        "category": "TREATY",
        "start_year": 1494,
        "end_year": 1494,
        "description": "Bilateral treaty between Spain and Portugal dividing newly charted extra-European territories.",
        "primary_source_key": "loc-archives",
        "secondary_source_ref": "Library of Congress World Digital Library; Wikidata Q180823",
        "source_url": "https://www.wikidata.org/wiki/Q180823",
        "location_name": "Tordesillas, Spain",
        "coords": (-5.0006, 41.5011),
        "evidence_verification_status": "independently_corroborated",
        "entities": [("ENT_PORTUGAL", "signatory"), ("ENT_SPAIN", "signatory")],
    },
    {
        "event_code": "WD_Q243678",
        "wikidata_qid": "Q243678",
        "name": "Battle of Chaldiran",
        "category": "BATTLE",
        "start_year": 1514,
        "end_year": 1514,
        "description": "Decisive Ottoman victory over the Safavid Empire establishing Ottoman control over eastern Anatolia.",
        "secondary_source_ref": "Cambridge History of Iran Vol. 6; Wikidata Q243678",
        "source_url": "https://www.wikidata.org/wiki/Q243678",
        "location_name": "Chaldiran, Iran",
        "coords": (44.3250, 39.0889),
        "evidence_verification_status": "partially_corroborated",
        "entities": [("ENT_OTTOMAN_EMPIRE", "belligerent"), ("ENT_SAFAVID_EMPIRE", "belligerent")],
    },
    {
        "event_code": "WD_Q155442",
        "wikidata_qid": "Q155442",
        "name": "Peace of Augsburg",
        "category": "TREATY",
        "start_year": 1555,
        "end_year": 1555,
        "description": "Imperial diet settlement within the Holy Roman Empire establishing Cuius regio, eius religio.",
        "secondary_source_ref": "Encyclopaedia Britannica; Wikidata Q155442",
        "source_url": "https://www.wikidata.org/wiki/Q155442",
        "location_name": "Augsburg",
        "coords": (10.8978, 48.3705),
        "evidence_verification_status": "partially_corroborated",
        "entities": [("ENT_HOLY_ROMAN_EMPIRE", "signatory")],
    },
    {
        "event_code": "WD_Q172652",
        "wikidata_qid": "Q172652",
        "name": "Spanish Armada Expedition",
        "category": "BATTLE",
        "start_year": 1588,
        "end_year": 1588,
        "description": "Naval campaign by Philip II of Spain against England during the Anglo-Spanish War.",
        "secondary_source_ref": "Wikidata Q172652",
        "source_url": "https://www.wikidata.org/wiki/Q172652",
        "location_name": "English Channel",
        "coords": (-2.0000, 50.2000),
        "evidence_verification_status": "source_recorded",
        "entities": [("ENT_SPAIN", "belligerent")],
    },
    {
        "event_code": "WD_Q2354534",
        "wikidata_qid": "Q2354534",
        "name": "Treaty of Zuhab",
        "category": "TREATY",
        "start_year": 1639,
        "end_year": 1639,
        "description": "Peace treaty fixing the Ottoman–Safavid frontier in Mesopotamia and the Caucasus.",
        "secondary_source_ref": "Cambridge History of Iran; Wikidata Q2354534",
        "source_url": "https://www.wikidata.org/wiki/Q2354534",
        "location_name": "Qasr-e Shirin / Zuhab",
        "coords": (45.5792, 34.5156),
        "evidence_verification_status": "partially_corroborated",
        "entities": [("ENT_OTTOMAN_EMPIRE", "signatory"), ("ENT_SAFAVID_EMPIRE", "signatory")],
    },
    {
        "event_code": "WD_Q1196945",
        "wikidata_qid": "Q1196945",
        "name": "Battle of Shanhai Pass",
        "category": "BATTLE",
        "start_year": 1644,
        "end_year": 1644,
        "description": "Decisive battle enabling Qing Manchu forces to enter China proper following the collapse of the Ming Dynasty.",
        "secondary_source_ref": "Cambridge History of China Vol. 9; Wikidata Q1196945",
        "source_url": "https://www.wikidata.org/wiki/Q1196945",
        "location_name": "Shanhaiguan",
        "coords": (119.7544, 40.0086),
        "evidence_verification_status": "partially_corroborated",
        "entities": [("ENT_MING_DYNASTY", "predecessor"), ("ENT_QING_DYNASTY", "belligerent")],
    },
    {
        "event_code": "WD_Q1062054",
        "wikidata_qid": "Q1062054",
        "name": "Shakushain's Revolt",
        "category": "REVOLUTION",
        "start_year": 1669,
        "end_year": 1672,
        "description": "Major Ainu rebellion in Hokkaido against Matsumae domain trade restrictions.",
        "secondary_source_ref": "Wikidata Q1062054",
        "source_url": "https://www.wikidata.org/wiki/Q1062054",
        "location_name": "Shinhidaka, Hokkaido",
        "coords": (142.3667, 42.3333),
        "evidence_verification_status": "source_recorded",
        "entities": [("ENT_AINU", "belligerent")],
    },
    {
        "event_code": "WD_Q244267",
        "wikidata_qid": "Q244267",
        "name": "Treaty of Nerchinsk",
        "category": "TREATY",
        "start_year": 1689,
        "end_year": 1689,
        "description": "First bilateral treaty between the Qing Empire and the Tsardom of Russia demarcating the Amur border.",
        "primary_source_key": "loc-archives",
        "secondary_source_ref": "Cambridge History of China Vol. 9; Wikidata Q244267",
        "source_url": "https://www.wikidata.org/wiki/Q244267",
        "location_name": "Nerchinsk",
        "coords": (116.5833, 51.9833),
        "evidence_verification_status": "independently_corroborated",
        "entities": [("ENT_QING_DYNASTY", "signatory"), ("ENT_TSARDOM_OF_MUSCOVY", "signatory")],
    },
    {
        "event_code": "WD_Q175267",
        "wikidata_qid": "Q175267",
        "name": "Acts of Union 1707",
        "category": "POLITICAL_TRANSITION",
        "start_year": 1707,
        "end_year": 1707,
        "description": "Parliamentary acts uniting the Kingdoms of England and Scotland into the Kingdom of Great Britain.",
        "primary_source_key": "uk-parliament-archives",
        "secondary_source_ref": "UK Parliament Archives (Union with Scotland Act 1706); Wikidata Q175267",
        "source_url": "https://www.wikidata.org/wiki/Q175267",
        "location_name": "Westminster, London",
        "coords": (-0.1246, 51.4995),
        "evidence_verification_status": "independently_corroborated",
        "entities": [("ENT_UNITED_KINGDOM", "successor")],
    },
    {
        "event_code": "WD_Q154994",
        "wikidata_qid": "Q154994",
        "name": "Dissolution of the Holy Roman Empire",
        "category": "POLITICAL_TRANSITION",
        "start_year": 1806,
        "end_year": 1806,
        "description": "Abdication of Emperor Francis II following the Treaty of Pressburg and formation of the Confederation of the Rhine.",
        "secondary_source_ref": "Encyclopaedia Britannica; Wikidata Q154994",
        "source_url": "https://www.wikidata.org/wiki/Q154994",
        "location_name": "Vienna",
        "coords": (16.3738, 48.2082),
        "evidence_verification_status": "partially_corroborated",
        "entities": [("ENT_HOLY_ROMAN_EMPIRE", "dissolved"), ("ENT_FRANCE", "belligerent")],
    },
    {
        "event_code": "WD_Q152499",
        "wikidata_qid": "Q152499",
        "name": "Peninsular War",
        "category": "WAR",
        "start_year": 1807,
        "end_year": 1814,
        "description": "Napoleonic conflict fought across the Iberian Peninsula involving Spain, Portugal, the United Kingdom, and France.",
        "secondary_source_ref": "Wikidata Q152499",
        "source_url": "https://www.wikidata.org/wiki/Q152499",
        "location_name": "Iberian Peninsula (Madrid / Lisbon)",
        "coords": (-3.7038, 40.4168),
        "evidence_verification_status": "source_recorded",
        "entities": [("ENT_SPAIN", "belligerent"), ("ENT_PORTUGAL", "belligerent"), ("ENT_FRANCE", "belligerent"), ("ENT_UNITED_KINGDOM", "belligerent")],
    },
    {
        "event_code": "WD_Q217428",
        "wikidata_qid": "Q217428",
        "name": "Treaty of Nanking",
        "category": "TREATY",
        "start_year": 1842,
        "end_year": 1842,
        "description": "Treaty concluding the First Opium War between the United Kingdom and the Qing Dynasty.",
        "primary_source_key": "loc-archives",
        "secondary_source_ref": "Treaty of Nanking (1842); Wikidata Q217428",
        "source_url": "https://www.wikidata.org/wiki/Q217428",
        "location_name": "Nanjing",
        "coords": (118.7969, 32.0603),
        "evidence_verification_status": "independently_corroborated",
        "entities": [("ENT_QING_DYNASTY", "signatory"), ("ENT_UNITED_KINGDOM", "signatory")],
    },
    {
        "event_code": "WD_Q187735",
        "wikidata_qid": "Q187735",
        "name": "Taiping Rebellion",
        "category": "REVOLUTION",
        "start_year": 1850,
        "end_year": 1864,
        "description": "Widespread civil war in southern China against the Qing Dynasty.",
        "secondary_source_ref": "Cambridge History of China Vol. 10; Wikidata Q187735",
        "source_url": "https://www.wikidata.org/wiki/Q187735",
        "location_name": "Nanjing",
        "coords": (118.7969, 32.0603),
        "evidence_verification_status": "partially_corroborated",
        "entities": [("ENT_QING_DYNASTY", "affected_state")],
    },
    {
        "event_code": "WD_Q215931",
        "wikidata_qid": "Q215931",
        "name": "Battle of Adwa",
        "category": "BATTLE",
        "start_year": 1896,
        "end_year": 1896,
        "description": "Decisive Ethiopian victory under Emperor Menelik II over Italian forces, preserving Ethiopian sovereignty.",
        "secondary_source_ref": "Encyclopaedia Britannica; Wikidata Q215931",
        "source_url": "https://www.wikidata.org/wiki/Q215931",
        "location_name": "Adwa, Ethiopia",
        "coords": (38.9000, 14.1667),
        "evidence_verification_status": "partially_corroborated",
        "entities": [("ENT_ETHIOPIA", "belligerent")],
    },
    {
        "event_code": "WD_Q190517",
        "wikidata_qid": "Q190517",
        "name": "Xinhai Revolution",
        "category": "REVOLUTION",
        "start_year": 1911,
        "end_year": 1912,
        "description": "Revolution that overthrew the Qing Dynasty and ended imperial rule in China.",
        "secondary_source_ref": "Encyclopaedia Britannica; Wikidata Q190517",
        "source_url": "https://www.wikidata.org/wiki/Q190517",
        "location_name": "Wuchang (Wuhan)",
        "coords": (114.3055, 30.5928),
        "evidence_verification_status": "partially_corroborated",
        "entities": [("ENT_QING_DYNASTY", "dissolved")],
    },
]


class Command(BaseCommand):
    help = "Idempotently seed verified HistoricalEvent records, PostGIS spatial correlations, and Neo4j event links."

    def handle(self, *args, **options):
        sources_by_key = {s.dataset_key: s for s in seed_historical_sources()}
        wd_src = sources_by_key.get("wikidata")

        canon_by_id = {c.canonical_id: c for c in CanonicalHistoricalEntity.objects.all()}
        canon_by_name = {c.primary_name.lower(): c for c in canon_by_id.values()}
        for al in HistoricalEntityAlias.objects.select_related("entity").filter(is_ambiguous=False):
            canon_by_name.setdefault(al.alias_name.lower(), al.entity)

        PRIMARY_ARCHIVAL_CODES = {
            "WD_Q193243",  # Treaty of Lausanne
            "WD_Q2746159", # Government of India Act 1858
            "WD_Q1656540", # Indian Independence Act 1947
            "WD_Q754129",  # Belovezha Accords
            "WD_Q150995",  # Peace of Westphalia
            "WD_Q152154",  # Congress of Vienna
        }
        ARCHIVAL_SOURCE_MAP = {
            "WD_Q2746159": "uk-parliament-archives",
            "WD_Q1656540": "uk-parliament-archives",
            "WD_Q740748": "loc-archives",
        }

        ev_created = 0
        doc_links = 0
        geo_links = 0

        lg = TemporalLineageGraph()
        driver = lg.connect()

        with transaction.atomic():
            for item in HISTORICAL_EVENTS_CATALOG:
                lon, lat = item["coords"]
                pt = Point(lon, lat, srid=4326)

                # PostGIS spatial lookup: closest preceding named HistoricalBoundary containing point
                containing = list(
                    HistoricalBoundary.objects.filter(start_year__lte=item["start_year"])
                    .exclude(entity_name="Unknown Territory")
                    .filter(geom__contains=pt)
                    .order_by("-start_year")
                )
                best_yr = containing[0].start_year if containing else None
                containing = [b for b in containing if b.start_year == best_yr] if best_yr is not None else []
                snap = containing[0] if containing else None

                sy = item["start_year"]
                period = (
                    "Ancient"
                    if sy < 500
                    else ("Medieval" if sy < 1500 else ("Early Modern" if sy < 1800 else "Modern"))
                )
                src_key = item.get("primary_source_key") or ARCHIVAL_SOURCE_MAP.get(item["event_code"], "wikidata")
                primary_src = sources_by_key.get(src_key, wd_src)
                ev_ver = item.get("evidence_verification_status")
                if not ev_ver:
                    ev_ver = (
                        "independently_corroborated"
                        if item["event_code"] in PRIMARY_ARCHIVAL_CODES
                        else "partially_corroborated"
                    )

                ev, created = HistoricalEvent.objects.update_or_create(
                    event_code=item["event_code"],
                    defaults={
                        "name": item["name"],
                        "category": item["category"],
                        "start_year": sy,
                        "end_year": item["end_year"],
                        "date_precision": "year",
                        "historical_period": period,
                        "description": item["description"],
                        "primary_source": primary_src,
                        "secondary_source_ref": item["secondary_source_ref"],
                        "source_url": item["source_url"],
                        "publication_details": f"{primary_src.title} | {item['secondary_source_ref']}"[:255],
                        "location_name": item["location_name"],
                        "location_geom": pt,
                        "associated_snapshot": snap,
                        "verification_status": "verified",
                        "evidence_verification_status": ev_ver,
                        "evidence_notes": item.get("evidence_notes", ""),
                        "confidence_score": 0.95 if ev_ver == "independently_corroborated" else (0.85 if ev_ver == "partially_corroborated" else 0.70),
                        "wikidata_qid": item["wikidata_qid"],
                    },
                )
                if created:
                    ev_created += 1

                role_to_rel = {
                    "belligerent": "PARTICIPATED_IN",
                    "participant": "PARTICIPATED_IN",
                    "primary_actor": "INITIATED",
                    "signatory": "SIGNED",
                    "successor": "SUCCEEDED",
                    "predecessor": "DISSOLVED",
                    "dissolved": "DISSOLVED",
                    "ceding_state": "ANNEXED",
                    "affected_state": "INVOLVED_IN",
                }

                documented_ids = set()
                for ent_id, role in item["entities"]:
                    canon = canon_by_id.get(ent_id)
                    if not canon:
                        continue
                    documented_ids.add(canon.id)
                    rel_t = role_to_rel.get(role, "INVOLVED_IN")
                    _, l_created = HistoricalEventEntityLink.objects.update_or_create(
                        event=ev,
                        entity=canon,
                        association_type="directly_documented",
                        defaults={
                            "relationship_type": rel_t,
                            "role": role,
                            "notes": item["secondary_source_ref"],
                        },
                    )
                    if l_created:
                        doc_links += 1

                for b in containing:
                    canon = canon_by_name.get(b.entity_name.lower())
                    if canon and canon.id not in documented_ids:
                        # Never overwrite or shadow an existing directly_documented link
                        if HistoricalEventEntityLink.objects.filter(
                            event=ev, entity=canon, association_type="directly_documented"
                        ).exists():
                            continue
                        _, g_created = HistoricalEventEntityLink.objects.get_or_create(
                            event=ev,
                            entity=canon,
                            association_type="geographically_correlated",
                            defaults={
                                "relationship_type": "INVOLVED_IN",
                                "role": "spatial_overlap",
                                "notes": f"Location ({lon}, {lat}) falls within {b.entity_name} ({b.start_year}) PostGIS boundary; correlation does not imply causation.",
                            },
                        )
                        if g_created:
                            geo_links += 1

                if driver:
                    with driver.session() as session:
                        session.run(
                            """
                            MERGE (e:HistoricalEvent {event_code: $code})
                            SET e.name = $name, e.category = $cat, e.start_year = $sy, e.wikidata_qid = $qid
                            """,
                            code=ev.event_code,
                            name=ev.name,
                            cat=ev.category,
                            sy=ev.start_year,
                            qid=ev.wikidata_qid,
                        )
                        for link in ev.entity_links.select_related("entity").all():
                            rel_label = link.relationship_type or "INVOLVED_IN"
                            # Check for an equivalent relationship before creating; never replace documented with spatial_overlap
                            exists_rec = session.run(
                                f"""
                                MATCH (h:HistoricalEntity {{entity_id: $eid}})-[r]->(e:HistoricalEvent {{event_code: $code}})
                                WHERE (type(r) = $rel_type AND r.association_type = $atype)
                                   OR ($atype = 'geographically_correlated' AND r.association_type = 'directly_documented')
                                RETURN count(r) AS c
                                """,
                                code=ev.event_code,
                                eid=link.entity.canonical_id,
                                rel_type=rel_label,
                                atype=link.association_type,
                            ).single()
                            if exists_rec and exists_rec["c"] > 0:
                                continue
                            session.run(
                                f"""
                                MATCH (e:HistoricalEvent {{event_code: $code}})
                                MATCH (h:HistoricalEntity {{entity_id: $eid}})
                                MERGE (h)-[r:{rel_label} {{association_type: $atype}}]->(e)
                                ON CREATE SET
                                    r.role = $role,
                                    r.source_reference = $src_ref,
                                    r.verification_status = $ver,
                                    r.confidence = $conf
                                """,
                                code=ev.event_code,
                                eid=link.entity.canonical_id,
                                atype=link.association_type,
                                role=link.role,
                                src_ref=ev.secondary_source_ref,
                                ver=ev.verification_status,
                                conf=ev.confidence_score,
                            )

        lg.close()
        self.stdout.write(
            self.style.SUCCESS(
                f"Historical Events seeded: {HistoricalEvent.objects.count()} events ({ev_created} new), "
                f"{HistoricalEventEntityLink.objects.count()} entity links (doc +{doc_links}, geo +{geo_links})."
            )
        )
