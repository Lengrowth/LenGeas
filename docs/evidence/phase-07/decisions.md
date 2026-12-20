# Phase 07 implementation decisions

- Progression node progress is stored in the `player_states` namespace
  document `progression.{graph_id}`; quest instances live in `quests` and
  achievement progress in `achievements`, all named core collections from
  `docs/07-data-and-persistence.md`. No new collection is introduced.
- Graph roots are explicit entry nodes; reachability for required nodes is
  computed forward from entries only, so publication rejects required nodes
  that no entry can reach.
- Unlock idempotency identity includes the actor, matching the Phase 06
  economy scope; the same key replaying a different node inside one graph is
  an idempotency conflict.
- Quest definition pinning stores the active definition digest at start;
  objective writes and claims under a different digest fail with
  `quest_definition_pin_conflict` rather than mutating in-flight instances.
- Quest claim rewards are granted through the injected Phase 06 economy
  granter with a derived idempotency key (`quest-claim:{quest}:{key}`), so
  the grant is atomic and replay-safe at the economy layer; the claim
  itself is claim-once by status.
- Hidden achievements are absent from projections until unlocked; the
  server never confirms their existence. Global achievements unlock in
  target games only through the approved cross-game delivery contract.
- Modifier registration rejects per-target policy mixing, duplicate
  modifier IDs, and ownership conflicts at build time; evaluation is
  ordered by priority descending then modifier ID ascending, and durations
  expire on logical time or a fired event type.
- One SDK catalog (`packages/schemas/sdk/v1/sdk-catalog.json`) is the single
  source for all five SDKs; `task generate` emits deterministic per-language
  catalogs, and the generated Python catalog is ruff-format-stable so
  generation is idempotent.
- SDK request bodies are canonical JSON (sorted keys, no whitespace) so the
  conformance server can fingerprint bytes across languages.
- The conformance scripted API derives the expected request sequence and the
  auth-challenge indexes from the scenario itself; runners never re-derive
  expectations, so all five SDKs are compared against one server-computed
  truth.
- The Python SDK lives under `packages/sdk-python/lengeas_sdk` (the parent
  directory name cannot be a Python package identifier), so strict mypy runs
  against a temporary mirror inside `task typecheck`.
- Local evidence uses deterministic in-memory adapters and the local SDK
  toolchains; the C# SDK was compiled and verified with a temporary
  portable .NET SDK kept outside the repository and not installed
  system-wide. The hosted matrix is the authoritative evidence for Kotlin
  and Swift, and external tooling is disclosed in blockers rather than
  represented as completed.
