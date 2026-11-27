"""Transport Adapters for Sony BRAVIA Hybrid and Generic Android TV (ADB)."""

from __future__ import annotations

import json
import re
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
import xml.sax.saxutils as xml_escape
from collections.abc import Callable
from typing import Any, Protocol

from tv_remote.models import (
    ActionResult,
    AppShortcut,
    InputShortcut,
    PowerState,
    RemoteCommand,
    TransportKind,
    TVProfile,
    VolumeState,
)

TcpProbeFn = Callable[[str, int, float], bool]
HttpPostFn = Callable[[str, dict[str, str], bytes], tuple[int, str]]
SleepFn = Callable[[float], None]

_CREATE_NO_WINDOW = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0

_ADB_KEYCODES: dict[RemoteCommand, int] = {
    RemoteCommand.UP: 19,
    RemoteCommand.DOWN: 20,
    RemoteCommand.LEFT: 21,
    RemoteCommand.RIGHT: 22,
    RemoteCommand.SELECT: 23,
    RemoteCommand.BACK: 4,
    RemoteCommand.HOME: 3,
    RemoteCommand.PLAY_PAUSE: 85,
    RemoteCommand.REWIND: 89,
    RemoteCommand.FAST_FORWARD: 90,
    RemoteCommand.PREV: 88,
    RemoteCommand.NEXT: 87,
    RemoteCommand.VOLUME_UP: 24,
    RemoteCommand.VOLUME_DOWN: 25,
    RemoteCommand.MUTE: 164,
}

_SONY_IRCC_CANDIDATES: dict[RemoteCommand, tuple[str, ...]] = {
    RemoteCommand.UP: ("Up", "CursorUp"),
    RemoteCommand.DOWN: ("Down", "CursorDown"),
    RemoteCommand.LEFT: ("Left", "CursorLeft"),
    RemoteCommand.RIGHT: ("Right", "CursorRight"),
    RemoteCommand.SELECT: ("Confirm", "DpadCenter", "Enter"),
    RemoteCommand.BACK: ("Return", "Exit"),
    RemoteCommand.HOME: ("Home",),
    RemoteCommand.REWIND: ("Rewind",),
    RemoteCommand.FAST_FORWARD: ("Forward",),
    RemoteCommand.PREV: ("Prev",),
    RemoteCommand.NEXT: ("Next",),
    RemoteCommand.VOLUME_UP: ("VolumeUp",),
    RemoteCommand.VOLUME_DOWN: ("VolumeDown",),
    RemoteCommand.MUTE: ("Mute",),
}

_KNOWN_STREAMING_APPS: dict[str, str] = {
    "com.plexapp.android": "Plex",
    "org.smarttube.stable": "SmartTube",
    "com.teamsmart.videomanager.tv": "SmartTube Beta",
    "com.google.android.youtube.tv": "YouTube",
    "com.google.android.youtube.tvmusic": "YouTube Music",
    "com.netflix.ninja": "Netflix",
    "com.amazon.amazonvideo.livingroom": "Prime Video",
    "com.disney.disneyplus": "Disney+",
    "com.hulu.livingroomplus": "Hulu",
    "com.wbd.stream": "Max",
    "com.spotify.tv.android": "Spotify",
    "tv.twitch.android.app": "Twitch",
    "org.xbmc.kodi": "Kodi",
    "org.jellyfin.androidtv": "Jellyfin",
    "com.valvesoftware.steamlink": "Steam Link",
    "com.apple.atve.androidtv.appletv": "Apple TV",
    "com.peacocktv.peacockandroid": "Peacock",
    "com.cbs.ott": "Paramount+",
    "com.crunchyroll.crunchyroid": "Crunchyroll",
}

