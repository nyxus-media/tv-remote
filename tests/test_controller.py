"""Tests for RemoteController orchestration seam."""

from __future__ import annotations

from pathlib import Path

from tv_remote.controller import RemoteController
from tv_remote.models import (
    ActionResult,
    AppConfig,
    AppShortcut,
    InputShortcut,
    PowerState,
    RemoteCommand,
    TimerConfig,
    TimerStatus,
    TransportKind,
    TVProfile,
    VolumeState,
)
from tv_remote.profile_store import ProfileStore
from tv_remote.timer_engine import PowerOffTimerEngine


class FakeAdapter:
    def __init__(
        self,
        power_state: PowerState = PowerState.AWAKE,
        volume: VolumeState | None = None,
        awake_seconds: int | None = None,
    ) -> None:
        self.power_state = power_state
        self.volume = volume or VolumeState(level=10, muted=False)
        self.awake_seconds = awake_seconds
        self.commands: list[RemoteCommand] = []
        self.volumes_set: list[int] = []
        self.inputs_switched: list[InputShortcut] = []
        self.apps_launched: list[AppShortcut] = []
        self.texts_sent: list[str] = []
        self.wake_standby_count = 0
        self.power_off_count = 0

    def probe_state(self) -> PowerState:
        return self.power_state

    def get_awake_seconds(self) -> int | None:
        return self.awake_seconds if self.power_state is PowerState.AWAKE else None

    def get_volume(self) -> VolumeState | None:
        return self.volume

    def wake_from_standby(self) -> ActionResult:
        self.wake_standby_count += 1
        if self.power_state is PowerState.OFFLINE:
            return ActionResult(ok=False, message="Offline", via="fake")
        self.power_state = PowerState.AWAKE
        return ActionResult(ok=True, message="Woken", via="fake")

    def send_command(self, cmd: RemoteCommand) -> ActionResult:
        self.commands.append(cmd)
        return ActionResult(ok=True, via="fake")

    def set_volume(self, level: int) -> ActionResult:
        self.volumes_set.append(level)
        self.volume = VolumeState(level=level, muted=self.volume.muted)
        return ActionResult(ok=True, via="fake")

    def switch_input(self, shortcut: InputShortcut) -> ActionResult:
        self.inputs_switched.append(shortcut)
        return ActionResult(ok=True, via="fake")

    def launch_app(self, shortcut: AppShortcut) -> ActionResult:
        self.apps_launched.append(shortcut)
        return ActionResult(ok=True, via="fake")

    def send_text(self, text: str) -> ActionResult:
        self.texts_sent.append(text)
        return ActionResult(ok=True, via="fake")

    def power_off(self) -> ActionResult:
        self.power_off_count += 1
        self.power_state = PowerState.STANDBY
        return ActionResult(ok=True, via="fake")

    def list_installed_apps(self) -> list[AppShortcut]:
        return []


def test_polling_and_timer_expiration_warn_and_power_off(tmp_path: Path) -> None:
    now = 1000.0
    p1 = TVProfile(
        id="sony",
        name="Living Room Sony",
        ip="192.168.1.3",
        timer=TimerConfig(enabled=True, default_minutes=90, warning_minutes=5),
    )
    store = ProfileStore(tmp_path / "profiles.json")
    store.save(AppConfig(active_profile_id="sony", profiles=[p1]))
    timer = PowerOffTimerEngine(profiles=[p1], state_path=tmp_path / "timer_state.json")

    fake_adapter = FakeAdapter(power_state=PowerState.AWAKE, volume=VolumeState(level=15, muted=False))
    warnings: list[tuple[str, int]] = []

    ctrl = RemoteController(
        store=store,
        timer_engine=timer,
        adapter_factory=lambda _p: fake_adapter,
        wake_fn=lambda p: ActionResult(ok=True, via="fake_wake"),
        clock=lambda: now,
        on_timer_warning=lambda profile, rem: warnings.append((profile.id, rem)),
    )

    state, vol = ctrl.poll_profile("sony", include_volume=True)
    assert state is PowerState.AWAKE
    assert vol == VolumeState(level=15, muted=False)
    assert ctrl.timer_snapshot("sony").status is TimerStatus.RUNNING
    assert ctrl.timer_snapshot("sony").remaining_seconds == 5400

    # Cross 5-minute warning threshold
    now = 6100.0
    outcome = ctrl.tick_timers()
    assert warnings == [("sony", 300)]
    assert len(outcome.warnings) == 1
    assert fake_adapter.power_off_count == 0

    # Reach expiration -> automatic Power Off executed
    now = 6400.0
    outcome = ctrl.tick_timers()
    assert len(outcome.power_offs) == 1
    assert fake_adapter.power_off_count == 1
    assert ctrl.get_power_state("sony") is PowerState.STANDBY
    assert ctrl.timer_snapshot("sony").status is TimerStatus.IDLE


