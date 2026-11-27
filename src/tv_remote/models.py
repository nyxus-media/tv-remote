"""Domain models for TV Remote."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class PowerState(str, Enum):
    """Observed power state of a television."""

    AWAKE = "awake"
    STANDBY = "standby"
    OFFLINE = "offline"


class TransportKind(str, Enum):
    """Protocol implementation bound to a TV Profile while awake."""

    SONY_BRAVIA_HYBRID = "sony_bravia_hybrid"
    ANDROID_ADB = "android_adb"


class WakeKind(str, Enum):
    """Wake Strategy used to execute Power On from standby."""

    ETHERNET_WOL = "ethernet_wol"
    WIFI_WOL = "wifi_wol"
    HTTP_WEBHOOK = "http_webhook"


class RemoteCommand(str, Enum):
    """Logical remote commands issued by the UI or keyboard."""

    UP = "up"
    DOWN = "down"
    LEFT = "left"
    RIGHT = "right"
    SELECT = "select"
    BACK = "back"
    HOME = "home"
    PLAY_PAUSE = "play_pause"
    REWIND = "rewind"
    FAST_FORWARD = "fast_forward"
    PREV = "prev"
    NEXT = "next"
    VOLUME_UP = "volume_up"
    VOLUME_DOWN = "volume_down"
    MUTE = "mute"


@dataclass(slots=True)
class InputShortcut:
    """User-visible input shortcut for switching television sources."""

    label: str
    ircc_name: str
    uri: str = ""


@dataclass(slots=True)
class AppShortcut:
    """Quick-launch application shortcut for a television."""

    label: str
    package: str
    sony_uri: str = ""


@dataclass(slots=True)
class WakeConfig:
    """Wake Strategy configuration for a TV Profile."""

    kind: WakeKind = WakeKind.ETHERNET_WOL
    mac_address: str = ""
    bind_ip: str = ""
    broadcast_ip: str = ""
    wol_port: int = 9
    webhook_url: str = ""
    webhook_method: str = "POST"
    webhook_headers: dict[str, str] = field(default_factory=dict)
    webhook_body: str = ""


@dataclass(slots=True)
class TimerConfig:
    """Automatic Power-Off Timer settings for a TV Profile."""

    enabled: bool = True
    default_minutes: int = 90
    warning_minutes: int = 5


@dataclass(slots=True)
class TVProfile:
    """Saved configuration representing a single controllable television."""

    id: str
    name: str
    ip: str
    transport: TransportKind = TransportKind.SONY_BRAVIA_HYBRID
    sony_psk: str = ""
    adb_port: int = 5555
    wake: WakeConfig = field(default_factory=WakeConfig)
    timer: TimerConfig = field(default_factory=TimerConfig)
    inputs: list[InputShortcut] = field(default_factory=list)
    apps: list[AppShortcut] = field(default_factory=list)


@dataclass(slots=True)
class AppConfig:
    """Top-level application configuration containing all TV Profiles."""

    active_profile_id: str = ""
    global_hotkey: str = "Alt+Shift+R"
    always_on_top: bool = False
    start_minimized: bool = True
    window_width: int = 360
    window_height: int = 620
    profiles: list[TVProfile] = field(default_factory=list)


@dataclass(slots=True)
class VolumeState:
    """Observed volume level and mute status from a television."""

    level: int
    muted: bool
    min_volume: int = 0
    max_volume: int = 100


@dataclass(slots=True)
class ActionResult:
    """Outcome of a remote or wake action."""

    ok: bool
    message: str = ""
    via: str = ""


class TimerStatus(str, Enum):
    """Runtime status of a TV Profile's Power-Off Timer."""

    IDLE = "idle"
    RUNNING = "running"
    PAUSED = "paused"
    DISABLED_FOR_SESSION = "disabled_for_session"


@dataclass(slots=True)
class TimerSnapshot:
    """Immutable view of a TV Profile's Power-Off Timer state."""

    profile_id: str
    status: TimerStatus
    remaining_seconds: int
    default_minutes: int
    enabled: bool


@dataclass(slots=True)
class TimerEvent:
    """Base class for events emitted by PowerOffTimerEngine."""

    profile_id: str


@dataclass(slots=True)
class WarningDueEvent(TimerEvent):
    """Emitted once when remaining countdown reaches the warning threshold."""

    remaining_seconds: int


@dataclass(slots=True)
class PowerOffDueEvent(TimerEvent):
    """Emitted when a TV Profile's Power-Off Timer reaches zero."""
