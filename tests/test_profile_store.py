"""Tests for ProfileStore seam."""

from __future__ import annotations

from pathlib import Path

from tv_remote.models import (
    AppConfig,
    AppShortcut,
    InputShortcut,
    TimerConfig,
    TransportKind,
    TVProfile,
    WakeConfig,
    WakeKind,
)
from tv_remote.profile_store import ProfileStore, default_config_path


def test_load_seeds_default_sony_profile_when_file_missing(tmp_path: Path) -> None:
    config_path = tmp_path / "TVRemote" / "profiles.json"
    store = ProfileStore(config_path)

    cfg = store.load()

    assert config_path.exists()
    assert cfg.active_profile_id == "sony-xbr-60x830f"
    assert cfg.global_hotkey == "Alt+Shift+R"
    assert len(cfg.profiles) == 1

    sony = cfg.profiles[0]
    assert sony.id == "sony-xbr-60x830f"
    assert sony.name == "Living Room Sony (X830F)"
    assert sony.ip == "192.168.1.100"
    assert sony.transport is TransportKind.SONY_BRAVIA_HYBRID
    assert sony.sony_psk == ""
    assert sony.adb_port == 5555
    assert sony.wake.kind is WakeKind.ETHERNET_WOL
    assert sony.wake.mac_address == "00:11:22:33:44:55"
    assert sony.wake.bind_ip == ""
    assert sony.wake.broadcast_ip == "192.168.1.255"
    assert sony.timer.enabled is True
    assert sony.timer.default_minutes == 90
    assert sony.timer.warning_minutes == 5
    assert [(i.label, i.ircc_name) for i in sony.inputs] == [
        ("HDMI 1", "Hdmi1"),
        ("HDMI 2", "Hdmi2"),
        ("HDMI 3", "Hdmi3"),
        ("HDMI 4", "Hdmi4"),
    ]
    assert [(a.label, a.package) for a in sony.apps] == [
        ("Plex", "com.plexapp.android"),
        ("SmartTube", "org.smarttube.stable"),
        ("YouTube", "com.google.android.youtube.tv"),
        ("Netflix", "com.netflix.ninja"),
        ("Prime Video", "com.amazon.amazonvideo.livingroom"),
    ]


def test_save_and_reload_round_trips_multiple_profiles_and_settings(tmp_path: Path) -> None:
    config_path = tmp_path / "profiles.json"
    store = ProfileStore(config_path)

    cfg = AppConfig(
        active_profile_id="bedroom-tv",
        global_hotkey="Ctrl+Alt+R",
        always_on_top=True,
        start_minimized=False,
        profiles=[
            TVProfile(
                id="bedroom-tv",
                name="Bedroom Android TV",
                ip="192.168.1.44",
                transport=TransportKind.ANDROID_ADB,
                adb_port=5555,
                wake=WakeConfig(
                    kind=WakeKind.WIFI_WOL,
                    mac_address="aa:bb:cc:dd:ee:ff",
                    bind_ip="192.168.1.92",
                    broadcast_ip="192.168.1.255",
                    wol_port=7,
                ),
                timer=TimerConfig(enabled=False, default_minutes=45, warning_minutes=3),
                inputs=[InputShortcut(label="HDMI 1", ircc_name="Hdmi1", uri="extInput:hdmi?port=1")],
                apps=[AppShortcut(label="Kodi", package="org.xbmc.kodi", sony_uri="com.sony.dtv.kodi")],
            ),
            TVProfile(
                id="den-cec-tv",
                name="Den TV via CEC",
                ip="192.168.1.50",
                transport=TransportKind.SONY_BRAVIA_HYBRID,
                sony_psk="1234",
                wake=WakeConfig(
                    kind=WakeKind.HTTP_WEBHOOK,
                    webhook_url="http://192.168.1.88:5000/wake",
                    webhook_method="PUT",
                    webhook_headers={"X-Token": "abc"},
                    webhook_body='{"power": "on"}',
                ),
            ),
        ],
    )

    store.save(cfg)
    reloaded = store.load()

    assert reloaded.active_profile_id == "bedroom-tv"
    assert reloaded.global_hotkey == "Ctrl+Alt+R"
    assert reloaded.always_on_top is True
    assert reloaded.start_minimized is False
    assert len(reloaded.profiles) == 2

    bedroom = reloaded.profiles[0]
    assert bedroom.transport is TransportKind.ANDROID_ADB
    assert bedroom.wake.kind is WakeKind.WIFI_WOL
    assert bedroom.wake.wol_port == 7
    assert bedroom.timer.enabled is False
    assert bedroom.timer.default_minutes == 45
    assert bedroom.timer.warning_minutes == 3
    assert bedroom.inputs[0].uri == "extInput:hdmi?port=1"
    assert bedroom.apps[0].sony_uri == "com.sony.dtv.kodi"

    den = reloaded.profiles[1]
    assert den.sony_psk == "1234"
    assert den.wake.kind is WakeKind.HTTP_WEBHOOK
    assert den.wake.webhook_url == "http://192.168.1.88:5000/wake"
    assert den.wake.webhook_method == "PUT"
    assert den.wake.webhook_headers == {"X-Token": "abc"}
    assert den.wake.webhook_body == '{"power": "on"}'


def test_crud_operations_and_active_profile_reassignment(tmp_path: Path) -> None:
    store = ProfileStore(tmp_path / "profiles.json")
    store.load()  # seeds sony-xbr-60x830f

    added = TVProfile(
        id="office-tv",
        name="Office TV",
        ip="192.168.1.99",
        transport=TransportKind.ANDROID_ADB,
    )
    cfg = store.add_profile(added, make_active=True)
    assert cfg.active_profile_id == "office-tv"
    assert [p.id for p in store.load().profiles] == ["sony-xbr-60x830f", "office-tv"]

    updated = TVProfile(
        id="office-tv",
        name="Office TV Renamed",
        ip="192.168.1.100",
        transport=TransportKind.ANDROID_ADB,
    )
    cfg = store.update_profile(updated)
    assert [p.name for p in cfg.profiles if p.id == "office-tv"] == ["Office TV Renamed"]

    cfg = store.set_active_profile("sony-xbr-60x830f")
    assert cfg.active_profile_id == "sony-xbr-60x830f"

    # Deleting the Active Profile reassigns active_profile_id to remaining profile
    cfg = store.delete_profile("sony-xbr-60x830f")
    assert cfg.active_profile_id == "office-tv"
    assert [p.id for p in cfg.profiles] == ["office-tv"]

    # Deleting the last profile clears active_profile_id cleanly
    cfg = store.delete_profile("office-tv")
    assert cfg.active_profile_id == ""
    assert cfg.profiles == []


def test_default_config_path_uses_appdata(monkeypatch) -> None:
    monkeypatch.setenv("APPDATA", r"C:\Users\Test\AppData\Roaming")
    assert default_config_path() == Path(r"C:\Users\Test\AppData\Roaming\TVRemote\profiles.json")


