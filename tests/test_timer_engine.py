"""Tests for PowerOffTimerEngine seam."""

from __future__ import annotations

from pathlib import Path

from tv_remote.models import (
    PowerOffDueEvent,
    PowerState,
    TimerConfig,
    TimerStatus,
    TVProfile,
    WarningDueEvent,
)
from tv_remote.timer_engine import PowerOffTimerEngine, default_timer_state_path


def _make_profile(
    profile_id: str = "sony",
    enabled: bool = True,
    default_minutes: int = 90,
    warning_minutes: int = 5,
) -> TVProfile:
    return TVProfile(
        id=profile_id,
        name="Sony TV",
        ip="192.168.1.3",
        timer=TimerConfig(
            enabled=enabled,
            default_minutes=default_minutes,
            warning_minutes=warning_minutes,
        ),
    )


def test_sync_awake_starts_countdown_only_when_enabled(tmp_path: Path) -> None:
    enabled_profile = _make_profile("enabled-tv", enabled=True, default_minutes=90)
    disabled_profile = _make_profile("disabled-tv", enabled=False, default_minutes=90)
    engine = PowerOffTimerEngine(
        profiles=[enabled_profile, disabled_profile],
        state_path=tmp_path / "timer_state.json",
    )

    events_a = engine.sync_power_state("enabled-tv", PowerState.AWAKE, now=1000.0)
    events_b = engine.sync_power_state("disabled-tv", PowerState.AWAKE, now=1000.0)

    assert events_a == []
    assert events_b == []

    snap_a = engine.snapshot("enabled-tv", now=1000.0)
    assert snap_a.status is TimerStatus.RUNNING
    assert snap_a.remaining_seconds == 5400
    assert snap_a.default_minutes == 90
    assert snap_a.enabled is True

    snap_b = engine.snapshot("disabled-tv", now=1000.0)
    assert snap_b.status is TimerStatus.IDLE
    assert snap_b.remaining_seconds == 0
    assert snap_b.enabled is False


def test_manual_standby_or_offline_cancels_timer_and_re_arms_on_next_wake(tmp_path: Path) -> None:
    engine = PowerOffTimerEngine(
        profiles=[_make_profile("sony", default_minutes=90)],
        state_path=tmp_path / "timer_state.json",
    )

    engine.sync_power_state("sony", PowerState.AWAKE, now=1000.0)
    engine.sync_power_state("sony", PowerState.STANDBY, now=2000.0)
    snap_off = engine.snapshot("sony", now=2000.0)
    assert snap_off.status is TimerStatus.IDLE
    assert snap_off.remaining_seconds == 0

    engine.sync_power_state("sony", PowerState.AWAKE, now=3000.0)
    snap_reawake = engine.snapshot("sony", now=3000.0)
    assert snap_reawake.status is TimerStatus.RUNNING
    assert snap_reawake.remaining_seconds == 5400

    engine.sync_power_state("sony", PowerState.OFFLINE, now=3500.0)
    assert engine.snapshot("sony", now=3500.0).status is TimerStatus.IDLE


def test_tick_emits_warning_once_and_power_off_on_expiration(tmp_path: Path) -> None:
    engine = PowerOffTimerEngine(
        profiles=[_make_profile("sony", default_minutes=90, warning_minutes=5)],
        state_path=tmp_path / "timer_state.json",
    )
    engine.sync_power_state("sony", PowerState.AWAKE, now=1000.0)

    # Before 5-minute threshold (301s left)
    assert engine.tick(now=6099.0) == []

    # Crossing into <= 300s emits WarningDueEvent once
    warn_events = engine.tick(now=6100.0)
    assert warn_events == [WarningDueEvent(profile_id="sony", remaining_seconds=300)]

    # Subsequent ticks while still > 0 do not repeat warning
    assert engine.tick(now=6200.0) == []

    # Reaching deadline emits PowerOffDueEvent and returns timer to IDLE
    off_events = engine.tick(now=6400.0)
    assert off_events == [PowerOffDueEvent(profile_id="sony")]
    snap = engine.snapshot("sony", now=6400.0)
    assert snap.status is TimerStatus.IDLE
    assert snap.remaining_seconds == 0


