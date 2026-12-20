# Phase 10 handoff

## Review status

Phase 10 is `in_review`. No owner acceptance is recorded. The full
Phase 10 battery (166 tests across unit, property, contract,
integration, e2e, security, and performance events suites) passed
locally, lint and strict type checks passed, and the prior-phase
evidence manifests were refreshed for the shared-tooling digests.
Phases 06, 07, 08, and 09 acceptance also remain outstanding and must
not be assumed. The Phase 10 entry caveat (Phase 09 was `in_review`
when implementation started) is recorded in `blockers.md`.

## What is operational

- `packages/domain/event_catalog.py` + `packages/schemas/events/`:
  the checked-in event catalog (70 event types, partition classes,
  retention, PII classes, analytics mappings, owners, dashboards,
  replay procedures) and the public event envelope JSON Schema.
- `packages/domain/outbox.py` +
  `packages/persistence/mongodb/outbox.py`: the transactional outbox
  publisher with leases, producer idempotence, dead-letter streams,
  backlog replay, and stall detection.
- `packages/domain/event_consumers.py` +
  `packages/persistence/mongodb/consumer_offsets.py`: consumer
  workers with inbox dedupe, retries, poison dead-lettering, and
  replay-safe quest/achievement projectors.
- `apps/workers/celery_app.py` + `packages/schemas/tasks/catalog.yaml`
  + `packages/domain/tasks.py`: the canonical Celery app (quorum
  queues, confirms, late acks, result expiry, beat schedule), the task
  catalog, task idempotency records, and the task-event metrics
  collector.
- `packages/domain/timers.py` + `apps/workers/timer_scheduler.py` +
  `packages/persistence/mongodb/timers.py`: partition scan, Valkey
  leases, stable firing keys, recurring schedules from scheduled time,
  bounded catch-up, cancellation, and due-time SLO reporting.
- `packages/domain/analytics/` + `packages/schemas/analytics/` +
  `apps/workers/analytics_ingest.py` +
  `packages/persistence/r2/analytics.py`: standard/custom analytics
  catalogs, business-event mappings, pseudonymization, PII rejection,
  dedupe, deterministic hourly Parquet partitions, and the R2 adapter.
- `packages/domain/analytics/query.py` +
  `apps/api/app/analytics_api.py` +
  `packages/persistence/mongodb/analytics.py`: governed queries with
  scoping, pruning, privacy suppression, saved metrics, and audited
  exports.
- `packages/domain/analytics/quality.py` +
  `apps/workers/data_quality.py`: the eight data-quality checks with
  invalid-dashboards/results marking.
- `packages/domain/telemetry.py` + `infrastructure/observability/`:
  W3C trace propagation through every boundary plus checked-in
  dashboards and alerts.
- `packages/domain/notifications/` +
  `apps/api/app/notifications_api.py` +
  `apps/workers/notifications_worker.py` +
  `packages/persistence/mongodb/notifications.py`: versioned templates,
  four channels, consent/quiet-hours/caps, dedupe, receipts,
  retry/dead-letter, token lifecycle, idempotent reward claims, audit.
- Terraform: MSK topic/IAM contract
  (`infrastructure/terraform/modules/msk/topics.tf`) and the
  Cloudflare Pipelines → Basin Catalog Iceberg analytics lake
  (`infrastructure/terraform/modules/r2/analytics.tf`), both
  validate-clean and gated behind the Phase 02 enable flag.

## Public interfaces and versions

- Topics `lengeas.<env>.<domain>.v1`; dead letters
  `lengeas.<env>.<domain>.dlq.v1`; partition keys `game_id:player_id`
  and `match_id`.
- Event catalog digest, task catalog digest, and analytics catalog
  digest are computed by their loaders and pinned in the Terraform
  contract (`catalog_digest` variable).
- Timer firing key `<timer_id>:<scheduled_due_at>`; Celery queues
  `critical`, `default`, `simulation`, `email`, `maintenance`.
- Analytics partition layout
  `environment/game_id/date/hour/event_type/schema_major` with
  content-addressed `part-<sha256>.parquet` objects; pyarrow pinned at
  26.0.1.
- Stable error codes are listed in
  `docs/reference/events-jobs-timers-analytics-v1.md`.

## Migrations and rollback boundary

No database migration was applied in this phase. The new Mongo
collections (`outbox_events`, `consumer_offsets`, `task_idempotency`,
`timers`, `timer_fired_keys`, `analytics_metrics`,
`analytics_query_audit`, `notification_inbox`,
`notification_preferences`, `notification_audit`) are created through
`ensure_indexes` in the deployment step. Rollback boundary: the phase
is additive; disabling the beat schedule stops all new dispatching
without touching durable state.

## Feature flags and their required state

- MSK/R2/Pipelines Terraform stays behind `var.enabled = false` until
  the ADR-0011 production activation gate.
- Celery compositions (outbox, timers, analytics, data quality,
  notifications) fail closed until `configure_*` wiring runs.
- `ANALYTICS_PSEUDONYM_SECRET`, `R2_*`, and provider credentials are
  referenced by secret name only.

## Dashboards, alerts, and runbooks

- Dashboards: `infrastructure/observability/dashboards/platform-services.json`
  (outbox, kafka-lag, queues, timers, analytics, notifications,
  platform SLOs).
- Alerts: `infrastructure/observability/alerts/platform-alerts.json`
  (12 alerts with severity, owner, impact, dashboard, runbook, and
  multi-window SLO burn rates).
- Runbooks: `outbox-stall.md`, `kafka-lag.md`, `queue-backlog.md`,
  `timer-backlog.md`, `analytics-partitions.md`,
  `notifications-delivery.md`.

## Known medium/low risks (owner: repository owner)

1. Live MSK/RabbitMQ/Valkey failover, literal lag metrics, and broker
   confirm behavior require hosted infrastructure.
2. Cloudflare Pipelines, Basin Catalog, and R2 SQL need owner
   provider access before the export/recovery acceptance test runs.
3. Live notification providers (Resend, SNS, VAPID) need credentials;
   in-memory provider-faithful adapters carried the failure matrix.
4. The Phase 06/08 Celery service apps are not yet consolidated onto
   the canonical app; production composition should merge them.
5. The checked-in module `.tftest.hcl` files fail on pinned Terraform
   1.15.8 for plan-phase `terraform_data` outputs (pre-existing on
   HEAD); CI gates use `fmt -check` and `validate`, which pass.

## Credentials or external setup the next phase needs

Secret names only: `MONGODB_URI`, `MONGODB_DATABASE`,
`CELERY_BROKER_URL`, `ANALYTICS_PSEUDONYM_SECRET`, `R2_ACCOUNT_ID`,
`R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY`, `R2_ANALYTICS_BUCKET`,
`R2_SQL_ACCESS_KEY_ID`, `R2_SQL_SECRET_ACCESS_KEY`, `R2_SQL_ENDPOINT`,
plus the Resend/SNS/VAPID provider credentials.

## Exact first command for Phase 11

`task generate`

## Prohibited assumptions

Do not assume Phase 06, 07, 08, 09, or 10 acceptance, live broker or
database operation, provider credentials, or any first-party game
content. Simulation results are content-addressed and must never be
recomputed under a different seed set without a new run specification.
Experiment decisions are owner-recorded; agents never stop experiments
on their own authority beyond the documented guardrail automation.
