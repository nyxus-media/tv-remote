"""Tests for TransportAdapter seam (SonyBraviaHybridAdapter & AdbTransportAdapter)."""

from __future__ import annotations

import json

from tv_remote.models import (
    AppShortcut,
    InputShortcut,
    PowerState,
    RemoteCommand,
    TransportKind,
    TVProfile,
    VolumeState,
)
from tv_remote.transport import AdbTransportAdapter, SonyBraviaHybridAdapter


class FakeAdbRunner:
    def __init__(self, responses: dict[tuple[str, ...], tuple[int, str, str]] | None = None) -> None:
        self.responses = responses or {}
        self.calls: list[tuple[str, list[str]]] = []

    def run(self, endpoint: str, args: list[str], timeout: float = 5.0) -> tuple[int, str, str]:
        self.calls.append((endpoint, list(args)))
        return self.responses.get(tuple(args), (0, "", ""))


def test_offline_probe_short_circuits_without_http_or_adb() -> None:
    profile = TVProfile(
        id="sony",
        name="Sony",
        ip="192.168.1.3",
        transport=TransportKind.SONY_BRAVIA_HYBRID,
        adb_port=5555,
    )
    http_calls: list[tuple[str, dict[str, str], bytes]] = []
    adb = FakeAdbRunner()

    def never_http(url: str, headers: dict[str, str], body: bytes) -> tuple[int, str]:
        http_calls.append((url, headers, body))
        raise AssertionError("HTTP must not be called when ports are closed")

    def closed_probe(host: str, port: int, timeout: float) -> bool:
        return False

    sony = SonyBraviaHybridAdapter(
        profile=profile,
        tcp_probe=closed_probe,
        http_post=never_http,
        adb_runner=adb,
    )
    generic = AdbTransportAdapter(
        profile=profile,
        tcp_probe=closed_probe,
        adb_runner=adb,
    )

    assert sony.probe_state() is PowerState.OFFLINE
    assert generic.probe_state() is PowerState.OFFLINE
    assert http_calls == []
    assert adb.calls == []


def test_sony_probe_state_and_get_volume_parse_json_rpc() -> None:
    profile = TVProfile(
        id="sony",
        name="Sony",
        ip="192.168.1.3",
        transport=TransportKind.SONY_BRAVIA_HYBRID,
    )
    power_status = "active"

    def open_port_80(host: str, port: int, timeout: float) -> bool:
        return port == 80

    def fake_http(url: str, headers: dict[str, str], body: bytes) -> tuple[int, str]:
        payload = json.loads(body.decode("utf-8"))
        if url.endswith("/sony/system") and payload["method"] == "getPowerStatus":
            return 200, json.dumps({"result": [{"status": power_status}], "id": 1})
        if url.endswith("/sony/audio") and payload["method"] == "getVolumeInformation":
            return 200, json.dumps(
                {
                    "result": [
                        [
                            {"target": "headphone", "volume": 12, "mute": True, "maxVolume": 100, "minVolume": 0},
                            {"target": "speaker", "volume": 5, "mute": False, "maxVolume": 100, "minVolume": 0},
                        ]
                    ],
                    "id": 1,
                }
            )
        raise AssertionError(f"Unexpected HTTP call: {url} {payload}")

    adapter = SonyBraviaHybridAdapter(
        profile=profile,
        tcp_probe=open_port_80,
        http_post=fake_http,
        adb_runner=FakeAdbRunner(),
    )

    assert adapter.probe_state() is PowerState.AWAKE
    assert adapter.get_volume() == VolumeState(level=5, muted=False, min_volume=0, max_volume=100)

    power_status = "standby"
    assert adapter.probe_state() is PowerState.STANDBY


