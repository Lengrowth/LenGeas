# Queue backlog and broker failover response

## Scope

Celery runs on Amazon MQ for RabbitMQ with durable quorum queues
(`critical`, `default`, `simulation`, `email`, `maintenance`), publisher
confirms, late acks, and dead-letter exchanges. This runbook covers queue
backlog, broker failover, and dead-letter handling.

Owner: platform_operations_owner. Dashboard: `queues` (depth by queue,
oldest unacked age, task failure count, dead-letter count, beat lag).
Alerts: `QueueDepthHigh` (depth > 10,000 for 5 minutes), `QueueAgeHigh`
(oldest unacked > 300 seconds), `TaskDeadLetterRate` (any dead letter on
a `critical` queue task).

## Diagnosis

1. Identify the queue and the task catalog entries routed to it
   (`packages/schemas/tasks/catalog.yaml` is the routing authority).
2. Read depth, oldest-message age, ack rate, and worker count from the
   dashboard (sourced from the task event metrics collector).
3. Classify:
   - **Depth growing, ack rate normal:** producer burst or capacity
     shortfall.
   - **Depth growing, ack rate zero:** workers down or broker split.
   - **Dead letters accumulating on one task:** handler defect or a
     downstream provider outage; read the recorded reason.
   - **Beat lag:** the scheduler lease is stuck (see
     `timer-backlog.md`).

## Response

### Queue backlog

1. Scale the worker service for the queue within the approved capacity
   policy. Never move work between queues; the queue *is* the priority
   and time-limit contract.
2. If a producer is flooding a queue, throttle the producer at its
   source and record the incident against the producing service.
3. Value-sensitive queues (`critical`, `simulation`) must drain to zero
   before any worker deployment continues; acks are late, so a killed
   worker's tasks redeliver automatically.

### Broker failover

1. Amazon MQ fails over across AZs; publishers retry with the
   configured backoff until the failover completes. Do not restart
   workers during failover — redelivery is the recovery mechanism.
2. Every task handler runs under a task-level idempotency record keyed
   by the catalog's idempotency key. A task whose record is complete
   replays the stored result and never re-executes the handler, so
   redelivery after failover cannot duplicate value.
3. A reservation left by a killed worker is claimable after its lease
   expires (default 300 seconds). Do not force-claim records manually;
   at-least-once execution with idempotent handlers is the contract.

### Dead letters

1. Dead letters carry the task name, idempotency key, attempt count, and
   the final exception. Fix the handler or the provider, then re-run the
   task from its original input; the idempotency record makes the rerun
   safe.
2. `dead_letter: false` tasks (pure sweeps) are never dead-lettered;
   they fail and rely on the next beat run. Do not convert a sweep task
   to a dead-lettered one without a catalog change.

## Recovery criteria

- Depth returns under the alert threshold and the oldest unacked age
  decreases monotonically.
- No new dead letters for the affected task for 30 minutes.
- The event publication and timer SLOs stay within budget (they run on
  the `critical` queue and preempt lower queues by routing, not by
  priority fields).

## Post-incident

Record the queue, duration, peak depth, task names dead-lettered, and
the root cause. If a handler was not idempotent under redelivery, file
that as a defect — it is a platform integrity bug, not an operational
issue.
