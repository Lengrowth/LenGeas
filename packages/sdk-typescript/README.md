# LenGeas TypeScript SDK

`@lengeas/sdk-typescript` is the TypeScript client SDK for the Phase 07
platform REST contracts. It provides the typed REST client, Supabase
token-provider interface, idempotency helpers, retry classifier, opaque
cursors, operation polling, offline journal primitives, typed event
envelopes, WebSocket protocol base, telemetry hooks, and version negotiation.
It never embeds game definitions or authoritative rules.

`src/catalog.ts` is generated from `packages/schemas/sdk/v1/sdk-catalog.json`
by `task generate`; do not edit it by hand. `src/definition-v0_1.ts` contains
the generated v0.1 definition shapes and schema validators.

Sources use explicit `.ts` import extensions so the conformance runners can
execute them directly with `node --experimental-strip-types`. Release builds
rewrite the extensions and emit JavaScript with declarations through
`tools/dev/sdk_release.py`; the conformance harness in
`tests/contract/sdk-conformance/` runs the same neutral scenario through all
five SDKs.
