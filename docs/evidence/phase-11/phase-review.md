# Phase 11 Review

- Phase document: `docs/phases/11-simulation-experiments-monetization.md`
- Candidate commit: review fixes committed on `main`; see `manifest.json` `final_commit`
- Manifest digest: `a2a2608dbe01b94d1ed3a1806ca78774254d1fa577aa99966fa2a2abc7c7ac17` (SHA-256 of the LF-normalized refreshed `manifest.json`)
- Reviewer: independent review agent; all responsibility roles are held by the repository owner
- Review UTC: 2026-12-21T04:50:00Z

## Prerequisites

- [ ] Prior phase is accepted. Phase 10 (and Phases 06-09) remain `in_review`; the repository owner must record Phase 10 acceptance before accepting Phase 11.
- [x] Required reading and ADRs exist at recorded digests; Phase 11 contracts and ADR-0011 are present.
- [x] Every task is `in_review` with valid evidence (`task phase:gate PHASE=11`).
- [x] Requirement/task/artifact/evidence links resolve; traceability, requirements, docs links, and evidence manifest verified.

## Verification

- [x] Bootstrap/generation checks: `task generate`, `task format`, `task lint`, `task typecheck` pass; hosted qualification run 50728003143 passed bootstrap/generate on pre-review commit `e44605f`. A clean-clone bootstrap was not re-run from the workstation.
- [x] `task verify` passes the non-dependency checks and all local suites; local `test:integration` and `test:e2e` fail closed only because Docker and `LENGEAS_E2E_*` are unavailable on the workstation (documented blockers). Hosted qualification run 50728003143 passed `task verify` with the Compose stack on pre-review commit `e44605f`; review corrections were verified locally on the review commit and the hosted workflow was not re-dispatched.
- [x] `task phase:gate PHASE=11` passes after evidence refresh.
- [x] Phase 11 suites pass: 93 tests across unit, property, contract, integration, e2e, security, performance, and determinism; combined line coverage 88.42%.
- [x] Security/privacy negative cases pass, including cross-studio/game/player scope, owner-only decisions, consent/caps, purchase conflicts, webhook replay, support case access, and release-gate fail-closed checks.
- [x] Rollback/failure scenarios pass: interrupted checkpoint recovery, provider outage, refund/chargeback/debt, blocked publishing report preservation, and resume after evidence repair.
- [x] Documentation, OpenAPI/schemas, generated outputs, dashboards, alerts, and runbooks match behavior after review corrections; signed corpus report verifies; simulation/MSK Terraform modules validate.
- [x] No TODO/FIXME/placeholder/mandatory skip exists in the Phase 11 tree; the Mongo simulation sync placeholder was replaced with a real async bridge and worker wiring.
- [x] No first-party game or out-of-phase feature exists.

## Findings

