# Phase 09 performance evidence

The Phase 09 suites are functional correctness suites over in-process
services; no wall-clock latency bound is asserted locally beyond the
repository's existing evaluator budgets.

The chaos suite proves the structural performance properties: many
concurrent divergent syncs converge on exactly one state digest with no
duplicate value granted, and idempotent retries add no work. The hosted
workflow `.github/workflows/phase-09-qualification.yml` runs the saves
domain suites, migration fixture and matrix validation, lint, and strict
type checks, plus the full repository regression battery with the
dependency stack; its result is recorded in
`hosted-qualification.json`. The literal 10,000-device scale run and
Atlas/Valkey failover drills belong on hosted performance infrastructure
and remain disclosed in blockers.
