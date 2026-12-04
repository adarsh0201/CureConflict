from django.core.management.base import BaseCommand
from entities.models import TerritoryPair
from gametheory.tasks import compute_pair_payoff_matrix


class Command(BaseCommand):
    help = "Dynamically derive 2x2 Game Theory payoff matrices and calculate Nash Equilibria via nashpy."

    def add_arguments(self, parser):
        parser.add_argument(
            "--pair",
            type=str,
            default=None,
            help="Specific territory pair ISO code (e.g. 'IND-PAK' or 'CHN-IND').",
        )
        parser.add_argument(
            "--days",
            type=int,
            default=60,
            help="Rolling event window in days (default: 60).",
        )

    def handle(self, *args, **options):
        pair_code = options.get("pair")
        days = options.get("days", 60)

        pairs = TerritoryPair.objects.select_related("territory_a", "territory_b").all()
        if pair_code:
            pairs = pairs.filter(
                territory_a__iso3__in=pair_code.split("-"),
                territory_b__iso3__in=pair_code.split("-"),
            )

        self.stdout.write(self.style.NOTICE(f"=== Calculating Game Theory Nash Equilibria ({days}-day window) ==="))

        for pair in pairs:
            matrix = compute_pair_payoff_matrix(pair, days=days)
            eq_results = matrix.equilibria.all()

            self.stdout.write(self.style.SUCCESS(f"\n[Territory Pair: {pair}]"))
            self.stdout.write(f"  Matrix A ({pair.territory_a.name}): {matrix.matrix_a}")
            self.stdout.write(f"  Matrix B ({pair.territory_b.name}): {matrix.matrix_b}")

            for eq in eq_results:
                self.stdout.write(f"  -> Equilibrium Type: {eq.get_equilibrium_type_display()}")
                self.stdout.write(f"  -> Profile A: {eq.profile_a} | Profile B: {eq.profile_b}")
                self.stdout.write(f"  -> Expected Payoffs: ({eq.expected_payoff_a}, {eq.expected_payoff_b})")
                self.stdout.write(f"  -> Strategy Assessment: {eq.interpretation}")

        self.stdout.write(self.style.SUCCESS("\nGame Theory computation completed successfully."))
