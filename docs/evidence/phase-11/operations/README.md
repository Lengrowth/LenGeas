# Phase 11 operational evidence

Index creation is exposed by `ensure_indexes` on the new Mongo adapters:
`MongoSimulationCheckpointStore` (`simulation_runs`,
`simulation_checkpoints`, `simulation_samples`),
`MongoExperimentRepository` (`experiments`, `experiment_assignments`,
`experiment_exposures`, `experiment_outcomes`), and
`MongoMonetizationRepository` (`product_catalog`, `ad_placements`,
`ad_decisions`, `ad_outcomes`, `offers`, `offer_exposures`,
`purchase_records`, `subscription_renewals`, `purchase_audit`). They must
run through the repository migration process before traffic. Adapter
index, serialization, and simulation worker-wiring contracts are covered
by unit tests with fake async collections; real Mongo transaction
behavior for these collections remains a production activation item.
The experiment and monetization services in this phase use in-memory
repositories, so production composition must wire the durable adapters
before activation.

Operational runbooks added in this phase:

- `docs/runbooks/simulation-runs.md` — simulation queue, checkpoint
  resume, budget/assertion failures, cancellation
- `docs/runbooks/balance-regression.md` — digest mismatch, budget,
  assertion blocks, seeded corpus, release gate
- `docs/runbooks/experiment-integrity.md` — guardrails, SRM, late
  exposure, key rotation/rebucketing, owner decisions
- `docs/runbooks/monetization-incidents.md` — kill switches, provider
  outage, refund/chargeback/debt, subscription expiry/renewal,
  reconciliation, support views

The signed balance/exploit corpus report is checked in at
`docs/evidence/phase-11/operations/corpus-report.json` and verifies with
`uv run --frozen python tools/dev/phase11_corpus.py verify`.

Dashboards (`simulation`, `experiments`, `monetization`) and alerts are
checked in under `infrastructure/observability/` and applied by the
production observability composition. Replay/operation commands:
simulation Celery tasks on the `simulation` queue
(`lengeas.simulation.start`, `run_shard`, `aggregate`, `cancel`), the
corpus CLI, and the release-gate evaluation API.
