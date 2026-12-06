from django.core.management.base import BaseCommand
from django.db import transaction

from entities.models import CanonicalHistoricalEntity, HistoricalEntityAlias


class Command(BaseCommand):
    help = "Phase 8.3 Stage 1 (low-risk): Idempotently apply evidence-supported alias fixes."

    def handle(self, *args, **options):
        with transaction.atomic():
            # 1. ENT_SOVIET_UNION: add USSR and X_USSR aliases from historical-basemaps
            ussr = CanonicalHistoricalEntity.objects.filter(canonical_id="ENT_SOVIET_UNION").first()
            if ussr:
                for code in ("USSR", "X_USSR"):
                    _, created = HistoricalEntityAlias.objects.get_or_create(
                        entity=ussr,
                        alias_name="USSR",
                        dataset_code=code,
                        source_dataset="historical-basemaps",
                        defaults={"alias_type": "historical_variant"},
                    )
                    if created:
                        self.stdout.write(f"Added alias USSR ({code}) -> ENT_SOVIET_UNION")

            # 2. ENT_RUSSIAN_EMPIRE: remove modern ISO3 'RUSSIA' collision (1783-1815 still match by entity_name='Russian Empire')
            deleted_rus, _ = HistoricalEntityAlias.objects.filter(
                entity__canonical_id="ENT_RUSSIAN_EMPIRE",
                dataset_code="RUSSIA",
            ).delete()
            if deleted_rus:
                self.stdout.write(f"Removed {deleted_rus} modern 'RUSSIA' code collision(s) from ENT_RUSSIAN_EMPIRE")
