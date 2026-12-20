"""Analytics ingestion Celery task on the canonical app."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from apps.workers.celery_app import celery_app

_composition: dict[str, Any] = {}


def configure_analytics_ingestion(
    ingestor: Any,
    batch: Any,
    publisher: Any,
    *,
    environment: str,
) -> None:
    """Wire the validated ingestor, batch buffer, and partition publisher."""
    _composition.update(
        ingestor=ingestor,
        batch=batch,
        publisher=publisher,
        environment=environment,
    )


@celery_app.task(  # type: ignore[misc]
    bind=True,
    name="lengeas.analytics.ingest_batch",
    queue="default",
    max_retries=5,
    retry_backoff=True,
    retry_backoff_max=120,
    soft_time_limit=300,
    time_limit=360,
)
def ingest_batch(
    self: Any,
    batch_id: str,
    events: list[Mapping[str, Any]],
) -> dict[str, Any]:
    """Validate, dedupe, and partition one analytics batch.

    Idempotency key: `analytics_batch:{batch_id}`. Re-running the same
    batch re-ingests the same event IDs, which the dedupe store rejects,
    and republishing identical partitions is content-addressed.
    """
    del self
    try:
        ingestor = _composition["ingestor"]
        batch = _composition["batch"]
        publisher = _composition["publisher"]
    except KeyError as error:
        raise RuntimeError("analytics_ingestion_unconfigured") from error
    result = batch.ingest(ingestor, list(events))
    manifests = publisher.publish(batch.flush()) if len(batch) else ()
    return {
        "batch_id": batch_id,
        "accepted": len(result.accepted),
        "rejected": len(result.rejected),
        "rejections": [
            {"event_id": rejection.event_id, "reason": rejection.reason}
            for rejection in result.rejected
        ],
        "partitions": [
            {
                "object_key": manifest.object_key,
                "digest": manifest.digest,
                "row_count": manifest.row_count,
            }
            for manifest in manifests
        ],
    }


def analytics_secret_provider(secret_reader: Callable[[str], bytes]) -> Callable[[], bytes]:
    """Resolve the pseudonym secret by name at ingestion time."""

    def load() -> bytes:
        return secret_reader("ANALYTICS_PSEUDONYM_SECRET")

    return load
