from django.core.management.base import BaseCommand
from entities.models import Territory
from prediction.macro_impact import fetch_world_bank_macro, fetch_fao_food_index


class Command(BaseCommand):
    help = "Fetch latest World Bank CPI/Inflation & food-import baselines and FAO Food Price Index."

    def add_arguments(self, parser):
        parser.add_argument(
            "--countries",
            nargs="*",
            default=None,
            help="Optional list of ISO-3 codes (e.g. IND PAK RUS UKR). Defaults to all tracked territories.",
        )

    def handle(self, *args, **options):
        self.stdout.write(self.style.NOTICE("=== Ingesting World Bank CPI & FAO Food Price Baselines ==="))

        fao = fetch_fao_food_index()
        self.stdout.write(
            self.style.SUCCESS(
                f"FAO Global Food Price Index: {fao['fao_food_price_index']} "
                f"(Pressure: {fao['global_food_pressure']}, Source: {fao['source']})\n"
            )
        )

        codes = options.get("countries")
        if not codes:
            codes = list(Territory.objects.values_list("iso3", flat=True))
            # Include key global import-dependent & exporter benchmarks
            for extra in ["EGY", "SGP", "JPN", "BRA", "DEU"]:
                if extra not in codes:
                    codes.append(extra)

        for iso3 in codes:
            wb = fetch_world_bank_macro(iso3)
            self.stdout.write(
                f"  [{wb['iso3']}] CPI Inflation: {wb['cpi_annual_pct']}% ({wb['cpi_year']}) | "
                f"Momentum: {wb['cpi_momentum']:+.2f}% | "
                f"Food Imports: {wb['food_imports_pct_merchandise']}%"
            )

        self.stdout.write(
            self.style.SUCCESS(f"\nIngested macro-economic baselines for {len(codes)} countries.")
        )
