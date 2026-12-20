from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from packages.domain.publishing import (
    InMemoryPublishingService,
    PublishingError,
    StageFailure,
    reconstruct_from_events,
)
from packages.domain.registry import (
    ActorRef,
    InMemoryDefinitionRegistry,
    InMemoryModuleRegistry,
    ModuleLock,
    ModuleRelease,
)

NOW = datetime(2026, 12, 20, 12, 0, 0, tzinfo=UTC)
OWNER = ActorRef("owner-1", "account")
AI = ActorRef("agent-1", "ai_agent")


def published_version(
    registry: InMemoryDefinitionRegistry,
    modules: InMemoryModuleRegistry,
    *,
    with_module: bool = True,
    promote: bool = False,
) -> int:
    module_version = "1.1.0" if with_module else "1.0.0"
    digest = "c" * 64 if with_module else "e" * 64
    if not any(release.version == module_version for release in modules.releases()):
        release = ModuleRelease("idle_module", module_version, digest, "^1.0.0", "sig", NOW)
        modules.publish(release, OWNER, reason="release", now=NOW)
    locks = (ModuleLock("idle_module", module_version, digest),)
    draft = registry.create_draft("game_1", "studio-1", {"game": {}}, OWNER, reason="seed", now=NOW)
    registry.freeze_draft(draft.draft_id, OWNER, reason="seed", now=NOW)
    version = registry.create_version(
        draft.draft_id,
        schema_digest="a" * 64,
        engine_range="^1.0.0",
        module_locks=locks,
        localization_digests={"en": "b" * 64},
        actor=OWNER,
        reason="seed",
        now=NOW,
    )
    if promote:
        for target in ("testing", "staging", "published"):
            registry.transition_version(
                "game_1", version.version, target, OWNER, reason="seed", now=NOW
            )
        registry.point_channel(
            "game_1", "production", version.version, OWNER, reason="anchor", now=NOW
        )
    return version.version


def service(
    registry: InMemoryDefinitionRegistry,
    modules: InMemoryModuleRegistry,
    *,
    health: dict[int, dict[str, int]] | None = None,
    hooks: dict[str, object] | None = None,
    soak: timedelta = timedelta(hours=24),
    clock: object | None = None,
) -> InMemoryPublishingService:
    def monitor(game_id: str, step: int) -> dict[str, int]:
        return (health or {}).get(step, {})

    default_hooks = {
        "test": lambda stage, context: {"conformance": "passed"},
        "migrate": lambda stage, context: {"dry_run": "passed"},
        "simulate": lambda stage, context: {"balance": "passed"},
    }
    default_hooks.update(hooks or {})
    return InMemoryPublishingService(
        registry,
        modules,
        stage_hooks=default_hooks,
        health_monitor=monitor,
        signer=lambda payload: "sig-" + str(len(payload)),
        soak=soak,
        approval_window=timedelta(hours=48),
        clock=clock or (lambda: NOW),
    )


def first_version(registry: InMemoryDefinitionRegistry, modules: InMemoryModuleRegistry) -> int:
    return published_version(registry, modules, with_module=False, promote=True)


def test_full_publish_walks_every_stage_and_records_channel() -> None:
    registry = InMemoryDefinitionRegistry()
    modules = InMemoryModuleRegistry()
    first = first_version(registry, modules)
    second = published_version(registry, modules)
    publisher = service(registry, modules, soak=timedelta(0))
    operation = publisher.create_operation("game_1", "production", second, OWNER, reason="upgrade")
    publisher.record_approval(operation.operation_id, OWNER, reason="approved")
    finished = publisher.advance(operation.operation_id, OWNER)
    assert finished.status == "succeeded"
    assert [stage.stage for stage in finished.stages if stage.status == "succeeded"] == [
        "freeze",
        "validate",
        "test",
        "migrate",
        "simulate",
        "report",
        "stage",
        "soak",
        "approve",
        "publish",
        "canary",
    ]
    assert registry.read_channel("game_1", "production").current_version == second
    assert first < second
    assert registry.read_version("game_1", second).status == "published"


def test_failed_publication_preserves_report_and_is_resumable() -> None:
    registry = InMemoryDefinitionRegistry()
    modules = InMemoryModuleRegistry()
    second = published_version(registry, modules)
    calls: list[str] = []

    def flaky(stage: str, context: dict[str, object]) -> dict[str, str]:
        calls.append(stage)
        if len(calls) == 1:
            raise StageFailure(stage, "migrate_dry_run_failed")
        return {"migrated": "true"}

    hooks = {"migrate": flaky, "test": lambda stage, context: {"ran": "true"}}
    publisher = service(registry, modules, soak=timedelta(0), hooks=hooks)
    operation = publisher.create_operation("game_1", "production", second, OWNER, reason="upgrade")
    publisher.record_approval(operation.operation_id, OWNER, reason="approved")
    failed = publisher.advance(operation.operation_id, OWNER)
    assert failed.status == "failed"
    assert failed.failure_code == "migrate_dry_run_failed"
    finished = publisher.resume(operation.operation_id, OWNER)
    assert finished.status == "succeeded"
    assert calls == ["migrate", "migrate"]
    report = publisher.release_report(operation.operation_id)
    assert publisher.release_report(operation.operation_id) == report
    stages = {
        attempt.stage: attempt for attempt in publisher.operation(operation.operation_id).stages
    }
    assert stages["report"].status == "succeeded"


