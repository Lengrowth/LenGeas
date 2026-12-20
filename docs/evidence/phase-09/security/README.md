# Phase 09 security evidence

The Phase 09 security suite covers: a stolen device key cannot sync
(journal entries signed with a different secret fail
`device_signature_invalid`); an altered result digest is rejected and
the disputed value is quarantined with a support reference; quarantine
resolution requires a non-empty audited reason; offline clock rollback
credits zero and reports the shift; a definition cap above the 30-day
platform cap is rejected as invalid input; and quarantine listing is
scoped to the requesting player with no cross-player disclosure.

The integration suite additionally proves that concurrent divergent
syncs converge on exactly one state digest, duplicate commits after
simulated network loss return byte-identical responses, repeated
rejections escalate into recorded fraud signals, and stale device
sequences fail closed.

Observed local result: `task test:security -- phase09` passed 5 tests
and `task test:integration -- phase09` passed 4 tests. No unresolved
high-severity defect was found in the exercised local cases. Live
Atlas/Valkey failovers, the full 10,000-device scale run, and
production composition were not run locally and remain disclosed
risks; this report does not claim those checks passed.
