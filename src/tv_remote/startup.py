"""Windows Startup shortcut helpers for TV Remote."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

from tv_remote._json_io import app_data_dir

_CREATE_NO_WINDOW = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0


def startup_dir() -> Path:
    """Return the Windows per-user Startup folder path."""
    appdata = os.environ.get("APPDATA")
    base = Path(appdata) if appdata else Path.home() / "AppData" / "Roaming"
    return base / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"


def tv_remote_shortcut_path() -> Path:
    return startup_dir() / "TVRemote.lnk"


def legacy_sleep_timer_shortcut_path() -> Path:
    return startup_dir() / "SonyTVSleepTimer.lnk"


def legacy_shortcut_backup_path() -> Path:
    return app_data_dir() / "legacy_backup" / "SonyTVSleepTimer.lnk"


def project_root_dir() -> Path:
    return Path(__file__).resolve().parents[2]


def install_startup_shortcut(*, retire_legacy: bool = False) -> tuple[bool, str]:
    """Install TVRemote.lnk in Windows Startup using launch_tv_remote.vbs --minimized."""
    if sys.platform != "win32":
        return False, "Windows Startup shortcuts are only supported on Windows."

    root = project_root_dir()
    vbs_path = root / "launch_tv_remote.vbs"
    lnk_path = tv_remote_shortcut_path()

    ps_script = (
        "$wsh = New-Object -ComObject WScript.Shell; "
        f"$sc = $wsh.CreateShortcut('{str(lnk_path).replace("'", "''")}'); "
        "$sc.TargetPath = 'wscript.exe'; "
        f"$sc.Arguments = '\"{str(vbs_path).replace("'", "''")}\" --minimized'; "
        f"$sc.WorkingDirectory = '{str(root).replace("'", "''")}'; "
        "$sc.Description = 'TV Remote Tray Companion & Power-Off Timer'; "
        "$sc.Save()"
    )
    res = subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps_script],
        capture_output=True,
        text=True,
        timeout=10,
        creationflags=_CREATE_NO_WINDOW,
    )
    if res.returncode != 0:
        return False, res.stderr.strip() or "Failed to create Startup shortcut."

    msg = f"Installed Startup shortcut at {lnk_path}."
    if retire_legacy:
        legacy = legacy_sleep_timer_shortcut_path()
        if legacy.exists():
            backup = legacy_shortcut_backup_path()
            backup.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(legacy), str(backup))
            msg += f" Moved SonyTVSleepTimer.lnk to {backup}."
    return True, msg


def remove_startup_shortcut() -> tuple[bool, str]:
    """Remove TVRemote.lnk from Windows Startup if present."""
    lnk = tv_remote_shortcut_path()
    if lnk.exists():
        lnk.unlink()
        return True, "Removed TVRemote.lnk from Windows Startup."
    return True, "TVRemote.lnk was not present in Windows Startup."
