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
- The simulation runner is deterministic over the specification,
  behavior knobs, and seed derivation. Runtime wall/CPU/memory/cost
  measurements are reported outside the result digest; the result digest
  covers aggregate metrics, sampled trace, and deterministic environment
  metadata so repeated simulations match digests. Checkpoints store
  completed sample keys/outcomes and resume without duplicate samples;
  budget breaches fail closed and are not cached.
- Aggregate Parquet bytes are deterministic (pinned pyarrow 26.0.1,
  sorted rows, fixed string schema, zstd, no dictionary) and stored by
  content digest; the specification digest key is retained alongside the
  content key in the artifact manifest for R2 layout compatibility.
- Balance assertions evaluate normalized decimal values with
  nearest-rank percentile summaries and normal-approximation confidence
  intervals from aggregate mean/stddev/count (or binomial rate
  intervals). Blocking failures block publication; warnings require a
  recorded approval comment; baseline comparisons require the exact
  digest-addressed result digest and report Cohen's d and relative
  effect size.
- Experiments use versioned HMAC-SHA256 secrets and deterministic
  weighted buckets over 10,000 slots. Assignments are persisted before
  exposure; exposures are recorded only on first behavior observation
  (idempotent), and late exposures (after experiment end or the exposure
  window) are flagged and excluded from analysis. Mutually exclusive
  layers reject overlapping active experiments and return no assignment
  on conflict. Key rotation adds a secret version; rebucketing updates
  only unexposed assignments while exposed players remain locked.
- Experiment guardrail breaches stop the experiment automatically; only
  an account actor (repository owner) records a decision. Sample-ratio
  mismatch requires both the 5% deviation tolerance and chi-square
  critical value so small samples are not falsely invalidated; data
  quality or late exposures invalidate analysis results.
- Ads enforce consent, personalized-consent, per-day/per-session caps,
  minimum intervals, an explicit outcome state machine, a single
  rewarded grant on completion, and idempotent kill switches. Offers
  accept bounded targeting fields and localized price entries only and
  use UTC windows and kill switches. Analytics projections never claim
  revenue prediction and carry no PII.
- Purchases use the Phase 06 entitlement repository and ledger only:
  provider transaction IDs are permanent idempotency keys, pending
  purchases survive provider verification outages, refunds and
  chargebacks revoke entitlements and post compensating ledger
  transactions (or record an open debt when value was spent) without
  editing history, subscriptions renew/expire through the entitlement
  repository, provider webhooks are idempotent, and reconciliation
  compares purchases against entitlements, ledger transactions, and
  debts. Support views require a case ID and audit every access.
- The signed corpus report uses an ephemeral Ed25519 key; the public key
  and signature are stored in the report and the private key is never
  persisted. The corpus baseline and every seeded defect/exploit scenario
  are deterministic and covered by blocking assertions.
- The release gate requires repeated simulation digest match, all
  artifact kinds, all required profiles/metrics, cost within budget,
  passing or approved balance assertions, experiment compatibility and
  valid results, monetization safety and purchase reconciliation, and
  valid data quality. Publishing embeds the gate report in the signed
  release report and fails the `report` stage with
  `release_gate_blocked:<code>` while preserving the report and channel
  pointer.
- Event catalog and analytics catalog gained the `experiment` and
  `monetization` domains/events and mappings; the MSK topic retention
  contract carries the matching domains.
- Independent review hardening: every experiment route now verifies
  studio/game ownership; simulation run reads, cancellation, assertions,
  and release-gate evaluation are scoped per studio/game; release-gate
  API evidence is derived from the stored simulation result instead of
  trusting client-supplied digests/profiles/metrics/cost; monetization
  studio/player routes verify game/player/studio ownership before
  mutation; ad placements, offers, and products carry optional studio
  ownership; balance targets with an effect-size limit require a
  digest-addressed baseline and fail closed when effect size cannot be
  computed; dimension sample sizes use the summary count; simulation
  result caches and run registries are scoped per studio/game; Mongo
  simulation adapters bridge async collections for the synchronous
  Celery runner and worker run-store writes resolve awaitables; adapter
  contracts are covered by fake async collection tests.
