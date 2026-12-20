# Phase 10 operational evidence

Index creation is exposed by `ensure_indexes` on the new Mongo
adapters: `MongoOutboxRepository` (`outbox_events`),
`MongoConsumerOffsets` (`consumer_offsets`), `MongoTaskIdempotencyStore`
(`task_idempotency`), `MongoTimerStore` (`timers`, `timer_fired_keys`),
`MongoMetricRegistry`/`MongoQueryAudit` (`analytics_metrics`,
`analytics_query_audit`), and `MongoInboxRepository`/
`MongoPreferenceRepository`/`MongoNotificationAuditRepository`
(`notification_inbox`, `notification_preferences`,
`notification_audit`). They must run through the repository migration
process before traffic.

Operational runbooks added in this phase:

- `docs/runbooks/outbox-stall.md` — outbox stall and outage replay
- `docs/runbooks/kafka-lag.md` — consumer lag and poison partitions
- `docs/runbooks/queue-backlog.md` — Celery queues, broker failover,
  and dead letters
- `docs/runbooks/timer-backlog.md` — scheduler failover and catch-up
- `docs/runbooks/analytics-partitions.md` — ingestion rejections,
  partition gaps, and data-quality failures
- `docs/runbooks/notifications-delivery.md` — the channel/provider
  failure matrix, token retirement, consent, and reward claims

Dashboards and alerts are checked in under
`infrastructure/observability/` and applied by the production
observability composition. Replay commands: the outbox replay task
(`lengeas.outbox.replay`), the timer scan (`lengeas.timers.scan`), the
data-quality daily (`lengeas.data_quality.daily`), and the
notification sweep (`lengeas.notifications.sweep`) are all beat- or
operator-driven through the canonical Celery app.

The local workstation has no Docker, `MONGODB_URI`, broker, or
provider credentials; the corresponding drills remain hosted work as
disclosed in blockers.
