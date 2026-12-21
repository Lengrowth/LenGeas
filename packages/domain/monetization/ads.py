"""Ad placements, rewarded/interstitial outcomes, consent, caps, and kill switches."""

from __future__ import annotations

import threading
from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any

from packages.domain.ids import new_uuid7

AD_FORMATS = ("rewarded", "interstitial")
AD_OUTCOMES = ("shown", "completed", "clicked", "dismissed", "skipped", "failed")
TERMINAL_OUTCOMES = frozenset({"completed", "clicked", "dismissed", "skipped", "failed"})
_TRANSITIONS = {
    "requested": frozenset(AD_OUTCOMES),
    "shown": frozenset({"completed", "clicked", "dismissed", "skipped", "failed"}),
    "completed": frozenset(),
    "clicked": frozenset(),
    "dismissed": frozenset(),
    "skipped": frozenset(),
    "failed": frozenset(),
}


class AdError(ValueError):
    """An ad placement or outcome violated its policy or state contract."""


def _aware(value: datetime, code: str) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise AdError(code)
    return value.astimezone(UTC)


@dataclass(frozen=True, slots=True)
class AdPlacement:
    placement_id: str
    game_id: str
    format: str
    reward_id: str | None = None
    frequency_cap_per_day: int = 10
    frequency_cap_per_session: int = 3
    min_interval_seconds: int = 30
    requires_consent: bool = True
    enabled: bool = True
    killed: bool = False
    studio_id: str = ""

    def __post_init__(self) -> None:
        if not self.placement_id or len(self.placement_id) > 128:
            raise AdError("ad_placement_id_invalid")
        if not self.game_id:
            raise AdError("ad_game_required")
        if len(self.studio_id) > 128:
            raise AdError("ad_studio_id_invalid")
        if self.format not in AD_FORMATS:
            raise AdError("ad_format_invalid")
        if self.format == "rewarded" and not self.reward_id:
            raise AdError("ad_reward_id_required")
        if self.reward_id is not None and len(self.reward_id) > 128:
            raise AdError("ad_reward_id_invalid")
        if self.frequency_cap_per_day < 1 or self.frequency_cap_per_session < 1:
            raise AdError("ad_frequency_cap_invalid")
        if self.min_interval_seconds < 0:
            raise AdError("ad_interval_invalid")

    def as_dict(self) -> dict[str, Any]:
        return {
            "placement_id": self.placement_id,
            "studio_id": self.studio_id,
            "game_id": self.game_id,
            "format": self.format,
            "reward_id": self.reward_id,
            "frequency_cap_per_day": self.frequency_cap_per_day,
            "frequency_cap_per_session": self.frequency_cap_per_session,
            "min_interval_seconds": self.min_interval_seconds,
            "requires_consent": self.requires_consent,
            "enabled": self.enabled,
            "killed": self.killed,
        }


@dataclass(frozen=True, slots=True)
class AdConsent:
    player_id: str
    ad_consent: bool = False
    personalized_consent: bool = False


@dataclass(frozen=True, slots=True)
class AdDecision:
    decision_id: str
    placement_id: str
    game_id: str
    player_id: str
    format: str
    session_id: str
    eligible: bool
    reason: str
    requested_at: datetime
    personalized: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "decision_id": self.decision_id,
            "placement_id": self.placement_id,
            "game_id": self.game_id,
            "player_id": self.player_id,
            "format": self.format,
            "session_id": self.session_id,
            "eligible": self.eligible,
            "reason": self.reason,
            "requested_at": self.requested_at.isoformat(),
            "personalized": self.personalized,
        }


@dataclass(frozen=True, slots=True)
class AdOutcomeRecord:
    outcome_id: str
    decision_id: str
    placement_id: str
    player_id: str
    format: str
    session_id: str
    outcome: str
    occurred_at: datetime
    reward_granted: bool = False
    reward_id: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "outcome_id": self.outcome_id,
            "decision_id": self.decision_id,
            "placement_id": self.placement_id,
            "player_id": self.player_id,
            "format": self.format,
            "session_id": self.session_id,
            "outcome": self.outcome,
            "occurred_at": self.occurred_at.isoformat(),
            "reward_granted": self.reward_granted,
            "reward_id": self.reward_id,
        }


RewardHandler = Callable[[str, str, str], Any]


