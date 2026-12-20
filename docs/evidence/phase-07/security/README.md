# Phase 07 security evidence

The Phase 07 security suite covers unauthenticated fail-closed routes,
cross-tenant (cross-game) read denial through the Phase 03 policy service,
hidden-achievement non-disclosure before unlock, server-side requirement
gating that client request fields cannot bypass (unknown request fields are
rejected and requirement results are never accepted from clients), and
fail-closed unknown graph and quest identifiers.

The concurrency suite additionally proves that once-only progression nodes,
quest claims, and one-time achievements grant exactly once under parallel
duplicate requests, that idempotency-key replays are byte-identical, and
that cross-game achievement grants only succeed through the approved
contract path with delivery-limit and payload allowlist enforcement.

Observed local result: `task test:security -- phase07` passed 5 tests and
the integration atomicity suite passed 4 tests. No unresolved
high-severity defect was found in the exercised local cases. Production
principal composition, Mongo transaction races, broker-driven counters, and
external penetration testing were not run locally and remain disclosed
risks; this report does not claim those checks passed.
