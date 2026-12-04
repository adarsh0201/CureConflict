from collections import Counter
from django.core.management.base import BaseCommand
from events.models import ProcessedEvent
from events.classification import classify_cameo


class Command(BaseCommand):
    help = "Reclassify existing ProcessedEvent records (default: only 'OTHER') using CAMEO + keyword heuristics."

    def add_arguments(self, parser):
        parser.add_argument(
            "--all",
            action="store_true",
            help="Reclassify all ProcessedEvent records, not just those labeled 'OTHER'.",
        )

    def handle(self, *args, **options):
        reclassify_all = options.get("all", False)

        qs = ProcessedEvent.objects.select_related("raw_event")
        if not reclassify_all:
            qs = qs.filter(category=ProcessedEvent.EventCategory.OTHER)

        total = qs.count()
        self.stdout.write(
            self.style.NOTICE(f"Found {total} ProcessedEvent records to evaluate...")
        )

        if total == 0:
            self.stdout.write(self.style.SUCCESS("Nothing to reclassify."))
            return

        updated_count = 0
        distribution = Counter()

        for event in qs:
            raw = event.raw_event
            text_parts = [raw.title or "", raw.raw_content or ""]
            text = " ".join(part.strip() for part in text_parts if part.strip())

            new_category = classify_cameo(event.cameo_code, text=text)
            distribution[new_category] += 1

            if new_category != event.category:
                event.category = new_category
                event.save(update_fields=["category"])
                updated_count += 1

        self.stdout.write(
            self.style.SUCCESS(
                f"\nReclassification complete! Updated {updated_count} of {total} events."
            )
        )
        self.stdout.write("Category distribution:")
        for cat, count in distribution.most_common():
            self.stdout.write(f"  - {cat}: {count}")