class AdService:
    """Placements with consent, frequency caps, outcome state machine, kill switches."""

    def __init__(
        self,
        *,
        clock: Callable[[], datetime] | None = None,
        reward_handler: RewardHandler | None = None,
    ) -> None:
        self._clock = clock or (lambda: datetime.now(UTC))
        self._reward_handler = reward_handler
        self._lock = threading.RLock()
        self._placements: dict[str, AdPlacement] = {}
        self._decisions: dict[str, AdDecision] = {}
        self._outcomes: list[AdOutcomeRecord] = []
        self._terminal: dict[str, AdOutcomeRecord] = {}
        self._events: list[dict[str, Any]] = []
        self._analytics: list[dict[str, Any]] = []

    def now(self) -> datetime:
        return self._clock()

    def _emit(
        self,
        event_type: str,
        placement: AdPlacement,
        *,
        player_id: str | None = None,
        detail: Mapping[str, Any] | None = None,
        now: datetime | None = None,
    ) -> None:
        self._events.append(
            {
                "event_id": new_uuid7(),
                "type": event_type,
                "placement_id": placement.placement_id,
                "game_id": placement.game_id,
                "player_id": player_id,
                "occurred_at": (now or self.now()).isoformat(),
                **dict(detail or {}),
            }
        )

    def create_placement(
        self, placement: AdPlacement, *, now: datetime | None = None
    ) -> AdPlacement:
        with self._lock:
            if placement.placement_id in self._placements:
                raise AdError("ad_placement_exists")
            self._placements[placement.placement_id] = placement
            self._emit("monetization.ad_placement_created.v1", placement, now=now)
            return placement

    def placement(self, placement_id: str) -> AdPlacement:
        with self._lock:
            found = self._placements.get(placement_id)
        if found is None:
            raise AdError("ad_placement_not_found")
        return found

    def placements(self) -> tuple[AdPlacement, ...]:
        with self._lock:
            return tuple(self._placements.values())

    def kill_switch(
        self,
        placement_id: str,
        *,
        actor: str,
        reason: str,
        now: datetime | None = None,
    ) -> AdPlacement:
        if not reason:
            raise AdError("ad_kill_reason_required")
        with self._lock:
            placement = self.placement(placement_id)
            if placement.killed:
                return placement
            updated = replace(placement, killed=True, enabled=False)
            self._placements[placement_id] = updated
            self._emit(
                "monetization.ad_killed.v1",
                updated,
                detail={"actor": actor, "reason": reason},
                now=now,
            )
            return updated

    def _impression_records(self, placement_id: str, player_id: str) -> tuple[AdOutcomeRecord, ...]:
        earliest: dict[str, AdOutcomeRecord] = {}
        for record in self._outcomes:
            if (
                record.placement_id == placement_id
                and record.player_id == player_id
                and record.outcome in {"shown", "completed", "clicked"}
            ):
                existing = earliest.get(record.decision_id)
                if existing is None or record.occurred_at < existing.occurred_at:
                    earliest[record.decision_id] = record
        return tuple(earliest.values())

    def _impressions_for(self, placement_id: str, player_id: str, day: str, session: str) -> int:
        return sum(
            1
            for record in self._impression_records(placement_id, player_id)
            if record.occurred_at.date().isoformat() == day and record.session_id == session
        )

    def _daily_impressions(self, placement_id: str, player_id: str, day: str) -> int:
        return sum(
            1
            for record in self._impression_records(placement_id, player_id)
            if record.occurred_at.date().isoformat() == day
        )

    def _last_impression(self, placement_id: str, player_id: str) -> datetime | None:
        records = self._impression_records(placement_id, player_id)
        return max((record.occurred_at for record in records), default=None)

    def request(
        self,
        placement_id: str,
        player_id: str,
        *,
        consent: AdConsent,
        session_id: str,
        personalized: bool = False,
        now: datetime | None = None,
    ) -> AdDecision:
        if not player_id or not session_id:
            raise AdError("ad_request_identity_required")
        clock = _aware(now or self.now(), "ad_time_invalid")
        with self._lock:
            placement = self.placement(placement_id)
            reason = ""
            eligible = True
            if placement.killed:
                eligible, reason = False, "placement_killed"
            elif not placement.enabled:
                eligible, reason = False, "placement_disabled"
            elif consent.player_id != player_id:
                eligible, reason = False, "consent_required"
            elif placement.requires_consent and not consent.ad_consent:
                eligible, reason = False, "consent_required"
            elif personalized and not consent.personalized_consent:
                eligible, reason = False, "personalized_consent_required"
            else:
                day = clock.date().isoformat()
                if self._daily_impressions(placement_id, player_id, day) >= (
                    placement.frequency_cap_per_day
                ):
                    eligible, reason = False, "frequency_cap_reached"
                elif self._impressions_for(placement_id, player_id, day, session_id) >= (
                    placement.frequency_cap_per_session
                ):
                    eligible, reason = False, "session_cap_reached"
                else:
                    last = self._last_impression(placement_id, player_id)
                    if (
                        last is not None
                        and (clock - last).total_seconds() < placement.min_interval_seconds
                    ):
                        eligible, reason = False, "min_interval_not_elapsed"
            decision = AdDecision(
                new_uuid7(),
                placement.placement_id,
                placement.game_id,
                player_id,
                placement.format,
                session_id,
                eligible,
                reason or "eligible",
                clock,
                personalized,
            )
            self._decisions[decision.decision_id] = decision
            self._emit(
                "monetization.ad_decided.v1",
                placement,
                player_id=player_id,
                detail={"eligible": eligible, "reason": decision.reason},
                now=clock,
            )
            self._analytics.append(
                {
                    "event": "ad_opportunity",
                    "placement": placement.placement_id,
                    "shown": False,
                    "eligible": eligible,
                    "reason": decision.reason,
                    "player_id": player_id,
                    "occurred_at": clock.isoformat(),
                }
            )
            return decision

    def record_outcome(
        self,
        decision_id: str,
        outcome: str,
        *,
        now: datetime | None = None,
    ) -> AdOutcomeRecord:
        if outcome not in AD_OUTCOMES:
            raise AdError("ad_outcome_invalid")
        clock = _aware(now or self.now(), "ad_time_invalid")
        with self._lock:
            decision = self._decisions.get(decision_id)
            if decision is None:
                raise AdError("ad_decision_not_found")
            if not decision.eligible:
                raise AdError("ad_decision_not_eligible")
            if decision.format == "interstitial" and outcome == "completed":
                raise AdError("ad_outcome_invalid")
            existing_terminal = self._terminal.get(decision_id)
            if existing_terminal is not None:
                if existing_terminal.outcome == outcome:
                    return existing_terminal
                raise AdError("ad_outcome_conflict")
            last_state = "requested"
            for record in reversed(self._outcomes):
                if record.decision_id == decision_id:
                    last_state = record.outcome
                    break
            if outcome not in _TRANSITIONS.get(last_state, frozenset()):
                raise AdError("ad_outcome_transition_invalid")
            placement = self.placement(decision.placement_id)
            reward_granted = False
            if (
                placement.format == "rewarded"
                and outcome == "completed"
                and placement.reward_id is not None
            ):
                reward_granted = True
            record = AdOutcomeRecord(
                new_uuid7(),
                decision_id,
                placement.placement_id,
                decision.player_id,
                placement.format,
                decision.session_id,
                outcome,
                clock,
                reward_granted,
                placement.reward_id if reward_granted else None,
            )
            self._outcomes.append(record)
            if outcome in TERMINAL_OUTCOMES:
                self._terminal[decision_id] = record
            if reward_granted and self._reward_handler is not None:
                self._reward_handler(decision.player_id, str(placement.reward_id), decision_id)
            self._emit(
                "monetization.ad_outcome.v1",
                placement,
                player_id=decision.player_id,
                detail={"outcome": outcome, "reward_granted": reward_granted},
                now=clock,
            )
            self._analytics.append(
                {
                    "event": "ad_rewarded" if reward_granted else "ad_opportunity",
                    "placement": placement.placement_id,
                    "reward_id": placement.reward_id if reward_granted else None,
                    "outcome": outcome,
                    "shown": outcome in {"shown", "completed", "clicked"},
                    "player_id": decision.player_id,
                    "occurred_at": clock.isoformat(),
                }
            )
            return record

    def decision(self, decision_id: str) -> AdDecision:
        with self._lock:
            found = self._decisions.get(decision_id)
        if found is None:
            raise AdError("ad_decision_not_found")
        return found

    def outcomes(self, decision_id: str | None = None) -> tuple[AdOutcomeRecord, ...]:
        with self._lock:
            if decision_id is None:
                return tuple(self._outcomes)
            return tuple(item for item in self._outcomes if item.decision_id == decision_id)

    def analytics_events(self) -> tuple[dict[str, Any], ...]:
        with self._lock:
            return tuple(dict(item) for item in self._analytics)

    def events(self) -> tuple[dict[str, Any], ...]:
        with self._lock:
            return tuple(dict(item) for item in self._events)

    def impression_summary(self) -> dict[str, int]:
        with self._lock:
            return dict(Counter(record.outcome for record in self._outcomes))
