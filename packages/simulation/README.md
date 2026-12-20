# Simulation package

Headless simulation boundary: the runner and Celery workflow land here
in Phase 11. The run specification domain lives in
`packages/domain/simulation_spec.py` (pinned inputs, synthetic
profiles, seeds, budgets, content-addressed cache keys) and is shared
by the runner and the Studio.