def test_switching_active_profile_routes_actions_while_background_timer_runs(tmp_path: Path) -> None:
    now = 1000.0
    p1 = TVProfile(
        id="sony",
        name="Living Room Sony",
        ip="192.168.1.3",
        timer=TimerConfig(enabled=True, default_minutes=30, warning_minutes=5),
    )
    p2 = TVProfile(
        id="bedroom",
        name="Bedroom Android TV",
        ip="192.168.1.44",
        transport=TransportKind.ANDROID_ADB,
        timer=TimerConfig(enabled=False, default_minutes=60, warning_minutes=5),
    )
    store = ProfileStore(tmp_path / "profiles.json")
    store.save(AppConfig(active_profile_id="sony", profiles=[p1, p2]))
    timer = PowerOffTimerEngine(profiles=[p1, p2], state_path=tmp_path / "timer_state.json")

    adapters = {
        "sony": FakeAdapter(power_state=PowerState.AWAKE),
        "bedroom": FakeAdapter(power_state=PowerState.OFFLINE),
    }
    woken_ids: list[str] = []

    ctrl = RemoteController(
        store=store,
        timer_engine=timer,
        adapter_factory=lambda p: adapters[p.id],
        wake_fn=lambda p: (woken_ids.append(p.id), ActionResult(ok=True, via="fake"))[1],
        clock=lambda: now,
    )

    # Start Living Room timer while it is active
    ctrl.poll_profile("sony")
    assert ctrl.timer_snapshot("sony").remaining_seconds == 1800

    # Switch Active Profile to Bedroom TV (starts OFFLINE, Power On triggers wake_fn)
    ctrl.set_active_profile("bedroom")
    assert ctrl.active_profile.id == "bedroom"

    ctrl.power_on()
    adapters["bedroom"].power_state = PowerState.AWAKE
    ctrl.send_command(RemoteCommand.HOME)
    ctrl.set_volume(33)
    ctrl.switch_input(InputShortcut(label="HDMI 2", ircc_name="Hdmi2"))
    ctrl.launch_app(AppShortcut(label="Plex", package="com.plexapp.android"))
    ctrl.send_text("search query")

    assert woken_ids == ["bedroom"]
    assert adapters["bedroom"].commands == [RemoteCommand.HOME]
    assert adapters["bedroom"].volumes_set == [33]
    assert len(adapters["bedroom"].inputs_switched) == 1
    assert len(adapters["bedroom"].apps_launched) == 1
    assert adapters["bedroom"].texts_sent == ["search query"]
    assert adapters["sony"].commands == []

    # Background polling still updates non-active auto-power-off profiles, and expiration turns Sony off
    ctrl.poll_background_profiles()
    now = 2800.0
    outcome = ctrl.tick_timers()
    assert [p.id for p, _res in outcome.power_offs] == ["sony"]
    assert adapters["sony"].power_off_count == 1
    assert adapters["bedroom"].power_off_count == 0