KNOWN_TV_APP_LABELS: dict[str, str] = {
    **_KNOWN_STREAMING_APPS,
    "com.android.vending": "Google Play Store",
    "com.spocky.projengmenu": "Projectivy Launcher",
    "flar2.homebutton": "Button Mapper",
    "com.sony.dtv.smartmediaapp": "Media Player",
    "com.sony.dtv.osat.music": "Music",
    "screnmirroring.com": "Screen Mirroring",
    "com.sony.dtv.tvx": "TV",
    "com.sony.dtv.tvxlauncher.programguide": "Program Guide",
    "com.sony.dtv.smarthelp": "Help",
    "com.sony.dtv.smarthomesettings": "TV Control Setup",
    "com.sony.dtv.timers": "Timers",
}

_IRCC_SOAP_TEMPLATE = (
    '<?xml version="1.0" encoding="utf-8"?>'
    '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
    's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/">'
    '<s:Body><u:X_SendIRCC xmlns:u="urn:schemas-sony-com:service:IRCC:1">'
    "<IRCCCode>{code}</IRCCCode>"
    "</u:X_SendIRCC></s:Body></s:Envelope>"
)

_SHELL_ESCAPE_CHARS = frozenset(r"""\&|;<>()$"'`*?~![]{}""")


def escape_adb_input_text(text: str) -> str:
    """Escape text safely for Android `input text` over adb shell."""
    out: list[str] = []
    for ch in text:
        if ch == " ":
            out.append("%s")
        elif ch in _SHELL_ESCAPE_CHARS:
            out.append(f"\\{ch}")
        else:
            out.append(ch)
    return "".join(out)


def _friendly_app_label(package: str) -> str:
    if package in KNOWN_TV_APP_LABELS:
        return KNOWN_TV_APP_LABELS[package]
    parts = [p for p in package.split(".") if p and p not in ("com", "org", "tv", "android", "app", "stable")]
    if not parts:
        return package
    return parts[-1].replace("_", " ").title()


class AdbRunner(Protocol):
    """Subprocess boundary for ADB commands targeting host:port."""

    def run(
        self, endpoint: str, args: list[str], timeout: float = 5.0
    ) -> tuple[int, str, str]: ...


class TransportAdapter(Protocol):
    """Protocol seam implemented by television Transport Adapters."""

    def probe_state(self) -> PowerState: ...
    def get_awake_seconds(self) -> int | None: ...
    def get_volume(self) -> VolumeState | None: ...
    def send_command(self, cmd: RemoteCommand) -> ActionResult: ...
    def set_volume(self, level: int) -> ActionResult: ...
    def switch_input(self, shortcut: InputShortcut) -> ActionResult: ...
    def launch_app(self, shortcut: AppShortcut) -> ActionResult: ...
    def send_text(self, text: str) -> ActionResult: ...
    def wake_from_standby(self) -> ActionResult: ...
    def power_off(self) -> ActionResult: ...
    def list_installed_apps(self) -> list[AppShortcut]: ...


def system_tcp_probe(host: str, port: int, timeout: float = 1.0) -> bool:
    """Fast passive TCP port check without spawning any subprocess."""
    if not host.strip():
        return False
    try:
        with socket.create_connection((host.strip(), port), timeout=timeout):
            return True
    except (TimeoutError, OSError):
        return False


def urllib_http_post(url: str, headers: dict[str, str], body: bytes) -> tuple[int, str]:
    """Perform an HTTP POST request using the standard library."""
    req = urllib.request.Request(url, data=body, headers=dict(headers), method="POST")
    try:
        with urllib.request.urlopen(req, timeout=3.0) as resp:
            return int(resp.status), resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as err:
        return int(err.code), err.read().decode("utf-8", errors="replace")


