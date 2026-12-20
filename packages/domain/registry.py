"""Immutable definition and module registries with channels and ancestry."""

from __future__ import annotations

import hashlib
import threading
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any

from packages.domain.ids import new_uuid7

VERSION_STATUSES = frozenset(
    {"draft", "testing", "staging", "published", "deprecated", "archived", "rejected"}
)
ACTIVE_DRAFT_STATUSES = frozenset({"draft", "testing", "staging"})
CHANNEL_NAMES = frozenset({"testing", "staging", "production"})


class RegistryError(ValueError):
    """A registry operation violated immutability, ancestry, or state rules."""


def canonical_digest(value: Mapping[str, Any]) -> str:
    import json

    encoded = json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode()
    return hashlib.sha256(encoded).hexdigest()


@dataclass(frozen=True, slots=True)
class ActorRef:
    """The acting identity; AI agents are recorded with kind for approval gates."""

    actor_id: str
    actor_kind: str  # account | service_account | ai_agent

    def __post_init__(self) -> None:
        if not self.actor_id or self.actor_kind not in {"account", "service_account", "ai_agent"}:
            raise RegistryError("invalid_registry_actor")


@dataclass(frozen=True, slots=True)
class ModuleLock:
    """An exact resolved module version consumed by a definition version."""

    module_id: str
    version: str
    digest: str


@dataclass(frozen=True, slots=True)
class DefinitionDraft:
    """Mutable authoring state. Freezing derives the immutable bundle digest."""

    draft_id: str
    game_id: str
    studio_id: str
    bundle: Mapping[str, Any]
    author: ActorRef
    created_at: datetime
    frozen: bool = False
    frozen_digest: str = ""

    def __post_init__(self) -> None:
        if not self.draft_id or not self.game_id or not self.studio_id:
            raise RegistryError("draft_scope_required")


@dataclass(frozen=True, slots=True)
class DefinitionVersion:
    """One immutable game release version produced from a frozen draft."""

    version_id: str
    game_id: str
    studio_id: str
    version: int
    status: str
    bundle_digest: str
    schema_digest: str
    engine_range: str
    module_locks: tuple[ModuleLock, ...]
    localization_digests: Mapping[str, str]
    parent_version: int | None
    author: ActorRef
    created_at: datetime
    published_at: datetime | None = None

    def __post_init__(self) -> None:
        if self.status not in VERSION_STATUSES:
            raise RegistryError("invalid_definition_status")
        if self.version < 1:
            raise RegistryError("invalid_definition_version_number")
        if not self.bundle_digest or not self.schema_digest or not self.engine_range:
            raise RegistryError("definition_version_identity_required")


@dataclass(frozen=True, slots=True)
class ChannelState:
    """A named environment channel pointing at one published version."""

    game_id: str
    channel: str
    current_version: int | None
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class ModuleRelease:
    """A signed internal mechanics package release."""

    module_id: str
    version: str
    digest: str
    engine_range: str
    signature: str
    published_at: datetime
    revoked: bool = False
    revocation_reason: str = ""

    def __post_init__(self) -> None:
        if not self.module_id or not self.version or not self.digest:
            raise RegistryError("module_release_identity_required")
        if not self.signature:
            raise RegistryError("module_release_signature_required")


@dataclass(frozen=True, slots=True)
class ModuleRequirement:
    """A required module with the exact accepted release."""

    module_id: str
    version: str
    digest: str


@dataclass(frozen=True, slots=True)
class RegistryEvent:
    """An immutable audit fact emitted by every registry transition."""

    event_id: str
    event_type: str
    game_id: str
    subject: str
    actor: ActorRef
    reason: str
    detail: Mapping[str, Any]
    occurred_at: datetime


