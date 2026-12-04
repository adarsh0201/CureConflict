from celery import shared_task

from events.models import ProcessedEvent
from events.nlp import extract_entities, extract_territories
from events.sentiment import get_sentiment_score
from events.classification import classify_cameo
from ingestion.models import RawEvent


@shared_task
def process_raw_event(raw_event_id):
    """
    Convert one RawEvent into a ProcessedEvent.
    """

    try:
        raw_event = RawEvent.objects.get(id=raw_event_id)
    except RawEvent.DoesNotExist:
        return {"error": f"RawEvent {raw_event_id} does not exist"}

    # Combine available text for NLP processing.
    text_parts = [
        raw_event.title or "",
        raw_event.raw_content or "",
    ]

    text = " ".join(
        part.strip()
        for part in text_parts
        if part.strip()
    )

    # NER
    entities = extract_entities(text)

    # Territory extraction
    territories = extract_territories(text)

    primary_territory = (
        territories[0]
        if len(territories) >= 1
        else None
    )

    secondary_territory = (
        territories[1]
        if len(territories) >= 2
        else None
    )

    # Sentiment
    sentiment = get_sentiment_score(text)

    # CAMEO & keyword fallback classification
    metadata = raw_event.metadata or {}
    cameo_code = metadata.get(
        "event_code",
        "",
    )

    category = classify_cameo(cameo_code, text=text)

    # Create or update the processed event.
    processed_event, created = (
        ProcessedEvent.objects.update_or_create(
            raw_event=raw_event,
            defaults={
                "primary_territory": primary_territory,
                "secondary_territory": secondary_territory,
                "category": category,
                "cameo_code": cameo_code,
                "goldstein_score": metadata.get(
                    "goldstein_score"
                ),
                "sentiment_score": sentiment,
                "entities_detected": entities,
            },
        )
    )

    raw_event.status = (
        RawEvent.ProcessingStatus.PROCESSED
    )

    raw_event.error_message = ""

    raw_event.save(
        update_fields=[
            "status",
            "error_message",
        ]
    )

    return {
        "raw_event_id": raw_event.id,
        "processed_event_id": processed_event.id,
        "created": created,
        "category": category,
    }