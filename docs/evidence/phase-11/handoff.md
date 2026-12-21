# Phase 11 handoff

## Review status

Phase 11 is `in_review`. No owner acceptance is recorded. All eight
Phase 11 tasks are implemented with unit, property, contract,
integration, e2e, security, performance, and determinism suites, plus
the signed defect corpus report and release-gate publishing scenarios.
An independent review completed on 2026-12-21 and its findings were
resolved; the review recommendation is `ready_for_owner_approval` once
the repository owner records acceptance of the prior phases (Phase 10
in particular) and then Phase 11. Phases 06 through 10 acceptance
remains outstanding and must not be assumed. The entry caveat (Phase 10
was `in_review` when implementation started) is recorded in
`blockers.md`.

## What is operational

- `packages/domain/simulation_spec.py` + `packages/simulation/`:
  pinned content-addressed specifications, eleven synthetic profiles,
  35 required metrics, deterministic visible-state strategies, PCG64
  sample execution, per-cohort/overall aggregation, checkpointed
  Spot-safe resume without duplicate samples, R2 artifact manifests
  (inputs, logs, aggregate Parquet, sampled trace, environment,
  assertions), deterministic result digests, runtime/cost reporting,
  run registry/cancellation/assertion evaluation, and the seeded
  balance/exploit corpus with Ed25519-signed reports.
- `apps/workers/simulation_runner.py` + task catalog + canonical Celery
  app: `lengeas.simulation.start`, `run_shard`, `aggregate`, `cancel`
  on the `simulation` queue.
- `infrastructure/terraform/modules/simulation/`: disabled-by-default
  dedicated simulation ECS capacity-provider/task/service contract with
  immutable image digest and checkpoint recovery boundary.
- `packages/domain/balance_assertions.py`: ranges, cohorts, percentiles,
  dimensions, sample sizes, severities, confidence intervals, baseline
  digest binding, Cohen's d/relative effect sizes, approval comments,
  publication blocking, and canonical report digests.
- `packages/domain/experiments.py` + `apps/api/app/experiments_api.py` +
  `packages/persistence/mongodb/experiments.py`: versioned HMAC-SHA256
  assignment, weighted variants, mutually exclusive layers, eligibility
  snapshots, assignment-before-exposure, idempotent first exposure,
  late-exposure detection, guardrail auto-stop, stop/close/owner
  decision state machine, sample-ratio checks, analysis/lift, key
  rotation/rebucketing.
- `packages/domain/monetization/` + `apps/api/app/monetization_api.py` +
  `packages/persistence/mongodb/monetization.py`: ad placements
  (rewarded/interstitial), consent/caps/interval gates, outcome state
  machine, single rewarded grant, bounded offers with localized prices,
  idempotent kill switches, analytics projections; product catalog,
  pending/complete purchases with receipt verification and provider
  transaction idempotency, entitlement/ledger-only fulfillment,
  refund/chargeback compensation or debt, subscription renewal/expiry,
  webhook idempotency, reconciliation, case-bound audited support views.
- `packages/domain/release_gate.py` + publishing integration: release
  report requires simulation reproducibility/artifacts/profiles/metrics/
  cost, balance assertions, experiment compatibility/valid results,
  monetization safety/reconciliation, and data quality; blocked releases
  preserve the report and channel pointer and resume after repair.
- Studio view models: `packages/domain/studio_views.py` and
  `apps/studio/src/phase11.ts`.
- Observability: simulation/experiments/monetization dashboards and
  alerts; runbooks `simulation-runs.md`, `balance-regression.md`,
  `experiment-integrity.md`, `monetization-incidents.md`; reference
  `docs/reference/simulation-experiments-monetization-v1.md`.

## Public interfaces and versions

- Simulation API base: `/api/v1/studios/{studio_id}/games/{game_id}/simulations`
  (`POST /runs`, `GET /runs`, `GET /runs/{spec_digest}`,
  `GET /runs/{spec_digest}/result`, `POST /runs/{spec_digest}/assertions`,
  `POST /runs/{spec_digest}/cancel`) and
  `POST /api/v1/studios/{studio_id}/games/{game_id}/release-gate/evaluate`.
- Experiment API base:
  `/api/v1/studios/{studio_id}/games/{game_id}/experiments`.
