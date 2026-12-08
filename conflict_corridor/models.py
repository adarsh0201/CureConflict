"""
Conflict Corridor — AI Conflict Investigation Agent Models (Stage A).

Isolated relational persistence for investigations, discovered actors,
structured evidence registry, validated relationships, timeline events,
16-section reports, and evidence-grounded follow-up Q&A.

Strictly independent from:
- State Dossier / Track A historical tables (read-only references only)
- Track B ingestion / forecasting tables (read-only references only)
- gametheory/ models (zero coupling)
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

from django.db import models


def generate_investigation_id() -> str:
    year = datetime.now(timezone.utc).year
    suffix = uuid.uuid4().hex[:6].upper()
    return f"INV-{year}-{suffix}"


class InvestigationStatus(models.TextChoices):
    DRAFT = "DRAFT", "Draft"
    QUEUED = "QUEUED", "Queued"
    PLANNING = "PLANNING", "Planning Research"
    RESEARCHING = "RESEARCHING", "Researching Sources"
    ANALYZING_EVIDENCE = "ANALYZING_EVIDENCE", "Analyzing Evidence"
    DISCOVERING_ACTORS = "DISCOVERING_ACTORS", "Discovering Actors"
    VALIDATING_EVIDENCE = "VALIDATING_EVIDENCE", "Validating Evidence"
    VERIFYING_RELATIONSHIPS = "VERIFYING_RELATIONSHIPS", "Verifying Relationships"
    IDENTIFYING_CONTRADICTIONS = "IDENTIFYING_CONTRADICTIONS", "Identifying Contradictions"
    GAP_ANALYSIS = "GAP_ANALYSIS", "Analyzing Research Gaps"
    FOLLOW_UP_RESEARCH = "FOLLOW_UP_RESEARCH", "Follow-Up Research"
    BUILDING_GRAPH = "BUILDING_GRAPH", "Building Knowledge Graph"
    GENERATING_REPORT = "GENERATING_REPORT", "Generating Report"
    COMPLETED = "COMPLETED", "Completed"
    COMPLETED_WITH_WARNINGS = "COMPLETED_WITH_WARNINGS", "Completed with Warnings"
    INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE", "Insufficient Evidence"
    SOURCE_LIMIT_REACHED = "SOURCE_LIMIT_REACHED", "Source Limit Reached"
    ITERATION_LIMIT_REACHED = "ITERATION_LIMIT_REACHED", "Iteration Limit Reached"
    EXTERNAL_RESEARCH_UNAVAILABLE = "EXTERNAL_RESEARCH_UNAVAILABLE", "External Research Unavailable"
    FAILED = "FAILED", "Failed"
    CANCELLED = "CANCELLED", "Cancelled"


class InvestigationDepth(models.TextChoices):
    QUICK = "QUICK", "Quick"
    STANDARD = "STANDARD", "Standard"
    DEEP = "DEEP", "Deep"


class ConfidenceLevel(models.TextChoices):
    HIGH = "HIGH", "High"
    MODERATE = "MODERATE", "Moderate"
    LOW = "LOW", "Low"
    DISPUTED = "DISPUTED", "Disputed"
    UNKNOWN = "UNKNOWN", "Unknown"


class ActorOrigin(models.TextChoices):
    USER_PROVIDED = "USER_PROVIDED", "User Provided"
    AI_DISCOVERED = "AI_DISCOVERED", "AI Discovered"


class ActorValidationStatus(models.TextChoices):
    CONFIRMED = "CONFIRMED", "Confirmed"
    CANDIDATE = "CANDIDATE", "Candidate"
    AMBIGUOUS = "AMBIGUOUS", "Ambiguous"
    REJECTED = "REJECTED", "Rejected"


class ActorType(models.TextChoices):
    COUNTRY = "COUNTRY", "Country"
    TERRITORY = "TERRITORY", "Territory"
    GOVERNMENT = "GOVERNMENT", "Government"
    MILITARY_ORG = "MILITARY_ORG", "Military Organization"
    ARMED_GROUP = "ARMED_GROUP", "Armed Group"
    IGO = "IGO", "Intergovernmental Organization"
    ALLIANCE = "ALLIANCE", "Alliance"
    POLITICAL_ORG = "POLITICAL_ORG", "Political Organization"
    PUBLIC_PERSON = "PUBLIC_PERSON", "Public Person"
    COMPANY = "COMPANY", "Company"
    OTHER = "OTHER", "Other"


class FindingValidationStatus(models.TextChoices):
    PENDING = "PENDING", "Pending"
    SUPPORTED = "SUPPORTED", "Supported"
    CORROBORATED = "CORROBORATED", "Corroborated"
    DISPUTED = "DISPUTED", "Disputed"
    INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE", "Insufficient Evidence"
    REJECTED = "REJECTED", "Rejected"


class RelationshipType(models.TextChoices):
    FOUGHT_AGAINST = "FOUGHT_AGAINST", "Fought Against"
    PROVIDED_MILITARY_SUPPORT_TO = "PROVIDED_MILITARY_SUPPORT_TO", "Provided Military Support To"
    PROVIDED_FINANCIAL_SUPPORT_TO = "PROVIDED_FINANCIAL_SUPPORT_TO", "Provided Financial Support To"
    PROVIDED_DIPLOMATIC_SUPPORT_TO = "PROVIDED_DIPLOMATIC_SUPPORT_TO", "Provided Diplomatic Support To"
    SANCTIONED = "SANCTIONED", "Sanctioned"
    NEGOTIATED_WITH = "NEGOTIATED_WITH", "Negotiated With"
    MEDIATED_FOR = "MEDIATED_FOR", "Mediated For"
    ALLIED_WITH = "ALLIED_WITH", "Allied With"
    OCCUPIED_OR_CONTESTED = "OCCUPIED_OR_CONTESTED", "Occupied or Contested"
    CONDEMNED = "CONDEMNED", "Condemned"
    COOPERATED_WITH = "COOPERATED_WITH", "Cooperated With"
    DISPUTED_TERRITORY_WITH = "DISPUTED_TERRITORY_WITH", "Disputed Territory With"
    MEMBER_OF = "MEMBER_OF", "Member Of"
    LINKED_HISTORICALLY_TO = "LINKED_HISTORICALLY_TO", "Linked Historically To"


class ConflictInvestigation(models.Model):
    investigation_id = models.CharField(
        max_length=32,
        unique=True,
        db_index=True,
        default=generate_investigation_id,
    )
    title = models.CharField(max_length=255)
    description = models.TextField(blank=True, default="")
    research_question = models.TextField(blank=True, default="")
    start_date = models.DateField(null=True, blank=True)
    end_date = models.DateField(null=True, blank=True)
    depth = models.CharField(
        max_length=16,
        choices=InvestigationDepth.choices,
        default=InvestigationDepth.STANDARD,
    )
    focus_areas = models.JSONField(default=list, blank=True)
    historical_emphasis = models.BooleanField(default=True)

    status = models.CharField(
        max_length=32,
        choices=InvestigationStatus.choices,
        default=InvestigationStatus.DRAFT,
        db_index=True,
    )
    current_stage = models.CharField(max_length=64, blank=True, default="DRAFT")
    stage_history = models.JSONField(default=list, blank=True)
    warnings = models.JSONField(default=list, blank=True)
    error_message = models.TextField(blank=True, default="")
    provider_used = models.CharField(max_length=64, blank=True, default="deterministic_nlp_engine")

    neo4j_synced = models.BooleanField(default=False)
    neo4j_node_count = models.IntegerField(default=0)
    neo4j_rel_count = models.IntegerField(default=0)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["status", "-created_at"]),
        ]

    def __str__(self) -> str:
        return f"{self.investigation_id}: {self.title}"


class InvestigationCountry(models.Model):
    investigation = models.ForeignKey(
        ConflictInvestigation,
        on_delete=models.CASCADE,
        related_name="countries",
    )
    territory = models.ForeignKey(
        "entities.Territory",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="conflict_investigations",
    )
    iso3 = models.CharField(max_length=8, db_index=True)
    name = models.CharField(max_length=128)
    origin = models.CharField(
        max_length=24,
        choices=ActorOrigin.choices,
        default=ActorOrigin.USER_PROVIDED,
    )
    validation_status = models.CharField(
        max_length=24,
        choices=ActorValidationStatus.choices,
        default=ActorValidationStatus.CONFIRMED,
    )
    rationale = models.TextField(blank=True, default="")
    evidence_count = models.IntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = [("investigation", "iso3")]
        ordering = ["origin", "-evidence_count", "name"]


class InvestigationRun(models.Model):
    investigation = models.ForeignKey(
        ConflictInvestigation,
        on_delete=models.CASCADE,
        related_name="runs",
    )
    run_number = models.IntegerField(default=1)
    celery_task_id = models.CharField(max_length=128, blank=True, default="")
    status = models.CharField(
        max_length=32,
        choices=InvestigationStatus.choices,
        default=InvestigationStatus.QUEUED,
    )
    stage_log = models.JSONField(default=list, blank=True)
    error_message = models.TextField(blank=True, default="")
    started_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-run_number"]


class InvestigationSource(models.Model):
    class SourceType(models.TextChoices):
        CURECONFLICT_GDELT = "CURECONFLICT_GDELT", "CureConflict GDELT"
        CURECONFLICT_RSS = "CURECONFLICT_RSS", "CureConflict RSS"
        CURECONFLICT_HISTORICAL = "CURECONFLICT_HISTORICAL", "CureConflict Historical"
        CURECONFLICT_NEO4J_LINEAGE = "CURECONFLICT_NEO4J_LINEAGE", "CureConflict Neo4j Lineage"
        WIKIPEDIA_API = "WIKIPEDIA_API", "Wikipedia Summary API"
        EXTERNAL_WEB = "EXTERNAL_WEB", "External Web Source"

    investigation = models.ForeignKey(
        ConflictInvestigation,
        on_delete=models.CASCADE,
        related_name="sources",
    )
    source_key = models.CharField(max_length=64)
    source_type = models.CharField(max_length=32, choices=SourceType.choices)
    title = models.CharField(max_length=512)
    url = models.URLField(max_length=1024, blank=True, default="")
    canonical_url = models.CharField(max_length=1024, blank=True, default="")
    publisher = models.CharField(max_length=255, blank=True, default="")
    published_at = models.DateTimeField(null=True, blank=True)
    retrieved_at = models.DateTimeField(auto_now_add=True)
    raw_excerpt = models.TextField(blank=True, default="")
    metadata = models.JSONField(default=dict, blank=True)
    is_duplicate = models.BooleanField(default=False)

    class Meta:
        unique_together = [("investigation", "source_key")]
        ordering = ["-published_at", "-id"]


class InvestigationActor(models.Model):
    investigation = models.ForeignKey(
        ConflictInvestigation,
        on_delete=models.CASCADE,
        related_name="actors",
    )
    actor_key = models.CharField(max_length=96)
    name = models.CharField(max_length=255)
    actor_type = models.CharField(
        max_length=24,
        choices=ActorType.choices,
        default=ActorType.OTHER,
    )
    origin = models.CharField(
        max_length=24,
        choices=ActorOrigin.choices,
        default=ActorOrigin.AI_DISCOVERED,
    )
    validation_status = models.CharField(
        max_length=24,
        choices=ActorValidationStatus.choices,
        default=ActorValidationStatus.CANDIDATE,
    )
    iso3 = models.CharField(max_length=8, blank=True, default="")
    canonical_entity_id = models.CharField(max_length=128, blank=True, default="")
    description = models.TextField(blank=True, default="")
    aliases = models.JSONField(default=list, blank=True)
    evidence_count = models.IntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = [("investigation", "actor_key")]
        ordering = ["-evidence_count", "name"]


class InvestigationFinding(models.Model):
    class ClaimType(models.TextChoices):
        ACTOR_INVOLVEMENT = "ACTOR_INVOLVEMENT", "Actor Involvement"
        RELATIONSHIP = "RELATIONSHIP", "Relationship"
        TIMELINE_EVENT = "TIMELINE_EVENT", "Timeline Event"
        HISTORICAL_CONTEXT = "HISTORICAL_CONTEXT", "Historical Context"
        CONTRADICTION = "CONTRADICTION", "Contradiction"
        KNOWLEDGE_GAP = "KNOWLEDGE_GAP", "Knowledge Gap"

    investigation = models.ForeignKey(
        ConflictInvestigation,
        on_delete=models.CASCADE,
        related_name="findings",
    )
    finding_key = models.CharField(max_length=64)
    claim_type = models.CharField(max_length=32, choices=ClaimType.choices)
    statement = models.TextField()
    supporting_excerpt = models.TextField(blank=True, default="")
    validation_status = models.CharField(
        max_length=32,
        choices=FindingValidationStatus.choices,
        default=FindingValidationStatus.PENDING,
    )
    confidence = models.CharField(
        max_length=16,
        choices=ConfidenceLevel.choices,
        default=ConfidenceLevel.UNKNOWN,
    )
    source_ids = models.JSONField(default=list, blank=True)
    actor_keys = models.JSONField(default=list, blank=True)
    event_date = models.DateField(null=True, blank=True)
    date_precision = models.CharField(max_length=16, default="UNKNOWN")
    dispute_notes = models.TextField(blank=True, default="")
    extracted_by = models.CharField(max_length=64, default="deterministic_nlp_engine")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = [("investigation", "finding_key")]
        ordering = ["-id"]


class InvestigationRelationship(models.Model):
    investigation = models.ForeignKey(
        ConflictInvestigation,
        on_delete=models.CASCADE,
        related_name="relationships",
    )
    rel_key = models.CharField(max_length=128)
    source_actor = models.ForeignKey(
        InvestigationActor,
        on_delete=models.CASCADE,
        related_name="outgoing_relationships",
    )
    target_actor = models.ForeignKey(
        InvestigationActor,
        on_delete=models.CASCADE,
        related_name="incoming_relationships",
    )
    relationship_type = models.CharField(
        max_length=40,
        choices=RelationshipType.choices,
    )
    direction = models.CharField(max_length=16, default="DIRECTED")
    validation_status = models.CharField(
        max_length=24,
        choices=ActorValidationStatus.choices,
        default=ActorValidationStatus.CANDIDATE,
    )
    confidence = models.CharField(
        max_length=16,
        choices=ConfidenceLevel.choices,
        default=ConfidenceLevel.UNKNOWN,
    )
    valid_from = models.CharField(max_length=32, blank=True, default="UNKNOWN")
    valid_to = models.CharField(max_length=32, blank=True, default="UNKNOWN")
    summary = models.TextField(blank=True, default="")
    finding_ids = models.JSONField(default=list, blank=True)
    source_ids = models.JSONField(default=list, blank=True)
    is_disputed = models.BooleanField(default=False)
    contradiction_note = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = [("investigation", "rel_key")]
        ordering = ["-id"]


class InvestigationEvent(models.Model):
    investigation = models.ForeignKey(
        ConflictInvestigation,
        on_delete=models.CASCADE,
        related_name="events",
    )
    event_key = models.CharField(max_length=64)
    title = models.CharField(max_length=512)
    event_date = models.DateField(null=True, blank=True)
    year = models.IntegerField(null=True, blank=True)
    era = models.CharField(max_length=16, default="MODERN")
    category = models.CharField(max_length=32, blank=True, default="OTHER")
    summary = models.TextField(blank=True, default="")
    actor_keys = models.JSONField(default=list, blank=True)
    source_ids = models.JSONField(default=list, blank=True)
    confidence = models.CharField(
        max_length=16,
        choices=ConfidenceLevel.choices,
        default=ConfidenceLevel.MODERATE,
    )

    class Meta:
        unique_together = [("investigation", "event_key")]
        ordering = ["year", "event_date", "id"]


class InvestigationReport(models.Model):
    investigation = models.OneToOneField(
        ConflictInvestigation,
        on_delete=models.CASCADE,
        related_name="report",
    )
    executive_summary = models.TextField(blank=True, default="")
    sections = models.JSONField(default=dict, blank=True)
    overall_confidence = models.CharField(
        max_length=16,
        choices=ConfidenceLevel.choices,
        default=ConfidenceLevel.UNKNOWN,
    )
    provider_used = models.CharField(max_length=64, default="deterministic_nlp_engine")
    generated_at = models.DateTimeField(auto_now=True)


class InvestigationFollowUp(models.Model):
    investigation = models.ForeignKey(
        ConflictInvestigation,
        on_delete=models.CASCADE,
        related_name="follow_ups",
    )
    question = models.TextField()
    answer = models.TextField()
    cited_finding_ids = models.JSONField(default=list, blank=True)
    cited_source_ids = models.JSONField(default=list, blank=True)
    cited_actor_keys = models.JSONField(default=list, blank=True)
    confidence = models.CharField(
        max_length=16,
        choices=ConfidenceLevel.choices,
        default=ConfidenceLevel.UNKNOWN,
    )
    provider_used = models.CharField(max_length=64, default="deterministic_nlp_engine")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at"]


# =============================================================================
# Phase A5 — Evidence Registry & Claim Verification Engine (Additive Models)
# =============================================================================


class EvidenceOrigin(models.TextChoices):
    MODERN_EVENT = "MODERN_EVENT", "Modern Event"
    HISTORICAL_EVENT = "HISTORICAL_EVENT", "Historical Event"
    NEO4J_LINEAGE = "NEO4J_LINEAGE", "Neo4j Lineage"
    EXTERNAL_SOURCE = "EXTERNAL_SOURCE", "External Source"


class ClaimModality(models.TextChoices):
    REPORTED_EVENT = "REPORTED_EVENT", "Reported Event"
    OFFICIAL_STATEMENT = "OFFICIAL_STATEMENT", "Official Statement"
    ALLEGATION = "ALLEGATION", "Allegation"
    DENIAL = "DENIAL", "Denial"
    ESTIMATE = "ESTIMATE", "Estimate"
    POSSIBILITY = "POSSIBILITY", "Possibility"
    INTENTION = "INTENTION", "Intention"
    HISTORICAL_RECORD = "HISTORICAL_RECORD", "Historical Record"
    UNKNOWN = "UNKNOWN", "Unknown"


class EvidenceStance(models.TextChoices):
    SUPPORTS = "SUPPORTS", "Supports"
    CONTRADICTS = "CONTRADICTS", "Contradicts"
    QUALIFIES = "QUALIFIES", "Qualifies"
    MENTIONS_ONLY = "MENTIONS_ONLY", "Mentions Only"
    INSUFFICIENT = "INSUFFICIENT", "Insufficient"


class ClaimVerificationStatus(models.TextChoices):
    SUPPORTED = "SUPPORTED", "Supported"
    PARTIALLY_SUPPORTED = "PARTIALLY_SUPPORTED", "Partially Supported"
    DISPUTED = "DISPUTED", "Disputed"
    INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE", "Insufficient Evidence"
    UNVERIFIED = "UNVERIFIED", "Unverified"
    REJECTED = "REJECTED", "Rejected"


class ContradictionType(models.TextChoices):
    OUTCOME_CONFLICT = "OUTCOME_CONFLICT", "Conflicting Outcome"
    OFFICIAL_DENIAL = "OFFICIAL_DENIAL", "Official Denial of Allegation"
    DATE_CONFLICT = "DATE_CONFLICT", "Conflicting Event Date"
    ACTOR_CONFLICT = "ACTOR_CONFLICT", "Conflicting Actors"
    ACTION_CONFLICT = "ACTION_CONFLICT", "Conflicting Actions"
    CORRECTION = "CORRECTION", "Later Correction"


class ReviewAnnotationStatus(models.TextChoices):
    UNREVIEWED = "UNREVIEWED", "Unreviewed"
    RELEVANT = "RELEVANT", "Relevant / Correct"
    INCORRECT = "INCORRECT", "Incorrect"
    PARTIALLY_CORRECT = "PARTIALLY_CORRECT", "Partially Correct"
    UNCERTAIN = "UNCERTAIN", "Uncertain"


class EvidenceRecord(models.Model):
    """
    Phase A5 Persistent Investigation-Scoped Evidence Registry.
    Traceable back to original RawEvent / HistoricalEvent / Neo4j / External source
    without modifying or overwriting original source records.
    """

    investigation = models.ForeignKey(
        ConflictInvestigation,
        on_delete=models.CASCADE,
        related_name="evidence_records",
    )
    source = models.ForeignKey(
        InvestigationSource,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="evidence_records",
    )
    evidence_key = models.CharField(max_length=96)
    original_source_id = models.CharField(max_length=128)
    original_source_type = models.CharField(max_length=40)
    evidence_origin = models.CharField(
        max_length=24,
        choices=EvidenceOrigin.choices,
        default=EvidenceOrigin.MODERN_EVENT,
    )
    era_classification = models.CharField(max_length=16, default="MODERN")

    source_title = models.CharField(max_length=512)
    publisher = models.CharField(max_length=255, blank=True, default="")
    canonical_url = models.CharField(max_length=1024, blank=True, default="")
    original_url = models.CharField(max_length=1024, blank=True, default="")
    url_provenance_status = models.CharField(max_length=32, default="MISSING_URL")
    source_domain = models.CharField(max_length=255, blank=True, default="")
    excerpt = models.TextField(blank=True, default="")

    # Strictly separated timestamps (never infer event_occurred_at from published_at)
    published_at = models.DateTimeField(null=True, blank=True)
    event_occurred_text = models.CharField(max_length=64, blank=True, default="")
    event_date_precision = models.CharField(max_length=24, default="UNKNOWN")
    ingested_at = models.DateTimeField(null=True, blank=True)
    processed_at = models.DateTimeField(null=True, blank=True)
    retrieved_at = models.DateTimeField(auto_now_add=True)

    # Retrieval & Syndication metadata
    retrieval_methods = models.JSONField(default=list, blank=True)
    retrieval_ranks = models.JSONField(default=dict, blank=True)
    retrieval_metadata = models.JSONField(default=dict, blank=True)
    syndication_status = models.CharField(max_length=32, default="INDEPENDENCE_UNDETERMINED")
    syndication_cluster_id = models.CharField(max_length=64, blank=True, default="")
    syndication_basis = models.TextField(blank=True, default="")
    is_duplicate = models.BooleanField(default=False)
    counts_as_independent_corroboration = models.BooleanField(default=True)
    territory_attribution_status = models.CharField(max_length=32, default="unknown")
    attributed_iso3 = models.JSONField(default=list, blank=True)
    provenance_limitations = models.JSONField(default=list, blank=True)

    class Meta:
        unique_together = [("investigation", "evidence_key")]
        ordering = ["-id"]
        indexes = [
            models.Index(fields=["investigation", "era_classification"]),
            models.Index(fields=["investigation", "syndication_cluster_id"]),
        ]

    def __str__(self) -> str:
        return f"Evidence[{self.evidence_key}] ({self.original_source_id})"


class InvestigationClaim(models.Model):
    """
    Phase A5 Structured Atomic Claim with explicit modality, attribution,
    temporal precision, source-independence counts, and verification status.
    """

    investigation = models.ForeignKey(
        ConflictInvestigation,
        on_delete=models.CASCADE,
        related_name="claims",
    )
    claim_key = models.CharField(max_length=96)
    subject = models.CharField(max_length=255)
    predicate = models.CharField(max_length=255)
    object_entity = models.CharField(max_length=255, blank=True, default="")
    claim_text = models.TextField()

    # Temporal & Geographic context
    era_classification = models.CharField(max_length=16, default="MODERN")
    event_date_text = models.CharField(max_length=64, blank=True, default="UNKNOWN")
    event_start_date = models.DateField(null=True, blank=True)
    event_end_date = models.DateField(null=True, blank=True)
    event_date_precision = models.CharField(max_length=24, default="UNKNOWN")
    geographic_context = models.JSONField(default=list, blank=True)
    extracted_actor_candidates = models.JSONField(default=list, blank=True)

    # Epistemic modality & attribution
    modality = models.CharField(
        max_length=24,
        choices=ClaimModality.choices,
        default=ClaimModality.REPORTED_EVENT,
    )
    attribution = models.CharField(max_length=255, blank=True, default="")
    primary_evidence = models.ForeignKey(
        EvidenceRecord,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="primary_claims",
    )

    # Extraction & Verification audit trail
    extraction_method = models.CharField(max_length=64, default="deterministic_clause_extractor")
    extracted_at = models.DateTimeField(auto_now_add=True)

    verification_status = models.CharField(
        max_length=24,
        choices=ClaimVerificationStatus.choices,
        default=ClaimVerificationStatus.UNVERIFIED,
        db_index=True,
    )
    verification_explanation = models.TextField(blank=True, default="")
    verification_method = models.CharField(max_length=64, blank=True, default="")
    verified_at = models.DateTimeField(null=True, blank=True)

    # Explicit source-independence counters (no arbitrary numerical reliability score)
    source_record_count = models.IntegerField(default=0)
    independent_cluster_count = models.IntegerField(default=0)
    corroborating_cluster_count = models.IntegerField(default=0)
    contradicting_cluster_count = models.IntegerField(default=0)

    review_status = models.CharField(
        max_length=24,
        choices=ReviewAnnotationStatus.choices,
        default=ReviewAnnotationStatus.UNREVIEWED,
    )

    class Meta:
        unique_together = [("investigation", "claim_key")]
        ordering = ["-id"]
        indexes = [
            models.Index(fields=["investigation", "verification_status"]),
            models.Index(fields=["investigation", "era_classification"]),
        ]

    def __str__(self) -> str:
        return f"Claim[{self.verification_status}] {self.subject} {self.predicate} {self.object_entity}"


class ClaimEvidenceLink(models.Model):
    """
    Phase A5 Many-to-Many Evidence-to-Claim Stance Link.
    Records whether an EvidenceRecord SUPPORTS, CONTRADICTS, QUALIFIES,
    MENTIONS_ONLY, or is INSUFFICIENT for a specific InvestigationClaim.
    """

    investigation = models.ForeignKey(
        ConflictInvestigation,
        on_delete=models.CASCADE,
        related_name="claim_evidence_links",
    )
    claim = models.ForeignKey(
        InvestigationClaim,
        on_delete=models.CASCADE,
        related_name="evidence_links",
    )
    evidence = models.ForeignKey(
        EvidenceRecord,
        on_delete=models.CASCADE,
        related_name="claim_links",
    )
    stance = models.CharField(
        max_length=24,
        choices=EvidenceStance.choices,
        default=EvidenceStance.INSUFFICIENT,
    )
    supporting_excerpt = models.TextField(blank=True, default="")
    relevance_explanation = models.TextField(blank=True, default="")
    attribution = models.CharField(max_length=255, blank=True, default="")
    is_direct = models.BooleanField(default=False)
    verification_method = models.CharField(max_length=64, default="deterministic_stance_rules")
    verified_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = [("claim", "evidence")]
        ordering = ["-id"]


class ClaimContradiction(models.Model):
    """
    Phase A5 Explicit Contradiction Record between two claims in the same investigation.
    Preserves both claims and references all evidence involved without overwriting either.
    """

    investigation = models.ForeignKey(
        ConflictInvestigation,
        on_delete=models.CASCADE,
        related_name="claim_contradictions",
    )
    claim_a = models.ForeignKey(
        InvestigationClaim,
        on_delete=models.CASCADE,
        related_name="contradictions_as_a",
    )
    claim_b = models.ForeignKey(
        InvestigationClaim,
        on_delete=models.CASCADE,
        related_name="contradictions_as_b",
    )
    contradiction_type = models.CharField(
        max_length=32,
        choices=ContradictionType.choices,
        default=ContradictionType.ACTION_CONFLICT,
    )
    explanation = models.TextField()
    evidence_ids = models.JSONField(default=list, blank=True)
    detection_method = models.CharField(max_length=64, default="deterministic_contradiction_detector")
    detected_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = [("investigation", "claim_a", "claim_b", "contradiction_type")]
        ordering = ["-id"]


class ClaimReviewAnnotation(models.Model):
    """
    Phase A5 Human Review & Annotation Record.
    Never auto-populated by models; requires explicit rationale for completed reviews.
    """

    investigation = models.ForeignKey(
        ConflictInvestigation,
        on_delete=models.CASCADE,
        related_name="claim_review_annotations",
    )
    claim = models.ForeignKey(
        InvestigationClaim,
        on_delete=models.CASCADE,
        related_name="review_annotations",
    )
    overall_status = models.CharField(
        max_length=24,
        choices=ReviewAnnotationStatus.choices,
        default=ReviewAnnotationStatus.UNREVIEWED,
    )
    dimensions = models.JSONField(
        default=dict,
        blank=True,
        help_text="Per-dimension review labels: extraction, completeness, evidence_relevance, stance, verification_status, contradiction, temporal_accuracy, attribution.",
    )
    rationale = models.TextField(blank=True, default="")
    reviewer = models.CharField(max_length=128, blank=True, default="")
    reviewed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]


# =============================================================================
# Phase A6 — Dynamic Actor Relevance & Relationship Verification (Additive)
# =============================================================================


class CandidateEntityType(models.TextChoices):
    COUNTRY = "COUNTRY", "Country / State"
    GOVERNMENT_INSTITUTION = "GOVERNMENT_INSTITUTION", "Government Institution"
    INTERNATIONAL_ORG = "INTERNATIONAL_ORG", "International Organization"
    MILITARY_ORG = "MILITARY_ORG", "Military Organization"
    ARMED_GROUP = "ARMED_GROUP", "Armed Group"
    POLITICAL_ORG = "POLITICAL_ORG", "Political Organization"
    NON_STATE_ORG = "NON_STATE_ORG", "Non-State Organization"
    PUBLIC_OFFICIAL = "PUBLIC_OFFICIAL", "Public Official"
    OTHER = "OTHER", "Other Entity"


class IdentityResolutionStatus(models.TextChoices):
    EXACT_MATCH = "EXACT_MATCH", "Exact Identity Match"
    KNOWN_ALIAS = "KNOWN_ALIAS", "Known Alias"
    CONTEXTUALLY_SUPPORTED = "CONTEXTUALLY_SUPPORTED", "Contextually Supported"
    AMBIGUOUS = "AMBIGUOUS", "Ambiguous Match"
    UNRESOLVED = "UNRESOLVED", "Unresolved Entity"


class ActorRelevanceCategory(models.TextChoices):
    CORE_PARTICIPANT = "CORE_PARTICIPANT", "Core Participant"
    DIRECT_EXTERNAL_ACTOR = "DIRECT_EXTERNAL_ACTOR", "Direct External Actor"
    INDIRECT_EXTERNAL_ACTOR = "INDIRECT_EXTERNAL_ACTOR", "Indirect External Actor"
    DIPLOMATIC_OR_MEDIATING_ACTOR = "DIPLOMATIC_OR_MEDIATING_ACTOR", "Diplomatic or Mediating Actor"
    CONTEXTUAL_ACTOR = "CONTEXTUAL_ACTOR", "Contextual Actor"
    MENTION_ONLY = "MENTION_ONLY", "Mention Only"
    UNVERIFIED_CANDIDATE = "UNVERIFIED_CANDIDATE", "Unverified Candidate"
    INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE", "Insufficient Evidence"


class RelationshipVerificationStatus(models.TextChoices):
    VERIFIED = "VERIFIED", "Verified"
    PARTIALLY_SUPPORTED = "PARTIALLY_SUPPORTED", "Partially Supported"
    DISPUTED = "DISPUTED", "Disputed"
    ALLEGED = "ALLEGED", "Alleged"
    HISTORICALLY_DOCUMENTED = "HISTORICALLY_DOCUMENTED", "Historically Documented"
    UNVERIFIED = "UNVERIFIED", "Unverified"
    INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE", "Insufficient Evidence"
    REJECTED = "REJECTED", "Rejected"


class ActorCandidate(models.Model):
    """
    Phase A6A — Dynamically discovered actor candidate with evidence-based
    identity resolution, qualitative relevance classification, and multi-period roles.
    """

    investigation = models.ForeignKey(
        ConflictInvestigation,
        on_delete=models.CASCADE,
        related_name="actor_candidates",
    )
    candidate_key = models.CharField(max_length=96)
    original_name = models.CharField(max_length=255)
    normalized_name = models.CharField(max_length=255)
    entity_type = models.CharField(
        max_length=32,
        choices=CandidateEntityType.choices,
        default=CandidateEntityType.OTHER,
    )
    is_starting_country = models.BooleanField(default=False)

    # Identity resolution audit trail
    resolution_status = models.CharField(
        max_length=32,
        choices=IdentityResolutionStatus.choices,
        default=IdentityResolutionStatus.UNRESOLVED,
    )
    resolved_iso3 = models.CharField(max_length=8, blank=True, default="")
    resolved_canonical_id = models.CharField(max_length=128, blank=True, default="")
    resolution_method = models.CharField(max_length=64, blank=True, default="")
    resolution_explanation = models.TextField(blank=True, default="")
    aliases_matched = models.JSONField(default=list, blank=True)

    # Evidence-grounded relevance classification (no arbitrary numerical importance score)
    relevance_category = models.CharField(
        max_length=36,
        choices=ActorRelevanceCategory.choices,
        default=ActorRelevanceCategory.UNVERIFIED_CANDIDATE,
        db_index=True,
    )
    documented_roles = models.JSONField(default=list, blank=True)
    temporal_context = models.JSONField(default=list, blank=True)
    relevance_explanation = models.TextField(blank=True, default="")
    classification_method = models.CharField(max_length=64, default="deterministic_a6_relevance")

    # Provenance & source-independence counters
    supporting_claim_ids = models.JSONField(default=list, blank=True)
    supporting_evidence_ids = models.JSONField(default=list, blank=True)
    contradicting_evidence_ids = models.JSONField(default=list, blank=True)
    mention_context = models.TextField(blank=True, default="")
    source_record_count = models.IntegerField(default=0)
    independent_cluster_count = models.IntegerField(default=0)
    supporting_cluster_count = models.IntegerField(default=0)
    contradicting_cluster_count = models.IntegerField(default=0)
    unknown_independence_count = models.IntegerField(default=0)

    extraction_method = models.CharField(max_length=64, default="dynamic_claim_actor_discovery")
    review_status = models.CharField(
        max_length=24,
        choices=ReviewAnnotationStatus.choices,
        default=ReviewAnnotationStatus.UNREVIEWED,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = [("investigation", "candidate_key")]
        ordering = ["-is_starting_country", "-supporting_cluster_count", "normalized_name"]
        indexes = [
            models.Index(fields=["investigation", "relevance_category"]),
            models.Index(fields=["investigation", "resolution_status"]),
        ]

    def __str__(self) -> str:
        return f"ActorCandidate[{self.relevance_category}] {self.normalized_name}"


class VerifiedRelationshipCandidate(models.Model):
    """
    Phase A6B — Claim-derived, time-aware relationship candidate with explicit
    verification status. Never created from raw co-occurrence alone.
    """

    investigation = models.ForeignKey(
        ConflictInvestigation,
        on_delete=models.CASCADE,
        related_name="relationship_candidates",
    )
    rel_candidate_key = models.CharField(max_length=96)
    source_actor = models.ForeignKey(
        ActorCandidate,
        on_delete=models.CASCADE,
        related_name="outgoing_rel_candidates",
    )
    target_actor = models.ForeignKey(
        ActorCandidate,
        on_delete=models.CASCADE,
        related_name="incoming_rel_candidates",
    )
    original_predicate = models.CharField(max_length=255)
    normalized_relationship_type = models.CharField(max_length=64)
    direction = models.CharField(max_length=16, default="DIRECTED")

    claim = models.ForeignKey(
        InvestigationClaim,
        on_delete=models.CASCADE,
        related_name="relationship_candidates",
    )
    original_claim_text = models.TextField()
    evidence_ids = models.JSONField(default=list, blank=True)
    attribution = models.CharField(max_length=255, blank=True, default="")
    modality = models.CharField(max_length=24, default=ClaimModality.REPORTED_EVENT)
    era_classification = models.CharField(max_length=16, default="MODERN")

    # Time-aware modeling
    event_start_text = models.CharField(max_length=64, blank=True, default="UNKNOWN")
    event_end_text = models.CharField(max_length=64, blank=True, default="UNKNOWN")
    event_date_precision = models.CharField(max_length=24, default="UNKNOWN")
    geographic_context = models.JSONField(default=list, blank=True)

    # Source-independence counters
    source_record_count = models.IntegerField(default=0)
    independent_cluster_count = models.IntegerField(default=0)
    supporting_cluster_count = models.IntegerField(default=0)
    contradicting_cluster_count = models.IntegerField(default=0)
    unknown_independence_count = models.IntegerField(default=0)

    verification_status = models.CharField(
        max_length=32,
        choices=RelationshipVerificationStatus.choices,
        default=RelationshipVerificationStatus.UNVERIFIED,
        db_index=True,
    )
    verification_explanation = models.TextField(blank=True, default="")
    verification_method = models.CharField(max_length=64, default="deterministic_a6_rel_verifier")
    verified_at = models.DateTimeField(null=True, blank=True)
    review_status = models.CharField(
        max_length=24,
        choices=ReviewAnnotationStatus.choices,
        default=ReviewAnnotationStatus.UNREVIEWED,
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = [("investigation", "rel_candidate_key")]
        ordering = ["-id"]
        indexes = [
            models.Index(fields=["investigation", "verification_status"]),
            models.Index(fields=["investigation", "era_classification"]),
        ]


class ActorRelationshipReviewAnnotation(models.Model):
    """
    Phase A6 — Human Review & Annotation Record for ActorCandidate and
    VerifiedRelationshipCandidate assessments. Requires rationale for completed reviews.
    """

    class TargetType(models.TextChoices):
        ACTOR = "ACTOR", "Actor Candidate"
        RELATIONSHIP = "RELATIONSHIP", "Relationship Candidate"

    investigation = models.ForeignKey(
        ConflictInvestigation,
        on_delete=models.CASCADE,
        related_name="a6_review_annotations",
    )
    target_type = models.CharField(max_length=16, choices=TargetType.choices)
    actor_candidate = models.ForeignKey(
        ActorCandidate,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="review_annotations",
    )
    relationship_candidate = models.ForeignKey(
        VerifiedRelationshipCandidate,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="review_annotations",
    )
    overall_status = models.CharField(
        max_length=24,
        choices=ReviewAnnotationStatus.choices,
        default=ReviewAnnotationStatus.UNREVIEWED,
    )
    dimensions = models.JSONField(default=dict, blank=True)
    rationale = models.TextField(blank=True, default="")
    reviewer = models.CharField(max_length=128, blank=True, default="")
    reviewed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]


# =============================================================================
# Phase A7 — Human Evaluation, Benchmarking & Verification Calibration (Additive)
# =============================================================================


class BenchmarkSplit(models.TextChoices):
    DEV = "DEV", "Training / Development"
    VALIDATION = "VALIDATION", "Validation"
    HELD_OUT_TEST = "HELD_OUT_TEST", "Held-Out Test"


class EvaluationDimension(models.TextChoices):
    RETRIEVAL_RELEVANCE = "RETRIEVAL_RELEVANCE", "Retrieval Relevance"
    CLAIM_EXTRACTION = "CLAIM_EXTRACTION", "Claim Extraction"
    EVIDENCE_STANCE = "EVIDENCE_STANCE", "Evidence Stance"
    CLAIM_VERIFICATION = "CLAIM_VERIFICATION", "Claim Verification"
    CONTRADICTION_DETECTION = "CONTRADICTION_DETECTION", "Contradiction Detection"
    ACTOR_RELEVANCE = "ACTOR_RELEVANCE", "Actor Relevance"
    ENTITY_RESOLUTION = "ENTITY_RESOLUTION", "Entity Resolution"
    RELATIONSHIP_EXTRACTION = "RELATIONSHIP_EXTRACTION", "Relationship Extraction"
    RELATIONSHIP_VERIFICATION = "RELATIONSHIP_VERIFICATION", "Relationship Verification"
    TEMPORAL_ACCURACY = "TEMPORAL_ACCURACY", "Temporal Accuracy"
    ATTRIBUTION = "ATTRIBUTION", "Attribution"
    SOURCE_INDEPENDENCE = "SOURCE_INDEPENDENCE", "Source Independence"


class EvaluationOutcome(models.TextChoices):
    CORRECT = "CORRECT", "Correct"
    INCORRECT = "INCORRECT", "Incorrect"
    PARTIALLY_CORRECT = "PARTIALLY_CORRECT", "Partially Correct"
    UNCERTAIN = "UNCERTAIN", "Uncertain"
    NOT_APPLICABLE = "NOT_APPLICABLE", "Not Applicable"


class AdjudicationStatus(models.TextChoices):
    PENDING = "PENDING", "Pending"
    AGREED = "AGREED", "Agreed"
    DISAGREED = "DISAGREED", "Disagreed"
    ADJUDICATED = "ADJUDICATED", "Adjudicated"


class EvaluationBenchmarkItem(models.Model):
    """
    Phase A7.2 — Real-world benchmark item grounded in actual CureConflict records.
    Never mixes synthetic adversarial test cases into real-world evaluation splits.
    """

    investigation = models.ForeignKey(
        ConflictInvestigation,
        on_delete=models.CASCADE,
        related_name="benchmark_items",
    )
    item_key = models.CharField(max_length=96)
    benchmark_category = models.CharField(max_length=48)
    split = models.CharField(
        max_length=24,
        choices=BenchmarkSplit.choices,
        default=BenchmarkSplit.DEV,
        db_index=True,
    )
    era_classification = models.CharField(max_length=16, default="MODERN")
    record_type = models.CharField(max_length=32)
    record_id = models.IntegerField()
    syndication_cluster_key = models.CharField(max_length=96, blank=True, default="")
    event_group_key = models.CharField(max_length=96, blank=True, default="")
    is_negative_example = models.BooleanField(default=False)
    snapshot_payload = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = [("investigation", "item_key")]
        ordering = ["-id"]
        indexes = [
            models.Index(fields=["split", "benchmark_category"]),
            models.Index(fields=["syndication_cluster_key"]),
        ]


class HumanEvaluationAnnotation(models.Model):
    """
    Phase A7.3 — Versioned, immutable-history human evaluation annotation.
    Never silently overwrites a prior review; supports multi-reviewer disagreement
    and explicit adjudication.
    """

    investigation = models.ForeignKey(
        ConflictInvestigation,
        on_delete=models.CASCADE,
        related_name="human_evaluation_annotations",
    )
    benchmark_item = models.ForeignKey(
        EvaluationBenchmarkItem,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="annotations",
    )
    record_type = models.CharField(max_length=32)
    record_id = models.IntegerField()
    dimension = models.CharField(max_length=32, choices=EvaluationDimension.choices, db_index=True)
    label = models.CharField(max_length=24, choices=EvaluationOutcome.choices)
    specific_label = models.CharField(max_length=64, blank=True, default="")
    rationale = models.TextField()
    evidence_excerpt = models.TextField(blank=True, default="")
    reviewer_id = models.CharField(max_length=128)
    annotation_version = models.IntegerField(default=1)
    is_independent_review = models.BooleanField(default=True)
    adjudication_status = models.CharField(
        max_length=24,
        choices=AdjudicationStatus.choices,
        default=AdjudicationStatus.PENDING,
    )
    adjudicated_by = models.CharField(max_length=128, blank=True, default="")
    adjudication_rationale = models.TextField(blank=True, default="")
    supersedes = models.ForeignKey(
        "self",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="superseded_by",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["investigation", "dimension"]),
            models.Index(fields=["record_type", "record_id", "dimension"]),
        ]


class CalibrationSnapshot(models.Model):
    """
    Phase A7.10 — Versioned, reversible verification calibration snapshot.
    Preserves prior rules so any future human-validated calibration can be rolled back.
    """

    version_key = models.CharField(max_length=64, unique=True)
    config_payload = models.JSONField(default=dict)
    is_active = models.BooleanField(default=False, db_index=True)
    human_sample_count = models.IntegerField(default=0)
    dev_metrics_summary = models.JSONField(default=dict, blank=True)
    validation_metrics_summary = models.JSONField(default=dict, blank=True)
    approved_for_deployment = models.BooleanField(default=False)
    rollback_from = models.ForeignKey(
        "self",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="rollbacks",
    )
    notes = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]


# =============================================================================
# Phase A8 — Grounded Autonomous Conflict Research Agent (Additive, PG-Only)
# =============================================================================


class ResearchTaskPriority(models.TextChoices):
    REQUIRED = "REQUIRED", "Required Research"
    OPTIONAL = "OPTIONAL", "Optional Research"
    FOLLOW_UP = "FOLLOW_UP", "Follow-Up Research"
    BLOCKED_INSUFFICIENT_EVIDENCE = "BLOCKED_INSUFFICIENT_EVIDENCE", "Blocked by Insufficient Evidence"


class ResearchTaskStatus(models.TextChoices):
    PENDING = "PENDING", "Pending"
    IN_PROGRESS = "IN_PROGRESS", "In Progress"
    COMPLETED = "COMPLETED", "Completed"
    SKIPPED_DUPLICATE = "SKIPPED_DUPLICATE", "Skipped (Duplicate)"
    BLOCKED = "BLOCKED", "Blocked"
    CANCELLED = "CANCELLED", "Cancelled"
    FAILED = "FAILED", "Failed"


class ResearchGapAvailability(models.TextChoices):
    INVESTIGABLE_INTERNALLY = "INVESTIGABLE_INTERNALLY", "Investigable with Internal Sources"
    UNAVAILABLE_IN_CURRENT_DATASET = "UNAVAILABLE_IN_CURRENT_DATASET", "Unavailable in Current Dataset"
    REQUIRES_EXTERNAL_PRIMARY_SOURCE = "REQUIRES_EXTERNAL_PRIMARY_SOURCE", "Requires External Primary Source"


class ResearchGapStatus(models.TextChoices):
    OPEN = "OPEN", "Open"
    ADDRESSED = "ADDRESSED", "Addressed"
    UNRESOLVED_DATA_LIMITATION = "UNRESOLVED_DATA_LIMITATION", "Unresolved (Data Limitation)"


class ContradictionCategory(models.TextChoices):
    DIRECT_CONTRADICTION = "DIRECT_CONTRADICTION", "Direct Contradiction"
    DIFFERENT_TEMPORAL_SCOPE = "DIFFERENT_TEMPORAL_SCOPE", "Different Temporal Scope"
    DIFFERENT_DEFINITIONS = "DIFFERENT_DEFINITIONS", "Different Definitions"
    DIFFERENT_ATTRIBUTION = "DIFFERENT_ATTRIBUTION", "Different Attribution"
    DIFFERENT_INTERPRETATION = "DIFFERENT_INTERPRETATION", "Different Interpretation"
    UNRESOLVED_DISAGREEMENT = "UNRESOLVED_DISAGREEMENT", "Unresolved Disagreement"


class ResearchPlan(models.Model):
    """Phase A8.2 — Persistent, auditable research plan for an investigation."""

    investigation = models.ForeignKey(
        ConflictInvestigation,
        on_delete=models.CASCADE,
        related_name="research_plans",
    )
    plan_version = models.IntegerField(default=1)
    research_question = models.TextField(blank=True, default="")
    starting_iso3s = models.JSONField(default=list, blank=True)
    depth = models.CharField(max_length=16, default="STANDARD")
    date_scope = models.JSONField(default=dict, blank=True)
    focus_areas = models.JSONField(default=list, blank=True)
    external_search_available = models.BooleanField(default=False)
    deterministic_mode = models.BooleanField(default=True)
    provider_metadata = models.JSONField(default=dict, blank=True)
    status = models.CharField(max_length=32, default="ACTIVE")
    termination_reason = models.CharField(max_length=64, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-plan_version", "-created_at"]
        indexes = [models.Index(fields=["investigation", "plan_version"])]


class ResearchTask(models.Model):
    """Phase A8.2 — Individual grounded research task within a ResearchPlan."""

    plan = models.ForeignKey(
        ResearchPlan,
        on_delete=models.CASCADE,
        related_name="tasks",
    )
    investigation = models.ForeignKey(
        ConflictInvestigation,
        on_delete=models.CASCADE,
        related_name="research_tasks",
    )
    task_key = models.CharField(max_length=64)
    category = models.CharField(max_length=48)
    research_question = models.TextField()
    objective = models.TextField()
    required_evidence_type = models.CharField(max_length=64)
    starting_entities = models.JSONField(default=list, blank=True)
    temporal_scope = models.CharField(max_length=64, default="ALL_AVAILABLE")
    retrieval_strategy = models.CharField(max_length=64, default="HYBRID_RRF")
    priority_tier = models.CharField(
        max_length=32,
        choices=ResearchTaskPriority.choices,
        default=ResearchTaskPriority.REQUIRED,
    )
    priority_rationale = models.TextField()
    completion_criteria = models.TextField()
    status = models.CharField(
        max_length=24,
        choices=ResearchTaskStatus.choices,
        default=ResearchTaskStatus.PENDING,
        db_index=True,
    )
    is_duplicate = models.BooleanField(default=False)
    dedupe_signature = models.CharField(max_length=64, blank=True, default="", db_index=True)
    order_index = models.IntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = [("plan", "task_key")]
        ordering = ["order_index", "id"]
        indexes = [models.Index(fields=["investigation", "status"])]


class ResearchIterationLog(models.Model):
    """Phase A8.3 — Immutable audit trace for every executed research iteration."""

    investigation = models.ForeignKey(
        ConflictInvestigation,
        on_delete=models.CASCADE,
        related_name="research_iterations",
    )
    run = models.ForeignKey(
        InvestigationRun,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="research_iterations",
    )
    task = models.ForeignKey(
        ResearchTask,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="iterations",
    )
    iteration_number = models.IntegerField(default=1)
    research_question = models.TextField(blank=True, default="")
    retrieval_method = models.CharField(max_length=64, blank=True, default="HYBRID_RRF")
    action_rationale = models.TextField(blank=True, default="")
    retrieved_source_ids = models.JSONField(default=list, blank=True)
    new_evidence_ids = models.JSONField(default=list, blank=True)
    new_claim_ids = models.JSONField(default=list, blank=True)
    new_actor_candidate_ids = models.JSONField(default=list, blank=True)
    new_relationship_candidate_ids = models.JSONField(default=list, blank=True)
    verification_outcomes = models.JSONField(default=dict, blank=True)
    warnings = models.JSONField(default=list, blank=True)
    termination_reason = models.CharField(max_length=64, blank=True, default="")
    started_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["iteration_number", "id"]
        indexes = [models.Index(fields=["investigation", "iteration_number"])]


class ResearchGap(models.Model):
    """Phase A8.9 — Explicit evidence gap identified during autonomous research."""

    investigation = models.ForeignKey(
        ConflictInvestigation,
        on_delete=models.CASCADE,
        related_name="research_gaps",
    )
    task = models.ForeignKey(
        ResearchTask,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="gaps",
    )
    gap_key = models.CharField(max_length=64)
    gap_type = models.CharField(max_length=48)
    description = models.TextField()
    why_it_matters = models.TextField()
    missing_evidence_type = models.CharField(max_length=64)
    related_claim_ids = models.JSONField(default=list, blank=True)
    related_actor_ids = models.JSONField(default=list, blank=True)
    suggested_next_query = models.TextField(blank=True, default="")
    dataset_availability = models.CharField(
        max_length=36,
        choices=ResearchGapAvailability.choices,
        default=ResearchGapAvailability.UNAVAILABLE_IN_CURRENT_DATASET,
    )
    status = models.CharField(
        max_length=32,
        choices=ResearchGapStatus.choices,
        default=ResearchGapStatus.OPEN,
        db_index=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = [("investigation", "gap_key")]
        ordering = ["-id"]


class ContradictionAnalysisRecord(models.Model):
    """Phase A8.8 — Competing-explanation & contradiction analysis preserving both sides."""

    investigation = models.ForeignKey(
        ConflictInvestigation,
        on_delete=models.CASCADE,
        related_name="contradiction_analyses",
    )
    contradiction = models.ForeignKey(
        ClaimContradiction,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="analyses",
    )
    analysis_key = models.CharField(max_length=64)
    contradiction_category = models.CharField(
        max_length=32,
        choices=ContradictionCategory.choices,
        default=ContradictionCategory.UNRESOLVED_DISAGREEMENT,
    )
    side_a_summary = models.TextField(blank=True, default="")
    side_b_summary = models.TextField(blank=True, default="")
    claim_ids = models.JSONField(default=list, blank=True)
    evidence_ids = models.JSONField(default=list, blank=True)
    follow_up_questions = models.JSONField(default=list, blank=True)
    assessment_notes = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = [("investigation", "analysis_key")]
        ordering = ["-id"]


# =============================================================================
# Phase A9 — Controlled, Evidence-Provenance-Aware Neo4j Graph Projection
# =============================================================================


class ProjectionEligibilityStatus(models.TextChoices):
    ELIGIBLE = "ELIGIBLE", "Eligible (Pipeline-Verified)"
    ELIGIBLE_AS_PROVISIONAL = "ELIGIBLE_AS_PROVISIONAL", "Eligible as Provisional"
    ELIGIBLE_AS_ALLEGATION = "ELIGIBLE_AS_ALLEGATION", "Eligible as Allegation"
    ELIGIBLE_AS_DISPUTED = "ELIGIBLE_AS_DISPUTED", "Eligible as Disputed"
    ELIGIBLE_AS_HISTORICAL = "ELIGIBLE_AS_HISTORICAL", "Eligible as Historical"
    BLOCKED = "BLOCKED", "Blocked"
    REQUIRES_REVIEW = "REQUIRES_REVIEW", "Requires Human Review"


class ProjectionRunStatus(models.TextChoices):
    PREVIEWED = "PREVIEWED", "Previewed (Dry Run)"
    IN_PROGRESS = "IN_PROGRESS", "In Progress"
    COMPLETED = "COMPLETED", "Completed"
    PARTIAL_FAILURE = "PARTIAL_FAILURE", "Partial Failure"
    FAILED = "FAILED", "Failed"
    ROLLED_BACK = "ROLLED_BACK", "Rolled Back"
    RECONCILED = "RECONCILED", "Reconciled"


class GraphProjectionRun(models.Model):
    """Phase A9.8 — Versioned, auditable Neo4j graph projection run."""

    projection_id = models.CharField(max_length=48, unique=True, db_index=True)
    investigation = models.ForeignKey(
        ConflictInvestigation,
        on_delete=models.CASCADE,
        related_name="projection_runs",
    )
    projection_version = models.IntegerField(default=1)
    status = models.CharField(
        max_length=24,
        choices=ProjectionRunStatus.choices,
        default=ProjectionRunStatus.PREVIEWED,
        db_index=True,
    )
    is_dry_run = models.BooleanField(default=True)
    triggered_by = models.CharField(max_length=128, blank=True, default="system")
    summary_counts = models.JSONField(default=dict, blank=True)
    reconciliation_needed = models.BooleanField(default=False)
    error_details = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    rolled_back_at = models.DateTimeField(null=True, blank=True)
    rollback_reason = models.TextField(blank=True, default="")

    class Meta:
        ordering = ["-projection_version", "-created_at"]
        indexes = [models.Index(fields=["investigation", "projection_version"])]


class ProjectionEligibilityDecision(models.Model):
    """
    Phase A9.2 — Authoritative PostgreSQL projection eligibility decision.
    Strictly preserves A5/A6 pipeline_verification_status separately from
    human_review_status, adjudication_status, and projection_eligibility_status.
    """

    projection_run = models.ForeignKey(
        GraphProjectionRun,
        on_delete=models.CASCADE,
        related_name="eligibility_decisions",
    )
    investigation = models.ForeignKey(
        ConflictInvestigation,
        on_delete=models.CASCADE,
        related_name="projection_decisions",
    )
    candidate_type = models.CharField(max_length=24)  # ACTOR | RELATIONSHIP | CLAIM | EVIDENCE
    postgres_record_id = models.IntegerField()
    pipeline_verification_status = models.CharField(max_length=40, blank=True, default="")
    human_review_status = models.CharField(max_length=32, default="NOT_REVIEWED")
    human_validation_count = models.IntegerField(default=0)
    adjudication_status = models.CharField(max_length=32, default="NONE")
    projection_eligibility_status = models.CharField(
        max_length=32,
        choices=ProjectionEligibilityStatus.choices,
        default=ProjectionEligibilityStatus.BLOCKED,
        db_index=True,
    )
    graph_representation_type = models.CharField(max_length=48, blank=True, default="NONE")
    reasons = models.JSONField(default=list, blank=True)
    source_updated_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["id"]
        indexes = [
            models.Index(fields=["investigation", "candidate_type", "postgres_record_id"]),
        ]


class GraphProjectionLedgerEntry(models.Model):
    """
    Phase A9.8 — Exact reversible ledger of every Neo4j node/relationship written
    by a GraphProjectionRun. Supports reference-aware rollback without touching
    historical lineage or unrelated investigations.
    """

    class ElementType(models.TextChoices):
        NODE = "NODE", "Node"
        RELATIONSHIP = "RELATIONSHIP", "Relationship"

    class EntryStatus(models.TextChoices):
        PROJECTED = "PROJECTED", "Projected"
        REVERSED = "REVERSED", "Reversed"
        FAILED = "FAILED", "Failed"
        RECONCILED = "RECONCILED", "Reconciled"

    projection_run = models.ForeignKey(
        GraphProjectionRun,
        on_delete=models.CASCADE,
        related_name="ledger_entries",
    )
    investigation = models.ForeignKey(
        ConflictInvestigation,
        on_delete=models.CASCADE,
        related_name="projection_ledger_entries",
    )
    source_record_type = models.CharField(max_length=32)
    source_record_id = models.IntegerField()
    graph_element_type = models.CharField(max_length=16, choices=ElementType.choices)
    graph_label_or_type = models.CharField(max_length=48)
    graph_stable_key = models.CharField(max_length=128, db_index=True)
    projection_version = models.IntegerField(default=1)
    status = models.CharField(
        max_length=24,
        choices=EntryStatus.choices,
        default=EntryStatus.PROJECTED,
        db_index=True,
    )
    error_details = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    reversed_at = models.DateTimeField(null=True, blank=True)
    reversal_reason = models.TextField(blank=True, default="")

    class Meta:
        ordering = ["id"]
        indexes = [
            models.Index(fields=["graph_stable_key", "status"]),
            models.Index(fields=["investigation", "status"]),
        ]


# =============================================================================
# Phase A10 — API-Based Continuous Intelligence Acquisition & On-Demand Research
# =============================================================================


class ProviderHealthStatus(models.TextChoices):
    HEALTHY = "HEALTHY", "Healthy"
    DELAYED = "DELAYED", "Delayed"
    DEGRADED = "DEGRADED", "Degraded"
    UNAVAILABLE = "UNAVAILABLE", "Unavailable"
    DISABLED = "DISABLED", "Disabled"
    CREDENTIALS_MISSING = "CREDENTIALS_MISSING", "Credentials Missing"
    RATE_LIMITED = "RATE_LIMITED", "Rate Limited"
    UNKNOWN = "UNKNOWN", "Unknown"


class ExternalSourceProvider(models.Model):
    """
    Phase A10.4 / A10.11 / A10.12 — Persistent external API source registry.
    Never stores API keys or secrets (credentials are read strictly from env vars).
    """

    provider_id = models.CharField(max_length=48, unique=True, db_index=True)
    provider_name = models.CharField(max_length=128)
    provider_category = models.CharField(max_length=48)  # NEWS_DISCOVERY | CONFLICT_EVENTS | INSTITUTIONAL | ECONOMIC
    endpoint_identifier = models.CharField(max_length=255)
    allowed_hosts = models.JSONField(default=list, blank=True)
    auth_type = models.CharField(max_length=32, default="PUBLIC_NO_AUTH")  # PUBLIC_NO_AUTH | API_KEY_ENV | EMAIL_KEY_ENV
    is_enabled = models.BooleanField(default=True, db_index=True)

    # Freshness & Checkpoints
    last_attempted_fetch = models.DateTimeField(null=True, blank=True)
    last_successful_fetch = models.DateTimeField(null=True, blank=True)
    last_failed_fetch = models.DateTimeField(null=True, blank=True)
    latest_publication_date = models.DateTimeField(null=True, blank=True)
    last_provider_updated_at = models.DateTimeField(null=True, blank=True)
    last_cursor = models.CharField(max_length=255, blank=True, default="")
    etag = models.CharField(max_length=255, blank=True, default="")
    last_modified_header = models.CharField(max_length=128, blank=True, default="")

    # Health & Telemetry (no arbitrary numerical reliability scores)
    consecutive_failures = models.IntegerField(default=0)
    rate_limit_state = models.JSONField(default=dict, blank=True)
    health_status = models.CharField(
        max_length=24,
        choices=ProviderHealthStatus.choices,
        default=ProviderHealthStatus.UNKNOWN,
        db_index=True,
    )
    avg_retrieval_duration_ms = models.FloatField(default=0.0)
    records_retrieved_total = models.IntegerField(default=0)
    records_updated_total = models.IntegerField(default=0)
    records_rejected_total = models.IntegerField(default=0)
    duplicate_records_total = models.IntegerField(default=0)

    # Historical Coverage & Backfill
    earliest_available_date = models.CharField(max_length=32, blank=True, default="")
    latest_available_date = models.CharField(max_length=32, blank=True, default="")
    dataset_version = models.CharField(max_length=64, blank=True, default="")
    last_backfill_at = models.DateTimeField(null=True, blank=True)
    backfill_status = models.CharField(max_length=32, blank=True, default="NOT_RUN")

    # Governance & Licensing
    licensing_metadata = models.JSONField(default=dict, blank=True)
    retention_policy = models.CharField(max_length=255, blank=True, default="METADATA_AND_EXCERPT_ONLY")
    config_metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["provider_id"]


class ExternalIngestionRun(models.Model):
    """Phase A10.5 & A10.8 — Auditable continuous, backfill, or on-demand external retrieval run."""

    run_key = models.CharField(max_length=64, unique=True, db_index=True)
    provider = models.ForeignKey(
        ExternalSourceProvider,
        on_delete=models.CASCADE,
        related_name="ingestion_runs",
    )
    investigation = models.ForeignKey(
        ConflictInvestigation,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="external_ingestion_runs",
    )
    run_mode = models.CharField(max_length=24, default="CONTINUOUS")  # CONTINUOUS | ON_DEMAND | BACKFILL
    status = models.CharField(max_length=32, default="RUNNING", db_index=True)
    query_params = models.JSONField(default=dict, blank=True)
    previous_checkpoint = models.CharField(max_length=255, blank=True, default="")
    new_checkpoint = models.CharField(max_length=255, blank=True, default="")
    records_fetched = models.IntegerField(default=0)
    records_new = models.IntegerField(default=0)
    records_updated = models.IntegerField(default=0)
    records_duplicate = models.IntegerField(default=0)
    records_rejected = models.IntegerField(default=0)
    records_missing_url = models.IntegerField(default=0)
    records_unknown_event_date = models.IntegerField(default=0)
    duration_ms = models.FloatField(default=0.0)
    error_message = models.TextField(blank=True, default="")
    started_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-started_at"]
        indexes = [models.Index(fields=["provider", "status"])]


class ExternalIntelligenceRecord(models.Model):
    """
    Phase A10.6 / A10.7 / A10.9 — Normalized, raw-preserving, versioned external record.
    Strictly preserves distinct timestamps, original provider classifications,
    syndication status, and raw payload without erasing provenance.
    """

    provider = models.ForeignKey(
        ExternalSourceProvider,
        on_delete=models.CASCADE,
        related_name="records",
    )
    provider_record_id = models.CharField(max_length=160)
    record_version = models.IntegerField(default=1)

    original_publisher = models.CharField(max_length=255, blank=True, default="")
    original_url = models.CharField(max_length=1024, blank=True, default="")
    canonical_url = models.CharField(max_length=1024, blank=True, default="")
    title = models.CharField(max_length=512, blank=True, default="")
    content_excerpt = models.TextField(blank=True, default="")
    content_reference = models.CharField(max_length=512, blank=True, default="")

    # Strictly distinct timestamps (never substitute published_at for event_occurred_text!)
    published_at = models.DateTimeField(null=True, blank=True, db_index=True)
    event_occurred_text = models.CharField(max_length=64, blank=True, default="UNKNOWN")
    event_date_precision = models.CharField(max_length=24, default="UNKNOWN")
    retrieved_at = models.DateTimeField(auto_now_add=True)
    ingested_at = models.DateTimeField(auto_now_add=True)
    provider_updated_at = models.DateTimeField(null=True, blank=True)

    # Provider classifications preserved separately from CureConflict classifications
    source_type = models.CharField(max_length=48, default="EXTERNAL_API")
    provider_category = models.CharField(max_length=48, default="NEWS_DISCOVERY")
    country_codes = models.JSONField(default=list, blank=True)
    geographic_metadata = models.JSONField(default=dict, blank=True)
    provider_event_classification = models.CharField(max_length=128, blank=True, default="")
    provider_actor_names = models.JSONField(default=list, blank=True)
    language = models.CharField(max_length=24, blank=True, default="")
    raw_payload = models.JSONField(default=dict, blank=True)
    economic_indicator_data = models.JSONField(default=dict, blank=True)

    # Provenance, Deduplication & Versioning
    content_hash = models.CharField(max_length=64, db_index=True)
    provenance_status = models.CharField(max_length=32, default="PRESENT")
    syndication_status = models.CharField(max_length=32, default="INDEPENDENCE_UNDETERMINED")
    syndication_cluster_id = models.CharField(max_length=64, blank=True, default="", db_index=True)
    is_withdrawn = models.BooleanField(default=False)
    re_evaluation_status = models.CharField(max_length=32, default="PENDING_VERIFICATION")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = [("provider", "provider_record_id")]
        ordering = ["-ingested_at"]
        indexes = [
            models.Index(fields=["provider", "published_at"]),
            models.Index(fields=["canonical_url"]),
        ]


class ExternalRecordRevision(models.Model):
    """Phase A10.9 — Immutable revision trail for updated, corrected, or withdrawn provider records."""

    record = models.ForeignKey(
        ExternalIntelligenceRecord,
        on_delete=models.CASCADE,
        related_name="revisions",
    )
    previous_version = models.IntegerField()
    new_version = models.IntegerField()
    change_type = models.CharField(max_length=32)  # UPDATED | DATE_CORRECTED | CLASSIFICATION_CORRECTED | WITHDRAWN
    previous_content_hash = models.CharField(max_length=64)
    new_content_hash = models.CharField(max_length=64)
    provider_updated_at = models.DateTimeField(null=True, blank=True)
    retrieved_at = models.DateTimeField(auto_now_add=True)
    affected_claim_ids = models.JSONField(default=list, blank=True)
    re_evaluation_status = models.CharField(max_length=32, default="NEEDS_RE_EVALUATION")
    diff_summary = models.TextField(blank=True, default="")

    class Meta:
        ordering = ["-retrieved_at"]
