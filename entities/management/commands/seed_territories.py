import pycountry

from django.core.management.base import BaseCommand
from entities.models import Territory, TerritoryPair


class Command(BaseCommand):
    help = "Seeds territories from the ISO-3166 country list and creates initial territory pairs."

    def handle(self, *args, **options):
        self.stdout.write(
            self.style.NOTICE("Seeding ISO-3166 territories...")
        )

        territory_objs = {}

        # Load all countries from pycountry's ISO-3166 dataset
        for country in pycountry.countries:
            territory, created = Territory.objects.update_or_create(
                iso3=country.alpha_3,
                defaults={
                    "name": country.name,
                    "iso2": country.alpha_2,
                    "region": "",
                },
            )

            territory_objs[country.alpha_3] = territory

        self.stdout.write(
            self.style.SUCCESS(
                f"Successfully loaded {len(territory_objs)} territories."
            )
        )

        # Initial territory pairs for CureConflict
        pairs_data = [
            (
                "IND",
                "PAK",
                "India-Pakistan bilateral tension and border conflict tracking",
            ),
            (
                "CHN",
                "IND",
                "China-India LAC border disputes and geopolitical competition",
            ),
            (
                "RUS",
                "UKR",
                "Russia-Ukraine interstate conflict",
            ),
            (
                "ISR",
                "PSE",
                "Israel-Palestine regional conflict",
            ),
        ]

        self.stdout.write(
            self.style.NOTICE("Seeding initial territory pairs...")
        )

        for code_a, code_b, description in pairs_data:
            territory_a = territory_objs.get(code_a)
            territory_b = territory_objs.get(code_b)

            if not territory_a or not territory_b:
                self.stdout.write(
                    self.style.WARNING(
                        f"Skipping pair: {code_a}-{code_b}"
                    )
                )
                continue

            # Canonical ordering
            first, second = (
                (territory_a, territory_b)
                if territory_a.iso3 < territory_b.iso3
                else (territory_b, territory_a)
            )

            pair, created = TerritoryPair.objects.update_or_create(
                territory_a=first,
                territory_b=second,
                defaults={
                    "description": description,
                    "is_active": True,
                },
            )

            status = "Created" if created else "Updated"

            self.stdout.write(
                f"  [{status}] TerritoryPair: {pair}"
            )

        self.stdout.write(
            self.style.SUCCESS(
                "\nTerritories and territory pairs seeded successfully!"
            )
        )