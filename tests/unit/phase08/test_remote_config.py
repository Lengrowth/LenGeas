from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from packages.domain.remote_config import (
    FieldRule,
    InMemoryRemoteConfigService,
    RemoteConfigError,
)

NOW = datetime(2026, 12, 20, 12, 0, 0, tzinfo=UTC)
RULES = (
    FieldRule("reward_multiplier", "multiplier", minimum=0.5, maximum=2.0),
    FieldRule("event_enablement", "boolean"),
    FieldRule("presentation_text_key", "text_key"),
    FieldRule("tuning_parameter", "tuning", minimum=0, maximum=100),
)


def service() -> InMemoryRemoteConfigService:
    return InMemoryRemoteConfigService(RULES)


def test_allowlist_rejects_prohibited_fields() -> None:
    config = service()
    with pytest.raises(RemoteConfigError, match="field_not_liveops_mutable"):
        config.create_override(
            "game_1",
            "formula_operator",
            "add",
            cohort="all",
            owner="owner-1",
            reason="tune",
            approved_by="owner-1",
            start_at=NOW,
            end_at=NOW + timedelta(hours=1),
        )
    with pytest.raises(RemoteConfigError, match="field_not_liveops_mutable"):
        config.create_override(
            "game_1",
            "ledger_semantics",
            "rewrite",
            cohort="all",
            owner="owner-1",
            reason="tune",
            approved_by="owner-1",
            start_at=NOW,
            end_at=NOW + timedelta(hours=1),
        )


def test_bounds_reject_out_of_range_values() -> None:
    config = service()
    with pytest.raises(RemoteConfigError, match="value_above_maximum"):
        config.create_override(
            "game_1",
            "reward_multiplier",
            3.0,
            cohort="all",
            owner="owner-1",
            reason="tune",
            approved_by="owner-1",
            start_at=NOW,
            end_at=NOW + timedelta(hours=1),
        )
    with pytest.raises(RemoteConfigError, match="value_below_minimum"):
        config.create_override(
            "game_1",
            "reward_multiplier",
            0.1,
            cohort="all",
            owner="owner-1",
            reason="tune",
            approved_by="owner-1",
            start_at=NOW,
            end_at=NOW + timedelta(hours=1),
        )


def test_override_lifecycle_resolves_expires_and_kills() -> None:
    config = service()
    config.create_override(
        "game_1",
        "reward_multiplier",
        1.5,
        cohort="whales",
        owner="owner-1",
        reason="weekend boost",
        approved_by="owner-1",
        start_at=NOW - timedelta(minutes=1),
        end_at=NOW + timedelta(hours=2),
    )
    resolved = config.resolve("game_1", "whales", now=NOW)
    assert resolved == {"reward_multiplier": 1.5}
    assert config.resolve("game_1", "casuals", now=NOW) == {}
    expired_count = config.expire_due(now=NOW + timedelta(hours=3))
    assert expired_count == 1
    assert config.resolve("game_1", "whales", now=NOW) == {}


def test_kill_switch_takes_effect_immediately() -> None:
    config = service()
    override = config.create_override(
        "game_1",
        "event_enablement",
        True,
        cohort="all",
        owner="owner-1",
        reason="flash event",
        approved_by="owner-1",
        start_at=NOW,
        end_at=NOW + timedelta(days=7),
    )
    config.kill(override.override_id, actor="owner-1", reason="incident stop")
    assert config.resolve("game_1", "all") == {}
    killed = config.kill(override.override_id, actor="owner-1", reason="again")
    assert killed.killed


def test_ai_approval_is_rejected() -> None:
    config = service()
    with pytest.raises(RemoteConfigError, match="approval_not_human"):
        config.create_override(
            "game_1",
            "event_enablement",
            False,
            cohort="all",
            owner="agent-1",
            reason="ai tune",
            approved_by="ai:agent-1",
            start_at=NOW,
            end_at=NOW + timedelta(hours=1),
        )


def test_override_requires_accountability_fields() -> None:
    config = service()
    with pytest.raises(RemoteConfigError, match="override_accountability_required"):
        config.create_override(
            "game_1",
            "event_enablement",
            True,
            cohort="all",
            owner="",
            reason="",
            approved_by="",
            start_at=NOW,
            end_at=NOW + timedelta(hours=1),
        )


def test_window_must_be_valid() -> None:
    config = service()
    with pytest.raises(RemoteConfigError, match="override_window_invalid"):
        config.create_override(
            "game_1",
            "event_enablement",
            True,
            cohort="all",
            owner="owner-1",
            reason="bad window",
            approved_by="owner-1",
            start_at=NOW + timedelta(hours=2),
            end_at=NOW,
        )


def test_every_override_change_is_audited() -> None:
    config = service()
    override = config.create_override(
        "game_1",
        "reward_multiplier",
        1.25,
        cohort="all",
        owner="owner-1",
        reason="tune",
        approved_by="owner-1",
        start_at=NOW,
        end_at=NOW + timedelta(hours=1),
    )
    config.kill(override.override_id, actor="owner-1", reason="stop")
    types = [event["type"] for event in config.events()]
    assert types == [
        "remote.override_created.v1",
        "remote.override_killed.v1",
    ]
    created = config.events()[0]
    assert created["value"] == 1.25


def test_field_rule_rejects_non_mutable_declaration() -> None:
    with pytest.raises(RemoteConfigError, match="field_not_liveops_mutable"):
        FieldRule("entitlement", "boolean")


def test_tuning_bounds_enforced_for_numeric_kinds() -> None:
    config = service()
    with pytest.raises(RemoteConfigError, match="value_above_maximum"):
        config.create_override(
            "game_1",
            "tuning_parameter",
            101,
            cohort="all",
            owner="owner-1",
            reason="tune",
            approved_by="owner-1",
            start_at=NOW,
            end_at=NOW + timedelta(hours=1),
        )