def test_set_duration_session_only_and_adjust_remaining_rearms_and_clamps(tmp_path: Path) -> None:
    engine = PowerOffTimerEngine(
        profiles=[_make_profile("sony", default_minutes=90, warning_minutes=5)],
        state_path=tmp_path / "timer_state.json",
    )
    engine.sync_power_state("sony", PowerState.AWAKE, now=1000.0)

    # Set Timer overrides current session to 30m (1800s) without mutating default_minutes
    snap = engine.set_duration("sony", 1800, now=1100.0)
    assert snap.status is TimerStatus.RUNNING
    assert snap.remaining_seconds == 1800
    assert snap.default_minutes == 90

    # Advance until warning triggers (<= 300s)
    warn1 = engine.tick(now=2600.0)
    assert warn1 == [WarningDueEvent(profile_id="sony", remaining_seconds=300)]

    # Extend by +15m (900s -> 1200s remaining) re-arms warning!
    snap = engine.adjust_remaining("sony", 900, now=2600.0)
    assert snap.remaining_seconds == 1200
    assert engine.tick(now=3499.0) == []
    warn2 = engine.tick(now=3500.0)
    assert warn2 == [WarningDueEvent(profile_id="sony", remaining_seconds=300)]

    # Subtracting past zero clamps safely to 60 seconds (1 minute) instead of immediate shutoff
    snap = engine.adjust_remaining("sony", -9999, now=3500.0)
    assert snap.status is TimerStatus.RUNNING
    assert snap.remaining_seconds == 60
    assert engine.tick(now=3500.0) == []

    # Next wake cycle restores default 90 minutes
    engine.sync_power_state("sony", PowerState.STANDBY, now=3510.0)
    engine.sync_power_state("sony", PowerState.AWAKE, now=4000.0)
    assert engine.snapshot("sony", now=4000.0).remaining_seconds == 5400


def test_pause_resume_reset_and_disable_for_session(tmp_path: Path) -> None:
    engine = PowerOffTimerEngine(
        profiles=[_make_profile("sony", default_minutes=90, warning_minutes=5)],
        state_path=tmp_path / "timer_state.json",
    )
    engine.sync_power_state("sony", PowerState.AWAKE, now=1000.0)

    # Pause at 1600s (4800s left); advancing time leaves remaining frozen
    snap = engine.pause("sony", now=1600.0)
    assert snap.status is TimerStatus.PAUSED
    assert snap.remaining_seconds == 4800
    assert engine.tick(now=9999.0) == []
    assert engine.snapshot("sony", now=9999.0).remaining_seconds == 4800

    # Resume starts from frozen 4800s at now=5000.0 -> expires at 9800.0
    snap = engine.resume("sony", now=5000.0)
    assert snap.status is TimerStatus.RUNNING
    assert snap.remaining_seconds == 4800

    # Reset restores default 90m (5400s) from now=5100.0
    snap = engine.reset("sony", now=5100.0)
    assert snap.status is TimerStatus.RUNNING
    assert snap.remaining_seconds == 5400

    # Disable for session suppresses countdown while TV remains AWAKE
    snap = engine.disable_for_session("sony", now=5200.0)
    assert snap.status is TimerStatus.DISABLED_FOR_SESSION
    assert snap.remaining_seconds == 0
    assert engine.sync_power_state("sony", PowerState.AWAKE, now=5300.0) == []
    assert engine.snapshot("sony", now=5300.0).status is TimerStatus.DISABLED_FOR_SESSION
    assert engine.tick(now=20000.0) == []

    # Next OFFLINE -> AWAKE cycle re-arms the automatic timer
    engine.sync_power_state("sony", PowerState.OFFLINE, now=21000.0)
    engine.sync_power_state("sony", PowerState.AWAKE, now=22000.0)
    snap_rearmed = engine.snapshot("sony", now=22000.0)
    assert snap_rearmed.status is TimerStatus.RUNNING
    assert snap_rearmed.remaining_seconds == 5400


