# Phase 08 performance evidence

The Phase 08 suites are functional correctness suites; the pipeline
engine is an in-process state machine over in-memory adapters, so no
latency bound is asserted beyond the Phase 05/07 evaluator budgets that
the definition content itself must respect.

The hosted workflow `.github/workflows/phase-08-qualification.yml` passed
in [GitHub Actions run 50648114175](https://github.com/Lengrowth/LenGeas/actions/runs/50648114175)
on commit `7776ffed4b4bf371bbb12ac320b0f84fe6f09f00`: the
publishing-domain job ran the Phase 08 unit, contract, integration, e2e,
and security suites plus lint and strict type checks, and the
full-regression job ran the complete `task verify` battery with the
dependency stack (including the fixture integration and e2e suites that
require Docker), all CI policy checks, and the Phase 08 evidence and
gate. Raw stage artifacts are not retained in Git; the per-job
conclusions are in `hosted-qualification.json`.
