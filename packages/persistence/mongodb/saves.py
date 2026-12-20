"""MongoDB save checkpoints, migrations metadata, and quarantine records."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from packages.domain.saves import SaveEnvelope, SaveError, canonical_state_digest


class MongoSaveRepository:
    """Immutable checkpoints in `saves`, current pointers in the profile doc."""

    def __init__(self, database: Any) -> None:
        self.database = database
        self.saves = database.saves
        self.save_migrations = database.save_migrations
        self.profiles = database.player_profiles

    async def ensure_indexes(self) -> None:
        await self.saves.create_index("checkpoint_id", unique=True, name="uq_save_checkpoint")
        await self.saves.create_index(
            [("studio_id", 1), ("game_id", 1), ("player_id", 1), ("created_at", -1)],
            name="save_player_time",
        )
        await self.save_migrations.create_index(
            [("studio_id", 1), ("game_id", 1), ("save_schema_version", 1)],
            unique=True,
            name="uq_migration_metadata",
        )

    async def commit_checkpoint(
        self,
        envelope: SaveEnvelope,
        *,
        prior_checkpoint_id: str | None,
    ) -> dict[str, Any]:
        from packages.domain.ids import new_uuid7

        digest = canonical_state_digest(envelope.state)
        checkpoint_id = new_uuid7()
        now = datetime.now(UTC)
        document = {
            "checkpoint_id": checkpoint_id,
            "studio_id": envelope.studio_id,
            "game_id": envelope.game_id,
            "player_id": envelope.player_id,
            "device_id": envelope.device_id,
            "game_version": envelope.game_version,
            "definition_digest": envelope.definition_digest,
            "engine_version": envelope.engine_version,
            "save_schema_version": envelope.save_schema_version,
            "module_state_versions": dict(envelope.module_state_versions),
            "state_version": envelope.state_version,
            "state": dict(envelope.state),
            "state_digest": digest,
            "logical_last_active_at": envelope.logical_last_active_at,
            "created_at": now,
        }
        await self.saves.insert_one(document)
        if prior_checkpoint_id is not None:
            prior = await self.saves.find_one({"checkpoint_id": prior_checkpoint_id})
            if prior is None:
                raise SaveError("prior_checkpoint_not_found")
        await self.profiles.update_one(
            {
                "studio_id": envelope.studio_id,
                "game_id": envelope.game_id,
                "player_id": envelope.player_id,
            },
            {
                "$set": {
                    "current_checkpoint_id": checkpoint_id,
                    "state_version": envelope.state_version,
                    "updated_at": now,
                }
            },
            upsert=True,
        )
        return {
            "checkpoint_id": checkpoint_id,
            "state_version": envelope.state_version,
            "state_digest": digest,
        }
