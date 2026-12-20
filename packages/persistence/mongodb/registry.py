"""MongoDB adapters for definition versions, channels, modules, and operations."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from pymongo.errors import DuplicateKeyError

from packages.domain.registry import (
    ActorRef,
    DefinitionVersion,
    ModuleLock,
    ModuleRelease,
    RegistryError,
)


class MongoRegistryRepository:
    """Durable registry using the documented registry collections."""

    def __init__(self, database: Any) -> None:
        self.database = database
        self.versions = database.definition_versions
        self.channels = database.definition_channels
        self.modules = database.module_releases
        self.operations = database.publishing_operations
        self.outbox = database.outbox_events

    async def ensure_indexes(self) -> None:
        await self.versions.create_index(
            [("studio_id", 1), ("game_id", 1), ("version", 1)],
            unique=True,
            name="uq_definition_version",
        )
        await self.versions.create_index(
            [("studio_id", 1), ("game_id", 1), ("status", 1)],
            name="definition_status",
        )
        await self.channels.create_index(
            [("studio_id", 1), ("game_id", 1), ("channel", 1)],
            unique=True,
            name="uq_definition_channel",
        )
        await self.modules.create_index(
            [("module_id", 1), ("version", 1)],
            unique=True,
            name="uq_module_release",
        )
        await self.operations.create_index(
            "operation_id", unique=True, name="uq_publishing_operation"
        )
        await self.outbox.create_index("event_id", unique=True, name="uq_outbox_event_id")

    @staticmethod
    def _actor(record: dict[str, Any]) -> ActorRef:
        return ActorRef(record["actor_id"], record["actor_kind"])

    @staticmethod
    def _version_document(version: DefinitionVersion) -> dict[str, Any]:
        return {
            "version_id": version.version_id,
            "studio_id": version.studio_id,
            "game_id": version.game_id,
            "version": version.version,
            "status": version.status,
            "bundle_digest": version.bundle_digest,
            "schema_digest": version.schema_digest,
            "engine_range": version.engine_range,
            "module_locks": [
                {"module_id": lock.module_id, "version": lock.version, "digest": lock.digest}
                for lock in version.module_locks
            ],
            "localization_digests": dict(version.localization_digests),
            "parent_version": version.parent_version,
            "author": {
                "actor_id": version.author.actor_id,
                "actor_kind": version.author.actor_kind,
            },
            "created_at": version.created_at,
            "published_at": version.published_at,
        }

    async def save_version(self, version: DefinitionVersion) -> None:
        try:
            await self.versions.insert_one(self._version_document(version))
        except DuplicateKeyError as error:
            raise RegistryError("definition_version_exists") from error

    async def read_version(self, studio_id: str, game_id: str, version: int) -> DefinitionVersion:
        document = await self.versions.find_one(
            {"studio_id": studio_id, "game_id": game_id, "version": version}
        )
        if document is None:
            raise RegistryError("definition_version_not_found")
        return DefinitionVersion(
            document["version_id"],
            game_id,
            studio_id,
            int(document["version"]),
            str(document["status"]),
            str(document["bundle_digest"]),
            str(document["schema_digest"]),
            str(document["engine_range"]),
            tuple(
                ModuleLock(lock["module_id"], lock["version"], lock["digest"])
                for lock in document.get("module_locks", [])
            ),
            dict(document.get("localization_digests", {})),
            document.get("parent_version"),
            self._actor(document["author"]),
            document["created_at"],
            document.get("published_at"),
        )

    async def point_channel(
        self,
        studio_id: str,
        game_id: str,
        channel: str,
        version: int,
        *,
        actor: ActorRef,
        reason: str,
    ) -> None:
        now = datetime.now(UTC)
        await self.channels.update_one(
            {"studio_id": studio_id, "game_id": game_id, "channel": channel},
            {
                "$set": {
                    "studio_id": studio_id,
                    "game_id": game_id,
                    "channel": channel,
                    "current_version": version,
                    "updated_by": {"actor_id": actor.actor_id, "actor_kind": actor.actor_kind},
                    "reason": reason,
                    "updated_at": now,
                }
            },
            upsert=True,
        )
        await self.outbox.insert_one(
            {
                "event_id": f"channel-{game_id}-{channel}-{version}",
                "type": "registry.channel_pointed.v1",
                "studio_id": studio_id,
                "game_id": game_id,
                "channel": channel,
                "version": version,
                "reason": reason,
                "status": "pending",
                "occurred_at": now,
            }
        )

    async def read_channel(self, studio_id: str, game_id: str, channel: str) -> int | None:
        document = await self.channels.find_one(
            {"studio_id": studio_id, "game_id": game_id, "channel": channel}
        )
        if document is None:
            return None
        value = document.get("current_version")
        return int(value) if value is not None else None

    async def save_module_release(self, release: ModuleRelease) -> None:
        try:
            await self.modules.insert_one(
                {
                    "module_id": release.module_id,
                    "version": release.version,
                    "digest": release.digest,
                    "engine_range": release.engine_range,
                    "signature": release.signature,
                    "published_at": release.published_at,
                    "revoked": release.revoked,
                    "revocation_reason": release.revocation_reason,
                }
            )
        except DuplicateKeyError as error:
            raise RegistryError("module_release_exists") from error
