# Phase 11 blockers and open risks

## Entry-gate caveat

Phase 11's documented entry is "Phase 10 is accepted". Phase 10 is
implemented, tested, and hosted-qualified (runs 50687669885 and
50689219531) but remains `in_review` because only the repository owner
records acceptance; the same holds for phases 06 through 10. Per the
orchestrator's assignment this phase implements without assuming any
prior acceptance and without recording any. The exit reviewer must
confirm Phase 10 acceptance before accepting Phase 11.

## Implementation blockers

None identified in the local specification, reproducibility, runner,
assertion, experiment, monetization, corpus, release-gate, or API
checks. Phase status remains `in_review` as tasks complete; no owner
acceptance is recorded.

## Unavailable qualification and infrastructure

- **Simulation ECS capacity:** headless simulation runs on the dedicated
  ECS capacity provider, which is inactive under ADR-0011; local
  evidence uses the in-process deterministic runtime and in-memory
  artifact/checkpoint stores. The Terraform module is validate-clean and
  disabled by default; the hosted qualification validates it and runs
  the full regression battery on the Compose dependency stack.
- **Live store sandboxes:** Apple App Store Server API and Google Play
  sandbox receipt verification remain unavailable locally (the Phase 06
  pattern continues); fixture provider contracts carry
  purchase/subscription tests and the hosted qualification runs the
  Compose stack.
- **MongoDB transactions:** the workstation has no MongoDB/Docker; the
  Mongo simulation/experiment/monetization adapters expose documented
  collections and `ensure_indexes`. Adapter index, serialization, and
  worker-wiring contracts are covered by unit tests with fake async
  collections; real MongoDB transaction behavior for these new
  collections was not exercised locally and has no Phase 11-specific
  Mongo integration test. Functional suites use the in-memory adapters.
  Production composition must inject durable repositories and validate
  the new collections against Mongo before activation.
- **Hosted qualification:** the phase-11 qualification workflow was
  re-dispatched on the current review commit and passed (run 50779876058
  on commit b142ec6); both the simulation-domain and full-regression jobs
  passed with the Compose dependency stack, Terraform validation, and the
  Phase 11 evidence + phase gate. The earlier successful run 50728003143
  on commit e44605f is preserved under `historical_runs` in
  `performance/hosted-qualification.json`. Live production simulation
  ECS capacity and provider sandboxes remain unavailable under ADR-0011.
- **Grafana/Prometheus live dashboards:** the simulation, experiment,
  and monetization dashboard and alert definitions are checked in as
  JSON and apply only with the production observability stack under the
  ADR-0011 gate.