def test_sony_psk_caches_ircc_sends_soap_sets_volume_and_uses_adb_for_play_pause_and_text() -> None:
    profile = TVProfile(
        id="sony",
        name="Sony",
        ip="192.168.1.3",
        transport=TransportKind.SONY_BRAVIA_HYBRID,
        sony_psk="0000",
    )
    ircc_fetch_count = 0
    soap_bodies: list[tuple[dict[str, str], str]] = []
    volume_calls: list[dict] = []

    def all_open(host: str, port: int, timeout: float) -> bool:
        return True

    def fake_http(url: str, headers: dict[str, str], body: bytes) -> tuple[int, str]:
        nonlocal ircc_fetch_count
        if url.endswith("/sony/system"):
            payload = json.loads(body.decode("utf-8"))
            if payload["method"] == "getRemoteControllerInfo":
                ircc_fetch_count += 1
                return 200, json.dumps(
                    {
                        "result": [
                            {"bundled": True},
                            [
                                {"name": "Home", "value": "IRCC_HOME=="},
                                {"name": "Hdmi1", "value": "IRCC_HDMI1=="},
                            ],
                        ],
                        "id": 1,
                    }
                )
        if url.endswith("/sony/IRCC"):
            soap_bodies.append((dict(headers), body.decode("utf-8")))
            return 200, "<s:Envelope/>"
        if url.endswith("/sony/audio"):
            payload = json.loads(body.decode("utf-8"))
            volume_calls.append(payload)
            return 200, json.dumps({"result": [0], "id": 1})
        raise AssertionError(f"Unexpected HTTP call: {url}")

    adb = FakeAdbRunner()
    adapter = SonyBraviaHybridAdapter(
        profile=profile,
        tcp_probe=all_open,
        http_post=fake_http,
        adb_runner=adb,
    )

    assert adapter.send_command(RemoteCommand.HOME).ok is True
    assert adapter.switch_input(InputShortcut(label="HDMI 1", ircc_name="Hdmi1")).ok is True
    assert ircc_fetch_count == 1  # lazily cached after first fetch
    assert len(soap_bodies) == 2
    assert soap_bodies[0][0]["X-Auth-PSK"] == "0000"
    assert '"urn:schemas-sony-com:service:IRCC:1#X_SendIRCC"' in soap_bodies[0][0]["SOAPACTION"]
    assert "<IRCCCode>IRCC_HOME==</IRCCCode>" in soap_bodies[0][1]
    assert "<IRCCCode>IRCC_HDMI1==</IRCCCode>" in soap_bodies[1][1]

    assert adapter.set_volume(22).ok is True
    assert volume_calls[0]["method"] == "setAudioVolume"
    assert volume_calls[0]["params"] == [{"target": "speaker", "volume": "22"}]

    # PLAY_PAUSE and send_text go through ADB even when PSK is configured
    assert adapter.send_command(RemoteCommand.PLAY_PAUSE).ok is True
    assert adapter.send_text("hello tv").ok is True
    assert adb.calls == [
        ("192.168.1.3:5555", ["shell", "input", "keyevent", "85"]),
        ("192.168.1.3:5555", ["shell", "input", "text", "hello%stv"]),
    ]


def test_sony_falls_back_to_adb_when_psk_blank_or_403_and_explains_hdmi_requirement() -> None:
    profile_no_psk = TVProfile(
        id="sony",
        name="Sony",
        ip="192.168.1.3",
        transport=TransportKind.SONY_BRAVIA_HYBRID,
        sony_psk="",
    )
    adb = FakeAdbRunner(
        responses={
            ("shell", "dumpsys", "power"): (0, "mWakefulness=Awake", ""),
        }
    )

    def all_open(host: str, port: int, timeout: float) -> bool:
        return True

    def forbidden_http(url: str, headers: dict[str, str], body: bytes) -> tuple[int, str]:
        return 403, json.dumps({"error": [403, "Forbidden"]})

    adapter = SonyBraviaHybridAdapter(
        profile=profile_no_psk,
        tcp_probe=all_open,
        http_post=forbidden_http,
        adb_runner=adb,
        sleep_fn=lambda _s: None,
    )

    assert adapter.send_command(RemoteCommand.UP).ok is True
    assert adapter.set_volume(18).ok is True
    assert adapter.power_off().ok is True

    hdmi_res = adapter.switch_input(InputShortcut(label="HDMI 1", ircc_name="Hdmi1"))
    assert hdmi_res.ok is False
    assert "Pre-Shared Key" in hdmi_res.message

    # Even if PSK is configured wrong and TV returns 403, still falls back to ADB
    profile_bad_psk = TVProfile(
        id="sony",
        name="Sony",
        ip="192.168.1.3",
        transport=TransportKind.SONY_BRAVIA_HYBRID,
        sony_psk="wrong",
    )
    adb2 = FakeAdbRunner(
        responses={
            ("shell", "dumpsys", "power"): (0, "mWakefulness=Awake", ""),
        }
    )
    adapter2 = SonyBraviaHybridAdapter(
        profile=profile_bad_psk,
        tcp_probe=all_open,
        http_post=forbidden_http,
        adb_runner=adb2,
        sleep_fn=lambda _s: None,
    )
    assert adapter2.set_volume(18).ok is True
    assert adapter2.power_off().ok is True
    assert any(args == ["shell", "media", "volume", "--stream", "3", "--set", "18"] for _, args in adb2.calls)
    assert any(args == ["shell", "input", "keyevent", "26"] for _, args in adb2.calls)


