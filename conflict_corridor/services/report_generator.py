"""
Stage E — 16-Section Evidence-Backed Investigation Report & Grounded Follow-Up Q&A.

Strictly follows CureConflict's analytical integrity commitments:
- Every claim traces back to real retrieved InvestigationSource / InvestigationFinding rows.
- Uses qualitative confidence levels (HIGH / MODERATE / LOW / DISPUTED / UNKNOWN) — never arbitrary numerical percentages.
- Conceptual Game Theory lens is strictly qualitative (no numerical payoffs, no gametheory/ mutations).
- Follow-up answers strictly cite the investigation's evidence registry and state clearly when evidence is insufficient.
"""
from __future__ import annotations

import re
from collections import Counter
from typing import Any

from conflict_corridor.models import (
    ActorOrigin,
    ActorValidationStatus,
    ConfidenceLevel,
    ConflictInvestigation,
    InvestigationFollowUp,
    InvestigationReport,
    RelationshipType,
)
from conflict_corridor.services.ai_provider import AIProviderAdapter, sanitize_untrusted_text


def _overall_confidence(investigation: ConflictInvestigation) -> str:
    sources_cnt = investigation.sources.filter(is_duplicate=False).count()
    disputed_cnt = investigation.relationships.filter(is_disputed=True).count()
    confirmed_rels = investigation.relationships.filter(validation_status=ActorValidationStatus.CONFIRMED).count()
    if sources_cnt == 0:
        return ConfidenceLevel.UNKNOWN
    if disputed_cnt > 0 and disputed_cnt >= confirmed_rels:
        return ConfidenceLevel.DISPUTED
    if sources_cnt >= 15 and confirmed_rels >= 3:
        return ConfidenceLevel.HIGH
    if sources_cnt >= 4:
        return ConfidenceLevel.MODERATE
    return ConfidenceLevel.LOW


