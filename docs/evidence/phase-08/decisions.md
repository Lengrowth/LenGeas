# Phase 08 implementation decisions

- Definition versions are immutable once created: the registry stores
  every version and enforces the full state machine; publishing never
  edits a version, only transitions status before `published`.
- The channel pointer only accepts `published` targets; rollback moves
  the pointer and never a version. `registry.channel_pointed.v1` events
  carry the previous and new version.
- Publishing stages are content-addressed: each stage input digest chains
  the bundle digest with prior succeeded stage digests, so `resume`
  re-runs only the failed stage. Failed operations preserve the signed
  report, stage list, and failure code.
- The soak window applies only to non-emergency operations; emergency
  releases still require the repository owner's human approval, which
  expires after the configured window. AI agents cannot approve by
  actor-kind enforcement, not policy text.
- Module releases are keyed by (module_id, version) with immutable
  signature and digest; revocation is terminal and reason-required, and
  the pipeline validate stage resolves exact locks before anything is
  staged.
- Remote config enforces a closed field allowlist declared by
  `FieldRule`s wired from schema metadata; every override carries owner,
  reason, approver, cohort, and window, and the audit event stores the
  value for reconstruction.
- LiveOps overlap checking rejects same-name window collisions before
  creation; end behaviors are applied by `close_due` and kills are
  idempotent and terminal.
- Assets never enter MongoDB: metadata lives in the domain service and
  binaries in content-addressed quarantine/approved stores whose keys
  follow `<studio>/<game>/<type>/<digest>`. The R2 adapter signs
  requests with in-process SigV4; credentials arrive only as secret
  names.
- Localization validation is structural ICU MessageFormat 2 checking
  (argument names, function names, plural/select `other` branches,
  brace balance) plus deterministic catalog digests; full ICU rendering
  belongs to the runtime and Studio preview.
- Local evidence uses deterministic in-memory adapters and injected
  scanners; external Mongo, ClamAV, broker, and object-store checks are
  disclosed in blockers rather than represented as completed.