class SubprocessAdbRunner:
    """Production AdbRunner suppressing Windows console windows."""

    def __init__(self, adb_executable: str = "adb") -> None:
        self.adb_executable = adb_executable

    def _ensure_connected(self, endpoint: str) -> None:
        try:
            res = subprocess.run(
                [self.adb_executable, "devices"],
                capture_output=True,
                text=True,
                timeout=3,
                creationflags=_CREATE_NO_WINDOW,
            )
        except OSError:
            return
        if f"{endpoint}\tdevice" in res.stdout:
            return
        if f"{endpoint}\toffline" in res.stdout:
            subprocess.run(
                [self.adb_executable, "disconnect", endpoint],
                capture_output=True,
                timeout=3,
                creationflags=_CREATE_NO_WINDOW,
            )
        subprocess.run(
            [self.adb_executable, "connect", endpoint],
            capture_output=True,
            timeout=4,
            creationflags=_CREATE_NO_WINDOW,
        )

    def run(
        self, endpoint: str, args: list[str], timeout: float = 5.0
    ) -> tuple[int, str, str]:
        self._ensure_connected(endpoint)
        try:
            res = subprocess.run(
                [self.adb_executable, "-s", endpoint, *args],
                capture_output=True,
                text=True,
                timeout=timeout,
                creationflags=_CREATE_NO_WINDOW,
            )
            return res.returncode, res.stdout.strip(), res.stderr.strip()
        except Exception as exc:
            return 1, "", str(exc)