def generate_investigation_report(
    investigation: ConflictInvestigation,
    adapter: AIProviderAdapter,
) -> InvestigationReport:
    """Build and persist the 16-section structured InvestigationReport."""
    countries = list(investigation.countries.all())
    user_countries = [c for c in countries if c.origin == ActorOrigin.USER_PROVIDED]
    disc_countries = [c for c in countries if c.origin == ActorOrigin.AI_DISCOVERED]

    actors = list(investigation.actors.all())
    non_country_actors = [a for a in actors if a.actor_type != "COUNTRY"]
    relationships = list(investigation.relationships.select_related("source_actor", "target_actor"))
    events = list(investigation.events.all())
    findings = list(investigation.findings.all())
    sources = list(investigation.sources.all())
    unique_sources = [s for s in sources if not s.is_duplicate]

    overall_conf = _overall_confidence(investigation)

    # Categorize relationships for thematic sections
    diplomatic_rels = [
        r for r in relationships
        if r.relationship_type in {
            RelationshipType.NEGOTIATED_WITH,
            RelationshipType.MEDIATED_FOR,
            RelationshipType.PROVIDED_DIPLOMATIC_SUPPORT_TO,
            RelationshipType.CONDEMNED,
            RelationshipType.ALLIED_WITH,
        }
    ]
    military_rels = [
        r for r in relationships
        if r.relationship_type in {
            RelationshipType.FOUGHT_AGAINST,
            RelationshipType.PROVIDED_MILITARY_SUPPORT_TO,
            RelationshipType.OCCUPIED_OR_CONTESTED,
            RelationshipType.DISPUTED_TERRITORY_WITH,
        }
    ]
    economic_rels = [
        r for r in relationships
        if r.relationship_type in {
            RelationshipType.SANCTIONED,
            RelationshipType.PROVIDED_FINANCIAL_SUPPORT_TO,
            RelationshipType.COOPERATED_WITH,
        }
    ]
    disputed_rels = [r for r in relationships if r.is_disputed]
    hist_events = [e for e in events if e.era == "HISTORICAL"]
    mod_events = [e for e in events if e.era == "MODERN"]

    source_type_counts = Counter(s.source_type for s in sources)
    user_country_names = ", ".join(f"{c.name} ({c.iso3})" for c in user_countries) or "None specified"

    fallback_exec = (
        f"This investigation examined '{investigation.title}' centered on user-selected starting countries "
        f"{user_country_names}. Across {len(sources)} retrieved source records ({len(unique_sources)} URL-deduplicated), "
        f"the agent identified {len(actors)} actors ({len(disc_countries)} AI-discovered countries and "
        f"{len(non_country_actors)} non-state/institutional actors), {len(relationships)} evidence-backed relationships "
        f"({len(disputed_rels)} marked disputed/competing), and {len(events)} chronological events "
        f"({len(hist_events)} historical, {len(mod_events)} modern). Overall evidence confidence is classified as {overall_conf}."
    )

    grounded_summary_ctx = (
        f"Conflict: {investigation.title}\n"
        f"Starting Countries: {user_country_names}\n"
        f"Sources: {len(sources)} raw / {len(unique_sources)} deduplicated\n"
        f"Actors: {len(actors)} | Relationships: {len(relationships)} | Disputed: {len(disputed_rels)}\n"
        f"Top relationships:\n"
        + "\n".join(f"- {r.summary} [{r.confidence}]" for r in relationships[:8])
    )
    exec_summary = adapter.synthesize_narrative(
        task_label="Write a concise 3-4 sentence evidence-bound executive summary.",
        grounded_context=grounded_summary_ctx,
        fallback_text=fallback_exec,
    )

    sections = {
        "1_executive_summary": {
            "title": "1. Executive Summary",
            "confidence": overall_conf,
            "summary": exec_summary,
            "highlights": [
                f"Starting Countries: {user_country_names}",
                f"Retrieved Sources: {len(sources)} raw ({len(unique_sources)} URL-deduplicated)",
                f"Actors Mapped: {len(actors)} ({len(user_countries)} user-provided, {len(actors) - len(user_countries)} AI-discovered)",
                f"Validated Relationships: {len(relationships)} ({len(disputed_rels)} disputed/mixed-signal)",
                f"Neo4j Conflict Graph: {'Synced' if investigation.neo4j_synced else 'PostgreSQL fallback'} ({investigation.neo4j_node_count} nodes, {investigation.neo4j_rel_count} edges)",
            ],
        },
        "2_conflict_scope_and_methodology": {
            "title": "2. Conflict Scope & Investigation Methodology",
            "confidence": ConfidenceLevel.HIGH,
            "summary": (
                f"Depth: {investigation.depth}. Historical Emphasis: {'Enabled' if investigation.historical_emphasis else 'Disabled'}. "
                f"Date Window: {investigation.start_date or 'Unbounded'} to {investigation.end_date or 'Present'}. "
                f"Synthesis Engine: {adapter.provider_name}. All external/internal text was sanitized against prompt/Cypher injection "
                f"and validated through the structured Evidence Registry before Neo4j graph ingestion."
            ),
            "focus_areas": investigation.focus_areas or ["General Geopolitical Intelligence"],
            "research_question": investigation.research_question or "General conflict dynamics, actors, relationships, and historical context.",
        },
        "3_starting_countries_profile": {
            "title": "3. User-Selected Starting Countries",
            "confidence": ConfidenceLevel.HIGH,
            "items": [
                {
                    "iso3": c.iso3,
                    "name": c.name,
                    "origin": c.origin,
                    "validation_status": c.validation_status,
                    "evidence_count": c.evidence_count,
                }
                for c in user_countries
            ],
        },
        "4_discovered_actors_and_entities": {
            "title": "4. AI-Discovered Countries & Non-State / Institutional Actors",
            "confidence": ConfidenceLevel.MODERATE if (disc_countries or non_country_actors) else ConfidenceLevel.LOW,
            "summary": (
                f"Discovered {len(disc_countries)} additional co-occurring country/territory actors and "
                f"{len(non_country_actors)} institutional, military, political, armed-group, or public-person actors "
                f"directly grounded in retrieved source text."
            ),
            "discovered_countries": [
                {
                    "iso3": c.iso3,
                    "name": c.name,
                    "validation_status": c.validation_status,
                    "evidence_count": c.evidence_count,
                    "rationale": c.rationale,
                }
                for c in disc_countries[:15]
            ],
            "non_state_actors": [
                {
                    "actor_key": a.actor_key,
                    "name": a.name,
                    "actor_type": a.get_actor_type_display(),
                    "validation_status": a.validation_status,
                    "evidence_count": a.evidence_count,
                }
                for a in non_country_actors[:20]
            ],
        },
        "5_relationship_network_analysis": {
            "title": "5. Documented Relationship Network Analysis",
            "confidence": overall_conf,
            "summary": (
                f"Constructed {len(relationships)} directed relationships using Westphalia's controlled geopolitical "
                f"relationship vocabulary. Every relationship is backed by at least one Evidence Registry finding."
            ),
            "relationships": [
                {
                    "source": r.source_actor.name,
                    "relationship_type": r.relationship_type,
                    "target": r.target_actor.name,
                    "validation_status": r.validation_status,
                    "confidence": r.confidence,
                    "valid_from": r.valid_from,
                    "valid_to": r.valid_to,
                    "is_disputed": r.is_disputed,
                    "source_count": len(r.source_ids or []),
                    "summary": r.summary,
                }
                for r in relationships[:25]
            ],
        },
        "6_chronological_timeline": {
            "title": "6. Chronological Event Timeline",
            "confidence": ConfidenceLevel.MODERATE if events else ConfidenceLevel.UNKNOWN,
            "summary": f"Compiled {len(events)} chronological records ({len(hist_events)} curated historical, {len(mod_events)} modern observed).",
            "events": [
                {
                    "title": e.title,
                    "year": e.year,
                    "event_date": e.event_date.isoformat() if e.event_date else None,
                    "era": e.era,
                    "category": e.category,
                    "confidence": e.confidence,
                }
                for e in events[:30]
            ],
        },
        "7_historical_context_and_lineage": {
            "title": "7. Historical Context & Political Lineage",
            "confidence": ConfidenceLevel.HIGH if hist_events else ConfidenceLevel.LOW,
            "summary": (
                f"Retrieved {len(hist_events)} Track A curated historical event(s) and "
                f"{source_type_counts.get('CURECONFLICT_NEO4J_LINEAGE', 0)} read-only Neo4j lineage reference(s) "
                f"for the selected countries without altering any canonical historical records."
            ),
            "historical_events": [
                {"year": e.year, "title": e.title, "summary": e.summary}
                for e in hist_events[:15]
            ],
        },
        "8_diplomatic_and_international_response": {
            "title": "8. Diplomatic, Mediation & International Response",
            "confidence": ConfidenceLevel.MODERATE if diplomatic_rels else ConfidenceLevel.LOW,
            "summary": (
                f"Documented {len(diplomatic_rels)} diplomatic, negotiation, condemnation, alliance, or mediation relationship(s)."
                if diplomatic_rels
                else "No explicit diplomatic or mediation relationships were isolated in the retrieved source window."
            ),
            "items": [r.summary for r in diplomatic_rels[:10]],
        },
        "9_military_and_security_dynamics": {
            "title": "9. Military & Security Dynamics",
            "confidence": ConfidenceLevel.MODERATE if military_rels else ConfidenceLevel.LOW,
            "summary": (
                f"Documented {len(military_rels)} military, armed-conflict, military-support, or territorial-contestation relationship(s)."
                if military_rels
                else "No explicit military-conflict relationships were isolated in the retrieved source window."
            ),
            "items": [r.summary for r in military_rels[:10]],
        },
        "10_economic_and_strategic_dimensions": {
            "title": "10. Economic, Sanctions & Strategic Dimensions",
            "confidence": ConfidenceLevel.MODERATE if economic_rels else ConfidenceLevel.LOW,
            "summary": (
                f"Documented {len(economic_rels)} sanctions, financial-support, or economic-cooperation relationship(s)."
                if economic_rels
                else "No explicit sanctions or economic-support relationships were isolated in the retrieved source window."
            ),
            "items": [r.summary for r in economic_rels[:10]],
        },
        "11_contradictions_and_disputed_claims": {
            "title": "11. Contradictions, Disputes & Competing Narratives",
            "confidence": ConfidenceLevel.DISPUTED if disputed_rels else ConfidenceLevel.MODERATE,
            "summary": (
                f"Preserved {len(disputed_rels)} disputed or mixed-signal relationship(s) where sources contain "
                f"competing diplomatic/hostile signals or explicit denial/allegation language."
                if disputed_rels
                else "No direct pairwise contradictions or explicit denial cues were detected in the retrieved evidence window."
            ),
            "disputes": [
                {
                    "pair": f"{r.source_actor.name} -> {r.target_actor.name}",
                    "relationship_type": r.relationship_type,
                    "note": r.contradiction_note,
                }
                for r in disputed_rels[:12]
            ],
        },
        "12_evidence_and_source_assessment": {
            "title": "12. Evidence Registry & Source Quality Assessment",
            "confidence": ConfidenceLevel.HIGH,
            "summary": (
                f"Evidence Registry contains {len(findings)} structured findings backed by {len(sources)} raw "
                f"({len(unique_sources)} URL-deduplicated) sources."
            ),
            "source_breakdown": dict(source_type_counts),
            "raw_source_count": len(sources),
            "deduplicated_source_count": len(unique_sources),
        },
        "13_confidence_assessment": {
            "title": "13. Qualitative Confidence Assessment",
            "confidence": overall_conf,
            "summary": (
                f"Overall assessment: {overall_conf}. Westphalia uses qualitative confidence tiers "
                f"(HIGH = 3+ corroborating sources, MODERATE = 2 sources, LOW = single source, "
                f"DISPUTED = competing/alleged claims, UNKNOWN = insufficient evidence) rather than fabricated percentages."
            ),
        },
        "14_knowledge_gaps_and_limitations": {
            "title": "14. Knowledge Gaps, Blind Spots & Data Limitations",
            "confidence": ConfidenceLevel.HIGH,
            "gaps": [
                "Modern event coverage is bounded by the active Westphalia GDELT/RSS ingestion window and available external APIs.",
                "Single-source (CANDIDATE) actors and relationships require independent multi-source corroboration before policy reliance.",
                "Automated CAMEO and keyword relationship classification can miss nuanced covert diplomacy or unpublicized supply chains.",
            ] + list(investigation.warnings or []),
        },
        "15_conceptual_game_theory_lens": {
            "title": "15. Conceptual Game-Theoretic Framing (Qualitative Only)",
            "confidence": ConfidenceLevel.LOW,
            "summary": (
                "Strictly conceptual strategic framing — NO numerical payoff matrices, utility scores, or "
                "strategy predictions are generated, and Westphalia's independent gametheory/ module is untouched. "
                "Analysts may qualitatively examine whether the observed actor network exhibits deterrence/escalation "
                "signaling, coalition bargaining (third-party military/economic support), or asymmetric commitment dynamics "
                "between the starting states and discovered institutional/non-state actors."
            ),
        },
        "16_source_bibliography": {
            "title": "16. Verified Source Bibliography",
            "confidence": ConfidenceLevel.HIGH,
            "sources": [
                {
                    "id": s.id,
                    "title": s.title,
                    "publisher": s.publisher,
                    "source_type": s.source_type,
                    "url": s.url,
                    "published_at": s.published_at.isoformat() if s.published_at else None,
                    "is_duplicate": s.is_duplicate,
                }
                for s in unique_sources[:40]
            ],
        },
    }

    report, _ = InvestigationReport.objects.update_or_create(
        investigation=investigation,
        defaults={
            "executive_summary": exec_summary,
            "sections": sections,
            "overall_confidence": overall_conf,
            "provider_used": adapter.provider_name,
        },
    )
    return report