def test_failure_after_report_preserves_the_signed_report() -> None:
    registry = InMemoryDefinitionRegistry()
    modules = InMemoryModuleRegistry()
    second = published_version(registry, modules)
    publisher = service(registry, modules)
    operation = publisher.create_operation("game_1", "production", second, OWNER, reason="upgrade")
    publisher.record_approval(operation.operation_id, OWNER, reason="approved")
    failed = publisher.advance(operation.operation_id, OWNER)
    assert failed.status == "failed"
    assert failed.failure_code == "soak_window_incomplete"
    report = publisher.release_report(operation.operation_id)
    assert report.startswith('{"bundle_digest"')
    stages = {attempt.stage: attempt for attempt in failed.stages}
    assert stages["report"].status == "succeeded"
    assert dict(stages["report"].artifact_digests)["release_report_signature"].startswith("sig-")


def test_missing_approval_fails_the_operation() -> None:
    registry = InMemoryDefinitionRegistry()
    modules = InMemoryModuleRegistry()
    second = published_version(registry, modules)
    publisher = service(registry, modules, soak=timedelta(0))
    operation = publisher.create_operation("game_1", "production", second, OWNER, reason="upgrade")
    failed = publisher.advance(operation.operation_id, OWNER)
    assert failed.status == "failed"
    assert failed.failure_code == "approval_missing"


def test_ai_agents_cannot_approve() -> None:
    registry = InMemoryDefinitionRegistry()
    modules = InMemoryModuleRegistry()
    second = published_version(registry, modules)
    publisher = service(registry, modules, soak=timedelta(0))
    operation = publisher.create_operation("game_1", "production", second, OWNER, reason="upgrade")
    with pytest.raises(PublishingError, match="approval_not_human"):
        publisher.record_approval(operation.operation_id, AI, reason="ai approves")


def test_approval_expires_and_blocks_publish() -> None:
    registry = InMemoryDefinitionRegistry()
    modules = InMemoryModuleRegistry()
    second = published_version(registry, modules)
    time = {"now": NOW}

    def clock() -> datetime:
        return time["now"]

    publisher = service(registry, modules, soak=timedelta(0), clock=clock)
    operation = publisher.create_operation("game_1", "production", second, OWNER, reason="upgrade")
    publisher.record_approval(operation.operation_id, OWNER, reason="approved")
    time["now"] = NOW + timedelta(hours=49)
    failed = publisher.advance(operation.operation_id, OWNER)
    assert failed.status == "failed"
    assert failed.failure_code == "approval_expired"


def test_soak_window_blocks_rush_release_but_emergency_bypasses() -> None:
    registry = InMemoryDefinitionRegistry()
    modules = InMemoryModuleRegistry()
    second = published_version(registry, modules)
    publisher = service(registry, modules)
    operation = publisher.create_operation("game_1", "production", second, OWNER, reason="upgrade")
    publisher.record_approval(operation.operation_id, OWNER, reason="approved")
    failed = publisher.advance(operation.operation_id, OWNER)
    assert failed.status == "failed"
    assert failed.failure_code == "soak_window_incomplete"

    third = published_version(registry, modules)
    emergency = publisher.create_operation(
        "game_1", "production", third, OWNER, reason="security fix", emergency=True
    )
    publisher.record_approval(emergency.operation_id, OWNER, reason="emergency approved")
    finished = publisher.advance(emergency.operation_id, OWNER)
    assert finished.status == "succeeded"


def test_corrupt_bundle_fails_freeze_stage() -> None:
    registry = InMemoryDefinitionRegistry()
    modules = InMemoryModuleRegistry()
    publisher = service(registry, modules, soak=timedelta(0))
    operation = publisher.create_operation("game_1", "production", 99, OWNER, reason="upgrade")
    failed = publisher.advance(operation.operation_id, OWNER)
    assert failed.status == "failed"
    assert failed.failure_code == "definition_version_not_found"


def test_revoked_module_fails_validation_stage() -> None:
    registry = InMemoryDefinitionRegistry()
    modules = InMemoryModuleRegistry()
    first_version(registry, modules)
    second = published_version(registry, modules)
    modules.revoke("idle_module", "1.1.0", OWNER, reason="supply chain incident", now=NOW)
    publisher = service(registry, modules, soak=timedelta(0))
    operation = publisher.create_operation("game_1", "production", second, OWNER, reason="upgrade")
    failed = publisher.advance(operation.operation_id, OWNER)
    assert failed.status == "failed"
    assert failed.failure_code == "module_revoked"