class AdbTransportAdapter:
    """Transport Adapter using ADB over TCP/IP."""

    def __init__(
        self,
        profile: TVProfile,
        tcp_probe: TcpProbeFn = system_tcp_probe,
        adb_runner: AdbRunner | None = None,
        sleep_fn: SleepFn | None = None,
    ) -> None:
        self.profile = profile
        self._tcp_probe = tcp_probe
        self._adb = adb_runner if adb_runner is not None else SubprocessAdbRunner()
        self._sleep = sleep_fn or time.sleep

    @property
    def endpoint(self) -> str:
        return f"{self.profile.ip}:{self.profile.adb_port}"

    def probe_state(self) -> PowerState:
        """Probe TV power state passively via TCP before touching ADB."""
        if not self._tcp_probe(self.profile.ip, self.profile.adb_port, 1.0):
            return PowerState.OFFLINE
        rc, out, _err = self._adb.run(self.endpoint, ["shell", "dumpsys", "power"])
        if rc != 0 or not out:
            return PowerState.OFFLINE
        if "mWakefulness=Awake" in out or "Display Power: state=ON" in out:
            return PowerState.AWAKE
        if "mWakefulness=Asleep" in out or "Display Power: state=OFF" in out:
            return PowerState.STANDBY
        return PowerState.AWAKE

    def get_awake_seconds(self) -> int | None:
        """Return how many seconds the TV has been awake from `dumpsys power` if available."""
        if not self._tcp_probe(self.profile.ip, self.profile.adb_port, 1.0):
            return None
        rc, out, _err = self._adb.run(self.endpoint, ["shell", "dumpsys", "power"])
        if rc != 0 or not out:
            return None
        if "mWakefulness=Asleep" in out or (
            "mWakefulness=Awake" not in out and "Display Power: state=ON" not in out
        ):
            return None
        match = re.search(r"mLastWakeTime=\d+\s*\((\d+)\s*ms ago\)", out)
        if not match:
            return None
        return max(0, int(match.group(1)) // 1000)

    def get_volume(self) -> VolumeState | None:
        """Read Android STREAM_MUSIC volume via ADB."""
        if not self._tcp_probe(self.profile.ip, self.profile.adb_port, 1.0):
            return None
        rc, out, _err = self._adb.run(
            self.endpoint, ["shell", "media", "volume", "--stream", "3", "--get"]
        )
        if rc != 0:
            return None
        match = re.search(r"volume is (\d+) in range \[(\d+)\.\.(\d+)\]", out)
        if not match:
            return None
        return VolumeState(
            level=int(match.group(1)),
            muted=False,
            min_volume=int(match.group(2)),
            max_volume=int(match.group(3)),
        )

    def set_volume(self, level: int) -> ActionResult:
        """Set Android STREAM_MUSIC volume via ADB."""
        clamped = max(0, min(100, int(level)))
        rc, _out, err = self._adb.run(
            self.endpoint,
            ["shell", "media", "volume", "--stream", "3", "--set", str(clamped)],
        )
        if rc == 0:
            return ActionResult(ok=True, via="adb")
        return ActionResult(ok=False, message=err or "ADB volume failed", via="adb")

    def send_command(self, cmd: RemoteCommand) -> ActionResult:
        """Dispatch a logical remote command via Android input keyevent."""
        keycode = _ADB_KEYCODES[cmd]
        rc, _out, err = self._adb.run(
            self.endpoint, ["shell", "input", "keyevent", str(keycode)]
        )
        if rc == 0:
            return ActionResult(ok=True, via="adb")
        return ActionResult(ok=False, message=err or "ADB keyevent failed", via="adb")

    def switch_input(self, shortcut: InputShortcut) -> ActionResult:
        """Reject HDMI switching cleanly when only generic ADB is available."""
        return ActionResult(
            ok=False,
            message="Direct input switching is only supported via Sony IP Control with a Pre-Shared Key.",
            via="adb",
        )

    def launch_app(self, shortcut: AppShortcut) -> ActionResult:
        """Launch an Android TV app package via Leanback or standard launcher."""
        pkg = shortcut.package.strip()
        if not pkg:
            return ActionResult(ok=False, message="App package is empty.", via="adb")
        for category in (
            "android.intent.category.LEANBACK_LAUNCHER",
            "android.intent.category.LAUNCHER",
        ):
            rc, out, err = self._adb.run(
                self.endpoint,
                ["shell", "monkey", "-p", pkg, "-c", category, "1"],
            )
            if rc == 0 and "No activities found" not in out:
                return ActionResult(
                    ok=True, message=f"Launched {shortcut.label}.", via="adb"
                )
        return ActionResult(
            ok=False,
            message=f"Could not launch {shortcut.label} ({pkg}).",
            via="adb",
        )

    def send_text(self, text: str) -> ActionResult:
        """Type text into the TV's focused field via ADB."""
        if not text:
            return ActionResult(ok=False, message="No text to send.", via="adb")
        escaped = escape_adb_input_text(text)
        rc, _out, err = self._adb.run(
            self.endpoint, ["shell", "input", "text", escaped]
        )
        if rc == 0:
            return ActionResult(ok=True, message="Sent text to TV.", via="adb")
        return ActionResult(ok=False, message=err or "ADB text input failed", via="adb")

    def wake_from_standby(self) -> ActionResult:
        """Idempotently wake a TV in shallow standby via ADB without toggling an awake TV."""
        state = self.probe_state()
        if state is PowerState.AWAKE:
            return ActionResult(ok=True, message="TV is already awake.", via="adb")
        if state is PowerState.OFFLINE:
            return ActionResult(ok=False, message="TV is offline (deep sleep).", via="adb")

        rc, _out, err = self._adb.run(self.endpoint, ["shell", "input", "keyevent", "224"])
        self._sleep(0.6)
        if self.probe_state() is PowerState.STANDBY:
            rc, _out, err = self._adb.run(
                self.endpoint, ["shell", "input", "keyevent", "26"]
            )
            self._sleep(0.8)
        if rc != 0:
            return ActionResult(ok=False, message=err or "ADB wake failed", via="adb")
        return ActionResult(ok=True, message="Woke TV from standby via ADB.", via="adb")

    def power_off(self) -> ActionResult:
        """Idempotently put an awake TV to sleep without waking a sleeping TV."""
        state = self.probe_state()
        if state in (PowerState.STANDBY, PowerState.OFFLINE):
            return ActionResult(ok=True, message="TV is already off.", via="adb")

        self._adb.run(self.endpoint, ["shell", "input", "keyevent", "127"])
        self._sleep(0.5)
        rc, _out, err = self._adb.run(self.endpoint, ["shell", "input", "keyevent", "26"])
        self._sleep(1.5)
        if self.probe_state() is PowerState.AWAKE:
            rc2, _out2, err2 = self._adb.run(
                self.endpoint, ["shell", "input", "keyevent", "177"]
            )
            self._sleep(1.5)
            if rc2 != 0:
                return ActionResult(ok=False, message=err2 or "ADB power off failed", via="adb")
        elif rc != 0:
            return ActionResult(ok=False, message=err or "ADB power off failed", via="adb")
        return ActionResult(ok=True, message="Sent Power Off via ADB.", via="adb")

    def list_installed_apps(self) -> list[AppShortcut]:
        """Discover installed launchable, third-party, and known streaming apps on the TV."""
        if not self._tcp_probe(self.profile.ip, self.profile.adb_port, 1.0):
            return []

        found_packages: list[str] = []
        seen: set[str] = set()

        def _add_package(pkg: str) -> None:
            cleaned = pkg.strip()
            if cleaned and cleaned not in seen:
                seen.add(cleaned)
                found_packages.append(cleaned)

        rc_lb, out_lb, _ = self._adb.run(
            self.endpoint,
            [
                "shell",
                "cmd",
                "package",
                "query-activities",
                "--brief",
                "-a",
                "android.intent.action.MAIN",
                "-c",
                "android.intent.category.LEANBACK_LAUNCHER",
            ],
        )
        if rc_lb == 0 and out_lb:
            for line in out_lb.splitlines():
                stripped = line.strip()
                if "/" in stripped and not stripped.startswith(("Activity", "priority=")):
                    pkg = stripped.split("/", 1)[0]
                    if "." in pkg and " " not in pkg:
                        _add_package(pkg)

        rc3, out3, _ = self._adb.run(self.endpoint, ["shell", "pm", "list", "packages", "-3"])
        if rc3 == 0:
            for line in out3.splitlines():
                if line.startswith("package:"):
                    _add_package(line.removeprefix("package:"))

        rc_all, out_all, _ = self._adb.run(self.endpoint, ["shell", "pm", "list", "packages"])
        if rc_all == 0:
            for line in out_all.splitlines():
                if line.startswith("package:"):
                    pkg = line.removeprefix("package:").strip()
                    if pkg in _KNOWN_STREAMING_APPS:
                        _add_package(pkg)

        shortcuts = [
            AppShortcut(label=_friendly_app_label(pkg), package=pkg)
            for pkg in found_packages
        ]
        shortcuts.sort(key=lambda item: item.label.lower())
        return shortcuts


class SonyBraviaHybridAdapter:
    """Transport Adapter combining Sony BRAVIA HTTP/IRCC with automatic ADB fallback."""

    def __init__(
        self,
        profile: TVProfile,
        tcp_probe: TcpProbeFn = system_tcp_probe,
        http_post: HttpPostFn = urllib_http_post,
        adb_runner: AdbRunner | None = None,
        sleep_fn: SleepFn | None = None,
    ) -> None:
        self.profile = profile
        self._tcp_probe = tcp_probe
        self._http_post = http_post
        self._adb_runner = adb_runner if adb_runner is not None else SubprocessAdbRunner()
        self._ircc_codes: dict[str, str] | None = None
        self._adb = AdbTransportAdapter(
            profile=profile,
            tcp_probe=tcp_probe,
            adb_runner=self._adb_runner,
            sleep_fn=sleep_fn,
        )

    def probe_state(self) -> PowerState:
        """Passively probe port 80 and ADB port before sending any HTTP/ADB traffic."""
        http_up = self._tcp_probe(self.profile.ip, 80, 1.0)
        adb_up = self._tcp_probe(self.profile.ip, self.profile.adb_port, 1.0)
        if not http_up and not adb_up:
            return PowerState.OFFLINE

        if http_up:
            status_code, data = self._sony_rpc("system", "getPowerStatus")
            if status_code == 200 and "result" in data:
                status = (data["result"][0].get("status") or "").lower()
                if status == "active":
                    return PowerState.AWAKE
                if status in ("standby", "off"):
                    return PowerState.STANDBY

        if adb_up:
            return self._adb.probe_state()
        return PowerState.OFFLINE

    def get_awake_seconds(self) -> int | None:
        """Read elapsed TV awake seconds via ADB `dumpsys power` if reachable."""
        return self._adb.get_awake_seconds()

    def get_volume(self) -> VolumeState | None:
        """Query speaker volume and mute status via Sony JSON-RPC or ADB fallback."""
        if self._tcp_probe(self.profile.ip, 80, 1.0):
            status_code, data = self._sony_rpc("audio", "getVolumeInformation")
            if status_code == 200 and data.get("result"):
                entries = data["result"][0]
                if isinstance(entries, list) and entries:
                    chosen = next(
                        (e for e in entries if e.get("target") == "speaker"),
                        entries[0],
                    )
                    return VolumeState(
                        level=int(chosen.get("volume", 0)),
                        muted=bool(chosen.get("mute", False)),
                        min_volume=int(chosen.get("minVolume", 0)),
                        max_volume=int(chosen.get("maxVolume", 100)),
                    )
        return self._adb.get_volume()

    def send_command(self, cmd: RemoteCommand) -> ActionResult:
        """Dispatch navigation, playback, or volume command via Sony IRCC or ADB."""
        if cmd is RemoteCommand.PLAY_PAUSE or not self.profile.sony_psk.strip():
            return self._adb.send_command(cmd)

        candidates = _SONY_IRCC_CANDIDATES.get(cmd, ())
        code_map = self._ensure_ircc_codes()
        for name in candidates:
            if name in code_map:
                res = self._send_ircc_code(code_map[name])
                if res.ok:
                    return res
                break
        return self._adb.send_command(cmd)

    def set_volume(self, level: int) -> ActionResult:
        """Set exact speaker volume level (0-100)."""
        clamped = max(0, min(100, int(level)))
        if self.profile.sony_psk.strip():
            status_code, data = self._sony_rpc(
                "audio",
                "setAudioVolume",
                params=[{"target": "speaker", "volume": str(clamped)}],
            )
            if status_code == 200 and "error" not in data:
                return ActionResult(ok=True, via="sony_http")
        return self._adb.set_volume(clamped)

    def switch_input(self, shortcut: InputShortcut) -> ActionResult:
        """Switch directly to an HDMI or external input via Sony IP Control."""
        if not self.profile.sony_psk.strip():
            return ActionResult(
                ok=False,
                message="Direct HDMI switching requires a Sony Pre-Shared Key (Settings > Network > IP Control).",
                via="sony_http",
            )
        if shortcut.ircc_name:
            code_map = self._ensure_ircc_codes()
            ircc_code = code_map.get(shortcut.ircc_name)
            if ircc_code:
                return self._send_ircc_code(ircc_code)
        if shortcut.uri:
            code, data = self._sony_rpc(
                "avContent", "setPlayContent", params=[{"uri": shortcut.uri}]
            )
            if code == 200 and "error" not in data:
                return ActionResult(ok=True, via="sony_http")
        return ActionResult(
            ok=False, message=f"Input {shortcut.label} not supported by TV.", via="sony_http"
        )

    def launch_app(self, shortcut: AppShortcut) -> ActionResult:
        """Launch a streaming app via Sony App Control (with PSK) or ADB fallback."""
        if self.profile.sony_psk.strip() and shortcut.sony_uri.strip():
            code, data = self._sony_rpc(
                "appControl", "setActiveApp", params=[{"uri": shortcut.sony_uri.strip()}]
            )
            if code == 200 and "error" not in data:
                return ActionResult(
                    ok=True, message=f"Launched {shortcut.label}.", via="sony_http"
                )
        return self._adb.launch_app(shortcut)

    def send_text(self, text: str) -> ActionResult:
        """Send PC keyboard text directly to Android TV via ADB."""
        return self._adb.send_text(text)

    def wake_from_standby(self) -> ActionResult:
        """Idempotently wake a TV in shallow standby via Sony HTTP or ADB fallback."""
        state = self.probe_state()
        if state is PowerState.AWAKE:
            return ActionResult(ok=True, message="TV is already awake.", via="probe")
        if state is PowerState.OFFLINE:
            return ActionResult(ok=False, message="TV is offline (deep sleep).", via="probe")

        if self.profile.sony_psk.strip() and self._tcp_probe(self.profile.ip, 80, 1.0):
            status_code, data = self._sony_rpc(
                "system", "setPowerStatus", params=[{"status": True}]
            )
            if status_code == 200 and "error" not in data:
                return ActionResult(
                    ok=True, message="Woke TV from standby via Sony HTTP.", via="sony_http"
                )
        return self._adb.wake_from_standby()

    def power_off(self) -> ActionResult:
        """Idempotently pause active media over ADB if reachable, then put awake TV into standby."""
        state = self.probe_state()
        if state in (PowerState.STANDBY, PowerState.OFFLINE):
            return ActionResult(ok=True, message="TV is already off.", via="probe")

        adb_up = self._tcp_probe(self.profile.ip, self.profile.adb_port, 1.0)
        if self.profile.sony_psk.strip():
            if adb_up:
                self._adb_runner.run(
                    self._adb.endpoint, ["shell", "input", "keyevent", "127"]
                )
            status_code, data = self._sony_rpc(
                "system", "setPowerStatus", params=[{"status": False}]
            )
            if status_code == 200 and "error" not in data:
                return ActionResult(
                    ok=True, message="Sent Power Off via Sony HTTP.", via="sony_http"
                )
        return self._adb.power_off()

    def list_installed_apps(self) -> list[AppShortcut]:
        """Discover installed apps via ADB."""
        return self._adb.list_installed_apps()

    def _ensure_ircc_codes(self) -> dict[str, str]:
        if self._ircc_codes is not None:
            return self._ircc_codes
        status_code, data = self._sony_rpc("system", "getRemoteControllerInfo")
        if status_code == 200 and len(data.get("result", [])) >= 2:
            items = data["result"][1]
            self._ircc_codes = {
                item["name"]: item["value"]
                for item in items
                if isinstance(item, dict) and "name" in item and "value" in item
            }
            return self._ircc_codes
        return {}

    def _send_ircc_code(self, ircc_code: str) -> ActionResult:
        url = f"http://{self.profile.ip}/sony/IRCC"
        headers = {
            "Content-Type": "text/xml; charset=UTF-8",
            "SOAPACTION": '"urn:schemas-sony-com:service:IRCC:1#X_SendIRCC"',
        }
        if self.profile.sony_psk.strip():
            headers["X-Auth-PSK"] = self.profile.sony_psk.strip()
        body = _IRCC_SOAP_TEMPLATE.format(
            code=xml_escape.escape(ircc_code)
        ).encode("utf-8")
        try:
            code, _ = self._http_post(url, headers, body)
        except Exception as exc:
            return ActionResult(ok=False, message=str(exc), via="sony_ircc")
        if code == 200:
            return ActionResult(ok=True, via="sony_ircc")
        return ActionResult(ok=False, message=f"Sony IRCC HTTP {code}", via="sony_ircc")

    def _sony_rpc(
        self,
        service: str,
        method: str,
        params: list[Any] | None = None,
        version: str = "1.0",
    ) -> tuple[int, dict[str, Any]]:
        url = f"http://{self.profile.ip}/sony/{service}"
        headers = {"Content-Type": "application/json"}
        if self.profile.sony_psk.strip():
            headers["X-Auth-PSK"] = self.profile.sony_psk.strip()
        payload = json.dumps(
            {
                "id": 1,
                "method": method,
                "version": version,
                "params": params if params is not None else [],
            }
        ).encode("utf-8")
        try:
            code, text = self._http_post(url, headers, payload)
        except Exception:
            return 0, {}
        try:
            parsed = json.loads(text) if text else {}
        except ValueError:
            parsed = {}
        return code, parsed if isinstance(parsed, dict) else {}


def create_transport_adapter(profile: TVProfile) -> TransportAdapter:
    """Create the configured Transport Adapter for a TV Profile."""
    if profile.transport is TransportKind.SONY_BRAVIA_HYBRID:
        return SonyBraviaHybridAdapter(profile=profile)
    return AdbTransportAdapter(profile=profile)
