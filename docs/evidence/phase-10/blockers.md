# Phase 10 blockers and open risks

## Entry-gate caveat

Phase 10's documented entry is "Phase 09 is accepted". Phase 09 is
implemented, tested, and hosted-qualified but remains `in_review` because
only the repository owner records acceptance; the same holds for phases
06, 07, and 08. Per the orchestrator's assignment this phase implements
without assuming any prior acceptance and without recording any. The exit
reviewer must confirm Phase 09 acceptance before accepting Phase 10.

## Implementation blockers

None identified in the local domain, adapter-contract, API-boundary,
analytics, timer, notification, or gate checks. Phase status remains
`in_review`; no owner acceptance is recorded.

## Unavailable qualification and infrastructure

- **MSK/RabbitMQ/Valkey live operation:** Docker, mongosh, a Kafka client,
  and `CELERY_BROKER_URL`/`MONGODB_URI` are unavailable on this
  workstation. Broker outage replay, broker failover, and lease-loss
  drills ran on deterministic in-memory brokers, lease stores, and task
  executors; the hosted qualification runs the full regression battery
  with the Compose dependency stack (Redpanda for MSK, RabbitMQ, Mongo,
  Valkey-compatible store), but live MSK/RabbitMQ/Valkey failover drills
  remain hosted/production work.
- **Cloudflare Pipelines, R2 Data Catalog, R2 SQL:** no Cloudflare
  credentials are configured locally. The Iceberg table contract,
  compaction/snapshot policy, R2 SQL query adapter, and export fallback
  are provisioned through checked-in Terraform/Wrangler definitions and
  exercised against in-memory object stores and query adapters; the
  export/recovery acceptance test named in the technology standard runs
  when the owner configures provider access.
- **Live notification providers:** Resend, Amazon SNS APNs/FCM, and VAPID
  web push are not configured locally. Provider adapters run against the
  in-memory provider implementations with injected failures; provider
  receipts and retry/dead-letter behavior are provider-faithful
  contracts.
- **Grafana/Prometheus live dashboards:** dashboards and alert rules are
  checked in as JSON definitions; applying them requires the production
  observability stack that ADR-0011 keeps inactive.