- Monetization API: studio catalog/kill/reconcile/support routes under
  `/api/v1/studios/{studio_id}/games/{game_id}/monetization/...` and
  player ad/offer/purchase routes under
  `/api/v1/games/{game_id}/players/{player_id}/...`.
- Artifact layout: `<studio_id>/<game_id>/<artifact_type>/<digest>`;
  corpus report digest and Ed25519 public key/signature recorded in
  `docs/evidence/phase-11/operations/corpus-report.json`.
- Event catalog domains added: `experiment`, `monetization`; analytics
  mappings added for experiment exposure, offer exposure, and purchase
  completion.

## Migrations and rollback boundary

No database migration was applied in this phase. New Mongo collections
(`simulation_runs`, `simulation_checkpoints`, `simulation_samples`,
`experiments`, `experiment_assignments`, `experiment_exposures`,
`experiment_outcomes`, `product_catalog`, `ad_placements`,
`ad_decisions`, `ad_outcomes`, `offers`, `offer_exposures`,
`purchase_records`, `subscription_renewals`, `purchase_audit`) are
created through `ensure_indexes` in the deployment step. Rollback
boundary: additive domains/APIs; disabling the simulation Celery
routing/worker and kill switches stops new work without mutating
durable history.

## Feature flags and their required state

- Simulation Terraform stays behind `var.enabled = false` until the
  ADR-0011 production activation gate.
- Simulation workers fail closed until `configure_simulation` wiring
  runs; release-gate publishing fails closed when a gate is configured
  without an evidence provider.
- Provider credentials and R2/Mongo secrets are referenced by secret
  name only (`MONGODB_URI`, `MONGODB_DATABASE`, `CELERY_BROKER_URL`,
  `R2_ACCOUNT_ID`, `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY`,
  `R2_BUCKET`, Apple/Google store credentials).

## Dashboards, alerts, and runbooks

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

## Known medium/low risks (owner: repository owner)

1. Simulation ECS capacity, Spot termination, and live provider outage
   drills require the ADR-0011 production activation gate.
2. Live Apple/Google sandbox receipt verification requires provider
   credentials; fixture store verifier and existing adapters carry the
   local evidence.
3. MongoDB transaction boundaries for the new adapters were not
   exercised locally; adapter contracts use fake async collections and
   the experiment/monetization services remain in-memory, so production
   composition must wire the durable repositories and validate Mongo
   transactions before activation.
4. The corpus report signing key is ephemeral per generation; the
   checked-in public key verifies the checked-in report, and production
   key custody should use an owner-managed signing key.
5. Dashboard/alert definitions apply only with the production
   observability stack.
6. `NetworkBehavior.packet_loss_ratio` and `PaymentBehavior` refund/
   chargeback probabilities are pinned in the specification digest and
   API but are not yet modeled in the local synthetic trajectory; live
   provider/network fault drills remain activation work.
7. Hosted qualification was re-dispatched on the current review commit
   and passed (run 50779876058 on b142ec6); the earlier successful run
   50728003143 on e44605f is preserved in
   `performance/hosted-qualification.json`. Local review verification and
   the hosted qualification both pass on the review commit.

## Credentials or external setup the next phase needs

Secret names only: `MONGODB_URI`, `MONGODB_DATABASE`,
`CELERY_BROKER_URL`, `R2_ACCOUNT_ID`, `R2_ACCESS_KEY_ID`,
`R2_SECRET_ACCESS_KEY`, `R2_BUCKET`, `ANALYTICS_PSEUDONYM_SECRET`,
`R2_ANALYTICS_BUCKET`, `R2_SQL_ACCESS_KEY_ID`,
`R2_SQL_SECRET_ACCESS_KEY`, `R2_SQL_ENDPOINT`, plus Apple App Store
Server API and Google Play service-account credentials and existing
Supabase/Resend/SNS/VAPID provider credentials.

## Exact first command for Phase 12

`task generate`

## Prohibited assumptions

Do not assume Phase 06, 07, 08, 09, or 10 acceptance, live simulation
ECS capacity, live store sandboxes, MongoDB/Docker operation on the
workstation, or provider credentials. Experiment decisions and
publication approvals are owner-recorded; agents cannot record them.
Simulation results are content-addressed and must never be recomputed
under a different seed set without a new pinned specification.
