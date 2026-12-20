# Phase 07 blockers and open risks

## Implementation blockers

None identified in the local domain, adapter-contract, API-boundary, SDK
parity, or gate checks. Phase status remains `in_review`; no owner
acceptance is recorded. Phase 06 was also still `in_review` when Phase 07
work began at the repository owner's direction; its implementation,
evidence, and hosted qualification were complete and only owner
acceptance remains outstanding there as well.

## Unavailable qualification and infrastructure

- **C#, Kotlin, and Swift toolchains:** no .NET SDK, Gradle, or Swift
  compiler is installed on this workstation. Those three SDKs were compiled
  and conformance-tested only by the hosted matrix in
  `.github/workflows/phase-07-qualification.yml`; local parity covers
  Python and TypeScript byte-for-byte.
- **Mongo transaction integration:** Docker and `mongosh` are not installed
  and `MONGODB_URI` is absent, so `MongoProgressionRepository` index and
  transaction behavior was not exercised locally. Quest and achievement
  instance uniqueness, idempotency replays, and races were verified against
  the in-memory adapters instead.
- **Private registry publish:** no npm/PyPI/NuGet/Maven registry
  credentials are configured (the GitHub token lacks package-write scope).
  Packages were built, hashed, and clean-install verified; the actual
  publish is an owner-configured deployment step recorded in the handoff.
- **Production router composition:** the Phase 07 router requires the
  trusted Phase 03 identity provider, published-definition providers, the
  server-side requirement evaluator, and the active definition digest
  provider from production composition. No production deployment exists to
  exercise that wiring yet.
- **Broker-driven quest counters:** event delivery flows through the Phase
  10 outbox/broker; quest subscriptions were exercised with direct ordered
  events.
