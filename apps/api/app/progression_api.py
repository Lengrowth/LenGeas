"""Authenticated Phase 07 progression/quest/achievement routes over injected services."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from datetime import UTC, datetime
from typing import Any, cast

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from packages.domain.achievements import AchievementDefinition
from packages.domain.authorization.policy import (
    Actor,
    PolicyDecisionService,
    PolicyRequest,
    Resource,
)
from packages.domain.player_state import PlayerStateScope
from packages.domain.progression import ProgressionError, ProgressionGraph
from packages.domain.quests import QuestDefinition, QuestError
from packages.domain.tenancy.models import Environment

TrustedIdentity = Callable[[], Awaitable[tuple[Actor, Environment]]]
GraphProvider = Callable[[str], Awaitable[ProgressionGraph]]
QuestDefinitionProvider = Callable[[], Awaitable[Mapping[str, QuestDefinition]]]
AchievementDefinitionProvider = Callable[[], Awaitable[Mapping[str, AchievementDefinition]]]
RequirementEvaluator = Callable[[str, str, str], Awaitable[bool]]
DefinitionDigestProvider = Callable[[], Awaitable[str]]
QuestRewardGranter = Callable[[Mapping[str, Any]], Awaitable[Any]]
LogicalClock = Callable[[], datetime]

CONFLICT_CODES = frozenset(
    {
        "idempotency_conflict",
        "state_conflict",
        "progression_node_already_unlocked",
        "progression_node_already_completed",
        "progression_cooldown_active",
        "progression_exclusive_branch_locked",
        "quest_already_active",
        "quest_already_claimed",
        "quest_definition_pin_conflict",
        "achievement_already_unlocked",
    }
)
NOT_FOUND_CODES = frozenset(
    {
        "unknown_progression_node",
        "unknown_quest",
        "unknown_quest_objective",
        "unknown_achievement",
    }
)


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ProgressionActionRequest(StrictModel):
    game_profile_id: str = Field(min_length=1, max_length=128)


def _error_status(code: str) -> int:
    if code in NOT_FOUND_CODES:
        return 404
    if code in CONFLICT_CODES:
        return 409
    return 422


def create_progression_router(
    progression_repository: Any,
    quest_repository: Any,
    achievement_repository: Any,
    trusted_identity: TrustedIdentity,
    graph_provider: GraphProvider,
    quest_definition_provider: QuestDefinitionProvider,
    achievement_definition_provider: AchievementDefinitionProvider,
    requirement_evaluator: RequirementEvaluator,
    definition_digest_provider: DefinitionDigestProvider,
    *,
    reward_granter: QuestRewardGranter | None = None,
    logical_clock: LogicalClock | None = None,
) -> APIRouter:
    """Create routes that require the Phase 03 trusted actor/environment provider.

    Requirement conditions and definition digests are resolved server-side from
    published definitions; request fields never carry authoritative state,
    digests, or requirement results.
    """
    router = APIRouter(prefix="/api/v1/games/{game_id}/players/{player_id}")
    policy = PolicyDecisionService()

    async def identity() -> tuple[Actor, Environment]:
        try:
            return await trusted_identity()
        except Exception as error:
            raise HTTPException(401, detail={"code": "authentication_required"}) from error

    def authorize(actor: Actor, environment: Environment, game_id: str, action: str) -> None:
        decision = policy.decide(
            PolicyRequest(
                actor,
                action,
                Resource("player_progression", game_id, actor.studio_id, game_id),
                environment,
            )
        )
        if not decision.allowed:
            raise HTTPException(403, detail={"code": decision.code})

    def now() -> datetime:
        return logical_clock() if logical_clock is not None else datetime.now(UTC)

    async def load_graph(graph_id: str) -> ProgressionGraph:
        try:
            return await graph_provider(graph_id)
        except Exception as error:
            raise HTTPException(404, detail={"code": "unknown_progression_graph"}) from error

    def scope(actor: Actor, game_id: str, player_id: str, profile_id: str) -> PlayerStateScope:
        return PlayerStateScope(str(actor.studio_id), game_id, player_id, profile_id)

    @router.get("/progression")
    async def project_progression(
        game_id: str,
        player_id: str,
        game_profile_id: str,
        graph_id: str,
        who: tuple[Actor, Environment] = Depends(identity),
    ) -> Mapping[str, Any]:
        actor, environment = who
        authorize(actor, environment, game_id, "read")
        graph = await load_graph(graph_id)
        return cast(
            Mapping[str, Any],
            progression_repository.projection(
                scope(actor, game_id, player_id, game_profile_id), graph
            ),
        )

    @router.post("/progression/graphs/{graph_id}/nodes/{node_id}/unlock", status_code=201)
    async def unlock_node(
        game_id: str,
        player_id: str,
        graph_id: str,
        node_id: str,
        body: ProgressionActionRequest,
        idempotency_key: str = Header(alias="Idempotency-Key", min_length=1, max_length=128),
        who: tuple[Actor, Environment] = Depends(identity),
    ) -> Mapping[str, Any]:
        actor, environment = who
        authorize(actor, environment, game_id, "write")
        graph = await load_graph(graph_id)
        requirements_met = await requirement_evaluator(graph_id, node_id, player_id)
        try:
            receipt = progression_repository.unlock(
                scope(actor, game_id, player_id, body.game_profile_id),
                graph,
                node_id,
                idempotency_key=idempotency_key,
                logical_now=now(),
                requirements_met=bool(requirements_met),
                actor_id=actor.actor_id,
            )
        except ProgressionError as error:
            code = str(error)
            raise HTTPException(_error_status(code), detail={"code": code}) from error
        return cast(Mapping[str, Any], receipt.as_public_dict())

    @router.post("/progression/graphs/{graph_id}/nodes/{node_id}/complete", status_code=201)
    async def complete_node(
        game_id: str,
        player_id: str,
        graph_id: str,
        node_id: str,
        body: ProgressionActionRequest,
        idempotency_key: str = Header(alias="Idempotency-Key", min_length=1, max_length=128),
        who: tuple[Actor, Environment] = Depends(identity),
    ) -> Mapping[str, Any]:
        actor, environment = who
        authorize(actor, environment, game_id, "write")
        graph = await load_graph(graph_id)
        try:
            receipt = progression_repository.complete(
                scope(actor, game_id, player_id, body.game_profile_id),
                graph,
                node_id,
                idempotency_key=idempotency_key,
                logical_now=now(),
                actor_id=actor.actor_id,
            )
        except ProgressionError as error:
            code = str(error)
            raise HTTPException(_error_status(code), detail={"code": code}) from error
        return cast(Mapping[str, Any], receipt.as_public_dict())

    @router.get("/quests")
    async def project_quests(
        game_id: str,
        player_id: str,
        game_profile_id: str,
        who: tuple[Actor, Environment] = Depends(identity),
    ) -> Mapping[str, Any]:
        actor, environment = who
        authorize(actor, environment, game_id, "read")
        return cast(
            Mapping[str, Any],
            quest_repository.projection(scope(actor, game_id, player_id, game_profile_id)),
        )

    @router.post("/quests/{quest_id}/start", status_code=201)
    async def start_quest(
        game_id: str,
        player_id: str,
        quest_id: str,
        body: ProgressionActionRequest,
        idempotency_key: str = Header(alias="Idempotency-Key", min_length=1, max_length=128),
        who: tuple[Actor, Environment] = Depends(identity),
    ) -> Mapping[str, Any]:
        actor, environment = who
        authorize(actor, environment, game_id, "write")
        definitions = await quest_definition_provider()
        definition = definitions.get(quest_id)
        if definition is None:
            raise HTTPException(404, detail={"code": "unknown_quest"})
        requirements_met = await requirement_evaluator(f"quest:{quest_id}", quest_id, player_id)
        definition_digest = await definition_digest_provider()
        try:
            instance = quest_repository.start(
                scope(actor, game_id, player_id, body.game_profile_id),
                definition,
                idempotency_key=idempotency_key,
                logical_now=now(),
                definition_digest=definition_digest,
                requirements_met=bool(requirements_met),
                actor_id=actor.actor_id,
            )
        except QuestError as error:
            code = str(error)
            raise HTTPException(_error_status(code), detail={"code": code}) from error
        return cast(Mapping[str, Any], instance.as_dict())

    @router.post("/quests/{quest_id}/objectives/{objective_id}/complete", status_code=201)
    async def complete_quest_objective(
        game_id: str,
        player_id: str,
        quest_id: str,
        objective_id: str,
        body: ProgressionActionRequest,
        idempotency_key: str = Header(alias="Idempotency-Key", min_length=1, max_length=128),
        who: tuple[Actor, Environment] = Depends(identity),
    ) -> Mapping[str, Any]:
        actor, environment = who
        authorize(actor, environment, game_id, "write")
        definitions = await quest_definition_provider()
        if quest_id not in definitions:
            raise HTTPException(404, detail={"code": "unknown_quest"})
        definition_digest = await definition_digest_provider()
        try:
            instance = quest_repository.complete_objective(
                scope(actor, game_id, player_id, body.game_profile_id),
                definitions,
                quest_id,
                objective_id,
                idempotency_key=idempotency_key,
                logical_now=now(),
                definition_digest=definition_digest,
                actor_id=actor.actor_id,
            )
        except QuestError as error:
            code = str(error)
            raise HTTPException(_error_status(code), detail={"code": code}) from error
        return cast(Mapping[str, Any], instance.as_dict())

    @router.post("/quests/{quest_id}/claim", status_code=201)
    async def claim_quest(
        game_id: str,
        player_id: str,
        quest_id: str,
        body: ProgressionActionRequest,
        idempotency_key: str = Header(alias="Idempotency-Key", min_length=1, max_length=128),
        who: tuple[Actor, Environment] = Depends(identity),
    ) -> Mapping[str, Any]:
        actor, environment = who
        authorize(actor, environment, game_id, "write")
        definitions = await quest_definition_provider()
        definition = definitions.get(quest_id)
        if definition is None:
            raise HTTPException(404, detail={"code": "unknown_quest"})
        try:
            instance = quest_repository.claim(
                scope(actor, game_id, player_id, body.game_profile_id),
                definitions,
                quest_id,
                idempotency_key=idempotency_key,
                logical_now=now(),
                actor_id=actor.actor_id,
            )
        except QuestError as error:
            code = str(error)
            raise HTTPException(_error_status(code), detail={"code": code}) from error
        if reward_granter is not None:
            try:
                await reward_granter(
                    {
                        "quest_id": quest_id,
                        "rewards": tuple(definition.rewards),
                        "idempotency_key": f"quest-claim:{quest_id}:{idempotency_key}",
                    }
                )
            except Exception as error:
                raise HTTPException(409, detail={"code": "quest_reward_grant_conflict"}) from error
        return cast(Mapping[str, Any], instance.as_dict())

    @router.get("/achievements")
    async def project_achievements(
        game_id: str,
        player_id: str,
        game_profile_id: str,
        who: tuple[Actor, Environment] = Depends(identity),
    ) -> Mapping[str, Any]:
        actor, environment = who
        authorize(actor, environment, game_id, "read")
        definitions = await achievement_definition_provider()
        projection = achievement_repository.projection(
            scope(actor, game_id, player_id, game_profile_id), definitions
        )
        return cast(Mapping[str, Any], projection)

    return router
