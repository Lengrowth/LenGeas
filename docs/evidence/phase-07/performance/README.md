# Phase 07 performance evidence

`tests/performance/phase07/test_progression_bounds.py` bounds the pure
domain operations: 2,000-node graph build and projection, a 2,000-node
unlock chain, a 5,000-event quest projector rebuild, a 5,000-event
achievement backfill replay, a 5,000-event progression projector rebuild,
and a 1,000-modifier deterministic evaluation. All completed under the
declared local bounds (5 s per operation class, 2 s projection).

The SDK conformance harness fingerprints every request byte; the local
parity report `local-parity.json` records Python, TypeScript, and C#
passing the identical 16-request scenario with zero mismatches (C# through
a temporary portable .NET SDK), and Kotlin and Swift as
toolchain-unavailable locally. The hosted workflow
`.github/workflows/phase-07-qualification.yml` runs the domain suites, the
five-language conformance matrix, packaging, and clean-install checks on
GitHub-hosted toolchains; its result is recorded in
`hosted-qualification.json`. Raw request bodies beyond the fingerprint log
are not retained.
