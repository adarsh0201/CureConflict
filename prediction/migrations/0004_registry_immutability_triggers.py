from django.db import migrations


TRIGGER_SQL = """
CREATE OR REPLACE FUNCTION fn_fmv_guard_insert() RETURNS trigger AS $$
BEGIN
    IF NEW.is_empirical = FALSE THEN
        RAISE EXCEPTION 'Synthetic models cannot be inserted into prediction_forecastmodelversion.';
    END IF;
    IF NEW.lifecycle_status = 'APPROVED' THEN
        RAISE EXCEPTION 'ForecastModelVersion cannot be inserted directly in APPROVED status.';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_fmv_guard_insert ON prediction_forecastmodelversion;
CREATE TRIGGER trg_fmv_guard_insert
BEFORE INSERT ON prediction_forecastmodelversion
FOR EACH ROW EXECUTE FUNCTION fn_fmv_guard_insert();

CREATE OR REPLACE FUNCTION fn_fmv_guard_update() RETURNS trigger AS $$
BEGIN
    IF NEW.model_id IS DISTINCT FROM OLD.model_id
       OR NEW.model_family IS DISTINCT FROM OLD.model_family
       OR NEW.algorithm IS DISTINCT FROM OLD.algorithm
       OR NEW.version IS DISTINCT FROM OLD.version
       OR NEW.target_type IS DISTINCT FROM OLD.target_type
       OR NEW.target_definition IS DISTINCT FROM OLD.target_definition
       OR NEW.feature_schema IS DISTINCT FROM OLD.feature_schema
       OR NEW.feature_version IS DISTINCT FROM OLD.feature_version
       OR NEW.forecast_horizon_days IS DISTINCT FROM OLD.forecast_horizon_days
       OR NEW.training_config IS DISTINCT FROM OLD.training_config
       OR NEW.pipeline_version IS DISTINCT FROM OLD.pipeline_version
       OR NEW.is_empirical IS DISTINCT FROM OLD.is_empirical THEN
        RAISE EXCEPTION 'Immutable ForecastModelVersion specification fields cannot be modified.';
    END IF;

    IF OLD.lifecycle_status = 'APPROVED' THEN
        IF NEW.lifecycle_status NOT IN ('APPROVED', 'RETIRED')
           OR NEW.training_dataset_cutoff IS DISTINCT FROM OLD.training_dataset_cutoff
           OR NEW.training_window_start IS DISTINCT FROM OLD.training_window_start
           OR NEW.training_window_end IS DISTINCT FROM OLD.training_window_end
           OR NEW.training_sample_count IS DISTINCT FROM OLD.training_sample_count
           OR NEW.positive_sample_count IS DISTINCT FROM OLD.positive_sample_count
           OR NEW.negative_sample_count IS DISTINCT FROM OLD.negative_sample_count
           OR NEW.eligible_identifiers IS DISTINCT FROM OLD.eligible_identifiers
           OR NEW.evaluation_run_id IS DISTINCT FROM OLD.evaluation_run_id
           OR NEW.baseline_comparison IS DISTINCT FROM OLD.baseline_comparison
           OR NEW.evaluation_metrics IS DISTINCT FROM OLD.evaluation_metrics
           OR NEW.calibration_info IS DISTINCT FROM OLD.calibration_info
           OR NEW.uncertainty_info IS DISTINCT FROM OLD.uncertainty_info
           OR NEW.limitations IS DISTINCT FROM OLD.limitations THEN
            RAISE EXCEPTION 'APPROVED ForecastModelVersion metadata cannot be modified (only retirement allowed).';
        END IF;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_fmv_guard_update ON prediction_forecastmodelversion;
CREATE TRIGGER trg_fmv_guard_update
BEFORE UPDATE ON prediction_forecastmodelversion
FOR EACH ROW EXECUTE FUNCTION fn_fmv_guard_update();
"""

DROP_TRIGGER_SQL = """
DROP TRIGGER IF EXISTS trg_fmv_guard_insert ON prediction_forecastmodelversion;
DROP FUNCTION IF EXISTS fn_fmv_guard_insert();
DROP TRIGGER IF EXISTS trg_fmv_guard_update ON prediction_forecastmodelversion;
DROP FUNCTION IF EXISTS fn_fmv_guard_update();
"""


class Migration(migrations.Migration):

    dependencies = [
        ("prediction", "0003_forecastmodelversion_modellifecycleaudit_and_more"),
    ]

    operations = [
        migrations.RunSQL(TRIGGER_SQL, reverse_sql=DROP_TRIGGER_SQL),
    ]
