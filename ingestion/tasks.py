from celery import shared_task
from django.core.management import call_command


@shared_task
def ingest_rss_task():
    call_command("ingest_rss")
    return "RSS ingestion completed"


@shared_task
def ingest_gdelt_task():
    call_command("ingest_gdelt")
    return "GDELT ingestion completed"