def test_persisted_deadlines_resume_discard_expired_and_isolate_profiles(tmp_path: Path) -> None:
    state_path = tmp_path / "TVRemote" / "timer_state.json"
    p1 = _make_profile("tv-one", default_minutes=90, warning_minutes=5)
    p2 = _make_profile("tv-two", default_minutes=30, warning_minutes=5)

    engine1 = PowerOffTimerEngine(profiles=[p1, p2], state_path=state_path)
    engine1.sync_power_state("tv-one", PowerState.AWAKE, now=1000.0)  # deadline 6400
    engine1.set_duration("tv-one", 2400, now=1200.0)                  # override deadline 3600
    engine1.sync_power_state("tv-two", PowerState.AWAKE, now=1200.0)  # deadline 3000

    # Restart at now=3200: tv-one still has 400s left; tv-two expired (3000 <= 3200)
    engine2 = PowerOffTimerEngine(profiles=[p1, p2], state_path=state_path)
    ev1 = engine2.sync_power_state("tv-one", PowerState.AWAKE, now=3200.0)
    ev2 = engine2.sync_power_state("tv-two", PowerState.AWAKE, now=3200.0)

    assert ev1 == []
    assert ev2 == []
    assert engine2.snapshot("tv-one", now=3200.0).remaining_seconds == 400
    # Expired deadline for tv-two was discarded (no immediate power-off); starts fresh 30m
    assert engine2.snapshot("tv-two", now=3200.0).remaining_seconds == 1800

    # Restart while tv-one is OFFLINE cancels persisted deadline cleanly
    engine3 = PowerOffTimerEngine(profiles=[p1, p2], state_path=state_path)
    engine3.sync_power_state("tv-one", PowerState.OFFLINE, now=3300.0)
    assert engine3.snapshot("tv-one", now=3300.0).status is TimerStatus.IDLE
    assert engine3.snapshot("tv-two", now=3300.0).status is TimerStatus.IDLE

    # Re-opening while tv-one wakes starts fresh 90m default
    engine4 = PowerOffTimerEngine(profiles=[p1, p2], state_path=state_path)
    engine4.sync_power_state("tv-one", PowerState.AWAKE, now=3400.0)
    assert engine4.snapshot("tv-one", now=3400.0).remaining_seconds == 5400


def test_default_timer_state_path_uses_appdata(monkeypatch) -> None:
    monkeypatch.setenv("APPDATA", r"C:\Users\Test\AppData\Roaming")
    assert default_timer_state_path() == Path(r"C:\Users\Test\AppData\Roaming\TVRemote\timer_state.json")


def test_sync_awake_subtracts_existing_tv_awake_duration(tmp_path: Path) -> None:
    engine = PowerOffTimerEngine(
        profiles=[
            _make_profile("sony", default_minutes=90),
            _make_profile("sony-over", default_minutes=90),
        ],
        state_path=tmp_path / "timer_state.json",
    )

    # TV has already been awake for 40 minutes (2400s) before app launched
    engine.sync_power_state("sony", PowerState.AWAKE, now=5000.0, awake_seconds=2400)
    assert engine.snapshot("sony", now=5000.0).remaining_seconds == 3000

    # If TV was already awake > 90m (6000s), clamp safely to 60s rather than instant shutoff
    engine.sync_power_state("sony-over", PowerState.AWAKE, now=5000.0, awake_seconds=6000)
    assert engine.snapshot("sony-over", now=5000.0).remaining_seconds == 60






