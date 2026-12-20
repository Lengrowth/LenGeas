# LenGeas C# SDK

`LenGeas.Sdk` is the C# client SDK for the Phase 07 platform REST contracts.
It provides the typed REST client, Supabase token-provider interface,
idempotency helpers, retry classifier, opaque cursors, operation polling,
offline journal primitives, typed event envelopes, WebSocket protocol base,
telemetry hooks, and version negotiation. It never embeds game definitions or
authoritative rules.

`src/LenGeas.Sdk/Catalog.cs` is generated from
`packages/schemas/sdk/v1/sdk-catalog.json` by `task generate`; do not edit it
by hand. `LenGeas.Conformance` executes the language-neutral conformance
scenario from `tests/contract/sdk-conformance/scenarios.json` and prints a
parity JSON line; the hosted workflow runs it in the Phase 07 CI matrix.
