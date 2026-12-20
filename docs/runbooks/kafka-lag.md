# Kafka consumer lag response

## Scope

Event consumers (the `event-projector` service) subscribe to the MSK
topics declared in `packages/schemas/events/catalog.yaml`. This runbook
covers consumer lag: the gap between the broker's log end offsets and
the consumer group's committed offsets.

Owner: platform_operations_owner. Dashboard: `kafka-lag` (per-topic lag
records, consumer offset age, rebalance count, poison count).
Alert: `ConsumerLagHigh` pages when lag exceeds 60,000 records for 5
minutes on any subscribed topic.

## Diagnosis

1. Identify the topic: `lengeas.<environment>.<domain>.v1`. Match it to
   the catalog entry to find the owner and expected volume.
2. Read the consumer group offsets and the broker end offsets; compute
   lag per partition. Partition keys are `game_id:player_id` for player
   events and `match_id` for match events, so lag concentrates where
   traffic concentrates.
3. Classify:
   - **Throughput lag:** lag grows evenly, consumers are busy and
     healthy — capacity shortfall.
   - **Stuck partition:** one partition's lag grows while others drain —
     a poison record or a slow handler.
   - **Rebalance loop:** offsets stop advancing and rebalance count
     climbs — consumer instability.
   - **No offsets at all:** consumer group is down or failed
     subscriptions.

## Response

### Throughput lag

1. Increase event-projector capacity (ECS service tasks) within the
   approved capacity policy; lag is a capacity signal, not a data-loss
   signal. Committed events remain in the outbox and on the broker until
   acknowledged.
2. Verify the consumer inbox dedupe is holding: duplicate deliveries
   are expected after redelivery and must not duplicate side effects.
3. Confirm the timer firing SLO (99.9% of server timers begin
   processing within 30 seconds of due time) if quest/achievement
   projections lag.

### Stuck partition (poison record)

1. Inspect the partition's tail records; a record that repeatedly throws
   enters the consumer retry policy and then the dead-letter stream
   (`lengeas.<environment>.<domain>.dlq.v1`).
2. Dead-lettered records keep their full envelope and failure reason;
   replay them only after the handler or producer defect is fixed, using
   the checked-in catalog's replay procedure for that event type.
3. Projection rebuilds are replay-safe: consumers rebuild projections
   from the inbox-deduplicated event history; rerunning a consumer over
   an already-processed range is a no-op.

### Rebalance loop

1. Check consumer health and session timeouts; a crashing handler that
   never commits causes continuous rebalancing.
2. Quarantine the failing handler version (deploy rollback), let the
   group stabilize, then fix forward.

## Recovery criteria

- Lag per topic returns under the alert threshold and the offset age
  decreases monotonically.
- The event publication SLO (99.9% within 60 seconds) and consumer
  side-effect duplication remain zero.

## Post-incident

Record the topic, partition, duration, peak lag, and root cause. If the
lag came from a producer burst, review the producer's rate with the
domain owner. If it came from a poison record, file the handler defect
with the dead-letter record ID.
