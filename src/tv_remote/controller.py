"""Application controller coordinating TV Profiles, Transport Adapters, and Power-Off Timers."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from tv_remote.models import (
    ActionResult,
    AppConfig,
    AppShortcut,
    InputShortcut,
    PowerOffDueEvent,
    PowerState,
    RemoteCommand,
    TimerSnapshot,
    TVProfile,
    VolumeState,
    WarningDueEvent,
)
from tv_remote.profile_store import ProfileStore
from tv_remote.timer_engine import PowerOffTimerEngine
from tv_remote.transport import TransportAdapter, create_transport_adapter
from tv_remote.wake import execute_wake


@dataclass(slots=True)
class TickOutcome:
    """Events and automatic Power Off actions triggered on a timer tick."""

    warnings: list[tuple[TVProfile, int]] = field(default_factory=list)
    power_offs: list[tuple[TVProfile, ActionResult]] = field(default_factory=list)


class RemoteController:
    """Deep orchestration module bridging ProfileStore, Transport Adapters, Wake Strategy, and Power-Off Timers."""

    def __init__(
        self,
        store: ProfileStore | None = None,
        timer_engine: PowerOffTimerEngine | None = None,
        adapter_factory: Callable[[TVProfile], TransportAdapter] = create_transport_adapter,
        wake_fn: Callable[[TVProfile], ActionResult] = execute_wake,
        clock: Callable[[], float] = time.time,
        on_timer_warning: Callable[[TVProfile, int], None] | None = None,
    ) -> None:
        self._lock = threading.RLock()
        self._store = store if store is not None else ProfileStore()
        self._config = self._store.load()
        self._timer_engine = (
            timer_engine
            if timer_engine is not None
            else PowerOffTimerEngine(profiles=self._config.profiles)
        )
        self._timer_engine.set_profiles(self._config.profiles)
        self._adapter_factory = adapter_factory
        self._wake_fn = wake_fn
        self._clock = clock
        self._on_timer_warning = on_timer_warning
        self._adapters: dict[str, TransportAdapter] = {}
        self._power_states: dict[str, PowerState] = {}
        self._volumes: dict[str, VolumeState | None] = {}

    @property
    def config(self) -> AppConfig:
        with self._lock:
            return self._config

    @property
    def active_profile(self) -> TVProfile | None:
        with self._lock:
            return self._find_profile_unlocked(self._config.active_profile_id)

    def _find_profile_unlocked(self, profile_id: str | None) -> TVProfile | None:
        target = profile_id or self._config.active_profile_id
        for p in self._config.profiles:
            if p.id == target:
                return p
        return None

    def _get_adapter(self, profile: TVProfile) -> TransportAdapter:
        with self._lock:
            adapter = self._adapters.get(profile.id)
            if adapter is None:
                adapter = self._adapter_factory(profile)
                self._adapters[profile.id] = adapter
            return adapter

    def _sync_profiles(self, cfg: AppConfig) -> None:
        with self._lock:
            self._config = cfg
            self._adapters.clear()
            self._timer_engine.set_profiles(cfg.profiles)

    def reload(self) -> AppConfig:
        """Reload configuration from ProfileStore and refresh runtime caches."""
        cfg = self._store.load()
        self._sync_profiles(cfg)
        return cfg

    def set_active_profile(self, profile_id: str) -> TVProfile:
        """Switch the Active Profile."""
        cfg = self._store.set_active_profile(profile_id)
        with self._lock:
            self._config = cfg
            profile = self._find_profile_unlocked(profile_id)
            if profile is None:
                raise KeyError(f"Unknown TV Profile id: {profile_id}")
            return profile

    def add_profile(self, profile: TVProfile, *, make_active: bool = True) -> AppConfig:
        cfg = self._store.add_profile(profile, make_active=make_active)
        self._sync_profiles(cfg)
        return cfg

    def update_profile(self, profile: TVProfile) -> AppConfig:
        cfg = self._store.update_profile(profile)
        self._sync_profiles(cfg)
        return cfg

    def delete_profile(self, profile_id: str) -> AppConfig:
        cfg = self._store.delete_profile(profile_id)
        self._sync_profiles(cfg)
        return cfg

    def update_app_settings(
        self,
        *,
        global_hotkey: str | None = None,
        always_on_top: bool | None = None,
        start_minimized: bool | None = None,
        window_width: int | None = None,
        window_height: int | None = None,
    ) -> AppConfig:
        with self._lock:
            cfg = self._store.load()
            if global_hotkey is not None:
                cfg.global_hotkey = global_hotkey
            if always_on_top is not None:
                cfg.always_on_top = always_on_top
            if start_minimized is not None:
                cfg.start_minimized = start_minimized
            if window_width is not None:
                cfg.window_width = max(310, int(window_width))
            if window_height is not None:
                cfg.window_height = max(520, int(window_height))
            self._store.save(cfg)
            self._config = cfg
            return cfg

    def get_power_state(self, profile_id: str | None = None) -> PowerState:
        with self._lock:
            profile = self._find_profile_unlocked(profile_id)
            if profile is None:
                return PowerState.OFFLINE
            return self._power_states.get(profile.id, PowerState.OFFLINE)

    def get_volume_state(self, profile_id: str | None = None) -> VolumeState | None:
        with self._lock:
            profile = self._find_profile_unlocked(profile_id)
            if profile is None:
                return None
            return self._volumes.get(profile.id)

    def poll_profile(
        self, profile_id: str | None = None, *, include_volume: bool = False
    ) -> tuple[PowerState, VolumeState | None]:
        """Probe a TV Profile's live power state (and optionally volume) and sync its timer."""
        with self._lock:
            profile = self._find_profile_unlocked(profile_id)
            if profile is None:
                return PowerState.OFFLINE, None
            adapter = self._get_adapter(profile)

        state = adapter.probe_state()
        volume = adapter.get_volume() if (include_volume and state is PowerState.AWAKE) else None
        awake_seconds: int | None = None
        if state is PowerState.AWAKE:
            with self._lock:
                needs_awake = self._timer_engine.should_query_awake_seconds(
                    profile.id, self._clock()
                )
            if needs_awake:
                awake_seconds = adapter.get_awake_seconds()

        with self._lock:
            self._power_states[profile.id] = state
            if state is not PowerState.AWAKE:
                self._volumes[profile.id] = None
            elif include_volume and volume is not None:
                self._volumes[profile.id] = volume
            self._timer_engine.sync_power_state(
                profile.id, state, self._clock(), awake_seconds=awake_seconds
            )
            return state, self._volumes.get(profile.id)

    def poll_background_profiles(self) -> list[str]:
        """Poll all non-active profiles that have auto-power-off enabled."""
        with self._lock:
            active_id = self._config.active_profile_id
            targets = [
                p.id
                for p in self._config.profiles
                if p.timer.enabled and p.id != active_id
            ]
        for pid in targets:
            self.poll_profile(pid, include_volume=False)
        return targets

    def collect_due_timer_events(
        self,
    ) -> tuple[list[tuple[TVProfile, int]], list[TVProfile]]:
        """Evaluate timers in-memory and return (warnings, profiles_due_for_power_off)."""
        with self._lock:
            events = self._timer_engine.tick(self._clock())
            profile_map = {p.id: p for p in self._config.profiles}

        warnings: list[tuple[TVProfile, int]] = []
        due_off: list[TVProfile] = []
        for event in events:
            profile = profile_map.get(event.profile_id)
            if profile is None:
                continue
            if isinstance(event, WarningDueEvent):
                warnings.append((profile, event.remaining_seconds))
                if self._on_timer_warning is not None:
                    self._on_timer_warning(profile, event.remaining_seconds)
            elif isinstance(event, PowerOffDueEvent):
                due_off.append(profile)
        return warnings, due_off

    def tick_timers(self) -> TickOutcome:
        """Evaluate all Power-Off Timers and execute warning callbacks or automatic Power Off."""
        warnings, due_off = self.collect_due_timer_events()
        outcome = TickOutcome(warnings=warnings)
        for profile in due_off:
            res = self.power_off(profile.id)
            outcome.power_offs.append((profile, res))
        return outcome

    def power_on(self, profile_id: str | None = None) -> ActionResult:
        """Execute idempotent Power On via standby wake when reachable or Wake Strategy when offline."""
        with self._lock:
            profile = self._find_profile_unlocked(profile_id)
            if profile is None:
                return ActionResult(ok=False, message="No TV Profile selected.")
            adapter = self._get_adapter(profile)

        state = adapter.probe_state()
        if state is PowerState.AWAKE:
            with self._lock:
                needs_awake = self._timer_engine.should_query_awake_seconds(
                    profile.id, self._clock()
                )
            awake_seconds = adapter.get_awake_seconds() if needs_awake else None
            with self._lock:
                self._power_states[profile.id] = PowerState.AWAKE
                self._timer_engine.sync_power_state(
                    profile.id,
                    PowerState.AWAKE,
                    self._clock(),
                    awake_seconds=awake_seconds,
                )
            return ActionResult(ok=True, message="TV is already awake.", via="probe")

        if state is PowerState.STANDBY:
            res = adapter.wake_from_standby()
            if res.ok:
                new_state = adapter.probe_state()
                vol = adapter.get_volume() if new_state is PowerState.AWAKE else None
                with self._lock:
                    self._power_states[profile.id] = new_state
                    if new_state is PowerState.AWAKE and vol is not None:
                        self._volumes[profile.id] = vol
                    self._timer_engine.sync_power_state(
                        profile.id,
                        new_state,
                        self._clock(),
                        awake_seconds=0 if new_state is PowerState.AWAKE else None,
                    )
                return res

        return self._wake_fn(profile)

    def power_off(self, profile_id: str | None = None) -> ActionResult:
        """Execute idempotent Power Off using the TV Profile's Transport Adapter."""
        with self._lock:
            profile = self._find_profile_unlocked(profile_id)
            if profile is None:
                return ActionResult(ok=False, message="No TV Profile selected.")
            adapter = self._get_adapter(profile)

        res = adapter.power_off()
        final_state = adapter.probe_state()
        with self._lock:
            self._power_states[profile.id] = final_state
            if final_state is not PowerState.AWAKE:
                self._volumes[profile.id] = None
            self._timer_engine.sync_power_state(
                profile.id, final_state, self._clock()
            )
        return res

    def send_command(
        self, cmd: RemoteCommand, profile_id: str | None = None
    ) -> ActionResult:
        with self._lock:
            profile = self._find_profile_unlocked(profile_id)
            if profile is None:
                return ActionResult(ok=False, message="No TV Profile selected.")
            adapter = self._get_adapter(profile)
        return adapter.send_command(cmd)

    def set_volume(self, level: int, profile_id: str | None = None) -> ActionResult:
        with self._lock:
            profile = self._find_profile_unlocked(profile_id)
            if profile is None:
                return ActionResult(ok=False, message="No TV Profile selected.")
            adapter = self._get_adapter(profile)
        res = adapter.set_volume(level)
        if res.ok:
            with self._lock:
                prev = self._volumes.get(profile.id)
                self._volumes[profile.id] = VolumeState(
                    level=max(0, min(100, int(level))),
                    muted=prev.muted if prev else False,
                )
        return res

    def switch_input(
        self, shortcut: InputShortcut, profile_id: str | None = None
    ) -> ActionResult:
        with self._lock:
            profile = self._find_profile_unlocked(profile_id)
            if profile is None:
                return ActionResult(ok=False, message="No TV Profile selected.")
            adapter = self._get_adapter(profile)
        return adapter.switch_input(shortcut)

    def launch_app(
        self, shortcut: AppShortcut, profile_id: str | None = None
    ) -> ActionResult:
        with self._lock:
            profile = self._find_profile_unlocked(profile_id)
            if profile is None:
                return ActionResult(ok=False, message="No TV Profile selected.")
            adapter = self._get_adapter(profile)
        return adapter.launch_app(shortcut)

    def send_text(self, text: str, profile_id: str | None = None) -> ActionResult:
        with self._lock:
            profile = self._find_profile_unlocked(profile_id)
            if profile is None:
                return ActionResult(ok=False, message="No TV Profile selected.")
            adapter = self._get_adapter(profile)
        return adapter.send_text(text)

    def list_installed_apps(
        self, profile_id: str | None = None
    ) -> list[AppShortcut]:
        with self._lock:
            profile = self._find_profile_unlocked(profile_id)
            if profile is None:
                return []
            adapter = self._get_adapter(profile)
        return adapter.list_installed_apps()

    def timer_snapshot(self, profile_id: str | None = None) -> TimerSnapshot | None:
        with self._lock:
            profile = self._find_profile_unlocked(profile_id)
            if profile is None:
                return None
            return self._timer_engine.snapshot(profile.id, self._clock())

    def set_timer_duration(
        self, seconds: int, profile_id: str | None = None
    ) -> TimerSnapshot | None:
        with self._lock:
            profile = self._find_profile_unlocked(profile_id)
            if profile is None:
                return None
            return self._timer_engine.set_duration(profile.id, seconds, self._clock())

    def adjust_timer(
        self, delta_seconds: int, profile_id: str | None = None
    ) -> TimerSnapshot | None:
        with self._lock:
            profile = self._find_profile_unlocked(profile_id)
            if profile is None:
                return None
            return self._timer_engine.adjust_remaining(
                profile.id, delta_seconds, self._clock()
            )

    def pause_timer(self, profile_id: str | None = None) -> TimerSnapshot | None:
        with self._lock:
            profile = self._find_profile_unlocked(profile_id)
            if profile is None:
                return None
            return self._timer_engine.pause(profile.id, self._clock())

    def resume_timer(self, profile_id: str | None = None) -> TimerSnapshot | None:
        with self._lock:
            profile = self._find_profile_unlocked(profile_id)
            if profile is None:
                return None
            return self._timer_engine.resume(profile.id, self._clock())

    def reset_timer(self, profile_id: str | None = None) -> TimerSnapshot | None:
        with self._lock:
            profile = self._find_profile_unlocked(profile_id)
            if profile is None:
                return None
            return self._timer_engine.reset(profile.id, self._clock())

    def disable_timer_for_session(
        self, profile_id: str | None = None
    ) -> TimerSnapshot | None:
        with self._lock:
            profile = self._find_profile_unlocked(profile_id)
            if profile is None:
                return None
            return self._timer_engine.disable_for_session(profile.id, self._clock())
