from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from packages.domain.liveops import (
    InMemoryLiveOpsService,
    LiveOpsError,
    LiveOpsObject,
)

NOW = datetime(2026, 12, 20, 12, 0, 0, tzinfo=UTC)
LATER = NOW + timedelta(days=3)


def event(name: str, start: datetime, end: datetime, *, game: str = "game_1") -> LiveOpsObject:
    return LiveOpsObject(
        object_id=f"live_event:{game}:{name}",
        game_id=game,
        object_type="live_event",
        name=name,
        start_at=start,
        end_at=end,
        end_behavior="stop",
        version=1,
        created_by="owner-1",
    )


def test_overlap_is_rejected_before_creation() -> None:
    service = InMemoryLiveOpsService()
    service.create(event("harvest", NOW, LATER), now=NOW)
    overlapping = LiveOpsObject(
        f"live_event:game_1:harvest:{NOW.isoformat()}",
        "game_1",
        "live_event",
        "harvest",
        NOW + timedelta(days=1),
        LATER + timedelta(days=1),
        "stop",
        1,
        "owner-1",
    )
    with pytest.raises(LiveOpsError, match="liveops_overlap_detected"):
        service.create(overlapping, now=NOW)


def test_disjoint_windows_are_allowed() -> None:
    service = InMemoryLiveOpsService()
    service.create(event("harvest", NOW, NOW + timedelta(days=1)), now=NOW)
    service.create(event("harvest_late", NOW + timedelta(days=2), LATER), now=NOW)
    assert len(service.objects()) == 2


def test_different_games_never_overlap_check() -> None:
    service = InMemoryLiveOpsService()
    service.create(event("harvest", NOW, LATER, game="game_1"), now=NOW)
    service.create(event("harvest", NOW, LATER, game="game_2"), now=NOW)
    assert len(service.objects()) == 2


def test_kill_switch_stops_active_objects() -> None:
    service = InMemoryLiveOpsService()
    created = service.create(event("harvest", NOW, LATER), now=NOW)
    killed = service.kill(created.object_id, actor="owner-1", reason="exploited reward loop")
    assert killed.killed and not killed.enabled
    assert service.active("game_1") == ()
    assert service.kill(created.object_id, actor="owner-1", reason="idempotent") == killed


def test_end_behaviors_apply_at_close() -> None:
    service = InMemoryLiveOpsService()
    stop = LiveOpsObject(
        "live_event:game_1:stop",
        "game_1",
        "live_event",
        "stop",
        NOW,
        NOW + timedelta(hours=1),
        "stop",
        1,
        "owner-1",
    )
    extend = LiveOpsObject(
        "season:game_1:extend",
        "game_1",
        "season",
        "extend",
        NOW,
        NOW + timedelta(hours=1),
        "extend",
        1,
        "owner-1",
    )
    service.create(stop, now=NOW)
    service.create(extend, now=NOW)
    closed = service.close_due(now=NOW + timedelta(hours=2))
    by_id = {item.object_id: item for item in closed}
    assert by_id[stop.object_id].enabled is False
    assert by_id[extend.object_id].enabled is True
    assert by_id[extend.object_id].end_at > extend.end_at


def test_active_projection_respects_windows_and_types() -> None:
    service = InMemoryLiveOpsService()
    service.create(event("harvest", NOW + timedelta(days=1), LATER), now=NOW)
    service.create(
        LiveOpsObject(
            "offer:game_1:bundle", "game_1", "offer", "bundle", NOW, LATER, "stop", 1, "owner-1"
        ),
        now=NOW,
    )
    assert service.active("game_1")[0].object_id == "offer:game_1:bundle"
    assert service.active("game_1", object_type="live_event") == ()
    later_active = service.active("game_1", now=NOW + timedelta(days=2))
    assert {item.object_id for item in later_active} == {
        "live_event:game_1:harvest",
        "offer:game_1:bundle",
    }


def test_calendar_reports_intersecting_windows_with_states() -> None:
    service = InMemoryLiveOpsService()
    service.create(event("harvest", NOW, LATER), now=NOW)
    service.create(event("winter", LATER, LATER + timedelta(days=3)), now=NOW)
    rows = service.calendar(
        "game_1", window_start=NOW, window_end=NOW + timedelta(days=10), now=NOW
    )
    assert [row["name"] for row in rows] == ["harvest", "winter"]
    assert rows[0]["state"] == "active"
    assert rows[1]["state"] == "scheduled"


def test_invalid_objects_rejected() -> None:
    with pytest.raises(LiveOpsError, match="invalid_liveops_type"):
        LiveOpsObject("x", "game_1", "party", "p", NOW, LATER, "stop", 1, "owner-1")
    with pytest.raises(LiveOpsError, match="invalid_end_behavior"):
        LiveOpsObject("x", "game_1", "live_event", "p", NOW, LATER, "explode", 1, "owner-1")
    with pytest.raises(LiveOpsError, match="liveops_window_invalid"):
        LiveOpsObject("x", "game_1", "live_event", "p", LATER, NOW, "stop", 1, "owner-1")
    with pytest.raises(LiveOpsError, match="liveops_version_invalid"):
        LiveOpsObject("x", "game_1", "live_event", "p", NOW, LATER, "stop", 0, "owner-1")


def test_cross_type_overlap_policy() -> None:
    strict = InMemoryLiveOpsService(allow_cross_type_overlap=False)
    strict.create(event("harvest", NOW, LATER), now=NOW)
    with pytest.raises(LiveOpsError, match="liveops_overlap_detected"):
        strict.create(
            LiveOpsObject(
                "offer:game_1:bundle",
                "game_1",
                "offer",
                "bundle",
                NOW,
                LATER,
                "stop",
                1,
                "owner-1",
            ),
            now=NOW,
        )


def test_kill_requires_reason_and_unknown_object_fails() -> None:
    service = InMemoryLiveOpsService()
    with pytest.raises(LiveOpsError, match="kill_reason_required"):
        service.kill("missing", actor="owner-1", reason="")
    with pytest.raises(LiveOpsError, match="liveops_object_not_found"):
        service.kill("missing", actor="owner-1", reason="stop")


def test_events_are_recorded_for_every_change() -> None:
    service = InMemoryLiveOpsService()
    created = service.create(event("harvest", NOW, LATER), now=NOW)
    service.kill(created.object_id, actor="owner-1", reason="stop")
    types = [item["type"] for item in service.events()]
    assert types == ["liveops.created.v1", "liveops.killed.v1"]
