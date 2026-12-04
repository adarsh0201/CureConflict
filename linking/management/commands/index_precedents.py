from django.core.management.base import BaseCommand
from linking.tasks import index_events_pipeline
from linking.models import EventEmbedding, PrecedentLink


class Command(BaseCommand):
    help = "Compute vector embeddings (sentence-transformers) and establish historical PrecedentLink connections via FAISS."

    def add_arguments(self, parser):
        parser.add_argument(
            "--batch-size",
            type=int,
            default=100,
            help="Number of unindexed ProcessedEvent records to process (default: 100).",
        )
        parser.add_argument(
            "--threshold",
            type=float,
            default=0.55,
            help="Minimum cosine similarity threshold to create a precedent link (default: 0.55).",
        )
        parser.add_argument(
            "--top-k",
            type=int,
            default=5,
            help="Number of top nearest neighbors to link per event (default: 5).",
        )

    def handle(self, *args, **options):
        batch_size = options.get("batch_size", 100)
        threshold = options.get("threshold", 0.55)
        top_k = options.get("top_k", 5)

        self.stdout.write(self.style.NOTICE("=== Running Vector Indexing & FAISS Precedent Linking Pipeline ==="))

        result = index_events_pipeline(
            batch_size=batch_size,
            similarity_threshold=threshold,
            top_k=top_k,
        )

        self.stdout.write(f"Result: {result['message']}")
        self.stdout.write(f"Total EventEmbedding records in database: {EventEmbedding.objects.count()}")
        self.stdout.write(f"Total PrecedentLink records in database: {PrecedentLink.objects.count()}")

        # Display sample precedent link if available
        sample_link = PrecedentLink.objects.select_related("source_event__raw_event", "target_event__raw_event").first()
        if sample_link:
            self.stdout.write(self.style.SUCCESS(
                f"\nSample Precedent Link: Event #{sample_link.source_event_id} -> #{sample_link.target_event_id} "
                f"(Score: {sample_link.similarity_score:.3f})\n"
                f"  Rationale: {sample_link.rationale}"
            ))
