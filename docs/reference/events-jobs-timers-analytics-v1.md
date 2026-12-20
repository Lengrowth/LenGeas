# Events, Jobs, Timers, and Analytics Reference v1

This reference documents the Phase 10 public contracts: the event
catalog and wire envelope, the transactional outbox and consumers, the
Celery queue and task catalog, the timer scheduler, the analytics lake,
the governed query layer, the data-quality battery, and the notification
service.

## Event catalog and envelope

- Authority: `packages/schemas/events/catalog.yaml` (loaded and
  validated by `packages/domain/event_catalog.py`; every event type
  literal in the platform must be registered there).
- Wire envelope schema:
  `packages/schemas/events/event-envelope.schema.json` (JSON Schema
  Draft 2020-12).
- Topics: `lengeas.<environment>.<domain>.v1`; dead-letter streams:
  `lengeas.<environment>.<domain>.dlq.v1`.
- Partition keys: player events use `game_id:player_id`; match events
  use `match_id`.
- Each catalog entry records producer, consumers, partition class,
  retention, PII class, analytics mapping, owner, dashboard, replay
  procedure, and a computed schema digest.

## Transactional outbox

- `packages/domain/outbox.py`: state mutation and outbox inserts share
  one persistence transaction; the publisher leases pending records,
  publishes with producer idempotence (per-producer per-partition-key
  sequence; broker deduplicates replays), records broker metadata, and
  marks delivered. Broker outages release leases without consuming
  attempts; rejections consume attempts and dead-letter at the catalog
  policy with a recorded reason. Stall detection pages when undelivered
  records exceed the 60-second publication SLO window.
- Delivery is at-least-once; ordering holds only within a partition
  key. Backlog replay drains after an outage exactly once per event.
- Mongo adapter: `packages/persistence/mongodb/outbox.py`
  (`outbox_events` collection).

## Event consumers

- `packages/domain/event_consumers.py`: catalog validation before
  handling, inbox dedupe keyed by (consumer, event ID) recorded before
  any side effect, bounded in-process retries, poison dead-lettering to
  the domain DLQ topic with reasons, and replay-safe quest/achievement
  projection consumers (pure folds over the ordered per-player history).
- Consumer offsets: `packages/persistence/mongodb/consumer_offsets.py`.

## Celery

- Canonical app: `apps/workers/celery_app.py` — durable quorum queues
  `critical`, `default`, `simulation`, `email`, `maintenance` with
  `x-dead-letter-exchange`, publisher confirms (5 s confirm timeout),
  publish retries, late acks, reject-on-worker-lost, 1-hour result expiry,
  and the beat schedule.
- Task catalog authority:
  `packages/schemas/tasks/catalog.yaml` (queue, idempotency key, retry
  schedule, time limits, dead-letter policy, owner, runbook per task).
- Task idempotency: `packages/domain/tasks.py` — reservation records
  with claimable leases; redelivery after worker loss re-executes under
  the same key and replays stored results; killed workers never
  duplicate value because handlers are idempotent by contract.
- Monitoring: `apps/workers/monitoring.py` (queue depth, oldest task
  age, failures — the Flower-equivalent metrics).

## Timers

- `packages/domain/timers.py`: partition scan, per-timer Valkey leases
  (TTL claim), stable firing key `<timer_id>:<scheduled_due_at>` as the
  firing idempotency boundary, recurrence advancing from the scheduled
  time, bounded catch-up plans (definition window + max firings with
  aggregation), cancellation, and due-time SLO reporting (99.9% within
  30 seconds).
- Celery: `lengeas.timers.scan` (beat) dispatches; `lengeas.timers.fire`
  executes exactly once per firing key.
- Mongo adapter: `packages/persistence/mongodb/timers.py`.

## Analytics lake

- Standard catalog: `packages/schemas/analytics/catalog.yaml` (18
  standard events, trusted-source policies, typed fields, privacy
  threshold 25, retention 730 days, and the business-event mapping table
  with `payload:`/`literal:` expressions).
- Ingestion (`packages/domain/analytics/ingestion.py`): validation
  before dedupe, PII rejection at any payload depth, per-environment
  HMAC pseudonyms (`ANALYTICS_PSEUDONYM_SECRET`), client events marked
  untrusted, custom studio event schemas, and server business events as
  the economy/purchase authority.
