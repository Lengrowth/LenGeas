# LenGeas Python SDK

`lengeas_sdk` is the Python server SDK for the Phase 07 platform REST
contracts. It provides the typed REST client, Supabase token-provider
interface, idempotency helpers, retry classifier, opaque cursors, operation
polling, offline journal primitives, typed event envelopes, WebSocket protocol
base, telemetry hooks, and version negotiation. It never embeds game
definitions or authoritative rules.

`definition_v0_1.py` is generated from the canonical Draft 2020-12 schema
catalog for authoring and validation tooling. The authoritative runtime
validator is `packages.schemas.definition_validation`.

The catalog module `lengeas_sdk/catalog.py` is generated from
`packages/schemas/sdk/v1/sdk-catalog.json` by `task generate`; do not edit it
by hand. The package builds with `uv build packages/sdk-python` and is
exercised byte-for-byte against the other four SDKs by the conformance
harness in `tests/contract/sdk-conformance/`.
