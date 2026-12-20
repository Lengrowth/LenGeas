# Phase 09 operational evidence

Checkpoint index creation is exposed by `MongoSaveRepository.ensure_indexes`
for the documented `saves` and `save_migrations` collections plus the
player-profile current pointer; it must run through the repository
migration process before traffic. Sync commits record accepted
sequences, rejected action codes, quarantine and support references,
and server times; quarantines hold disputed value pending an audited,
terminal resolution. The migration CLI validates golden fixtures and
prints the every-version matrix on demand.

Operational response steps are in `docs/runbooks/save-sync-support.md`.

The local workstation has no Docker, `MONGODB_URI`, or broker
credentials. Consequently the Mongo index/transaction drill, the
Atlas/Valkey failover drills, and the production composition were not
run locally; they remain explicit Phase 09 risks.
