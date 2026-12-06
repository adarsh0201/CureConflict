from django.core.management import call_command
from django.core.management.base import BaseCommand
from django.db import transaction

from entities.data_quality import audit_lineage_verification, seed_historical_sources
from entities.models import (
    CanonicalHistoricalEntity,
    HistoricalEntityAlias,
    HistoricalSource,
    LineageVerificationRecord,
)
from events.models import HistoricalEventEntityLink
from linking.lineage_graph import TemporalLineageGraph


class Command(BaseCommand):
    help = (
        "Phase 8.3 Controlled Implementation (Approved Steps 1-4): "
        "Turkey consolidation, 9 Central European entities, British Raj Dominion succession correction, and source provenance."
    )

    def handle(self, *args, **options):
        # Step 4: Seed new institutional HistoricalSource records (preserves existing sources)
        seed_historical_sources()
        un_src = HistoricalSource.objects.filter(dataset_key="un-treaty-series").first()
        self.stdout.write("Step 4: HistoricalSource provenance records synced.")

        # Step 1: Turkey Canonical Consolidation (ENT_REPUBLIC_OF_TURKEY_1930 -> ENT_TURKEY)
        with transaction.atomic():
            dup_tr = CanonicalHistoricalEntity.objects.filter(
                canonical_id="ENT_REPUBLIC_OF_TURKEY_1930"
            ).first()
            canon_tr = CanonicalHistoricalEntity.objects.filter(
                canonical_id="ENT_TURKEY"
            ).first()

            if dup_tr and canon_tr:
                HistoricalEntityAlias.objects.get_or_create(
                    entity=canon_tr,
                    alias_name="Republic of Turkey",
                    dataset_code="TURKEY",
                    source_dataset="historical-basemaps",
                    defaults={"alias_type": "historical_variant", "is_ambiguous": False},
                )

                migrated_links = 0
                for link in HistoricalEventEntityLink.objects.filter(entity=dup_tr):
                    if not HistoricalEventEntityLink.objects.filter(
                        event=link.event,
                        entity=canon_tr,
                        association_type=link.association_type,
                    ).exists():
                        link.entity = canon_tr
                        link.save()
                        migrated_links += 1
                    else:
                        link.delete()

                # Preserve LineageVerificationRecord audit history rather than silently discarding it
                for rec in LineageVerificationRecord.objects.filter(
                    source_entity_id="ENT_REPUBLIC_OF_TURKEY_1930"
                ) | LineageVerificationRecord.objects.filter(
                    target_entity_id="ENT_REPUBLIC_OF_TURKEY_1930"
                ):
                    note = "[SUPERSEDED by Phase 8.3 Step 1: ENT_REPUBLIC_OF_TURKEY_1930 consolidated into ENT_TURKEY]"
                    if note not in (rec.conflict_notes or ""):
                        rec.conflict_notes = f"{note} {rec.conflict_notes or ''}".strip()
                        rec.save(update_fields=["conflict_notes"])

                # Reassess Ottoman Sultanate -> Turkey (partially_verified; do not auto-upgrade)
                LineageVerificationRecord.objects.update_or_create(
                    source_entity_id="ENT_OTTOMAN_SULTANATE",
                    target_entity_id="ENT_TURKEY",
                    relationship_type="DISSOLVED_INTO",
                    transition_year=1923,
                    defaults={
                        "verification_status": "partially_verified",
                        "chronology_valid": True,
                        "has_evidence": True,
                        "evidence_summary": (
                            "Treaty of Lausanne (1923); un-treaty-series: Abolition of the Ottoman Sultanate (1922) "
                            "and proclamation of the Republic of Turkey (1923); consolidated from ENT_REPUBLIC_OF_TURKEY_1930."
                        ),
                        "source": un_src,
                        "conflict_notes": (
                            "Reassessed as partially_verified during Phase 8.3 Step 1 consolidation; "
                            "pending primary Ottoman/Turkish archival cross-check."
                        ),
                    },
                )

                assert not HistoricalEventEntityLink.objects.filter(entity=dup_tr).exists()
                dup_tr.delete()
                self.stdout.write(
                    f"Step 1 (PG): Consolidated ENT_REPUBLIC_OF_TURKEY_1930 -> ENT_TURKEY (migrated {migrated_links} event links)."
                )
            else:
                self.stdout.write("Step 1 (PG): ENT_REPUBLIC_OF_TURKEY_1930 already absent; idempotent skip.")

        # Step 1 & Step 3 in Neo4j
        lg = TemporalLineageGraph()
        driver = lg.connect()
        if driver:
            try:
                with driver.session() as session:
                    # Step 1 (Neo4j): Remove duplicate node & artificial RENAMED_AS 1938 edge
                    res_dup = session.run(
                        """
                        MATCH (dup:HistoricalEntity {entity_id: 'ENT_REPUBLIC_OF_TURKEY_1930'})
                        DETACH DELETE dup
                        RETURN count(dup) AS deleted
                        """
                    ).single()
                    self.stdout.write(f"Step 1 (Neo4j): Removed duplicate Turkey nodes: {res_dup['deleted']}.")

                    # Step 3 (Neo4j): Verify both Dominion entities and all 4 intermediate edges exist first
                    dom_ok = session.run(
                        """
                        MATCH (raj:HistoricalEntity {entity_id: 'ENT_BRITISH_RAJ'})
                        MATCH (di:HistoricalEntity {entity_id: 'ENT_DOMINION_OF_INDIA'})
                        MATCH (dp:HistoricalEntity {entity_id: 'ENT_DOMINION_OF_PAKISTAN'})
                        MATCH (ind:HistoricalEntity {entity_id: 'ENT_INDIA'})
                        MATCH (pak:HistoricalEntity {entity_id: 'ENT_PAKISTAN'})
                        MATCH (raj)-[:EVOLVED_INTO]->(di)-[:EVOLVED_INTO]->(ind)
                        MATCH (raj)-[:FRACTURED_INTO]->(dp)-[:EVOLVED_INTO]->(pak)
                        RETURN count(*) AS chain_count
                        """
                    ).single()["chain_count"]

                    if dom_ok < 1:
                        raise RuntimeError(
                            "Step 3 aborted: intermediate British Raj -> Dominion -> India/Pakistan chain is incomplete in Neo4j."
                        )

                    # Remove only the two direct shortcuts
                    res_cut = session.run(
                        """
                        MATCH (raj:HistoricalEntity {entity_id: 'ENT_BRITISH_RAJ'})-[r:EVOLVED_INTO|FRACTURED_INTO]->(dst:HistoricalEntity)
                        WHERE dst.entity_id IN ['ENT_INDIA', 'ENT_PAKISTAN']
                        DELETE r
                        RETURN count(r) AS deleted_shortcuts
                        """
                    ).single()
                    self.stdout.write(
                        f"Step 3 (Neo4j): Verified Dominion chain ({dom_ok}); removed {res_cut['deleted_shortcuts']} direct Raj shortcuts."
                    )
            finally:
                lg.close()

        # Preserve LineageVerificationRecord audit history for the two removed British Raj shortcuts
        for dst_id, rel_t in (("ENT_INDIA", "EVOLVED_INTO"), ("ENT_PAKISTAN", "FRACTURED_INTO")):
            for rec in LineageVerificationRecord.objects.filter(
                source_entity_id="ENT_BRITISH_RAJ",
                target_entity_id=dst_id,
                relationship_type=rel_t,
                transition_year=1947,
            ):
                note = (
                    "[SUPERSEDED by Phase 8.3 Step 3: replaced by intermediate Dominion succession chain; "
                    "political succession/partition does not imply complete territorial inheritance.]"
                )
                if note not in (rec.conflict_notes or ""):
                    rec.conflict_notes = f"{note} {rec.conflict_notes or ''}".strip()
                    rec.save(update_fields=["conflict_notes"])

        # Step 2 + Sync: Run seed_historical_lineage (registers the 9 approved entities and syncs Neo4j)
        call_command("seed_historical_lineage")
        # Re-run lineage verification audit so Postgres LineageVerificationRecord matches live Neo4j edges
        audit_lineage_verification()
        self.stdout.write(self.style.SUCCESS("Phase 8.3 Approved Steps 1-4 completed."))
