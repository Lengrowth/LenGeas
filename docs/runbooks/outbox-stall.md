# Outbox stall response

## Scope

Committed domain events live in the `outbox_events` collection until the
outbox publisher leases, publishes, and marks them delivered. This runbook
covers stalls: pending records the publisher cannot drain.

Owner: platform_operations_owner. Dashboards: `outbox` (publication queue
depth, oldest pending age, delivery failure count, dead-letter count).
Alert: `OutboxPublicationStalled` pages when the oldest pending record
exceeds 300 seconds or pending depth exceeds 10,000 for 5 minutes.

## Diagnosis

1. Confirm scope: which environment, studio, and game are affected.
2. Read the publisher metrics: published/released/failed counters,
   pending depth, and oldest pending age.
3. Run the stall detector (daily job contract):
   `OutboxStallDetector.report()` — or the Celery maintenance task
   `lengeas.outbox.stall_report` in production.
4. Classify:
   - **Broker outage:** publisher outcome shows `released > 0` and
     `published == 0`; the broker availability probe is red. Delivery
     attempts are not consumed during outages.
   - **Broker rejections:** outcome shows `failed > 0` and growing
     `attempts` per event; inspect `last_reason` on the records.
   - **Poisoned records:** a small set of events repeatedly fails while
     the rest drain; they dead-letter at `max_attempts`.
   - **Publisher down:** no lease tokens are being issued (all pending
     records have `lease_token = null`).

## Response

### Broker outage (MSK unavailable)

1. Stop only the publisher loop; do **not** touch committed state.
2. Follow the broker provider status page; the outbox is the durable
   buffer — committed actions never block on publication.
3. When the broker returns, run backlog replay:
   `OutboxPublisher.replay_backlog()` (Celery: `lengeas.outbox.replay`).
   The broker deduplicates by (producer, partition key) sequence, so
   replays never duplicate deliveries.
4. Confirm the publication SLO recovers: 99.9% of committed outbox
   events reach MSK within 60 seconds.

### Repeated rejections / poison records

1. Read `last_reason` on the failing events.
2. If the reason is a schema/catalog violation, fix the producer and
   replay; if the record itself is malformed, let it dead-letter and
   capture the dead-letter stream entry for review.
3. Dead-lettered records are terminal in the outbox; correct the source
   and re-emit a new event. Never resurrect a dead-lettered record in
   place.
4. Dead-letter streams are
   `lengeas.<environment>.<domain>.dlq.v1` with a 365-day retention.

### Publisher process loss

1. Leases expire after `lease_seconds` (default 60); a restarted
   publisher re-leases expired records automatically. No manual lease
   cleanup is required.
2. A crash between broker publish and the delivered mark is safe: the
   re-lease publishes again, the broker deduplicates, and the record is
   marked delivered exactly once.

## Recovery criteria

- Pending depth returns to zero (or to only retry-scheduled records).
- `OutboxStallDetector.report()` shows `stalled = 0`.
- The publication SLO burn rate returns under its alert threshold.

## Post-incident

Record the event ID range affected, the root cause, and the replay batch
counts in the incident log. File a follow-up when the same producer
poisons records more than once.
