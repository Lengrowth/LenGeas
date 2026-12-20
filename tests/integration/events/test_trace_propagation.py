"""Integration: one trace context flows API -> outbox -> broker -> consumer -> analytics -> R2."""

from __future__ import annotations

from datetime import UTC, datetime

from packages.domain.analytics import (
    AnalyticsIngestor,
    InMemoryAnalyticsStore,
    InMemoryEventDedupe,
    PartitionPublisher,
    load_analytics_catalog,
)
from packages.domain.outbox import (
    InMemoryEventBroker,
    InMemoryOutboxStore,
    OutboxPublisher,
    commit_actions,
)
from packages.domain.telemetry import (
    InMemoryTraceCollector,
    TraceContext,
    TraceSpan,
    build_log_record,
    celery_trace_header,
    inject_trace,
    r2_trace_headers,
    trace_from_envelope,
)

NOW = datetime(2026, 12, 22, 1, 0, 0, tzinfo=UTC)
DIGEST = "a" * 64
ANALYTICS = load_analytics_catalog()


class RecordingSink(InMemoryAnalyticsStore):
    def __init__(self, collector: InMemoryTraceCollector, context: TraceContext) -> None:
        super().__init__()
        self._collector = collector
        self._context = context

    def put(self, key: str, payload: bytes) -> None:
        span = self._context.child()
        self._collector.record(
            TraceSpan("analytics-lake", "partition_put", span, self._context.span_id, {"key": key})
        )
        super().put(key, payload)


def test_end_to_end_trace_spans_every_boundary() -> None:
    collector = InMemoryTraceCollector()
    root = TraceContext.root()

    # 1. API boundary: the edge request carries the traceparent header.
    headers = inject_trace({"authorization": "Bearer token"}, root, request_id="req-1")
    assert headers["traceparent"] == root.format()
    assert headers["x-request-id"] == "req-1"

    # 2. The action commit opens a child span and stamps the outbox events.
    api_span = root.child()
    collector.record(TraceSpan("platform-api", "action_commit", api_span, root.span_id))
    outbox = InMemoryOutboxStore()
    broker = InMemoryEventBroker()
    holder = {"now": NOW}
    publisher = OutboxPublisher(outbox, broker, clock=lambda: holder["now"])
    created = commit_actions(
        studio_id="studio-1",
        game_id="game_1",
        player_id="player-1",
        definition_digest=DIGEST,
        correlation_id="corr-trace",
        events=[("quest.started.v1", {"quest_id": "quest_intro", "definition_digest": DIGEST})],
        occurred_at=NOW,
        store=outbox,
        traceparent=api_span.format(),
    )
    assert publisher.publish_pending().published == 1

    # 3. The broker record carries the same trace; the consumer derives a child.
    record, _delivery = broker.log("lengeas.development.quest.v1")[0]
    envelope = record.envelope()
    consumed_context = trace_from_envelope(envelope)
    assert consumed_context is not None
    assert consumed_context.trace_id == root.trace_id
    consumer_span = consumed_context.child()
    collector.record(
        TraceSpan("event-projector", "quest_projection", consumer_span, consumed_context.span_id)
    )

    # 4. Celery task headers carry the producing span for worker dispatch.
    worker_headers = celery_trace_header(consumer_span)
    assert worker_headers["traceparent"] == consumer_span.format()
    assert TraceContext.parse(worker_headers["traceparent"]).trace_id == root.trace_id

    # 5. Analytics ingestion and the R2 partition write stay on the trace.
    ingestor = AnalyticsIngestor(
        ANALYTICS, InMemoryEventDedupe(), secret_provider=lambda: b"trace-secret"
    )
    ingested = ingestor.ingest_business_envelope(envelope, environment="development")
    analytics_span = consumer_span.child()
    collector.record(
        TraceSpan("analytics-ingest", "business_map", analytics_span, consumer_span.span_id)
    )
    store = RecordingSink(collector, analytics_span)
    manifests = PartitionPublisher(store, environment="development").publish([ingested])
    assert manifests
    r2_headers = r2_trace_headers(analytics_span)
    assert TraceContext.parse(r2_headers["traceparent"]).trace_id == root.trace_id

    # One trace id spans every recorded service boundary.
    assert collector.trace_ids() == {root.trace_id}
    services = collector.services_for(root.trace_id)
    assert services == [
        "platform-api",
        "event-projector",
        "analytics-ingest",
        "analytics-lake",
    ]

    # The structured log records along the path carry the required fields.
    api_log = build_log_record(
        timestamp=NOW.isoformat(),
        environment="development",
        service="platform-api",
        severity="info",
        outcome="success",
        traceparent=api_span.format(),
        request_id="req-1",
        game_id="game_1",
        action_id="quest_start",
        event_id=created[0].event_id,
        definition_digest=DIGEST,
        duration_ms=12,
    )
    assert api_log["trace_id"] == root.trace_id
    assert api_log["span_id"] == api_span.span_id
    failure_log = build_log_record(
        timestamp=NOW.isoformat(),
        environment="development",
        service="event-projector",
        severity="error",
        outcome="failure",
        error_code="handler_failed",
        traceparent=consumer_span.format(),
    )
    assert failure_log["error_code"] == "handler_failed"
    assert "stack" not in failure_log


def test_celery_trace_injection_uses_the_contextvar() -> None:
    import apps.workers.celery_app as app_module
    from apps.workers.celery_app import current_traceparent, set_current_trace

    context = TraceContext.root()
    set_current_trace(context.format())
    try:
        assert current_traceparent() == context.format()
        headers: dict[str, object] = {}
        # Simulate the before_task_publish signal payload.
        app_module._inject_traceparent(headers=headers)  # noqa: SLF001 - signal probe
        assert headers == {"traceparent": context.format()}
    finally:
        set_current_trace("")


def test_timer_fire_tasks_carry_the_originating_trace() -> None:
    from datetime import timedelta

    from packages.domain.timers import (
        InMemoryFiredKeyStore,
        InMemoryLeaseStore,
        InMemoryTimerStore,
        TimerRecord,
        TimerScheduler,
    )

    context = TraceContext.root()
    store = InMemoryTimerStore()
    store.schedule(
        TimerRecord(
            "timer-1",
            "studio-1",
            "game_1",
            "player-1",
            "action_produce",
            NOW,
            NOW - timedelta(hours=1),
            traceparent=context.format(),
        )
    )
    scheduler = TimerScheduler(
        store,
        InMemoryLeaseStore(lambda: NOW),
        InMemoryFiredKeyStore(),
        clock=lambda: NOW,
    )
    scheduler.scan()
    assert scheduler.dispatched[0].traceparent == context.format()


def test_log_record_contract_enforces_required_fields() -> None:
    import pytest

    from packages.domain.telemetry import TelemetryError

    with pytest.raises(TelemetryError, match="log_severity_invalid"):
        build_log_record(
            timestamp=NOW.isoformat(),
            environment="development",
            service="s",
            severity="critical",
            outcome="success",
        )
    with pytest.raises(TelemetryError, match="log_outcome_invalid"):
        build_log_record(
            timestamp=NOW.isoformat(),
            environment="development",
            service="s",
            severity="info",
            outcome="exploded",
        )
    with pytest.raises(TelemetryError, match="log_error_code_required"):
        build_log_record(
            timestamp=NOW.isoformat(),
            environment="development",
            service="s",
            severity="error",
            outcome="failure",
        )
    with pytest.raises(TelemetryError, match="trace_context_invalid"):
        TraceContext.parse("not-a-traceparent")
