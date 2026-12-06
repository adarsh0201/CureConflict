from django.core.management import call_command
from django.core.management.base import BaseCommand
from django.db import transaction

from entities.data_quality import audit_lineage_verification
from entities.models import HistoricalEntityAlias


class Command(BaseCommand):
    help = (
        "Phase 8.3.2: Remove ambiguous RUSSIA alias from ENT_RUSSIAN_EMPIRE and "
        "ambiguous ROME code alias from ENT_ROMAN_REPUBLIC, then resync lineage & provenance."
    )

    def handle(self, *args, **options):
        with transaction.atomic():
            del_rus, _ = HistoricalEntityAlias.objects.filter(
                entity__canonical_id="ENT_RUSSIAN_EMPIRE",
                dataset_code="RUSSIA",
            ).delete()
            del_rome, _ = HistoricalEntityAlias.objects.filter(
                entity__canonical_id="ENT_ROMAN_REPUBLIC",
                dataset_code="ROME",
            ).delete()
            self.stdout.write(
                f"Removed ambiguous aliases: ENT_RUSSIAN_EMPIRE/RUSSIA={del_rus}, ENT_ROMAN_REPUBLIC/ROME={del_rome}."
            )

        call_command("seed_historical_lineage")
        audit_lineage_verification()
        self.stdout.write(self.style.SUCCESS("Phase 8.3.2 alias & provenance remediation completed."))
