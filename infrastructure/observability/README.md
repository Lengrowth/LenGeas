# Observability definitions

Checked-in Grafana dashboard and Prometheus alert definitions for the
Phase 10 event, timer, queue, analytics, and notification services, plus
the platform SLO views from `docs/18-observability-sre-disaster-recovery.md`.

- `dashboards/platform-services.json` — seven dashboards: outbox
  publication, consumer lag, Celery queues, timers, the analytics lake,
  notification delivery, and platform SLOs.
- `alerts/platform-alerts.json` — twelve alerts. Every alert names
  severity, owner, user impact, dashboard, and runbook; SLO alerts use
  multi-window burn rates.

These definitions are applied to Amazon Managed Grafana and Amazon
Managed Service for Prometheus by the production observability
composition (the `observability` Terraform module under the ADR-0011
activation gate); they are reviewed as code here. Applying them to live
stacks requires the owner-configured provider access recorded in the
Phase 10 blockers.

Trace context (W3C `traceparent`) propagates from the edge request ID
through the outbox envelope, MSK records, Celery task headers
(`apps/workers/celery_app.py` injects the publishing contextvar), timer
fire tasks, analytics rows, and R2 object writes through
`packages/domain/telemetry.py`.
