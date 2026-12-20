# Phase 08 security evidence

The Phase 08 security suite covers: AI agents can author but never
approve (approval is rejected with `approval_not_human` by actor kind);
frozen drafts reject mutation even for the owner; published versions
reject every transition with `definition_version_immutable`; remote
configuration rejects prohibited fields (ledger semantics, formula
operators, item ownership, entitlement, and the rest of the
non-mutable set) by code; numeric bounds reject even the owner's
out-of-range values; revoked module releases cannot be re-published;
cross-studio and cross-game reads fail closed; and asset uploads reject
executables, scripts, archives, active-content SVG, digest spoofing,
size spoofing, and filename traversal at the upload boundary.

The integration suite additionally proves that racing publishers end on
exactly one channel version, every pipeline stage failure is recorded
with its code and preserved artifacts, resume never re-runs succeeded
content-addressed stages, and the full publishing audit stream
reconstructs stage, approval, and canary history.

Observed local result: `task test:security -- phase08` passed 8 tests and
`task test:integration -- phase08` passed 4 tests. No unresolved
high-severity defect was found in the exercised local cases. Live
ClamAV, object storage, broker, and production composition were not run
locally and remain disclosed risks; this report does not claim those
checks passed.
