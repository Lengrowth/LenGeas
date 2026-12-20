# Phase 10 performance evidence

The Phase 10 performance suite covers the governed query layer, the
platform's interactive analytics path: partition pruning means object
reads scale with the requested hour window rather than the stored data
(ten two-hour queries over twelve stored hours read exactly twenty
partition objects), and twenty interactive queries over hourly
partitions of 100 rows complete well inside the 250 ms p95 API class
locally.

Timer due-time SLO tracking is built into the scheduler
(`slo_report`: p99 lateness and 99.9% attainment against the 30-second
objective), and the notification frequency caps and retry budgets are
bounded by construction. The publication SLO (99.9% within 60
seconds) is tracked through the outbox stall detector.

The hosted qualification runs the Phase 10 suites plus the full
regression battery on the Compose dependency stack; the run URL is
recorded in `hosted-qualification.json` once dispatched.
