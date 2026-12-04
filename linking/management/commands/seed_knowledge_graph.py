from django.core.management.base import BaseCommand
from linking.graph import Neo4jKnowledgeGraph, calculate_historical_friction_score


class Command(BaseCommand):
    help = "Initialize Neo4j geopolitical ontology constraints, seed structural relationships, and test friction scores."

    def handle(self, *args, **options):
        kg = Neo4jKnowledgeGraph()
        if not kg.connect():
            self.stdout.write(
                self.style.WARNING(
                    "Neo4j is not running at NEO4J_URI (bolt://localhost:7687). "
                    "Start Neo4j (e.g. via Docker) and re-run this command."
                )
            )
            return

        self.stdout.write(self.style.NOTICE("Seeding Neo4j Knowledge Graph ontology..."))
        kg.seed_structural_ontology()
        kg.close()
        self.stdout.write(self.style.SUCCESS("Ontology seeded successfully!\n"))

        for iso_a, iso_b in [("IND", "PAK"), ("CHN", "IND"), ("RUS", "UKR"), ("ISR", "PSE")]:
            res = calculate_historical_friction_score(iso_a, iso_b)
            self.stdout.write(
                f"[{res['pair']}] Structural Friction Index: {res['friction_index']}/100 "
                f"(Wars: {res['breakdown'].get('wars_count', 0)}, "
                f"Resource Factor: {res['breakdown'].get('resource_component', 0)})"
            )
