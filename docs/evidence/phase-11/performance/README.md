# Phase 11 performance evidence

The Phase 11 performance suite exercises bounded execution of the new
paths: deterministic simulation runs (22 samples across all profiles and
35 metrics) complete well inside the local 5-second budget and 100
balance assertions evaluate in under a second; the full seeded corpus
(baseline plus 11 defect/exploit scenarios) builds within a 20-second
budget; 500 experiment assignments/exposures/outcomes and analysis
complete within 5 seconds; and 100 idempotent purchases plus ledger
reconciliation complete within 5 seconds. Runtime/cost reporting records
CPU, memory, wall clock, and estimated cost against pinned budgets and
fails closed on budget breach.

The hosted qualification runs the Phase 11 suites plus the full
regression battery and Terraform validation on the Compose dependency
stack; the run URL is recorded in `hosted-qualification.json` once
dispatched.
