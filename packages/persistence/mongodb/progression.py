"""MongoDB adapters for progression graphs, quest instances, and achievement progress."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from typing import Any, cast

from packages.domain.achievements import AchievementError
from packages.domain.progression import ACTIVE_STATUSES, ProgressionError
from packages.domain.quests import QuestError


class MongoProgressionRepository:
    """Commits progression, quest, and achievement state atomically with receipts.

    Node progress is stored in the `player_states` namespace document
    `progression.<graph_id>`; quest instances live in `quests`; achievement
    progress lives in `achievements`. Receipts, idempotency records, and
    outbox events use the documented Phase 06 collections.
    """

    def __init__(self, database: Any) -> None:
        self.database = database
        self.states = database.player_states
        self.quests = database.quests
        self.achievements = database.achievements
        self.receipts = database.action_receipts
        self.idempotency = database.idempotency_records
        self.outbox = database.outbox_events

    async def ensure_indexes(self) -> None:
        await self.states.create_index(
            [("studio_id", 1), ("game_id", 1), ("player_id", 1), ("namespace_id", 1)],
            unique=True,
            name="uq_player_state_namespace",
        )
        await self.quests.create_index(
            [
                ("studio_id", 1),
                ("game_id", 1),
                ("player_id", 1),
                ("quest_id", 1),
            ],
            unique=True,
            name="uq_quest_instance_scope",
        )
        await self.quests.create_index(
            [("studio_id", 1), ("game_id", 1), ("player_id", 1), ("status", 1)],
            name="quest_player_status",
        )
        await self.achievements.create_index(
            [
                ("studio_id", 1),
                ("game_id", 1),
                ("player_id", 1),
                ("achievement_id", 1),
            ],
            unique=True,
            name="uq_achievement_progress_scope",
        )
        await self.receipts.create_index("receipt_id", unique=True, name="uq_action_receipt_id")
        await self.idempotency.create_index(
            [
                ("studio_id", 1),
                ("game_id", 1),
                ("player_id", 1),
                ("action_id", 1),
                ("idempotency_key", 1),
            ],
            unique=True,
            name="uq_progression_idempotency_scope",
        )
        await self.outbox.create_index("event_id", unique=True, name="uq_outbox_event_id")

    async def _replay(
        self,
        scope: dict[str, str],
        action_id: str,
        idempotency_key: str,
        fingerprint: str,
    ) -> dict[str, Any] | None:
        query = {**scope, "action_id": action_id, "idempotency_key": idempotency_key}
        previous = await self.idempotency.find_one(query)
        if previous is None:
            return None
        if previous.get("fingerprint") != fingerprint:
            raise ProgressionError("idempotency_conflict")
        return cast(dict[str, Any], previous.get("response"))

    async def _commit(
        self,
        scope: dict[str, str],
        action_id: str,
        idempotency_key: str,
        fingerprint: str,
        response: dict[str, Any],
        outbox_events: list[dict[str, Any]],
    ) -> None:
        async with await self.database.client.start_session() as session:
            async with session.start_transaction():
                await self.idempotency.insert_one(
                    {
                        "studio_id": scope["studio_id"],
                        "game_id": scope["game_id"],
                        "player_id": scope["player_id"],
                        "action_id": action_id,
                        "idempotency_key": idempotency_key,
                        "fingerprint": fingerprint,
                        "response": response,
                        "created_at": datetime.now(UTC),
                    },
                    session=session,
                )
                for event in outbox_events:
                    await self.outbox.insert_one({**event, "status": "pending"}, session=session)

    async def unlock_progression_node(
        self,
        *,
        studio_id: str,
        game_id: str,
        player_id: str,
        actor_id: str,
        graph_id: str,
        node_id: str,
        dependencies_met: bool,
        exclusive_group: str | None,
        exclusive_group_unlocked: tuple[str, ...],
        repeat_policy: str,
        repeat_cooldown_ms: int,
        idempotency_key: str,
    ) -> dict[str, Any]:
        scope = {"studio_id": studio_id, "game_id": game_id, "player_id": player_id}
        namespace_id = f"progression.{graph_id}"
        payload = {
            "graph_id": graph_id,
            "node_id": node_id,
            "dependencies_met": dependencies_met,
            "repeat_policy": repeat_policy,
        }
        fingerprint = hashlib.sha256(
            json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        replayed = await self._replay(scope, "progression.unlock", idempotency_key, fingerprint)
        if replayed is not None:
            return replayed
        if not dependencies_met:
            raise ProgressionError("progression_dependencies_not_met")
        if exclusive_group and exclusive_group_unlocked:
            raise ProgressionError("progression_exclusive_branch_locked")
        state_doc = await self.states.find_one({**scope, "namespace_id": namespace_id})
        data = dict(state_doc.get("data", {})) if state_doc else {}
        state_version = int(state_doc.get("state_version", 0)) if state_doc else 0
        node_state = dict(data.get(node_id, {}))
        now = datetime.now(UTC)
        if node_state.get("status") in ACTIVE_STATUSES:
            if repeat_policy == "once":
                raise ProgressionError("progression_node_already_unlocked")
            if repeat_policy == "cooldown":
                unlocked_at = node_state.get("unlocked_at")
                if isinstance(unlocked_at, datetime):
                    elapsed_ms = int((now - unlocked_at).total_seconds() * 1000)
                    if elapsed_ms < repeat_cooldown_ms:
                        raise ProgressionError("progression_cooldown_active")
        receipt_id = hashlib.sha256(f"{graph_id}:{node_id}:{idempotency_key}".encode()).hexdigest()[
            :32
        ]
        data[node_id] = {
            "status": "unlocked",
            "unlocked_at": now,
            "times_unlocked": int(node_state.get("times_unlocked", 0)) + 1,
        }
        event_id = f"progression-{receipt_id}"
        response = {
            "receipt_id": receipt_id,
            "graph_id": graph_id,
            "node_id": node_id,
            "status": "unlocked",
            "state_version": state_version + 1,
            "event_ids": [event_id],
        }
        await self.states.update_one(
            {**scope, "namespace_id": namespace_id},
            {
                "$set": {
                    **scope,
                    "namespace_id": namespace_id,
                    "data": data,
                    "state_version": state_version + 1,
                    "updated_at": now,
                }
            },
            upsert=True,
        )
        await self.receipts.insert_one(
            {
                "receipt_id": receipt_id,
                **scope,
                "actor_id": actor_id,
                "action_id": "progression.unlock",
                "idempotency_key": idempotency_key,
                "response": response,
                "occurred_at": now,
            }
        )
        await self._commit(
            scope,
            "progression.unlock",
            idempotency_key,
            fingerprint,
            response,
            [
                {
                    "event_id": event_id,
                    "type": "progression.node_unlocked.v1",
                    **scope,
                    "graph_id": graph_id,
                    "node_id": node_id,
                    "occurred_at": now,
                }
            ],
        )
        return response

    async def start_quest(
        self,
        *,
        studio_id: str,
        game_id: str,
        player_id: str,
        actor_id: str,
        quest_id: str,
        definition_digest: str,
        objective_ids: tuple[str, ...],
        deadline_ms: int | None,
        idempotency_key: str,
    ) -> dict[str, Any]:
        scope = {"studio_id": studio_id, "game_id": game_id, "player_id": player_id}
        payload = {"quest_id": quest_id, "definition_digest": definition_digest}
        fingerprint = hashlib.sha256(
            json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        replayed = await self._replay(scope, "quest.start", idempotency_key, fingerprint)
        if replayed is not None:
            return replayed
        existing = await self.quests.find_one({**scope, "quest_id": quest_id})
        if existing is not None and existing.get("status") in {"active", "claimed"}:
            raise QuestError("quest_already_active")
        now = datetime.now(UTC)
        response = {
            "quest_id": quest_id,
            "status": "active",
            "definition_digest": definition_digest,
            "progress": {objective: 0 for objective in objective_ids},
            "started_at": now,
        }
        await self.quests.update_one(
            {**scope, "quest_id": quest_id},
            {
                "$set": {
                    **scope,
                    "quest_id": quest_id,
                    "status": "active",
                    "definition_digest": definition_digest,
                    "progress": {objective: 0 for objective in objective_ids},
                    "completed_objectives": [],
                    "deadline_ms_relative": deadline_ms,
                    "started_at": now,
                    "claimed_at": None,
                    "updated_at": now,
                }
            },
            upsert=True,
        )
        await self._commit(
            scope,
            "quest.start",
            idempotency_key,
            fingerprint,
            response,
            [
                {
                    "event_id": f"quest-start-{quest_id}-{idempotency_key[:16]}",
                    "type": "quest.started.v1",
                    **scope,
                    "quest_id": quest_id,
                    "definition_digest": definition_digest,
                    "occurred_at": now,
                }
            ],
        )
        return response

    async def complete_quest_objective(
        self,
        *,
        studio_id: str,
        game_id: str,
        player_id: str,
        actor_id: str,
        quest_id: str,
        objective_id: str,
        counter_target: int,
        objective_count: int,
        definition_digest: str,
        idempotency_key: str,
    ) -> dict[str, Any]:
        scope = {"studio_id": studio_id, "game_id": game_id, "player_id": player_id}
        payload = {
            "quest_id": quest_id,
            "objective_id": objective_id,
            "definition_digest": definition_digest,
        }
        fingerprint = hashlib.sha256(
            json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        replayed = await self._replay(scope, "quest.objective", idempotency_key, fingerprint)
        if replayed is not None:
            return replayed
        existing = await self.quests.find_one({**scope, "quest_id": quest_id})
        if existing is None or existing.get("status") not in {"active", "completed"}:
            raise QuestError("quest_not_active")
        if existing.get("definition_digest") != definition_digest:
            raise QuestError("quest_definition_pin_conflict")
        completed = list(existing.get("completed_objectives", []))
        if objective_id in completed:
            raise QuestError("quest_objective_already_completed")
        progress = dict(existing.get("progress", {}))
        progress[objective_id] = counter_target
        completed.append(objective_id)
        now = datetime.now(UTC)
        status = "completed" if len(completed) >= objective_count else "active"
        response = {
            "quest_id": quest_id,
            "objective_id": objective_id,
            "status": status,
            "progress": progress,
        }
        await self.quests.update_one(
            {**scope, "quest_id": quest_id},
            {
                "$set": {
                    "progress": progress,
                    "completed_objectives": completed,
                    "status": status,
                    "updated_at": now,
                }
            },
        )
        await self._commit(
            scope,
            "quest.objective",
            idempotency_key,
            fingerprint,
            response,
            [
                {
                    "event_id": f"quest-objective-{quest_id}-{objective_id}-{idempotency_key[:12]}",
                    "type": "quest.objective_completed.v1",
                    **scope,
                    "quest_id": quest_id,
                    "objective_id": objective_id,
                    "definition_digest": definition_digest,
                    "occurred_at": now,
                }
            ],
        )
        return response

    async def claim_quest(
        self,
        *,
        studio_id: str,
        game_id: str,
        player_id: str,
        actor_id: str,
        quest_id: str,
        rewards: tuple[dict[str, Any], ...],
        idempotency_key: str,
    ) -> dict[str, Any]:
        scope = {"studio_id": studio_id, "game_id": game_id, "player_id": player_id}
        payload = {"quest_id": quest_id, "claim": True}
        fingerprint = hashlib.sha256(
            json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        replayed = await self._replay(scope, "quest.claim", idempotency_key, fingerprint)
        if replayed is not None:
            return replayed
        existing = await self.quests.find_one({**scope, "quest_id": quest_id})
        if existing is None:
            raise QuestError("quest_not_active")
        if existing.get("status") == "claimed":
            raise QuestError("quest_already_claimed")
        if existing.get("status") != "completed":
            raise QuestError("quest_not_completed")
        now = datetime.now(UTC)
        response = {
            "quest_id": quest_id,
            "status": "claimed",
            "rewards": list(rewards),
            "claimed_at": now,
        }
        await self.quests.update_one(
            {**scope, "quest_id": quest_id},
            {"$set": {"status": "claimed", "claimed_at": now, "updated_at": now}},
        )
        await self._commit(
            scope,
            "quest.claim",
            idempotency_key,
            fingerprint,
            response,
            [
                {
                    "event_id": f"quest-claim-{quest_id}-{idempotency_key[:16]}",
                    "type": "quest.claimed.v1",
                    **scope,
                    "quest_id": quest_id,
                    "occurred_at": now,
                }
            ],
        )
        return response

    async def unlock_achievement(
        self,
        *,
        studio_id: str,
        game_id: str,
        player_id: str,
        actor_id: str,
        achievement_id: str,
        repeatable: bool,
        progress_target: int,
        idempotency_key: str,
    ) -> dict[str, Any]:
        scope = {"studio_id": studio_id, "game_id": game_id, "player_id": player_id}
        payload = {"achievement_id": achievement_id}
        fingerprint = hashlib.sha256(
            json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        replayed = await self._replay(scope, "achievement.unlock", idempotency_key, fingerprint)
        if replayed is not None:
            return replayed
        existing = await self.achievements.find_one({**scope, "achievement_id": achievement_id})
        if existing is not None and existing.get("unlocked") and not repeatable:
            raise AchievementError("achievement_already_unlocked")
        now = datetime.now(UTC)
        times_unlocked = int(existing.get("times_unlocked", 0)) + 1 if existing else 1
        response = {
            "achievement_id": achievement_id,
            "unlocked": True,
            "progress": progress_target,
            "times_unlocked": times_unlocked,
            "unlocked_at": now,
        }
        await self.achievements.update_one(
            {**scope, "achievement_id": achievement_id},
            {
                "$set": {
                    **scope,
                    "achievement_id": achievement_id,
                    "unlocked": True,
                    "progress": progress_target,
                    "times_unlocked": times_unlocked,
                    "unlocked_at": now,
                    "updated_at": now,
                }
            },
            upsert=True,
        )
        await self._commit(
            scope,
            "achievement.unlock",
            idempotency_key,
            fingerprint,
            response,
            [
                {
                    "event_id": f"achievement-{achievement_id}-{idempotency_key[:16]}",
                    "type": "achievement.unlocked.v1",
                    **scope,
                    "achievement_id": achievement_id,
                    "occurred_at": now,
                }
            ],
        )
        return response
