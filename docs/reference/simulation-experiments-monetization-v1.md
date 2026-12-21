# Simulation, Experiments, and Monetization Reference v1

This reference documents the Phase 11 public contracts: simulation
specifications/runs/artifacts, balance assertions, experiments,
ads/offers, purchases/subscriptions, the release gate, Studio view
models, dashboards, alerts, and runbooks.

## Simulation

- Specification authority: `packages/domain/simulation_spec.py`
  (content-addressed pinned inputs, eleven synthetic profiles, 34
  required metrics, seed sets, budgets, artifact kinds, result cache).
- Strategies: `packages/simulation/strategies.py` — deterministic
  visible-state-only choices seeded by runtime PCG64.
- Runner: `packages/simulation/runner.py` — deterministic sample
  execution, per-cohort/overall aggregation, checkpointed resume with no
  duplicate samples, R2 artifact manifests
  (`inputs`, `logs`, `aggregate` Parquet, `sampled_trace`,
  `environment`, `assertions`), deterministic result digest, measured
  wall/CPU/memory/cost runtime within pinned budgets.
- Service: `packages/simulation/service.py` — run registry, status,
  cancellation, assertion evaluation against stored results/baselines.
- Celery workflow: `apps/workers/simulation_runner.py` —
  `lengeas.simulation.start`, `lengeas.simulation.run_shard`,
  `lengeas.simulation.aggregate`, `lengeas.simulation.cancel` on the
  `simulation` queue.
- API (`apps/api/app/simulation_api.py`):
  `POST /api/v1/studios/{studio_id}/games/{game_id}/simulations/runs`,
  `GET .../simulations/runs`, `GET .../runs/{spec_digest}`,
  `GET .../runs/{spec_digest}/result`,
  `POST .../runs/{spec_digest}/assertions`,
  `POST .../runs/{spec_digest}/cancel`, and
  `POST .../release-gate/evaluate`. Run reads/cancellation/assertions are
  scoped by studio and game; release-gate evaluation verifies the supplied
  result digest and artifact digests against the stored run and derives
  profiles, metrics, and runtime cost from that stored result.
- Mongo adapters: `packages/persistence/mongodb/simulation.py`
  (`simulation_runs`, `simulation_checkpoints`, `simulation_samples`).
- Terraform: `infrastructure/terraform/modules/simulation/` (disabled
  by default; dedicated `simulation` ECS capacity provider, immutable
  image digest, checkpoint recovery contract).

## Balance assertions

- `packages/domain/balance_assertions.py`: targets carry metric, cohort,
  percentile (`mean`, `p50`, `p90`, `p95`, `p99`, `min`, `max`, `sum`),
  optional dimension, min/max range, minimum sample size, severity
  (`blocking`, `warning`), optional digest-addressed baseline, and
  effect-size limit.
- Results include observed value, sample size, confidence interval,
  baseline digest, Cohen's d effect size, relative effect, approval
  comment, and publication-blocking state. Blocking failures block
  publication; warnings require an approval comment. An effect-size limit
  requires a digest-addressed baseline and fails closed when effect size
  cannot be computed; dimension sample sizes use the summary count.

## Seeded corpus

- `packages/simulation/corpus.py` + `tools/dev/phase11_corpus.py`:
  baseline across all profiles/metrics plus seeded defects
  (`progression-fast`, `progression-slow`, `profitable-loop`,
  `impossible-node`, `excessive-ad`, `weak-sink`, `overflow`,
  `purchase-duplication`) and exploits (`exchange-cycle`, `claim-loop`,
  `offline-abuse`). Reports are content-digested and optionally
  Ed25519-signed; checked-in report:
  `docs/evidence/phase-11/operations/corpus-report.json`.

## Experiments

- `packages/domain/experiments.py`: versioned HMAC-SHA256 secret store,
  weighted allocation, stable buckets, assignments persisted before
  exposure, eligibility snapshots, mutually exclusive layers,
  schema-declared variant fields, idempotent first-observation
  exposures, late-exposure flagging, guardrail evaluation with automatic
  stop, stop/close/decision state machine, owner-only decisions,
  sample-ratio chi-square/deviation checks, analysis plan/lift/
  recommendation, data-quality invalidation, rebucketing of unexposed
  assignments after key rotation.
- API (`apps/api/app/experiments_api.py`) under
  `/api/v1/studios/{studio_id}/games/{game_id}/experiments`; every route
  verifies experiment studio/game ownership, and stop uses the
  authenticated actor.
