from django.core.management.base import BaseCommand
from entities.models import Territory, TerritoryPair


class Command(BaseCommand):
    help = "Seeds initial geopolitical territories and bilateral territory pairs (including India-Pakistan MVP pair)"

    def handle(self, *args, **options):
        self.stdout.write(self.style.NOTICE("Seeding geopolitical territories..."))

        territories_data = [
            {"name": "India", "iso2": "IN", "iso3": "IND", "region": "South Asia"},
            {"name": "Pakistan", "iso2": "PK", "iso3": "PAK", "region": "South Asia"},
            {"name": "China", "iso2": "CN", "iso3": "CHN", "region": "East Asia"},
            {"name": "United States", "iso2": "US", "iso3": "USA", "region": "North America"},
            {"name": "Russia", "iso2": "RU", "iso3": "RUS", "region": "Eastern Europe"},
            {"name": "Ukraine", "iso2": "UA", "iso3": "UKR", "region": "Eastern Europe"},
            {"name": "Israel", "iso2": "IL", "iso3": "ISR", "region": "Middle East"},
            {"name": "Palestine", "iso2": "PS", "iso3": "PSE", "region": "Middle East"},
        ]

        territory_objs = {}
        for item in territories_data:
            obj, created = Territory.objects.update_or_create(
                iso3=item["iso3"],
                defaults={
                    "name": item["name"],
                    "iso2": item["iso2"],
                    "region": item["region"],
                },
            )
            territory_objs[item["iso3"]] = obj
            status_text = "Created" if created else "Updated"
            self.stdout.write(f"  [{status_text}] Territory: {obj.name} ({obj.iso3})")

        self.stdout.write(self.style.NOTICE("\nSeeding canonical territory pairs..."))

        pairs_data = [
            ("IND", "PAK", "India-Pakistan bilateral tension and border conflict tracking"),
            ("CHN", "IND", "China-India LAC border disputes and geopolitical competition"),
            ("RUS", "UKR", "Russia-Ukraine interstate conflict"),
            ("ISR", "PSE", "Israel-Palestine regional conflict"),
        ]

        for code_a, code_b, desc in pairs_data:
            t_a = territory_objs.get(code_a)
            t_b = territory_objs.get(code_b)

            if t_a and t_b:
                # Ensure canonical alphabetical ordering
                first, second = (t_a, t_b) if t_a.iso3 < t_b.iso3 else (t_b, t_a)
                pair, created = TerritoryPair.objects.update_or_create(
                    territory_a=first,
                    territory_b=second,
                    defaults={"description": desc, "is_active": True},
                )
                status_text = "Created" if created else "Updated"
                self.stdout.write(f"  [{status_text}] TerritoryPair: {pair}")

        self.stdout.write(self.style.SUCCESS("\nSuccessfully seeded territories and pairs!"))