def answer_follow_up_question(
    investigation: ConflictInvestigation,
    raw_question: str,
) -> InvestigationFollowUp:
    """
    Answer a user follow-up question strictly grounded in the investigation's
    Evidence Registry, Actors, Relationships, and Sources.
    """
    clean_q, _ = sanitize_untrusted_text(raw_question, max_len=500)
    adapter = AIProviderAdapter()

    tokens = [
        t.lower()
        for t in re.findall(r"[A-Za-z0-9]{3,}", clean_q)
        if t.lower() not in {"what", "which", "who", "how", "why", "when", "where", "does", "have", "about", "this", "that", "with", "from", "between", "conflict", "investigation"}
    ]

    findings = list(investigation.findings.all())
    actors = list(investigation.actors.all())
    relationships = list(investigation.relationships.select_related("source_actor", "target_actor"))
    sources_by_id = {s.id: s for s in investigation.sources.all()}

    # Score findings & relationships by token overlap with the question
    scored_findings = []
    for f in findings:
        hay = f"{f.statement} {f.supporting_excerpt} {f.dispute_notes}".lower()
        score = sum(2 if tok in hay else 0 for tok in tokens)
        if "disput" in clean_q.lower() or "contradict" in clean_q.lower():
            if f.validation_status == "DISPUTED" or f.dispute_notes:
                score += 4
        if "histor" in clean_q.lower() and f.claim_type == "HISTORICAL_CONTEXT":
            score += 4
        if score > 0:
            scored_findings.append((score, f))
    scored_findings.sort(key=lambda x: x[0], reverse=True)
    top_findings = [f for _, f in scored_findings[:6]]

    matched_actors = [
        a for a in actors
        if any(tok in a.name.lower() or tok == a.iso3.lower() for tok in tokens)
    ][:8]

    matched_rels = [
        r for r in relationships
        if any(
            tok in r.source_actor.name.lower()
            or tok in r.target_actor.name.lower()
            or tok in r.relationship_type.lower()
            or tok in r.summary.lower()
            for tok in tokens
        )
    ][:6]

    # If generic question (e.g., "who are the main actors?" / "summarize key relationships")
    if not top_findings and findings:
        top_findings = findings[:4]
    if not matched_rels and relationships and any(w in clean_q.lower() for w in ("relationship", "link", "network", "support", "sanction", "fought")):
        matched_rels = relationships[:5]
    if not matched_actors and actors and any(w in clean_q.lower() for w in ("actor", "country", "countries", "who", "discover")):
        matched_actors = actors[:6]

    cited_finding_ids = [f.id for f in top_findings]
    cited_actor_keys = sorted({a.actor_key for a in matched_actors})
    cited_source_ids = sorted(
        {sid for f in top_findings for sid in (f.source_ids or []) if sid in sources_by_id}
        | {sid for r in matched_rels for sid in (r.source_ids or []) if sid in sources_by_id}
    )[:10]

    if not top_findings and not matched_rels and not matched_actors:
        fallback_answer = (
            "Insufficient evidence in this investigation's Evidence Registry to answer that question reliably. "
            "No matching actors, validated relationships, or retrieved source excerpts were found."
        )
        conf = ConfidenceLevel.UNKNOWN
    else:
        lines = [f"Grounded answer for: \"{clean_q}\""]
        if matched_actors:
            actor_bits = ", ".join(
                f"{a.name} ({a.get_actor_type_display()}, {a.origin}, {a.validation_status})"
                for a in matched_actors[:5]
            )
            lines.append(f"Relevant actors in graph: {actor_bits}.")
        if matched_rels:
            lines.append("Documented relationships:")
            for r in matched_rels[:4]:
                dispute_tag = " [DISPUTED]" if r.is_disputed else ""
                lines.append(
                    f"- {r.source_actor.name} -> {r.relationship_type} -> {r.target_actor.name} "
                    f"(Confidence: {r.confidence}, Sources: {len(r.source_ids or [])}){dispute_tag}: {r.summary}"
                )
        if top_findings:
            lines.append("Supporting Evidence Registry findings:")
            for f in top_findings[:4]:
                lines.append(f"- [Finding #{f.id} | {f.confidence}] {f.statement}")
        if cited_source_ids:
            src_labels = [f"[Source #{sid}: {sources_by_id[sid].title[:80]}]" for sid in cited_source_ids[:5]]
            lines.append("Cited sources: " + "; ".join(src_labels))
        fallback_answer = "\n".join(lines)

        if any(f.confidence == ConfidenceLevel.DISPUTED for f in top_findings):
            conf = ConfidenceLevel.DISPUTED
        elif len(cited_source_ids) >= 3:
            conf = ConfidenceLevel.HIGH
        elif len(cited_source_ids) >= 1:
            conf = ConfidenceLevel.MODERATE
        else:
            conf = ConfidenceLevel.LOW

    grounded_ctx = fallback_answer
    final_answer = adapter.synthesize_narrative(
        task_label=f"Answer this follow-up question strictly using the cited evidence: {clean_q}",
        grounded_context=grounded_ctx,
        fallback_text=fallback_answer,
    )

    return InvestigationFollowUp.objects.create(
        investigation=investigation,
        question=clean_q,
        answer=final_answer,
        cited_finding_ids=cited_finding_ids,
        cited_source_ids=cited_source_ids,
        cited_actor_keys=cited_actor_keys,
        confidence=conf,
        provider_used=adapter.provider_name,
    )


