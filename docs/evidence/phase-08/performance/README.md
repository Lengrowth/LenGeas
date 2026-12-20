# Phase 08 performance evidence

The Phase 08 suites are functional correctness suites; the pipeline
engine is an in-process state machine over in-memory adapters, so no
latency bound is asserted beyond the Phase 05/07 evaluator budgets that
the definition content itself must respect.

The hosted workflow `.github/workflows/phase-08-qualification.yml` runs
the publishing domain suites (unit, contract, integration, e2e,
security) plus the full repository regression battery with the dependency
stack on GitHub-hosted runners, then verifies the Phase 08 evidence and
gate. Its result is recorded in `hosted-qualification.json`; raw stage
artifacts are not retained in Git.
