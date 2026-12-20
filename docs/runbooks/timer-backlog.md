# Timer backlog response

## Scope

Server timers live in the `timers` collection. The scheduler is a
single logical beat process protected by per-timer Valkey leases; each
due occurrence fires as a Celery task on the `critical` queue under the
stable firing key `<timer_id>:<scheduled_due_at>`.

Owner: platform_operations_owner. Dashboard: `timers` (due depth,
firing lateness p99, SLO attainment, duplicate-fire count, aggregated
catch-up count). Alert: `TimerBacklogHigh` pages when due depth exceeds
1,000 or firing lateness p99 exceeds 30 seconds for 5 minutes. The SLO
is 99.9% of server timers beginning processing within 30 seconds of
due time.

## Diagnosis

1. Read the dashboard: due depth, oldest due age, lease contention
   (`skipped_busy`), and duplicate-fire count.
2. Classify:
   - **Depth growing, `skipped_busy` high:** more than one scheduler
     is winning leases inconsistently — check for duplicate beat
     processes.
   - **Depth growing, nothing busy:** the scan task is not running;
     check the beat schedule and the `critical` queue.
   - **Lateness p99 high:** the `critical` queue is backed up (see
     `queue-backlog.md`).
   - **Duplicate-fire count above zero:** the fired-key store is
     failing; treat as Sev-1 (integrity).

## Response

### Scheduler failover

1. Only one scheduler should hold a timer lease at a time. If the beat
   process is lost, another instance starts claiming as leases expire
   (default 30 seconds). Do not force-release leases manually.
2. A lease holder that crashes after dispatching a fire task is safe:
   the fire task's stable firing key prevents a second firing, and a
   redelivered fire task reports `duplicate`.

### Timer backlog / catch-up

1. After downtime, due timers are caught up in a bounded plan: the
   definition's maximum elapsed window and maximum firings bind, and
   overflow aggregates into one action when the handler supports
   aggregation. Never widen a definition's catch-up bounds during an
   incident.
2. If the backlog exceeds the scan batch limit, the beat schedule
   re-scans every 5 seconds; do not raise the batch limit without a
   capacity review.
3. Cancelled timers never fire; a fire task for a cancelled timer
   reports `cancelled` and is dropped.

### Repeated delivery

1. Repeated delivery of one fire task is always a no-op (`duplicate`).
   Investigate any actual double firing as a fired-key store failure.

## Recovery criteria

- Due depth returns to zero and firing lateness p99 is under 30
  seconds.
- The timer SLO report shows 99.9% attainment over the trailing day.
- No duplicate firing keys are recorded.

## Post-incident

Record the downtime window, the number of catch-up firings and
aggregated actions, and the SLO impact. If a recurring timer's next
due time drifted, verify it advanced from the scheduled time and not
from worker completion time.
