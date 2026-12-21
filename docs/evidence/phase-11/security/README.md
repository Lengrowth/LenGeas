# Phase 11 security evidence

The Phase 11 security suite covers tenant/studio scope enforcement and
fail-closed authentication on the simulation, experiment, and
monetization APIs; owner-only experiment decisions (AI agents receive
`experiment_decision_requires_owner`); mutually exclusive experiment
layers and eligibility snapshots; assignment-before-exposure and
undeclared-field rejection; ad consent and cross-player consent
binding, offer targeting and localized-price isolation, and idempotent
kill switches; purchase provider-transaction conflicts, duplicate
refund non-amplification, webhook replay/conflict handling, and
case-bound support views; required purchase idempotency keys; and
release-gate fail-closed behavior when any evidence category is missing.
Analytics projections never claim revenue prediction and carry no PII;
simulation artifacts and canonical payloads carry no floats or secrets.

Observed local result: `task test:security -- phase11` passed 6 tests
and the security-relevant unit/property/integration suites passed with
them. No unresolved high-severity defect was found in the exercised
local cases. Live provider sandboxes, Mongo transactions, and simulation
ECS capacity were not available locally; see blockers.