class InMemoryDefinitionRegistry:
    """Thread-safe registry adapter; production persistence uses Mongo transactions."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._drafts: dict[str, DefinitionDraft] = {}
        self._versions: dict[tuple[str, int], DefinitionVersion] = {}
        self._latest: dict[str, int] = {}
        self._channels: dict[tuple[str, str], ChannelState] = {}
        self._events: list[RegistryEvent] = []

    def _emit(
        self,
        event_type: str,
        game_id: str,
        subject: str,
        actor: ActorRef,
        reason: str,
        detail: Mapping[str, Any],
        now: datetime,
    ) -> None:
        self._events.append(
            RegistryEvent(
                new_uuid7(), event_type, game_id, subject, actor, reason, dict(detail), now
            )
        )

    def create_draft(
        self,
        game_id: str,
        studio_id: str,
        bundle: Mapping[str, Any],
        actor: ActorRef,
        *,
        reason: str,
        now: datetime,
    ) -> DefinitionDraft:
        draft = DefinitionDraft(new_uuid7(), game_id, studio_id, dict(bundle), actor, now)
        with self._lock:
            self._drafts[draft.draft_id] = draft
            self._emit(
                "registry.draft_created.v1",
                game_id,
                draft.draft_id,
                actor,
                reason,
                {"studio_id": studio_id},
                now,
            )
            return draft

    def patch_draft(
        self,
        draft_id: str,
        patch: Mapping[str, Any],
        actor: ActorRef,
        *,
        reason: str,
        now: datetime,
    ) -> DefinitionDraft:
        with self._lock:
            draft = self._drafts.get(draft_id)
            if draft is None:
                raise RegistryError("draft_not_found")
            if draft.frozen:
                raise RegistryError("draft_frozen")
            if not patch:
                raise RegistryError("draft_patch_empty")
            updated = DefinitionDraft(
                draft.draft_id,
                draft.game_id,
                draft.studio_id,
                {**draft.bundle, **dict(patch)},
                draft.author,
                draft.created_at,
                draft.frozen,
                draft.frozen_digest,
            )
            self._drafts[draft_id] = updated
            self._emit(
                "registry.draft_patched.v1",
                draft.game_id,
                draft_id,
                actor,
                reason,
                {"patch_digest": canonical_digest(patch)},
                now,
            )
            return updated

    def freeze_draft(
        self, draft_id: str, actor: ActorRef, *, reason: str, now: datetime
    ) -> DefinitionDraft:
        with self._lock:
            draft = self._drafts.get(draft_id)
            if draft is None:
                raise RegistryError("draft_not_found")
            if draft.frozen:
                raise RegistryError("draft_already_frozen")
            digest = canonical_digest(draft.bundle)
            frozen = replace(draft, frozen=True, frozen_digest=digest)
            self._drafts[draft_id] = frozen
            self._emit(
                "registry.draft_frozen.v1",
                draft.game_id,
                draft_id,
                actor,
                reason,
                {"bundle_digest": digest},
                now,
            )
            return frozen

    def next_version_number(self, game_id: str) -> int:
        with self._lock:
            return self._latest.get(game_id, 0) + 1

    def create_version(
        self,
        draft_id: str,
        *,
        schema_digest: str,
        engine_range: str,
        module_locks: tuple[ModuleLock, ...],
        localization_digests: Mapping[str, str],
        actor: ActorRef,
        reason: str,
        now: datetime,
    ) -> DefinitionVersion:
        with self._lock:
            draft = self._drafts.get(draft_id)
            if draft is None:
                raise RegistryError("draft_not_found")
            if not draft.frozen:
                raise RegistryError("draft_not_frozen")
            number = self._latest.get(draft.game_id, 0) + 1
            parent = number - 1 if number > 1 else None
            version = DefinitionVersion(
                new_uuid7(),
                draft.game_id,
                draft.studio_id,
                number,
                "draft",
                draft.frozen_digest,
                schema_digest,
                engine_range,
                module_locks,
                dict(localization_digests),
                parent,
                draft.author,
                now,
            )
            self._versions[(draft.game_id, number)] = version
            self._latest[draft.game_id] = number
            self._emit(
                "registry.version_created.v1",
                draft.game_id,
                str(number),
                actor,
                reason,
                {"bundle_digest": version.bundle_digest},
                now,
            )
            return version

    def transition_version(
        self,
        game_id: str,
        version: int,
        target: str,
        actor: ActorRef,
        *,
        reason: str,
        now: datetime,
    ) -> DefinitionVersion:
        allowed = {
            "draft": {"testing", "rejected"},
            "testing": {"staging", "rejected", "draft"},
            "staging": {"published", "rejected"},
            "published": {"deprecated"},
            "deprecated": {"archived"},
        }
        with self._lock:
            current = self._versions.get((game_id, version))
            if current is None:
                raise RegistryError("definition_version_not_found")
            if current.status in {"published", "deprecated", "archived", "rejected"}:
                raise RegistryError("definition_version_immutable")
            if target not in allowed.get(current.status, set()):
                raise RegistryError("definition_transition_invalid")
            published_at = current.published_at
            if target == "published":
                published_at = now
            updated = replace(current, status=target, published_at=published_at)
            if current.status != "draft" and target == "published":
                updated = replace(current, status=target, published_at=now)
            self._versions[(game_id, version)] = updated
            self._emit(
                "registry.version_transitioned.v1",
                game_id,
                str(version),
                actor,
                reason,
                {"from": current.status, "to": target},
                now,
            )
            return updated

    def read_version(self, game_id: str, version: int) -> DefinitionVersion:
        with self._lock:
            found = self._versions.get((game_id, version))
            if found is None:
                raise RegistryError("definition_version_not_found")
            return found

    def versions(self, game_id: str) -> tuple[DefinitionVersion, ...]:
        with self._lock:
            items = sorted(
                (item for (game, _), item in self._versions.items() if game == game_id),
                key=lambda item: item.version,
            )
            return tuple(items)

    def point_channel(
        self,
        game_id: str,
        channel: str,
        version: int,
        actor: ActorRef,
        *,
        reason: str,
        now: datetime,
    ) -> ChannelState:
        if channel not in CHANNEL_NAMES:
            raise RegistryError("invalid_channel")
        with self._lock:
            target = self._versions.get((game_id, version))
            if target is None:
                raise RegistryError("definition_version_not_found")
            if target.status != "published":
                raise RegistryError("channel_target_not_published")
            updated = ChannelState(game_id, channel, version, now)
            previous = self._channels.get((game_id, channel))
            self._channels[(game_id, channel)] = updated
            self._emit(
                "registry.channel_pointed.v1",
                game_id,
                channel,
                actor,
                reason,
                {
                    "version": version,
                    "previous_version": previous.current_version if previous else None,
                },
                now,
            )
            return updated

    def read_channel(self, game_id: str, channel: str) -> ChannelState:
        with self._lock:
            state = self._channels.get((game_id, channel))
            if state is None:
                return ChannelState(game_id, channel, None, datetime.now(UTC))
            return state

    def events(self) -> tuple[RegistryEvent, ...]:
        with self._lock:
            return tuple(self._events)


class InMemoryModuleRegistry:
    """Signed module releases with exact resolution, compatibility, and revocation."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._releases: dict[tuple[str, str], ModuleRelease] = {}
        self._events: list[RegistryEvent] = []

    def _emit(
        self,
        event_type: str,
        subject: str,
        actor: ActorRef,
        reason: str,
        detail: Mapping[str, Any],
        now: datetime,
    ) -> None:
        self._events.append(
            RegistryEvent(new_uuid7(), event_type, "", subject, actor, reason, dict(detail), now)
        )

    def publish(
        self,
        release: ModuleRelease,
        actor: ActorRef,
        *,
        reason: str,
        now: datetime,
    ) -> ModuleRelease:
        with self._lock:
            key = (release.module_id, release.version)
            if key in self._releases:
                raise RegistryError("module_release_exists")
            self._releases[key] = release
            self._emit(
                "registry.module_published.v1",
                f"{release.module_id}:{release.version}",
                actor,
                reason,
                {"digest": release.digest},
                now,
            )
            return release

    def revoke(
        self,
        module_id: str,
        version: str,
        actor: ActorRef,
        *,
        reason: str,
        now: datetime,
    ) -> ModuleRelease:
        if not reason:
            raise RegistryError("revocation_reason_required")
        with self._lock:
            key = (module_id, version)
            release = self._releases.get(key)
            if release is None:
                raise RegistryError("module_release_not_found")
            if release.revoked:
                raise RegistryError("module_release_already_revoked")
            updated = replace(release, revoked=True, revocation_reason=reason)
            self._releases[key] = updated
            self._emit(
                "registry.module_revoked.v1",
                f"{module_id}:{version}",
                actor,
                reason,
                {"digest": release.digest},
                now,
            )
            return updated

    def resolve(self, requirements: Iterable[ModuleRequirement]) -> tuple[ModuleRelease, ...]:
        """Resolve exact versions; duplicates, mismatches, and revocations reject."""
        resolved: list[ModuleRelease] = []
        seen: set[str] = set()
        for requirement in requirements:
            if requirement.module_id in seen:
                raise RegistryError("module_requirement_duplicate")
            seen.add(requirement.module_id)
            release = self._releases.get((requirement.module_id, requirement.version))
            if release is None:
                raise RegistryError("module_release_not_found")
            if release.digest != requirement.digest:
                raise RegistryError("module_digest_mismatch")
            if release.revoked:
                raise RegistryError("module_revoked")
            resolved.append(release)
        return tuple(resolved)

    def releases(self) -> tuple[ModuleRelease, ...]:
        with self._lock:
            return tuple(self._releases.values())

    def events(self) -> tuple[RegistryEvent, ...]:
        with self._lock:
            return tuple(self._events)