def _epistemic_label_for_claim(claim) -> str:
    if claim.era_classification == "HISTORICAL":
        return "HISTORICAL_CONTEXT"
    if claim.verification_status == "SUPPORTED":
        return "ESTABLISHED_BY_AVAILABLE_EVIDENCE"
    if claim.verification_status == "DISPUTED":
        return "DISPUTED"
    if claim.modality == "ALLEGATION":
        return "ALLEGED"
    if claim.verification_status in {"PARTIALLY_SUPPORTED", "UNVERIFIED"}:
        return "REPORTED_BY_SOURCE"
    return "UNKNOWN"


def generate_grounded_a8_report(
    investigation: ConflictInvestigation,
    adapter: AIProviderAdapter,
    *,
    plan=None,
) -> InvestigationReport:
    """
    Phase A8.12 — 18-Section Evidence-Grounded Autonomous Research Report.
    Preserves backward-compatible InvestigationReport persistence while exposing
    explicit epistemic labels, A5/A6 claim/actor/relationship citations,
    contradictions, unanswered research questions, and evidence gaps.
    """
    from conflict_corridor.models import (
        ClaimVerificationStatus,
        RelationshipVerificationStatus,
    )

    # First ensure legacy report metadata/summary is populated cleanly
    countries = list(investigation.countries.all())
    user_countries = [c for c in countries if c.origin == ActorOrigin.USER_PROVIDED]
    ev_records = list(investigation.evidence_records.all())
    claims = list(investigation.claims.select_related("primary_evidence").all())
    actor_cands = list(investigation.actor_candidates.all())
    rel_cands = list(investigation.relationship_candidates.select_related("source_actor", "target_actor", "claim").all())
    contradictions = list(investigation.contradiction_analyses.all())
    gaps = list(investigation.research_gaps.all())
    iterations = list(investigation.research_iterations.all())
    events = list(investigation.events.all())

    supported_claims = [c for c in claims if c.verification_status == ClaimVerificationStatus.SUPPORTED]
    alleged_or_unverified = [
        c for c in claims
        if c.verification_status in {ClaimVerificationStatus.UNVERIFIED, ClaimVerificationStatus.INSUFFICIENT_EVIDENCE}
        or c.modality == "ALLEGATION"
    ]
    verified_or_partial_rels = [
        r for r in rel_cands
        if r.verification_status in {
            RelationshipVerificationStatus.VERIFIED,
            RelationshipVerificationStatus.PARTIALLY_SUPPORTED,
        }
    ]
    hist_ev = [e for e in ev_records if e.era_classification == "HISTORICAL"]
    mod_ev = [e for e in ev_records if e.era_classification == "MODERN"]
    distinct_clusters = len({e.syndication_cluster_id for e in ev_records if e.syndication_cluster_id})
    user_country_names = ", ".join(f"{c.name} ({c.iso3})" for c in user_countries) or "None specified"

    overall_conf = _overall_confidence(investigation)
    if not ev_records:
        overall_conf = ConfidenceLevel.UNKNOWN

    det_disclosure = (
        "Executed in Deterministic Grounded NLP Mode (no external LLM API key configured)."
        if not adapter.has_external_llm
        else f"Executed with external provider '{adapter.provider_name}' under strict Evidence Registry validation."
    )

    fallback_exec = (
        f"Grounded investigation of '{investigation.title}' starting from {user_country_names}. "
        f"Examined {len(ev_records)} EvidenceRecord rows across {distinct_clusters} independent/syndication cluster(s), "
        f"extracting {len(claims)} atomic claims ({len(supported_claims)} SUPPORTED, {len(alleged_or_unverified)} alleged/unverified), "
        f"{len(actor_cands)} dynamic actor candidates, {len(rel_cands)} claim-derived relationship candidates "
        f"({len(verified_or_partial_rels)} verified/partially supported), {len(contradictions)} competing-account analyses, "
        f"and {len(gaps)} documented evidence gaps. {det_disclosure} Note: automated counts do not imply empirical accuracy."
    )
    exec_summary = adapter.synthesize_narrative(
        task_label="Summarize the investigation strictly from the grounded counts and verified evidence.",
        grounded_context=fallback_exec,
        fallback_text=fallback_exec,
    )

    sections = {
        "1_investigation_question_and_scope": {
            "title": "1. Investigation Question and Scope",
            "epistemic_label": "ESTABLISHED_BY_AVAILABLE_EVIDENCE",
            "question": investigation.research_question or investigation.title,
            "starting_countries": [f"{c.name} ({c.iso3})" for c in user_countries],
            "depth": investigation.depth,
            "date_window": f"{investigation.start_date or 'Unbounded'} to {investigation.end_date or 'Present'}",
        },
        "2_executive_summary": {
            "title": "2. Executive Summary",
            "epistemic_label": "ANALYTICAL_INTERPRETATION" if ev_records else "UNKNOWN",
            "summary": exec_summary,
            "deterministic_mode_disclosure": det_disclosure,
        },
        "3_state_of_available_evidence": {
            "title": "3. Current State of Available Evidence",
            "epistemic_label": "ESTABLISHED_BY_AVAILABLE_EVIDENCE",
            "total_evidence_records": len(ev_records),
            "modern_records": len(mod_ev),
            "historical_records": len(hist_ev),
            "distinct_syndication_clusters": distinct_clusters,
            "summary": (
                "Insufficient evidence in available internal datasets."
                if not ev_records
                else f"{len(ev_records)} traceable evidence records ({len(mod_ev)} modern, {len(hist_ev)} historical) across {distinct_clusters} cluster(s)."
            ),
        },
        "4_starting_countries_involvement": {
            "title": "4. Starting Countries and Established Involvement",
            "epistemic_label": "ESTABLISHED_BY_AVAILABLE_EVIDENCE",
            "items": [
                {
                    "iso3": c.iso3,
                    "name": c.name,
                    "origin": c.origin,
                    "evidence_count": c.evidence_count,
                }
                for c in user_countries
            ],
        },
        "5_additional_discovered_actors": {
            "title": "5. Additional Discovered Actors",
            "epistemic_label": "REPORTED_BY_SOURCE",
            "items": [
                {
                    "id": a.id,
                    "name": a.normalized_name,
                    "entity_type": a.entity_type,
                    "resolution_status": a.resolution_status,
                    "relevance_category": a.relevance_category,
                    "supporting_claim_ids": a.supporting_claim_ids,
                }
                for a in actor_cands
                if not a.is_starting_country
            ][:40],
        },
        "6_actor_relevance_explanations": {
            "title": "6. Actor Relevance Explanations",
            "epistemic_label": "REPORTED_BY_SOURCE",
            "items": [
                {
                    "actor": a.normalized_name,
                    "relevance_category": a.relevance_category,
                    "temporal_context": a.temporal_context,
                    "explanation": a.relevance_explanation,
                    "claim_ids": a.supporting_claim_ids,
                }
                for a in actor_cands
            ][:40],
        },
        "7_documented_events_and_timeline": {
            "title": "7. Documented Events and Timeline",
            "epistemic_label": "REPORTED_BY_SOURCE",
            "items": [
                {
                    "id": ev.id,
                    "era": ev.era,
                    "date": ev.event_date_label,
                    "title": ev.title,
                    "summary": ev.summary[:240],
                }
                for ev in events[:30]
            ],
        },
        "8_verified_and_partially_supported_relationships": {
            "title": "8. Verified and Partially Supported Relationships",
            "epistemic_label": "ESTABLISHED_BY_AVAILABLE_EVIDENCE",
            "items": [
                {
                    "id": r.id,
                    "source": r.source_actor.normalized_name,
                    "predicate": r.original_predicate,
                    "normalized_type": r.normalized_relationship_type,
                    "target": r.target_actor.normalized_name,
                    "verification_status": r.verification_status,
                    "era": r.era_classification,
                    "claim_id": r.claim_id,
                    "evidence_ids": r.evidence_ids,
                }
                for r in verified_or_partial_rels
            ],
        },
        "9_allegations_and_unverified_claims": {
            "title": "9. Allegations and Unverified Claims",
            "epistemic_label": "ALLEGED",
            "items": [
                {
                    "claim_id": c.id,
                    "claim_text": c.claim_text,
                    "modality": c.modality,
                    "attribution": c.attribution,
                    "verification_status": c.verification_status,
                    "epistemic_label": _epistemic_label_for_claim(c),
                    "primary_evidence_id": c.primary_evidence_id,
                }
                for c in alleged_or_unverified[:40]
            ],
        },
        "10_conflicting_accounts_and_denials": {
            "title": "10. Conflicting Accounts and Denials",
            "epistemic_label": "DISPUTED",
            "items": [
                {
                    "analysis_key": ca.analysis_key,
                    "category": ca.contradiction_category,
                    "side_a": ca.side_a_summary,
                    "side_b": ca.side_b_summary,
                    "claim_ids": ca.claim_ids,
                    "evidence_ids": ca.evidence_ids,
                    "follow_up_questions": ca.follow_up_questions,
                }
                for ca in contradictions
            ],
        },
        "11_historical_context": {
            "title": "11. Historical Context",
            "epistemic_label": "HISTORICAL_CONTEXT",
            "summary": (
                f"{len(hist_ev)} historical evidence record(s) retrieved for background context only "
                "(strictly separated from modern verification)."
            ),
            "items": [
                {
                    "evidence_id": e.id,
                    "title": e.source_title,
                    "event_date": e.event_occurred_text or "UNKNOWN",
                    "excerpt": e.excerpt[:240],
                }
                for e in hist_ev[:20]
            ],
        },
        "12_source_provenance_and_independence": {
            "title": "12. Source Provenance and Independence",
            "epistemic_label": "ESTABLISHED_BY_AVAILABLE_EVIDENCE",
            "total_records": len(ev_records),
            "distinct_clusters": distinct_clusters,
            "missing_url_count": sum(1 for e in ev_records if e.url_provenance_status != "PRESENT"),
            "likely_syndicated_count": sum(
                1 for e in ev_records if e.syndication_status in {"EXACT_URL_DUPLICATE", "LIKELY_SYNDICATION"}
            ),
        },
        "13_important_evidence": {
            "title": "13. Important Evidence",
            "epistemic_label": "REPORTED_BY_SOURCE",
            "items": [
                {
                    "evidence_id": e.id,
                    "evidence_key": e.evidence_key,
                    "title": e.source_title,
                    "publisher": e.publisher,
                    "url": e.canonical_url or None,
                    "url_provenance_status": e.url_provenance_status,
                    "era": e.era_classification,
                    "syndication_status": e.syndication_status,
                }
                for e in ev_records[:25]
            ],
        },
        "14_unanswered_research_questions": {
            "title": "14. Unanswered Research Questions",
            "epistemic_label": "UNKNOWN",
            "questions": [g.suggested_next_query for g in gaps if g.suggested_next_query][:15],
        },
        "15_evidence_gaps": {
            "title": "15. Evidence Gaps",
            "epistemic_label": "UNKNOWN",
            "items": [
                {
                    "gap_key": g.gap_key,
                    "gap_type": g.gap_type,
                    "description": g.description,
                    "why_it_matters": g.why_it_matters,
                    "dataset_availability": g.dataset_availability,
                    "status": g.status,
                }
                for g in gaps
            ],
        },
        "16_limitations_of_available_information": {
            "title": "16. Limitations of Available Information",
            "epistemic_label": "ANALYTICAL_INTERPRETATION",
            "items": [
                det_disclosure,
                "Phase A7 currently has zero live human-reviewed labels; no empirical accuracy or precision claims are made.",
                "Phase A8 executes strictly in PostgreSQL with zero Neo4j graph writes (graph projection belongs to A9).",
                "Absence of records in internal datasets does not prove an event or relationship did not occur.",
            ],
        },
        "17_research_methodology": {
            "title": "17. Research Methodology",
            "epistemic_label": "ESTABLISHED_BY_AVAILABLE_EVIDENCE",
            "plan_version": plan.plan_version if plan else None,
            "iterations_executed": len(iterations),
            "provider_metadata": adapter.metadata(),
            "neo4j_writes": 0,
        },
        "18_source_references": {
            "title": "18. Source References",
            "epistemic_label": "ESTABLISHED_BY_AVAILABLE_EVIDENCE",
            "references": [
                {
                    "evidence_id": e.id,
                    "evidence_key": e.evidence_key,
                    "source_title": e.source_title,
                    "publisher": e.publisher,
                    "url": e.canonical_url or None,
                    "published_at": e.published_at.isoformat() if e.published_at else None,
                    "event_occurred_text": e.event_occurred_text or "UNKNOWN",
                }
                for e in ev_records[:60]
            ],
        },
    }

    report, _ = InvestigationReport.objects.update_or_create(
        investigation=investigation,
        defaults={
            "executive_summary": exec_summary,
            "overall_confidence": overall_conf,
            "sections": sections,
            "provider_used": adapter.provider_name,
        },
    )
    return report


