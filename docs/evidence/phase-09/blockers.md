# Phase 09 blockers and open risks

## Implementation blockers

None identified in the local domain, adapter-contract, API-boundary,
sync, or gate checks. Phase status remains `in_review`; no owner
acceptance is recorded. Phases 06, 07, and 08 acceptance also remain
outstanding and must not be assumed.

## Unavailable qualification and infrastructure

- **Mongo checkpoint transactions:** Docker and `mongosh` are not
  installed and `MONGODB_URI` is absent, so `MongoSaveRepository`
  index and transaction behavior was not exercised locally. In-memory
  adapters carried all functional suites.
- **Atlas/Valkey failover drills:** hosted infrastructure with
  production-shaped Mongo and broker deployments is required for the
  literal failover drills; the local chaos suite covers concurrency,
  retry-after-loss, and rejection escalation on deterministic adapters.
- **10,000-device scale run:** the concurrent divergent sync suite
  proves single-digest convergence on in-memory adapters; the full
  scale run belongs on hosted performance infrastructure.
- **Production composition:** the sync router must be wired to durable
  repositories, the Phase 05 runtime action applier, real device key
  management, and the timer catch-up interface before traffic.
- **Cross-SDK journal parity:** the signed journal contract and
  reference implementation are complete; extending the Phase 07
  conformance harness with full journal byte parity across the five
  SDKs is a later hardening pass.
