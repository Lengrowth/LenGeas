# Analytics partitions and data quality response

## Scope

Analytics events are validated, pseudonymized, deduplicated, batched,
and written as hourly Parquet partitions to the analytics R2 bucket
through Cloudflare Pipelines into the Basin Catalog Iceberg table.
Governed queries run through the analytics API; direct unrestricted R2
access is forbidden.

Owner: analytics_owner. Dashboard: `analytics` (accepted/rejected
events, partition count and bytes, ingestion lag, data-quality status).
Alerts: `AnalyticsIngestRejected` (rejection rate > 1% for 15 minutes),
`AnalyticsPartitionGap` (missing hourly partition), `DataQualityFailed`
(any failed quality check marks dashboards and experiment results
invalid).

## Diagnosis

1. Read the ingest task results: accepted, rejected (with reason
   codes), and the partition manifests (object key, digest, row count).
2. Rejection reasons are stable codes: `analytics_pii_forbidden`,
   `analytics_duplicate_event`, `analytics_event_not_registered`,
   `analytics_field_missing`, `analytics_field_type_mismatch`,
   `analytics_field_unregistered`, `analytics_source_not_permitted`.
3. Partition layout is
   `environment/game_id/date/hour/event_type/schema_major`; partitions
   are content-addressed (`part-<sha256>.parquet`), so a rewritten
   partition with different bytes fails closed as a collision.

## Response

### Rejection surge

1. `analytics_pii_forbidden` surge: a client or producer is sending
   forbidden fields. Identify the game and event from the rejection
   records; the events never entered the lake. Fix the producer; no
   lake action is required.
2. `analytics_duplicate_event` surge: a producer is retrying with the
   same event IDs. Harmless for the lake (dedupe holds); fix the
   producer retry policy.
3. `analytics_event_not_registered` surge: an unregistered custom event
   or a renamed standard event. Register the custom schema or fix the
   producer; never loosen the standard catalog during an incident.

### Missing partition / lag

1. Verify the ingestion batch tasks are running (queue backlog
   runbook); events partition by occurrence hour, so late events land
   in their original hour, never the ingestion hour.
2. A missing hourly partition is a data-quality gap: run the daily
   data-quality check and mark affected dashboards invalid per the
   documented flow; never backfill by hand-written objects.
3. The hourly Parquet files are the raw authority; Pipelines writes the
   Iceberg mirror. If the Iceberg table is behind, verify pipeline
   status in the Cloudflare account before touching R2.

### Data-quality failure

1. The daily check reports schema validity, duplicates, event-time
   lag, missing partitions, impossible sequences, server/client
   disagreement, experiment sample ratios, and ledger-to-analytics
   totals.
2. Failed checks mark the affected partitions, dashboards, and
   experiment results invalid — the governed query layer serves them
   with an `invalid` marker until a rerun passes.
3. Never edit partitions in place. Corrective data flows through a new
   ingestion batch; content addressing keeps the history honest.

## Recovery criteria

- Rejection rate returns under 1% with no new `analytics_pii_forbidden`.
- The expected hourly partitions exist for the affected window.
- The daily data-quality check passes and dashboards unmark invalid.

## Post-incident

Record the affected environment/game/hour window, rejection codes
seen, and the producer fix. File a privacy review for any PII attempt;
the rejection is a security signal, not just a data-quality one.