def test_controller_power_on_wakes_shallow_standby_via_adapter_and_uses_wol_when_offline(tmp_path: Path) -> None:
    now = 1000.0
    p1 = TVProfile(
        id="sony",
        name="Living Room Sony",
        ip="192.168.1.3",
        timer=TimerConfig(enabled=True, default_minutes=90, warning_minutes=5),
    )
    store = ProfileStore(tmp_path / "profiles.json")
    store.save(AppConfig(active_profile_id="sony", profiles=[p1]))
    timer = PowerOffTimerEngine(profiles=[p1], state_path=tmp_path / "timer_state.json")

    adapter = FakeAdapter(power_state=PowerState.STANDBY)
    wol_calls: list[str] = []

    ctrl = RemoteController(
        store=store,
        timer_engine=timer,
        adapter_factory=lambda _p: adapter,
        wake_fn=lambda p: (wol_calls.append(p.id), ActionResult(ok=True, via="wol"))[1],
        clock=lambda: now,
    )

    # Shallow standby: wakes via adapter.wake_from_standby(), NOT WoL-only
    res_standby = ctrl.power_on("sony")
    assert res_standby.ok is True
    assert wol_calls == []
    assert ctrl.get_power_state("sony") is PowerState.AWAKE

    # Already awake: idempotent, neither WoL nor redundant standby wake
    res_awake = ctrl.power_on("sony")
    assert res_awake.ok is True
    assert wol_calls == []

    # Offline (deep sleep): dispatches Wake Strategy (WoL / Webhook)
    adapter.power_state = PowerState.OFFLINE
    res_offline = ctrl.power_on("sony")
    assert res_offline.ok is True
    assert wol_calls == ["sony"]


def test_controller_initial_poll_accounts_for_tv_existing_awake_duration(tmp_path: Path) -> None:
    now = 5000.0
    p1 = TVProfile(
        id="sony",
        name="Living Room Sony",
        ip="192.168.1.3",
        timer=TimerConfig(enabled=True, default_minutes=90, warning_minutes=5),
    )
    store = ProfileStore(tmp_path / "profiles.json")
    store.save(AppConfig(active_profile_id="sony", profiles=[p1]))
    timer = PowerOffTimerEngine(profiles=[p1], state_path=tmp_path / "timer_state.json")

    adapter = FakeAdapter(power_state=PowerState.AWAKE, awake_seconds=3600)
    ctrl = RemoteController(
        store=store,
        timer_engine=timer,
        adapter_factory=lambda _p: adapter,
        wake_fn=lambda _p: ActionResult(ok=True),
        clock=lambda: now,
    )

    ctrl.poll_profile("sony")
    snap = ctrl.timer_snapshot("sony")
    assert snap.status is TimerStatus.RUNNING
    assert snap.remaining_seconds == 1800


def test_updating_profile_apps_adds_reorders_and_clears_all_apps(tmp_path: Path) -> None:
    p1 = TVProfile(
        id="sony",
        name="Living Room Sony",
        ip="192.168.1.3",
        apps=[
            AppShortcut(label="Plex", package="com.plexapp.android"),
            AppShortcut(label="Netflix", package="com.netflix.ninja"),
        ],
    )
    store = ProfileStore(tmp_path / "profiles.json")
    store.save(AppConfig(active_profile_id="sony", profiles=[p1]))
    timer = PowerOffTimerEngine(profiles=[p1], state_path=tmp_path / "timer_state.json")
    ctrl = RemoteController(store=store, timer_engine=timer)

    # Add and reorder
    p1.apps = [
        AppShortcut(label="SmartTube", package="org.smarttube.stable"),
        AppShortcut(label="Netflix", package="com.netflix.ninja"),
        AppShortcut(label="Plex", package="com.plexapp.android"),
    ]
    ctrl.update_profile(p1)
    reloaded = store.load().profiles[0]
    assert [a.label for a in reloaded.apps] == ["SmartTube", "Netflix", "Plex"]

    # Remove all apps
    p1.apps = []
    ctrl.update_profile(p1)
    assert store.load().profiles[0].apps == []
    assert ctrl.active_profile.apps == []