- Partitions (`packages/domain/analytics/partitions.py`):
  `environment/game_id/date/hour/event_type/schema_major` layout,
  deterministic Parquet (pinned pyarrow 26.0.1, zstd, sorted rows),
  content-addressed `part-<sha256>.parquet` objects; re-ingestion of
  identical batches writes byte-identical partitions.
- R2: `packages/persistence/r2/analytics.py` (SigV4 put/get/prefix
  listing) and the Cloudflare Pipelines → Basin Catalog Iceberg
  Terraform (`infrastructure/terraform/modules/r2/analytics.tf`).

## Governed queries

- `packages/domain/analytics/query.py`: studio/game/environment scope,
  saved metrics with typed aggregations (`count`, `sum`, `average`,
  `minimum`, `maximum`), partition pruning that reads only the requested
  hour range, cohort suppression below the privacy threshold, query
  digests, and audited exports.
- API: `apps/api/app/analytics_api.py` —
  `POST /api/v1/studios/{studio_id}/games/{game_id}/analytics/query`,
  `.../analytics/export` (202), `.../analytics/metrics` (GET/POST).
- Direct unrestricted R2 access is forbidden; re-identification stays
  in audited support workflows.

## Data quality

- `packages/domain/analytics/quality.py` runs the eight documented
  checks (schema validity, duplicates, impossible sequences, event-time
  lag, missing partitions, server/client disagreement, experiment
  sample ratio at 5% tolerance, ledger reconciliation against the Phase
  06 ledger) and marks affected dashboards and experiment results
  invalid; a clean rerun clears the dashboard marker.
- Celery: `lengeas.data_quality.daily`.

## Telemetry

- `packages/domain/telemetry.py`: W3C traceparent contexts, child span
  derivation, header injection for API/Celery/R2 boundaries, and the
  structured log record contract (timestamp, environment, service,
  version, region, severity, request/trace/span IDs, pseudonymous
  domain IDs, duration, outcome, stable error codes; no stack traces).
- Celery task headers carry the publishing trace context
  (`apps/workers/celery_app.py`); timer fire tasks carry the originating
  trace.
- Dashboards and alerts:
  `infrastructure/observability/dashboards/platform-services.json`,
  `infrastructure/observability/alerts/platform-alerts.json`.

## Notifications

- Templates (`packages/domain/notifications/templates.py`): versioned,
  immutable per (template, version, locale), typed variable schemas,
  markup-escaped rendering, transactional/critical/marketing classes.
- Service (`packages/domain/notifications/service.py`): marketing
  requires recorded consent; critical notifications override marketing
  opt-out under the legal channel policy (audited); quiet hours with
  timezone offsets; per-channel frequency caps; schedules; dedupe keys
  that bind only terminal outcomes so deferred sends retry after their
  window; bounded exponential provider retries; dead-lettering with
  reasons; provider receipts; channel failover only under declared
  policy; invalid-token retirement; idempotent inbox reward claims
  referencing a separate reward action.
- Channels: in-game inbox, Resend email, Amazon SNS push (APNs/FCM),
  VAPID web push. Device tokens persist encrypted with HMAC
  fingerprints; rotation and account deletion retire tokens.
- API: `apps/api/app/notifications_api.py` —
  `POST .../players/{player_id}/notifications/send` (Idempotency-Key
  required), `GET .../notifications/inbox`,
  `POST .../notifications/inbox/{message_id}/claim`,
  `PUT .../notifications/preferences`.

## Error codes

Stable snake_case codes are used throughout, including
`partition_key_unavailable`, `lease_not_held`, `lease_expired`,
`event_type_not_registered`, `task_not_registered`,
`task_idempotency_key_required`, `timer_cancelled`,
`catch_up_window_invalid`, `analytics_pii_forbidden`,
`analytics_duplicate_event`, `analytics_event_not_registered`,
`metric_not_registered`, `query_scope_required`,
`quality_marker_required`, `marketing_consent_required`,
`inbox_message_not_found`, `template_version_not_found`,
`recipient_token_missing`, and `notification` provider failure classes.
