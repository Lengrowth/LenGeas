# Phase 09 implementation decisions

- Checkpoints are immutable and content-addressed; the only mutable
  state is the current pointer, and every transition validates against
  the prior checkpoint (optimistic pointer discipline).
- Device sequence staleness compares against the last accepted journal
  sequence for that (player, device) pair, not the state version —
  devices sync independently of the shared state version.
- Value domains always replay actions; the sync engine has no
  snapshot-winner code path at all, making the forbidden policy
  unimplementable rather than merely discouraged.
- Divergence between the server replay digest and the client's recorded
  result digest is a quarantine condition, never a grant; disputed
  value is held with a support reference until an audited resolution.
- Offline aggregation must equal bounded tick execution under the
  declared rounding rule; the evaluator proves the identity by time
  decomposition (`carry`) or rejects the definition
  (`floor_per_tick` mismatch). No silent rounding drift is possible.
- The 30-day platform cap is absolute; definitions may lower it and any
  higher declaration is invalid rather than clamped.
- Migration steps are adjacent, pure, noted, and duplicate-rejected;
  the CLI validates golden before/after/digest fixtures and reruns for
  every supported version, and the matrix proves v1 and v2 converge on
  identical final digests.
- Quarantine references and support references are full UUIDv7 values;
  time-prefix collisions observed with truncated IDs led to rejecting
  truncation for any identity used as a storage key.
- Local evidence uses deterministic in-memory adapters; external Mongo,
  broker, failover, and scale drills are disclosed in blockers rather
  than represented as completed.
