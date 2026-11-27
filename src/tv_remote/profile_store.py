"""Persistence seam for TV Profiles and application settings."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from tv_remote._json_io import app_data_dir, atomic_write_json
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


def default_config_path() -> Path:
    """Return the default Windows configuration file path under %APPDATA%."""
    return app_data_dir() / "profiles.json"


def build_default_app_config() -> AppConfig:
    """Create the pre-seeded AppConfig with the Living Room Sony XBR-60X830F profile."""
    sony_profile = TVProfile(
        id="sony-xbr-60x830f",
        name="Living Room Sony (X830F)",
        ip="192.168.1.100",
        transport=TransportKind.SONY_BRAVIA_HYBRID,
        sony_psk="",
        adb_port=5555,
        wake=WakeConfig(
            kind=WakeKind.ETHERNET_WOL,
            mac_address="00:11:22:33:44:55",
            bind_ip="",
            broadcast_ip="192.168.1.255",
            wol_port=9,
        ),
        timer=TimerConfig(enabled=True, default_minutes=90, warning_minutes=5),
        inputs=[
            InputShortcut(label="HDMI 1", ircc_name="Hdmi1"),
            InputShortcut(label="HDMI 2", ircc_name="Hdmi2"),
            InputShortcut(label="HDMI 3", ircc_name="Hdmi3"),
            InputShortcut(label="HDMI 4", ircc_name="Hdmi4"),
        ],
        apps=[
            AppShortcut(label="Plex", package="com.plexapp.android"),
            AppShortcut(label="SmartTube", package="org.smarttube.stable"),
            AppShortcut(label="YouTube", package="com.google.android.youtube.tv"),
            AppShortcut(label="Netflix", package="com.netflix.ninja"),
            AppShortcut(label="Prime Video", package="com.amazon.amazonvideo.livingroom"),
        ],
    )
    return AppConfig(
        active_profile_id=sony_profile.id,
        global_hotkey="Alt+Shift+R",
        always_on_top=False,
        start_minimized=True,
        profiles=[sony_profile],
    )


def _serialize_config(cfg: AppConfig) -> dict[str, Any]:
    return {
        "active_profile_id": cfg.active_profile_id,
        "global_hotkey": cfg.global_hotkey,
        "always_on_top": cfg.always_on_top,
        "start_minimized": cfg.start_minimized,
        "window_width": cfg.window_width,
        "window_height": cfg.window_height,
        "profiles": [
            {
                "id": p.id,
                "name": p.name,
                "ip": p.ip,
                "transport": p.transport.value,
                "sony_psk": p.sony_psk,
                "adb_port": p.adb_port,
                "wake": {
                    "kind": p.wake.kind.value,
                    "mac_address": p.wake.mac_address,
                    "bind_ip": p.wake.bind_ip,
                    "broadcast_ip": p.wake.broadcast_ip,
                    "wol_port": p.wake.wol_port,
                    "webhook_url": p.wake.webhook_url,
                    "webhook_method": p.wake.webhook_method,
                    "webhook_headers": dict(p.wake.webhook_headers),
                    "webhook_body": p.wake.webhook_body,
                },
                "timer": {
                    "enabled": p.timer.enabled,
                    "default_minutes": p.timer.default_minutes,
                    "warning_minutes": p.timer.warning_minutes,
                },
                "inputs": [
                    {"label": i.label, "ircc_name": i.ircc_name, "uri": i.uri}
                    for i in p.inputs
                ],
                "apps": [
                    {"label": a.label, "package": a.package, "sony_uri": a.sony_uri}
                    for a in p.apps
                ],
            }
            for p in cfg.profiles
        ],
    }


def _deserialize_config(raw: dict[str, Any]) -> AppConfig:
    profiles: list[TVProfile] = []
    for item in raw.get("profiles", []):
        wake_raw = item.get("wake", {})
        timer_raw = item.get("timer", {})
        inputs = [
            InputShortcut(
                label=i["label"],
                ircc_name=i.get("ircc_name", ""),
                uri=i.get("uri", ""),
            )
            for i in item.get("inputs", [])
        ]
        apps = [
            AppShortcut(
                label=a["label"],
                package=a["package"],
                sony_uri=a.get("sony_uri", ""),
            )
            for a in item.get("apps", [])
        ]
        profiles.append(
            TVProfile(
                id=item["id"],
                name=item["name"],
                ip=item["ip"],
                transport=TransportKind(item.get("transport", TransportKind.SONY_BRAVIA_HYBRID.value)),
                sony_psk=item.get("sony_psk", ""),
                adb_port=int(item.get("adb_port", 5555)),
                wake=WakeConfig(
                    kind=WakeKind(wake_raw.get("kind", WakeKind.ETHERNET_WOL.value)),
                    mac_address=wake_raw.get("mac_address", ""),
                    bind_ip=wake_raw.get("bind_ip", ""),
                    broadcast_ip=wake_raw.get("broadcast_ip", ""),
                    wol_port=int(wake_raw.get("wol_port", 9)),
                    webhook_url=wake_raw.get("webhook_url", ""),
                    webhook_method=wake_raw.get("webhook_method", "POST"),
                    webhook_headers=dict(wake_raw.get("webhook_headers", {})),
                    webhook_body=wake_raw.get("webhook_body", ""),
                ),
                timer=TimerConfig(
                    enabled=bool(timer_raw.get("enabled", True)),
                    default_minutes=int(timer_raw.get("default_minutes", 90)),
                    warning_minutes=int(timer_raw.get("warning_minutes", 5)),
                ),
                inputs=inputs,
                apps=apps,
            )
        )

    active_id = raw.get("active_profile_id", "")
    if profiles and not any(p.id == active_id for p in profiles):
        active_id = profiles[0].id
    elif not profiles:
        active_id = ""

    return AppConfig(
        active_profile_id=active_id,
        global_hotkey=raw.get("global_hotkey", "Alt+Shift+R"),
        always_on_top=bool(raw.get("always_on_top", False)),
        start_minimized=bool(raw.get("start_minimized", True)),
        window_width=max(310, int(raw.get("window_width", 360))),
        window_height=max(520, int(raw.get("window_height", 620))),
        profiles=profiles,
    )


class ProfileStore:
    """Deep persistence module for AppConfig and TV Profiles."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path if path is not None else default_config_path()

    def load(self) -> AppConfig:
        """Load configuration from disk, seeding defaults if missing."""
        if not self.path.exists():
            cfg = build_default_app_config()
            atomic_write_json(self.path, _serialize_config(cfg))
            return cfg
        raw = json.loads(self.path.read_text(encoding="utf-8"))
        return _deserialize_config(raw)

    def save(self, cfg: AppConfig) -> None:
        """Persist configuration atomically to disk."""
        atomic_write_json(self.path, _serialize_config(cfg))

    def add_profile(self, profile: TVProfile, *, make_active: bool = False) -> AppConfig:
        """Add a new TV Profile and optionally make it the Active Profile."""
        cfg = self.load()
        if any(p.id == profile.id for p in cfg.profiles):
            raise ValueError(f"Duplicate TV Profile id: {profile.id}")
        cfg.profiles.append(profile)
        if make_active or not cfg.active_profile_id:
            cfg.active_profile_id = profile.id
        self.save(cfg)
        return cfg

    def update_profile(self, profile: TVProfile) -> AppConfig:
        """Replace an existing TV Profile matching profile.id."""
        cfg = self.load()
        for idx, existing in enumerate(cfg.profiles):
            if existing.id == profile.id:
                cfg.profiles[idx] = profile
                self.save(cfg)
                return cfg
        raise KeyError(f"Unknown TV Profile id: {profile.id}")

    def set_active_profile(self, profile_id: str) -> AppConfig:
        """Switch the Active Profile to profile_id."""
        cfg = self.load()
        if not any(p.id == profile_id for p in cfg.profiles):
            raise KeyError(f"Unknown TV Profile id: {profile_id}")
        cfg.active_profile_id = profile_id
        self.save(cfg)
        return cfg

    def delete_profile(self, profile_id: str) -> AppConfig:
        """Remove a TV Profile and safely reassign Active Profile if needed."""
        cfg = self.load()
        remaining = [p for p in cfg.profiles if p.id != profile_id]
        if len(remaining) == len(cfg.profiles):
            raise KeyError(f"Unknown TV Profile id: {profile_id}")
        cfg.profiles = remaining
        if cfg.active_profile_id == profile_id:
            cfg.active_profile_id = remaining[0].id if remaining else ""
        self.save(cfg)
        return cfg