| ID | Severity | Owner | Evidence | Resolution |
| --- | --- | --- | --- | --- |
| P11-R01 | High | security_owner | Experiment mutation/action routes verified only studio path, not experiment studio/game; cross-tenant experiment operations by ID were possible (`experiments_api.py`). | Added `experiment_in_scope` ownership checks on every experiment route, authenticated stop actor, and cross-scope regression tests. |
| P11-R02 | High | platform_owner | Simulation cancel ignored `game_id`; release-gate API trusted client-supplied result/artifact/profile/metric/cost evidence (`simulation_api.py`). | Cancel now enforces run scope; release-gate evaluation verifies result/artifact/profile/metric fields against the stored run and derives cost from stored runtime; regression tests added. |
| P11-R03 | High | security_owner | Monetization routes ignored game/player/studio scope on renew, expiry, reconciliation, support, purchase completion, ad/offer player routes; kill switches mutated before scope check; placements/offers/products lacked studio ownership. | Added scoped service filters and API checks, studio ownership fields, ownership-before-mutation kill checks, scoped reconciliation/support/expiry/renewal, and cross-scope security tests. |
| P11-R04 | High | simulation_owner | Balance targets with only `effect_size_limit` could pass without a baseline or computed effect; dimension sample size used cohort count instead of summary count. | Require digest-addressed baseline for effect-size limits, fail closed with `effect_size_unavailable`, use summary count for sample size, and add regression tests. |
| P11-R05 | High | platform_owner | Simulation result cache and run registry were keyed only by spec digest, returning another studio/game's cached result and artifact keys for the same specification. | Scoped `ResultCache`, runner results, and `SimulationService` registry/API lookups per studio/game; regression tests cover cross-scope isolation. |
| P11-R06 | Medium | economy_owner | Ad frequency/session caps double-counted `shown` plus `completed`/`clicked` records for the same decision. | Count unique decision impressions at first qualifying outcome; regression test covers completion and daily cap behavior. |
| P11-R07 | Medium | economy_owner | Duplicate provider transactions could complete two purchases or reuse an idempotency key with a new transaction; webhook accepted before validation; expiry events suppressed after renewal. | Added provider-transaction conflict checks, webhook prevalidation/idempotency handling, expiry notification reset on renewal, and regression tests. |
| P11-R08 | Medium | security_owner | Experiment decision actor-kind defaulted unknown actors to `account`; rebucketing allowed non-running experiments; post-stop exposures were not late. | Unknown actors can no longer record owner decisions; rebucket requires running status; post-stop exposures are flagged late; tests added. |
| P11-R09 | Medium | studio_owner | `simulation_run_view(..., include_aggregate=True)` returned no aggregate because `manifest()` was preferred over `as_dict()`. | View helper now prefers `as_dict()`; regression test asserts aggregate, trace, and cached fields. |
| P11-R10 | Medium | platform_owner | Mongo simulation adapter sync `load`/`save` raised a placeholder error; worker did not await async run-store saves or call cancellation hooks; Phase 11 adapters had no tests despite qualification claims. | Added sync/async bridge for Mongo simulation store, worker awaitable resolution and cancellation hook, adapter contract tests over fake async collections, and corrected evidence docs about real Mongo/hosted coverage. |
| P11-R11 | Low | documentation_owner | Evidence and task docs stated 34 required metrics while the catalog has 35. | Corrected all Phase 11 evidence references to 35 metrics and documented review behavior changes in reference/handoff/decisions. |
| P11-R12 | Low | platform_owner | Hosted qualification evidence predates review fixes; local workstation cannot run Docker/E2E dependency-gated suites. | Recorded review commit local verification and stale hosted-qualification caveat in blockers/handoff/commands; owner should re-dispatch qualification before activation. |

Open medium/low risks remaining (owner: repository owner): prior-phase acceptance (Phase 10 and earlier) is not yet recorded; real Mongo transactions for the new collections and production wiring of experiment/monetization adapters remain activation work; simulation ECS/live store sandboxes/observability remain under ADR-0011; `packet_loss_ratio` and payment refund/chargeback probabilities are pinned but not modeled in local trajectories; corpus report signing key is ephemeral; hosted qualification was not re-dispatched after review fixes.

## Decision

`ready_for_owner_approval` — no open critical, high, or mandatory finding remains. The independent review fixed all findings on `main`, re-verified the Phase 11 suites (93 passed, 88.42% line coverage), regenerated the evidence manifest and test/coverage artifacts, and confirmed `task evidence PHASE=11` and `task phase:gate PHASE=11`. The repository owner must record acceptance of the prior phases (Phase 10 in particular) and then explicitly record Phase 11 as `accepted`; this review agent does not record acceptance. Acceptance authorizes only Phase 12.

Post-review evidence refresh (2026-12-21): hosted qualification was re-dispatched on review commit `b142ec6` as run 50779876058 and both jobs passed; the historical run 50728003143 remains recorded in `performance/hosted-qualification.json`. No review finding or recommendation changed, and owner acceptance remains unrecorded.