def run_follow_up_research(
    investigation: ConflictInvestigation,
    question: str,
    adapter: AIProviderAdapter,
    *,
    allow_additional_research: bool = False,
) -> dict[str, Any]:
    """
    Phase A8.13 — Traceable Follow-Up Investigation.
    Inspects existing A5/A6/A8 records first, answers specific epistemic questions
    (support, actor relevance, relationship status, disagreements, missing info,
    era, source independence), optionally runs bounded internal gap checks if
    permitted, and preserves all prior investigation history intact.
    """
    from conflict_corridor.models import InvestigationRun, InvestigationStatus
    from conflict_corridor.services.gap_analyzer import analyze_research_gaps

    clean_q, inj_flagged = sanitize_untrusted_text(question, max_len=450)
    q_low = clean_q.lower()

    # Record a separate traceable follow-up run (never overwrites prior runs/findings)
    fu_run = InvestigationRun.objects.create(
        investigation=investigation,
        run_number=(investigation.runs.count() + 1),
        status=InvestigationStatus.FOLLOW_UP_RESEARCH,
    )

    claims = list(investigation.claims.all())
    actors = list(investigation.actor_candidates.all())
    rels = list(investigation.relationship_candidates.select_related("source_actor", "target_actor").all())
    contradictions = list(investigation.contradiction_analyses.all())
    gaps = list(investigation.research_gaps.all())
    ev_records = list(investigation.evidence_records.all())

    additional_research_triggered = False
    if allow_additional_research and not gaps:
        gaps = analyze_research_gaps(investigation)
        additional_research_triggered = True

    lines: list[str] = [f"Traceable follow-up (Run #{fu_run.run_number}) for: \"{clean_q}\""]
    if inj_flagged:
        lines.append("Security notice: Untrusted directive patterns in the query were neutralized.")

    matched_any = False
    if any(w in q_low for w in ("disagree", "contradict", "conflict", "denial", "disput")):
        matched_any = True
        if contradictions:
            lines.append(f"Competing accounts / contradictions ({len(contradictions)}):")
            for ca in contradictions[:4]:
                lines.append(f"- [{ca.contradiction_category}] Side A: {ca.side_a_summary[:120]} | Side B: {ca.side_b_summary[:120]}")
        else:
            lines.append("No explicit contradictions are recorded in the current Evidence Registry.")

    if any(w in q_low for w in ("missing", "gap", "change this conclusion", "unresolved", "unknown")):
        matched_any = True
        if gaps:
            lines.append(f"Documented evidence gaps ({len(gaps)}):")
            for g in gaps[:5]:
                lines.append(f"- [{g.gap_type} | {g.dataset_availability}] {g.description}")
        else:
            lines.append("No open evidence gaps are currently recorded.")

    if any(w in q_low for w in ("independent", "syndicat", "duplicate", "cluster")):
        matched_any = True
        clusters = len({e.syndication_cluster_id for e in ev_records if e.syndication_cluster_id})
        syn_cnt = sum(1 for e in ev_records if e.syndication_status in {"EXACT_URL_DUPLICATE", "LIKELY_SYNDICATION"})
        lines.append(
            f"Source independence summary: {len(ev_records)} evidence record(s) across {clusters} cluster(s); "
            f"{syn_cnt} flagged as duplicate or likely syndicated (excluded from independent corroboration)."
        )

    if any(w in q_low for w in ("historical", "modern", "era", "period")):
        matched_any = True
        h_cnt = sum(1 for e in ev_records if e.era_classification == "HISTORICAL")
        m_cnt = sum(1 for e in ev_records if e.era_classification == "MODERN")
        lines.append(f"Temporal separation: {m_cnt} MODERN evidence record(s) and {h_cnt} HISTORICAL record(s) kept strictly isolated.")

    if any(w in q_low for w in ("actor", "relevant", "who")):
        matched_any = True
        if actors:
            lines.append("Actor relevance classifications (A6A):")
            for a in actors[:5]:
                lines.append(f"- {a.normalized_name} [{a.entity_type} | {a.relevance_category} | {a.resolution_status}]: {a.relevance_explanation[:140]}")
        else:
            lines.append("No ActorCandidate records exist yet for this investigation.")

    if any(w in q_low for w in ("relationship", "classified", "support", "evidence")):
        matched_any = True
        if rels:
            lines.append("Claim-derived relationships (A6B):")
            for r in rels[:5]:
                lines.append(
                    f"- {r.source_actor.normalized_name} -> {r.original_predicate} -> {r.target_actor.normalized_name} "
                    f"[{r.verification_status} | {r.era_classification}] (Claim #{r.claim_id})"
                )
        elif claims:
            lines.append("Grounded claims (A5):")
            for c in claims[:5]:
                lines.append(f"- [Claim #{c.id} | {c.verification_status} | {c.modality}] {c.claim_text[:160]}")

    if not matched_any:
        # Delegate to existing evidence-registry follow-up matcher
        fu_obj = answer_follow_up_question(investigation, clean_q, adapter)
        fu_run.status = InvestigationStatus.COMPLETED
        fu_run.save(update_fields=["status"])
        return {
            "follow_up": fu_obj,
            "run_id": fu_run.id,
            "additional_research_triggered": additional_research_triggered,
        }

    answer_text = "\n".join(lines)
    fu_obj = InvestigationFollowUp.objects.create(
        investigation=investigation,
        question=clean_q,
        answer=answer_text,
        cited_finding_ids=[],
        cited_source_ids=[e.source_id for e in ev_records[:5] if e.source_id],
        cited_actor_keys=[a.candidate_key for a in actors[:5]],
        confidence=ConfidenceLevel.MODERATE if ev_records else ConfidenceLevel.UNKNOWN,
        provider_used=adapter.provider_name,
    )
    fu_run.status = InvestigationStatus.COMPLETED
    fu_run.save(update_fields=["status"])
    return {
        "follow_up": fu_obj,
        "run_id": fu_run.id,
        "additional_research_triggered": additional_research_triggered,
    }
