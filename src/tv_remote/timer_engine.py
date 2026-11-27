"""Unified per-profile Power-Off Timer state machine and persistence."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from tv_remote._json_io import app_data_dir, atomic_write_json
from tv_remote.models import (
    PowerOffDueEvent,
    PowerState,
    TimerEvent,
    TimerSnapshot,
    TimerStatus,
    TVProfile,
    WarningDueEvent,
)


def default_timer_state_path() -> Path:
    """Return the default Windows timer persistence file path under %APPDATA%."""
    return app_data_dir() / "timer_state.json"


@dataclass
class _ProfileTimerState:
    last_power_state: PowerState | None = None
    status: TimerStatus = TimerStatus.IDLE
    deadline: float | None = None
    paused_remaining: int = 0
    warning_sent: bool = False


class PowerOffTimerEngine:
    """Tracks per-profile Power-Off Timer countdowns and persisted deadlines."""

    def __init__(
        self,
        profiles: list[TVProfile] | None = None,
        state_path: Path | None = None,
    ) -> None:
        self._profiles: dict[str, TVProfile] = {}
        self._states: dict[str, _ProfileTimerState] = {}
        self._state_path = state_path if state_path is not None else default_timer_state_path()
        self._pending_restore: dict[str, dict[str, Any]] = self._load_persisted()
        self.set_profiles(profiles or [])

    def set_profiles(self, profiles: list[TVProfile]) -> None:
        """Register or update TV Profiles monitored by the engine."""
        self._profiles = {p.id: p for p in profiles}
        for pid in list(self._states):
            if pid not in self._profiles:
                del self._states[pid]
        for pid in self._profiles:
            self._states.setdefault(pid, _ProfileTimerState())

    def should_query_awake_seconds(self, profile_id: str, now: float) -> bool:
        """Return True if syncing AWAKE will start a fresh default countdown."""
        profile = self._profiles.get(profile_id)
        if profile is None or not profile.timer.enabled:
            return False
        state = self._states.get(profile_id)
        if state is not None and state.last_power_state is PowerState.AWAKE:
            return False
        if state is not None and state.status is not TimerStatus.IDLE:
            return False
        pending = self._pending_restore.get(profile_id)
        if pending is not None:
            if pending.get("status") == TimerStatus.RUNNING.value:
                dl = pending.get("deadline")
                if isinstance(dl, (int, float)) and dl > now:
                    return False
            elif pending.get("status") == TimerStatus.PAUSED.value:
                if int(pending.get("paused_remaining", 0)) > 0:
                    return False
        return True

    def sync_power_state(
        self,
        profile_id: str,
        power_state: PowerState,
        now: float,
        awake_seconds: int | None = None,
    ) -> list[TimerEvent]:
        """Synchronize observed TV power state with the profile's Power-Off Timer."""
        profile = self._profiles[profile_id]
        state = self._states.setdefault(profile_id, _ProfileTimerState())
        pending = self._pending_restore.pop(profile_id, None)
        changed = pending is not None

        if power_state is PowerState.AWAKE:
            if pending is not None and self._restore_pending(state, pending, now):
                changed = True
            elif (
                state.last_power_state is not PowerState.AWAKE
                and state.status is TimerStatus.IDLE
                and profile.timer.enabled
            ):
                default_sec = profile.timer.default_minutes * 60
                if awake_seconds is not None and awake_seconds > 0:
                    remaining = max(60, default_sec - int(awake_seconds))
                else:
                    remaining = default_sec
                state.status = TimerStatus.RUNNING
                state.deadline = now + remaining
                state.paused_remaining = 0
                state.warning_sent = False
                changed = True
        elif power_state in (PowerState.STANDBY, PowerState.OFFLINE):
            if (
                state.status is not TimerStatus.IDLE
                or state.deadline is not None
                or state.paused_remaining != 0
            ):
                changed = True
            state.status = TimerStatus.IDLE
            state.deadline = None
            state.paused_remaining = 0
            state.warning_sent = False

        state.last_power_state = power_state
        if changed:
            self._persist()
        return []

    def tick(self, now: float) -> list[TimerEvent]:
        """Advance timer evaluation to now and return any warning or power-off events."""
        events: list[TimerEvent] = []
        dirty = False

        for pid, profile in self._profiles.items():
            state = self._states.get(pid)
            if state is None or state.status is not TimerStatus.RUNNING or state.deadline is None:
                continue

            if now >= state.deadline:
                state.status = TimerStatus.IDLE
                state.deadline = None
                state.paused_remaining = 0
                state.warning_sent = False
                events.append(PowerOffDueEvent(profile_id=pid))
                dirty = True
                continue

            remaining = math.ceil(state.deadline - now)
            warn_threshold = max(0, profile.timer.warning_minutes * 60)
            if warn_threshold > 0 and not state.warning_sent and remaining <= warn_threshold:
                state.warning_sent = True
                events.append(WarningDueEvent(profile_id=pid, remaining_seconds=remaining))
                dirty = True

        if dirty:
            self._persist()
        return events

    def set_duration(self, profile_id: str, seconds: int, now: float) -> TimerSnapshot:
        """Override the current session countdown without changing profile defaults."""
        profile = self._profiles[profile_id]
        state = self._states.setdefault(profile_id, _ProfileTimerState())
        self._pending_restore.pop(profile_id, None)
        duration = max(1, int(seconds))
        warn_threshold = max(0, profile.timer.warning_minutes * 60)

        state.status = TimerStatus.RUNNING
        state.deadline = now + duration
        state.paused_remaining = 0
        state.warning_sent = duration <= warn_threshold if warn_threshold > 0 else False
        self._persist()
        return self.snapshot(profile_id, now)

    def adjust_remaining(
        self, profile_id: str, delta_seconds: int, now: float
    ) -> TimerSnapshot:
        """Add or subtract relative seconds from an active or paused countdown."""
        profile = self._profiles[profile_id]
        state = self._states.setdefault(profile_id, _ProfileTimerState())
        warn_threshold = max(0, profile.timer.warning_minutes * 60)
        changed = False

        if state.status is TimerStatus.RUNNING and state.deadline is not None:
            current = math.ceil(max(0.0, state.deadline - now))
            updated = max(60, current + int(delta_seconds))
            state.deadline = now + updated
            if updated > warn_threshold:
                state.warning_sent = False
            changed = True
        elif state.status is TimerStatus.PAUSED:
            updated = max(60, state.paused_remaining + int(delta_seconds))
            state.paused_remaining = updated
            if updated > warn_threshold:
                state.warning_sent = False
            changed = True

        if changed:
            self._persist()
        return self.snapshot(profile_id, now)

    def pause(self, profile_id: str, now: float) -> TimerSnapshot:
        """Pause an active countdown, preserving its remaining seconds."""
        state = self._states.setdefault(profile_id, _ProfileTimerState())
        if state.status is TimerStatus.RUNNING and state.deadline is not None:
            state.paused_remaining = math.ceil(max(1.0, state.deadline - now))
            state.deadline = None
            state.status = TimerStatus.PAUSED
            self._persist()
        return self.snapshot(profile_id, now)

    def resume(self, profile_id: str, now: float) -> TimerSnapshot:
        """Resume a paused countdown from its saved remaining seconds."""
        profile = self._profiles[profile_id]
        state = self._states.setdefault(profile_id, _ProfileTimerState())
        if state.status is TimerStatus.PAUSED and state.paused_remaining > 0:
            warn_threshold = max(0, profile.timer.warning_minutes * 60)
            state.deadline = now + state.paused_remaining
            if state.paused_remaining > warn_threshold:
                state.warning_sent = False
            state.paused_remaining = 0
            state.status = TimerStatus.RUNNING
            self._persist()
        return self.snapshot(profile_id, now)

    def reset(self, profile_id: str, now: float) -> TimerSnapshot:
        """Reset countdown to the TV Profile's default duration."""
        profile = self._profiles[profile_id]
        return self.set_duration(profile_id, profile.timer.default_minutes * 60, now)

    def disable_for_session(self, profile_id: str, now: float) -> TimerSnapshot:
        """Suppress the Power-Off Timer until the television next turns off and wakes."""
        self._pending_restore.pop(profile_id, None)
        state = self._states.setdefault(profile_id, _ProfileTimerState())
        state.status = TimerStatus.DISABLED_FOR_SESSION
        state.deadline = None
        state.paused_remaining = 0
        state.warning_sent = False
        self._persist()
        return self.snapshot(profile_id, now)

    def snapshot(self, profile_id: str, now: float) -> TimerSnapshot:
        """Return an immutable snapshot of a profile's Power-Off Timer."""
        profile = self._profiles[profile_id]
        state = self._states.setdefault(profile_id, _ProfileTimerState())
        remaining = 0
        if state.status is TimerStatus.RUNNING and state.deadline is not None:
            remaining = math.ceil(max(0.0, state.deadline - now))
        elif state.status is TimerStatus.PAUSED:
            remaining = max(0, state.paused_remaining)
        return TimerSnapshot(
            profile_id=profile_id,
            status=state.status,
            remaining_seconds=remaining,
            default_minutes=profile.timer.default_minutes,
            enabled=profile.timer.enabled,
        )

    @staticmethod
    def _restore_pending(
        state: _ProfileTimerState, entry: dict[str, Any], now: float
    ) -> bool:
        status = entry.get("status")
        if status == TimerStatus.RUNNING.value:
            deadline = entry.get("deadline")
            if isinstance(deadline, (int, float)) and deadline > now:
                state.status = TimerStatus.RUNNING
                state.deadline = float(deadline)
                state.paused_remaining = 0
                state.warning_sent = bool(entry.get("warning_sent", False))
                return True
            return False
        if status == TimerStatus.PAUSED.value:
            rem = int(entry.get("paused_remaining", 0))
            if rem > 0:
                state.status = TimerStatus.PAUSED
                state.deadline = None
                state.paused_remaining = rem
                state.warning_sent = bool(entry.get("warning_sent", False))
                return True
        return False

    def _load_persisted(self) -> dict[str, dict[str, Any]]:
        if not self._state_path.exists():
            return {}
        try:
            data = json.loads(self._state_path.read_text(encoding="utf-8"))
            profiles_map = data.get("profiles", {})
            return profiles_map if isinstance(profiles_map, dict) else {}
        except (OSError, ValueError):
            return {}

    def _persist(self) -> None:
        serialized: dict[str, dict[str, Any]] = {}
        for pid, entry in self._pending_restore.items():
            if pid in self._profiles:
                serialized[pid] = entry
        for pid, state in self._states.items():
            if state.status is TimerStatus.RUNNING and state.deadline is not None:
                serialized[pid] = {
                    "status": TimerStatus.RUNNING.value,
                    "deadline": state.deadline,
                    "warning_sent": state.warning_sent,
                }
            elif state.status is TimerStatus.PAUSED and state.paused_remaining > 0:
                serialized[pid] = {
                    "status": TimerStatus.PAUSED.value,
                    "paused_remaining": state.paused_remaining,
                    "warning_sent": state.warning_sent,
                }
        atomic_write_json(self._state_path, {"profiles": serialized})