def test_canary_breach_rolls_back_to_previous_version() -> None:
    registry = InMemoryDefinitionRegistry()
    modules = InMemoryModuleRegistry()
    first = first_version(registry, modules)
    second = published_version(registry, modules)
    publisher = service(
        registry,
        modules,
        soak=timedelta(0),
        health={1: {}, 10: {"error_rate": 1}},
    )
    operation = publisher.create_operation("game_1", "production", second, OWNER, reason="upgrade")
    publisher.record_approval(operation.operation_id, OWNER, reason="approved")
    failed = publisher.advance(operation.operation_id, OWNER)
    assert failed.status == "failed"
    assert "health_breach" in failed.failure_code
    assert registry.read_channel("game_1", "production").current_version == first
    events = [event.event_type for event in publisher.events()]
    assert "publishing.canary_rolled_back.v1" in events


def test_canary_expands_only_on_healthy_steps() -> None:
    registry = InMemoryDefinitionRegistry()
    modules = InMemoryModuleRegistry()
    first = first_version(registry, modules)
    second = published_version(registry, modules)
    publisher = service(registry, modules, soak=timedelta(0), health={})
    operation = publisher.create_operation("game_1", "production", second, OWNER, reason="upgrade")
    publisher.record_approval(operation.operation_id, OWNER, reason="approved")
    finished = publisher.advance(operation.operation_id, OWNER)
    assert finished.status == "succeeded"
    assert finished.canary.assignment_percent == 100
    assert registry.read_channel("game_1", "production").current_version == second
    del first


def test_audit_reconstruction_rebuilds_operations() -> None:
    registry = InMemoryDefinitionRegistry()
    modules = InMemoryModuleRegistry()
    second = published_version(registry, modules)
    publisher = service(registry, modules, soak=timedelta(0))
    operation = publisher.create_operation("game_1", "production", second, OWNER, reason="upgrade")
    publisher.record_approval(operation.operation_id, OWNER, reason="approved")
    publisher.advance(operation.operation_id, OWNER)
    rebuilt = reconstruct_from_events(publisher.events())
    record = rebuilt[operation.operation_id]
    assert record["status"] == "succeeded"
    assert "approve" in record["stages"]
    assert record["approval"] == OWNER.actor_id


def test_release_report_is_signed_and_digest_stable() -> None:
    registry = InMemoryDefinitionRegistry()
    modules = InMemoryModuleRegistry()
    first = first_version(registry, modules)
    second = published_version(registry, modules)
    publisher = service(registry, modules, soak=timedelta(0))
    operation = publisher.create_operation("game_1", "production", second, OWNER, reason="upgrade")
    publisher.record_approval(operation.operation_id, OWNER, reason="approved")
    publisher.advance(operation.operation_id, OWNER)
    report = publisher.release_report(operation.operation_id)
    assert report.startswith('{"bundle_digest"')
    stages = {
        attempt.stage: attempt for attempt in publisher.operation(operation.operation_id).stages
    }
    report_artifacts = dict(stages["report"].artifact_digests)
    assert (
        report_artifacts["release_report_sha256"]
        == __import__("hashlib").sha256(report.encode()).hexdigest()
    )
    assert report_artifacts["release_report_signature"].startswith("sig-")
    del first


def test_resume_skips_succeeded_content_addressed_stages() -> None:
    registry = InMemoryDefinitionRegistry()
    modules = InMemoryModuleRegistry()
    second = published_version(registry, modules)
    attempts: list[str] = []

    def flaky(stage: str, context: dict[str, object]) -> dict[str, str]:
        attempts.append(stage)
        if len(attempts) == 1:
            raise StageFailure(stage, "migrate_dry_run_failed")
        return {"migrated": "true"}

    hooks = {"migrate": flaky, "test": lambda stage, context: {"ran": "true"}}
    publisher = service(registry, modules, soak=timedelta(0), hooks=hooks)
    operation = publisher.create_operation("game_1", "production", second, OWNER, reason="upgrade")
    publisher.record_approval(operation.operation_id, OWNER, reason="approved")
    failed = publisher.advance(operation.operation_id, OWNER)
    assert failed.status == "failed"
    finished = publisher.resume(operation.operation_id, OWNER)
    assert finished.status == "succeeded"
    assert attempts == ["migrate", "migrate"]
    succeeded = [
        attempt.stage
        for attempt in publisher.operation(operation.operation_id).stages
        if attempt.status == "succeeded"
    ]
    assert succeeded[: succeeded.index("migrate")] == ["freeze", "validate", "test"]
