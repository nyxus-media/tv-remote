"""Windows global hotkey registration and Qt native event filter."""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import sys

from PySide6.QtCore import QAbstractNativeEventFilter, QObject, Signal

_MOD_ALT = 0x0001
_MOD_CONTROL = 0x0002
_MOD_SHIFT = 0x0004
_MOD_WIN = 0x0008
_MOD_NOREPEAT = 0x4000
_WM_HOTKEY = 0x0312

_MOD_MAP = {
    "alt": _MOD_ALT,
    "ctrl": _MOD_CONTROL,
    "control": _MOD_CONTROL,
    "shift": _MOD_SHIFT,
    "win": _MOD_WIN,
    "meta": _MOD_WIN,
}

_NAMED_KEYS = {
    "space": 0x20,
    "enter": 0x0D,
    "return": 0x0D,
    "esc": 0x1B,
    "escape": 0x1B,
    "tab": 0x09,
    "backspace": 0x08,
    "up": 0x26,
    "down": 0x28,
    "left": 0x25,
    "right": 0x27,
}


def parse_hotkey(spec: str) -> tuple[int, int]:
    """Parse a shortcut string like 'Alt+Shift+R' into (win32_mods, win32_vk)."""
    parts = [p.strip() for p in spec.split("+") if p.strip()]
    if len(parts) < 2:
        raise ValueError(f"Hotkey must include at least one modifier and a key: {spec!r}")

    mods = 0
    for token in parts[:-1]:
        mod = _MOD_MAP.get(token.lower())
        if mod is None:
            raise ValueError(f"Unsupported modifier {token!r} in {spec!r}")
        mods |= mod

    key_token = parts[-1].lower()
    if len(key_token) == 1 and ("a" <= key_token <= "z" or "0" <= key_token <= "9"):
        vk = ord(key_token.upper())
    elif key_token.startswith("f") and key_token[1:].isdigit():
        fn = int(key_token[1:])
        if not 1 <= fn <= 24:
            raise ValueError(f"Unsupported function key {parts[-1]!r}")
        vk = 0x70 + (fn - 1)
    elif key_token in _NAMED_KEYS:
        vk = _NAMED_KEYS[key_token]
    else:
        raise ValueError(f"Unsupported key {parts[-1]!r} in {spec!r}")

    return mods, vk


def is_hotkey_available(spec: str) -> tuple[bool, str]:
    """Test whether a global hotkey string can be registered on Windows."""
    try:
        mods, vk = parse_hotkey(spec)
    except ValueError as exc:
        return False, str(exc)

    if sys.platform != "win32":
        return True, "Hotkey syntax is valid."

    user32 = ctypes.windll.user32
    probe_id = 0x7E01
    ok = bool(user32.RegisterHotKey(None, probe_id, mods | _MOD_NOREPEAT, vk))
    if ok:
        user32.UnregisterHotKey(None, probe_id)
        return True, f"{spec} is available."
    err = ctypes.GetLastError()
    if err == 1409:
        return False, f"{spec} is already registered by Windows or another app."
    return False, f"RegisterHotKey failed for {spec} (Win32 error {err})."


class GlobalHotkeyFilter(QAbstractNativeEventFilter):
    """Native Windows message filter capturing WM_HOTKEY events."""

    def __init__(self, hotkey_id: int, on_trigger) -> None:
        super().__init__()
        self._hotkey_id = hotkey_id
        self._on_trigger = on_trigger

    def nativeEventFilter(self, eventType, message):  # noqa: N802
        if sys.platform == "win32" and eventType in (
            b"windows_generic_MSG",
            b"windows_dispatcher_MSG",
        ):
            msg = wt.MSG.from_address(int(message))
            if msg.message == _WM_HOTKEY and msg.wParam == self._hotkey_id:
                self._on_trigger()
                return True, 0
        return False, 0


class GlobalHotkeyManager(QObject):
    """Manages a single global toggle hotkey for the desktop application."""

    triggered = Signal()

    def __init__(self, parent: QObject | None = None, hotkey_id: int = 0x5456) -> None:
        super().__init__(parent)
        self._hotkey_id = hotkey_id
        self._registered = False
        self._current_spec = ""
        self._filter = GlobalHotkeyFilter(hotkey_id, self.triggered.emit)

    @property
    def filter(self) -> GlobalHotkeyFilter:
        return self._filter

    def register(self, spec: str) -> tuple[bool, str]:
        """Register (or replace) the active global hotkey."""
        spec = spec.strip()
        if not spec:
            self.unregister()
            return True, "Global hotkey disabled."

        try:
            mods, vk = parse_hotkey(spec)
        except ValueError as exc:
            return False, str(exc)

        self.unregister()
        if sys.platform != "win32":
            self._registered = True
            self._current_spec = spec
            return True, f"Registered {spec} (non-Windows stub)."

        user32 = ctypes.windll.user32
        ok = bool(user32.RegisterHotKey(None, self._hotkey_id, mods | _MOD_NOREPEAT, vk))
        if ok:
            self._registered = True
            self._current_spec = spec
            return True, f"Registered global hotkey {spec}."

        err = ctypes.GetLastError()
        if err == 1409:
            return False, f"Hotkey {spec} is already in use by Windows or another app."
        return False, f"Could not register {spec} (Win32 error {err})."

    def unregister(self) -> None:
        """Unregister the active global hotkey if registered."""
        if self._registered and sys.platform == "win32":
            ctypes.windll.user32.UnregisterHotKey(None, self._hotkey_id)
        self._registered = False
        self._current_spec = ""
