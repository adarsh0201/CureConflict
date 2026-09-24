from django.core.management.base import BaseCommand
from ingestion.models import Source


class Command(BaseCommand):
    help = "Seeds initial data sources (GDELT 2.0 Global Event Database, ACLED, etc.)"

    def handle(self, *args, **options):
        self.stdout.write(self.style.NOTICE("Seeding data sources..."))

        sources = [
            {
                "name": "GDELT 2.0 Events",
                "source_type": Source.SourceType.GDELT,
                "base_url": "http://data.gdeltproject.org/events/",
                "is_active": True,
                "config": {
                    "v2_endpoint": "http://data.gdeltproject.org/gdeltv2/lastupdate.txt",
                    "historical_query": "bigquery-public-data.gdelt_vq.events",
                },
            },
            {
                "name": "ACLED Conflict Data",
                "source_type": Source.SourceType.ACLED,
                "base_url": "https://api.acleddata.com/acled/read",
                "is_active": False,
                "config": {},
            },
        ]

        for s in sources:
            obj, created = Source.objects.update_or_create(
                name=s["name"],
                defaults={
                    "source_type": s["source_type"],
                    "base_url": s["base_url"],
                    "is_active": s["is_active"],
                    "config": s["config"],
                },
            )
            status = "Created" if created else "Updated"
            self.stdout.write(f"  [{status}] Source: {obj}")

        self.stdout.write(self.style.SUCCESS("\nSuccessfully seeded data sources!"))