def test_adb_text_escaping_app_launch_power_off_fallback_and_app_scan() -> None:
    profile = TVProfile(
        id="generic",
        name="Generic Android TV",
        ip="192.168.1.44",
        transport=TransportKind.ANDROID_ADB,
    )
    adb = FakeAdbRunner(
        responses={
            ("shell", "monkey", "-p", "com.example.mobile", "-c", "android.intent.category.LEANBACK_LAUNCHER", "1"): (
                1,
                "** No activities found to run, monkey aborted.",
                "",
            ),
            ("shell", "monkey", "-p", "com.example.mobile", "-c", "android.intent.category.LAUNCHER", "1"): (
                0,
                "Events injected: 1",
                "",
            ),
            ("shell", "dumpsys", "power"): (0, "mWakefulness=Awake", ""),
            ("shell", "pm", "list", "packages", "-3"): (
                0,
                "package:org.smarttube.stable\npackage:com.plexapp.android\n",
                "",
            ),
            ("shell", "pm", "list", "packages"): (
                0,
                "package:android\npackage:com.netflix.ninja\npackage:com.google.android.youtube.tv\n",
                "",
            ),
        }
    )

    def open_adb(host: str, port: int, timeout: float) -> bool:
        return port == 5555

    adapter = AdbTransportAdapter(
        profile=profile, tcp_probe=open_adb, adb_runner=adb, sleep_fn=lambda _s: None
    )

    # Text escaping
    assert adapter.send_text("hello world & 'test'").ok is True
    assert adb.calls[-1][1] == ["shell", "input", "text", r"hello%sworld%s\&%s\'test\'"]

    # Launch app falls back from LEANBACK_LAUNCHER to LAUNCHER
    assert adapter.launch_app(AppShortcut(label="Mobile App", package="com.example.mobile")).ok is True

    # Power off tries KEYCODE_POWER (26), sees still AWAKE, and falls back to KEYCODE_TV_POWER (177)
    assert adapter.power_off().ok is True
    keyevents = [args[-1] for _, args in adb.calls if args[:3] == ["shell", "input", "keyevent"]]
    assert keyevents == ["127", "26", "177"]

    # App scan merges 3rd-party packages and known streaming system apps cleanly
    apps = adapter.list_installed_apps()
    packages = [a.package for a in apps]
    assert "org.smarttube.stable" in packages
    assert "com.plexapp.android" in packages
    assert "com.netflix.ninja" in packages
    assert "com.google.android.youtube.tv" in packages


def test_sony_power_off_with_psk_pauses_media_then_calls_set_power_status() -> None:
    profile = TVProfile(
        id="sony",
        name="Sony",
        ip="192.168.1.3",
        transport=TransportKind.SONY_BRAVIA_HYBRID,
        sony_psk="0000",
    )
    rpc_calls: list[dict] = []

    def all_open(host: str, port: int, timeout: float) -> bool:
        return True

    def fake_http(url: str, headers: dict[str, str], body: bytes) -> tuple[int, str]:
        payload = json.loads(body.decode("utf-8"))
        rpc_calls.append(payload)
        if payload["method"] == "getPowerStatus":
            return 200, json.dumps({"result": [{"status": "active"}], "id": 1})
        return 200, json.dumps({"result": [], "id": 1})

    adb = FakeAdbRunner()
    adapter = SonyBraviaHybridAdapter(
        profile=profile,
        tcp_probe=all_open,
        http_post=fake_http,
        adb_runner=adb,
    )

    assert adapter.power_off().ok is True
    assert adb.calls == [("192.168.1.3:5555", ["shell", "input", "keyevent", "127"])]
    assert [c["method"] for c in rpc_calls] == ["getPowerStatus", "setPowerStatus"]
    assert rpc_calls[1]["params"] == [{"status": False}]