- Mongo adapters: `packages/persistence/mongodb/experiments.py`.
- Events: `experiment.created/started/assigned/exposed/guardrail_breached/stopped/closed/decided.v1`.

## Monetization

- Ads/offers (`packages/domain/monetization/ads.py`,
  `offers.py`): placements (rewarded/interstitial), consent and
  personalized-consent gates, frequency/session caps, minimum intervals,
  outcome state machine, single rewarded grant on completion, bounded
  offer targeting, localized prices, UTC windows, idempotent kill
  switches, and analytics projections without revenue prediction.
- Purchases/subscriptions (`packages/domain/monetization/purchases.py`):
  validated product catalog with provider product mappings, pending ->
  completed lifecycle keyed by idempotency scope and permanent provider
  transaction IDs, receipt verification contract with fixture store
  verifier, entitlement fulfillment and ledger grants only through the
  Phase 06 services, refund/chargeback revocation with compensation or
  recorded debt, subscription renewal/expiry, provider webhook
  idempotency, reconciliation, and case-bound audited support views.
- API (`apps/api/app/monetization_api.py`) and Mongo adapters
  (`packages/persistence/mongodb/monetization.py`). Placements, offers,
  and products carry studio ownership; studio and player routes verify
  game/player/studio ownership before mutation, and renewal, expiry,
  reconciliation, and support views are scoped to studio/game.
- Events: `monetization.ad_placement_created/killed/decided/outcome.v1`,
  `monetization.offer_created/killed/exposed.v1`,
  `monetization.purchase_pending/completed/refunded/chargeback.v1`,
  `monetization.subscription_renewed/expired.v1`.

## Release gate

- `packages/domain/release_gate.py`: requires repeated simulation digest
  match, all artifact kinds, all required profiles/metrics, cost within
  budget, passing balance assertions (or approved warnings), experiment
  compatibility/valid results, monetization safety (policies, kill
  switches, purchase reconciliation), and valid data quality. Findings
  are classified by category with stable codes.
- Publishing integration (`packages/domain/publishing.py`): when a
  release gate and evidence provider are configured, the `report` stage
  embeds the gate report in the signed release report; a blocked gate
  fails the stage with `release_gate_blocked:<code>` while preserving the
  report and channel pointer.

## Studio view models

- Python: `packages/domain/studio_views.py` — simulation run/artifact
  digests and cost, assertion report, experiment state machine/analysis,
  monetization catalog/bounds/kill-switch actions, release gate view,
  saved analytics query list.
- TypeScript: `apps/studio/src/phase11.ts` (exported from
  `apps/studio/src/index.ts`).

## Observability and operations

- Dashboards: `simulation`, `experiments`, `monetization` in
  `infrastructure/observability/dashboards/platform-services.json`.
- Alerts: `SimulationQueueBacklog`,
  `SimulationRunFailedOrBudgetExceeded`, `BalanceAssertionBlockedRelease`,
  `ExperimentGuardrailBreached`, `ExperimentSampleRatioMismatch`,
  `PurchaseReconciliationGap`, `MonetizationKillSwitchActivated` in
  `infrastructure/observability/alerts/platform-alerts.json`.
- Runbooks: `docs/runbooks/simulation-runs.md`,
  `docs/runbooks/balance-regression.md`,
  `docs/runbooks/experiment-integrity.md`,
  `docs/runbooks/monetization-incidents.md`.

## Stable error codes

`simulation_interrupted`, `simulation_budget_exceeded`,
`simulation_scope_required`, `simulation_run_not_found`,
`simulation_cancelled`, `checkpoint_*`, `assertion_*`,
`baseline_digest_mismatch`, `experiment_*` (including
`experiment_layer_conflict`, `experiment_assignment_required`,
`experiment_variant_mismatch`, `experiment_decision_requires_owner`,
`experiment_decision_invalid`), `ad_*`, `offer_*`, `product_*`,
`purchase_*`, `receipt_verification_failed`, `provider_transaction_conflict`,
`renewal_*`, `product_scope_mismatch`, `release_gate_*` (including
`release_gate_result_mismatch`, `release_gate_artifact_mismatch`,
`release_gate_profiles_mismatch`, `release_gate_metrics_mismatch`), and
`balance_*` (`assertion_baseline_required`, `effect_size_unavailable`).
