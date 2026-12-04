from django.core.management.base import BaseCommand
from prediction.tasks import train_and_forecast_risk
from prediction.economic_ml import train_economic_fallout_models
from prediction.models import RiskScore


class Command(BaseCommand):
    help = "Train the walk-forward calibrated XGBoost/ViEWS risk forecasting pipeline and update SHAP feature attributions."

    def add_arguments(self, parser):
        parser.add_argument(
            "--window",
            type=int,
            default=90,
            help="Forecast horizon window in days (default: 90 days / 3 months).",
        )

    def handle(self, *args, **options):
        window_days = options.get("window", 90)

        self.stdout.write(self.style.NOTICE(f"=== Running ViEWS ML Conflict Risk Forecasting ({window_days}-day horizon) ==="))

        result = train_and_forecast_risk(forecast_window_days=window_days)

        self.stdout.write(self.style.SUCCESS(
            f"Successfully computed risk scores for {result['count']} territory pairs.\n"
            f"Model Version: {result['model_version']}\n"
            f"Validation Brier Score Benchmark: {result['brier_score']}\n"
        ))

        for score in result["scores"]:
            self.stdout.write(self.style.NOTICE(f"[{score.territory_pair}]"))
            self.stdout.write(f"  -> Forecast Window: {score.forecast_window_start} to {score.forecast_window_end}")
            self.stdout.write(f"  -> Calibrated Escalation Probability: {score.risk_probability:.1%}")
            self.stdout.write(f"  -> 90% Confidence Interval: [{score.confidence_lower:.1%} – {score.confidence_upper:.1%}]")
            self.stdout.write("  -> SHAP Attribution Drivers:")
            for feat, val in list(score.shap_breakdown.items())[:4]:
                direction = "+" if val >= 0 else ""
                self.stdout.write(f"     * {feat}: {direction}{val:.4f}")
            self.stdout.write("")

        self.stdout.write(self.style.SUCCESS(f"Total RiskScore records stored in database: {RiskScore.objects.count()}"))

        self.stdout.write(self.style.NOTICE("\n=== Training XGBoost Economic Fallout Models (Inflation & Food Shortages) ==="))
        econ_metrics = train_economic_fallout_models()
        self.stdout.write(
            self.style.SUCCESS(
                f"Economic Models Trained ({econ_metrics['model_version']}):\n"
                f"  -> Inflation Spike Model | ROC-AUC: {econ_metrics['inflation_auc']} | Brier: {econ_metrics['inflation_brier']}\n"
                f"  -> Food Shortage Model   | ROC-AUC: {econ_metrics['food_auc']} | Brier: {econ_metrics['food_brier']}"
            )
        )
