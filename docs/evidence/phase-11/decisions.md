# Phase 11 implementation decisions

- Phase 11 proceeds from the fully implemented, hosted-qualified Phase
  10 state while Phase 10 (and 06-09) remain `in_review`. No owner
  acceptance is assumed or recorded; the entry caveat is documented in
  `blockers.md`.
- Run specifications are content-addressed by a SHA-256 digest over the
  canonical JSON of every pinned field (engine/schema/definition/module
  digests, save schema, strategy version, profiles, cohort, seeds,
  schedule, network/payment/ad behavior, metrics, budgets, artifacts).
  Repeated specifications share one cache key and return the stored
  result; `force_recompute` bypasses the cache without changing the
  address.
- Floats never enter canonical bytes (the platform determinism
  contract): probabilities and cost caps are normalized decimal
  strings in the canonical payload, matching docs/04.
- Player seeds derive deterministically from the specification digest
  per (profile, cohort member, seed index) as 128-bit integers for the
  runtime PCG64, so identical specifications and seed indices generate
  identical streams.
- The default synthetic profile catalog implements exactly the eleven
  documented v1 strategies (casual, regular, heavy, no_spend,
  rewarded_ad, purchaser, completionist, optimizer, churn_risk,
  offline_heavy, adversarial) with declared goals; strategies select
  from visible state and never read hidden future rewards.
- Requested metrics must come from the documented required-metrics
  catalog; unknown or duplicate metric requests are rejected rather
  than ignored.
- Simulation result objects follow the R2 layout
  `<studio_id>/<game_id>/<artifact_type>/<digest>` with the artifact
  kinds inputs, logs, aggregate, sampled trace, environment, and
  assertions.
