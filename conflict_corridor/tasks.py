"""
Celery background task for the Conflict Corridor AI Investigation Agent.

Does NOT modify CELERY_BEAT_SCHEDULE or any existing ingestion/forecasting/gametheory tasks.
"""
from __future__ import annotations

import logging

from celery import shared_task

logger = logging.getLogger(__name__)


@shared_task(bind=True, name="conflict_corridor.run_conflict_investigation")
def run_conflict_investigation_task(self, investigation_id: str, run_id: int | None = None) -> dict:
    from conflict_corridor.services.orchestrator import execute_investigation_pipeline

    logger.info("Starting Celery conflict investigation task for %s (run_id=%s)", investigation_id, run_id)
    return execute_investigation_pipeline(investigation_id=investigation_id, run_id=run_id)


@shared_task(bind=True, name="conflict_corridor.run_autonomous_research")
def run_autonomous_research_task(
    self,
    investigation_id: str,
    run_id: int | None = None,
    resume: bool = False,
) -> dict:
    from conflict_corridor.services.autonomous_orchestrator import execute_autonomous_research

    logger.info("Starting Celery Phase A8 autonomous research for %s (run_id=%s, resume=%s)", investigation_id, run_id, resume)
    return execute_autonomous_research(investigation_id=investigation_id, run_id=run_id, resume=resume)


@shared_task(bind=True, name="conflict_corridor.run_external_provider_ingestion")
def run_external_provider_ingestion_task(
    self,
    provider_id: str,
    limit: int = 20,
    run_mode: str = "CONTINUOUS",
) -> dict:
    from conflict_corridor.services.continuous_ingestion import run_continuous_ingestion_for_provider

    logger.info("Starting Celery Phase A10 ingestion for provider=%s (mode=%s)", provider_id, run_mode)
    return run_continuous_ingestion_for_provider(provider_id=provider_id, limit=limit, run_mode=run_mode)