def test_adb_get_awake_seconds_parses_dumpsys_last_wake_time() -> None:
    profile = TVProfile(
        id="sony",
        name="Sony",
        ip="192.168.1.3",
        transport=TransportKind.ANDROID_ADB,
    )
    dumpsys_awake = (
        "  mWakefulness=Awake\n"
        "  mWakefulnessChanging=false\n"
        "  mLastWakeTime=181000967 (660162 ms ago)\n"
        "  mLastSleepTime=180976662 (684467 ms ago)\n"
    )
    adb = FakeAdbRunner(
        responses={("shell", "dumpsys", "power"): (0, dumpsys_awake, "")}
    )
    adapter = AdbTransportAdapter(
        profile=profile,
        tcp_probe=lambda _h, _p, _t: True,
        adb_runner=adb,
        sleep_fn=lambda _s: None,
    )
    assert adapter.get_awake_seconds() == 660

    adb_asleep = FakeAdbRunner(
        responses={("shell", "dumpsys", "power"): (0, "  mWakefulness=Asleep\n", "")}
    )
    asleep_adapter = AdbTransportAdapter(
        profile=profile,
        tcp_probe=lambda _h, _p, _t: True,
        adb_runner=adb_asleep,
        sleep_fn=lambda _s: None,
    )
    assert asleep_adapter.get_awake_seconds() is None


def test_adb_power_off_is_idempotent_when_already_standby_or_offline() -> None:
    profile = TVProfile(
        id="sony",
        name="Sony",
        ip="192.168.1.3",
        transport=TransportKind.ANDROID_ADB,
    )
    adb_standby = FakeAdbRunner(
        responses={("shell", "dumpsys", "power"): (0, "  mWakefulness=Asleep\n", "")}
    )
    standby_adapter = AdbTransportAdapter(
        profile=profile,
        tcp_probe=lambda _h, _p, _t: True,
        adb_runner=adb_standby,
        sleep_fn=lambda _s: None,
    )
    res_standby = standby_adapter.power_off()
    assert res_standby.ok is True
    assert not any("keyevent" in args for _ep, args in adb_standby.calls)

    adb_offline = FakeAdbRunner()
    offline_adapter = AdbTransportAdapter(
        profile=profile,
        tcp_probe=lambda _h, _p, _t: False,
        adb_runner=adb_offline,
        sleep_fn=lambda _s: None,
    )
    res_offline = offline_adapter.power_off()
    assert res_offline.ok is True
    assert adb_offline.calls == []


def test_adb_wake_from_standby_wakes_standby_and_is_idempotent_when_awake() -> None:
    profile = TVProfile(
        id="sony",
        name="Sony",
        ip="192.168.1.3",
        transport=TransportKind.ANDROID_ADB,
    )
    dumpsys_states = ["  mWakefulness=Asleep\n", "  mWakefulness=Asleep\n", "  mWakefulness=Awake\n"]

    class SteppingAdbRunner(FakeAdbRunner):
        def run(self, endpoint: str, args: list[str], timeout: float = 5.0):
            self.calls.append((endpoint, list(args)))
            if args == ["shell", "dumpsys", "power"] and dumpsys_states:
                return 0, dumpsys_states.pop(0), ""
            return 0, "", ""

    adb_standby = SteppingAdbRunner()
    standby_adapter = AdbTransportAdapter(
        profile=profile,
        tcp_probe=lambda _h, _p, _t: True,
        adb_runner=adb_standby,
        sleep_fn=lambda _s: None,
    )
    res_wake = standby_adapter.wake_from_standby()
    assert res_wake.ok is True
    keyevents = [args[-1] for _ep, args in adb_standby.calls if args[:3] == ["shell", "input", "keyevent"]]
    assert keyevents == ["224", "26"]

    adb_awake = FakeAdbRunner(
        responses={("shell", "dumpsys", "power"): (0, "  mWakefulness=Awake\n", "")}
    )
    awake_adapter = AdbTransportAdapter(
        profile=profile,
        tcp_probe=lambda _h, _p, _t: True,
        adb_runner=adb_awake,
        sleep_fn=lambda _s: None,
    )
    res_already = awake_adapter.wake_from_standby()
    assert res_already.ok is True
    assert not any("keyevent" in args for _ep, args in adb_awake.calls)

    adb_offline = FakeAdbRunner()
    offline_adapter = AdbTransportAdapter(
        profile=profile,
        tcp_probe=lambda _h, _p, _t: False,
        adb_runner=adb_offline,
        sleep_fn=lambda _s: None,
    )
    assert offline_adapter.wake_from_standby().ok is False
    assert adb_offline.calls == []


