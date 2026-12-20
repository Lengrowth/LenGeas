# Phase 07 operational evidence

Progression, quest, and achievement writes carry optimistic namespace
versions, idempotency receipts, and outbox events
(`progression.node_unlocked.v1`, `progression.node_completed.v1`,
`quest.*`, `achievement.*`). `MongoProgressionRepository.ensure_indexes`
creates the unique quest-instance, achievement-progress, idempotency, and
receipt indexes and must run through the repository migration process
before traffic is enabled. Operational response steps for stuck quests,
pinned-digest conflicts, hidden achievements, cross-game grants, and
modifier disputes are in `docs/runbooks/progression-support.md`.

The local workstation has no Docker, `MONGODB_URI`, Gradle, or Swift
toolchain. Consequently the Mongo index/transaction drill and the
Kotlin/Swift builds could not run locally; the C# SDK was verified with a
temporary portable .NET SDK and the hosted matrix is the operative
evidence for the Kotlin and Swift lanes.
