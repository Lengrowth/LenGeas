# Simulation package

Headless simulation for Phase 11:

- `packages/domain/simulation_spec.py` — pinned, content-addressed run
  specifications, profiles, seeds, budgets, and the result cache.
- `packages/simulation/strategies.py` — the eleven deterministic
  synthetic strategies over visible state only.
- `packages/simulation/metrics.py` — per-sample deterministic execution,
  required-metric collection, and cohort aggregation.
- `packages/simulation/runner.py` — checkpointed Spot-safe sample
  execution, R2 artifact manifests, Parquet aggregate output, and
  content-addressed result caching.
- `packages/simulation/corpus.py` — the seeded balance/exploit defect
  corpus and signed report.

The Celery workflow lives in `apps/workers/simulation_runner.py`; Mongo
checkpoint/run adapters live in
`packages/persistence/mongodb/simulation.py`; the dedicated simulation
ECS capacity contract is in
`infrastructure/terraform/modules/simulation/`.
