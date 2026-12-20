# LenGeas Kotlin SDK

`dev.lengeas.sdk` is the Kotlin client SDK for the Phase 07 platform REST
contracts. It provides the typed REST client, Supabase token-provider
interface, idempotency helpers, retry classifier, opaque cursors, operation
polling, offline journal primitives, typed event envelopes, WebSocket
protocol base, telemetry hooks, and version negotiation. It never embeds game
definitions or authoritative rules.

`src/main/kotlin/dev/lengeas/sdk/Catalog.kt` is generated from
`packages/schemas/sdk/v1/sdk-catalog.json` by `task generate`; do not edit it
by hand. The conformance entry point is
`dev.lengeas.sdk.conformance.MainKt`; run it with the Gradle `conformanceRun`
task. The hosted workflow runs the same neutral scenario through all five
SDKs.