def test_adb_list_installed_apps_includes_leanback_launchable_activities() -> None:
    profile = TVProfile(
        id="sony",
        name="Sony",
        ip="192.168.1.3",
        transport=TransportKind.ANDROID_ADB,
    )
    leanback_out = (
        "16 activities found:\n"
        "  Activity #0:\n"
        "    priority=0 preferredOrder=0 match=0x108000 specificIndex=-1 isDefault=true\n"
        "    com.android.vending/com.google.android.finsky.tvmainactivity.TvMainActivity\n"
        "  Activity #1:\n"
        "    priority=0 preferredOrder=0 match=0x108000 specificIndex=-1 isDefault=true\n"
        "    com.spocky.projengmenu/.ui.home.MainActivity\n"
        "  Activity #2:\n"
        "    priority=0 preferredOrder=0 match=0x108000 specificIndex=-1 isDefault=false\n"
        "    com.spocky.projengmenu/.ui.guidedActions.activities.input.SourceHDMI1Activity\n"
        "  Activity #3:\n"
        "    com.sony.dtv.smartmediaapp/.MainActivity\n"
        "  Activity #4:\n"
        "    com.sony.dtv.osat.music/com.sonyericsson.music.MusicActivity\n"
        "  Activity #5:\n"
        "    screnmirroring.com/.StartScreenMirroringHomeActivity\n"
        "  Activity #6:\n"
        "    flar2.homebutton/a.a\n"
    )
    adb = FakeAdbRunner(
        responses={
            (
                "shell",
                "cmd",
                "package",
                "query-activities",
                "--brief",
                "-a",
                "android.intent.action.MAIN",
                "-c",
                "android.intent.category.LEANBACK_LAUNCHER",
            ): (0, leanback_out, ""),
            ("shell", "pm", "list", "packages", "-3"): (
                0,
                "package:com.spocky.projengmenu\npackage:org.smarttube.stable\n",
                "",
            ),
            ("shell", "pm", "list", "packages"): (
                0,
                "package:com.netflix.ninja\n",
                "",
            ),
        }
    )
    adapter = AdbTransportAdapter(
        profile=profile,
        tcp_probe=lambda _h, _p, _t: True,
        adb_runner=adb,
        sleep_fn=lambda _s: None,
    )

    apps = adapter.list_installed_apps()
    by_pkg = {a.package: a.label for a in apps}
    assert by_pkg["com.android.vending"] == "Google Play Store"
    assert by_pkg["com.spocky.projengmenu"] == "Projectivy Launcher"
    assert by_pkg["flar2.homebutton"] == "Button Mapper"
    assert by_pkg["com.sony.dtv.smartmediaapp"] == "Media Player"
    assert by_pkg["com.sony.dtv.osat.music"] == "Music"
    assert by_pkg["screnmirroring.com"] == "Screen Mirroring"
    assert by_pkg["org.smarttube.stable"] == "SmartTube"
    assert by_pkg["com.netflix.ninja"] == "Netflix"
    assert len([a for a in apps if a.package == "com.spocky.projengmenu"]) == 1

    # Tolerates query-activities returning non-zero gracefully
    adb_fallback = FakeAdbRunner(
        responses={
            (
                "shell",
                "cmd",
                "package",
                "query-activities",
                "--brief",
                "-a",
                "android.intent.action.MAIN",
                "-c",
                "android.intent.category.LEANBACK_LAUNCHER",
            ): (1, "", "Unknown command"),
            ("shell", "pm", "list", "packages", "-3"): (0, "package:org.smarttube.stable\n", ""),
            ("shell", "pm", "list", "packages"): (0, "", ""),
        }
    )
    fallback_apps = AdbTransportAdapter(
        profile=profile,
        tcp_probe=lambda _h, _p, _t: True,
        adb_runner=adb_fallback,
        sleep_fn=lambda _s: None,
    ).list_installed_apps()
    assert [a.package for a in fallback_apps] == ["org.smarttube.stable"]






