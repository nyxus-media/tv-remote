# TV Remote

> [!WARNING]
> This project is entirely vibe coded with no QC done. Use at your own risk.

A Windows desktop remote control and automated Power-Off Timer companion for managing network televisions from a PC, built with Python and PySide6.

## Features

- **Multi-profile support:** Manage one or more **TV Profiles** with per-TV IP, transport, wake strategy, input shortcuts (HDMI 1–4), and app shortcuts.
- **Transport Adapters:**
  - `sony_bravia_hybrid` (Sony Bravia IP control + ADB)
  - `android_adb` (Android TV / Google TV over ADB)
- **Wake Strategies (idempotent Power On):**
  - `ethernet_wol` (Wake-on-LAN magic packet with LAN adapter auto-matching)
  - `wifi_wol` (WoL burst for wireless TVs)
  - `http_webhook` (custom HTTP wake endpoint)
- **PC-managed Power-Off Timer:** Automatically starts when a TV wakes, with configurable defaults, presets, pause/resume, and pre-sleep warnings.
- **Tray-resident UI & global hotkey:** Runs in the Windows system tray and toggles with a configurable global hotkey (default `Alt+Shift+R`).

## Requirements

- Windows (for tray/hotkey/startup integration)
- Python `>=3.12`
- `PySide6 >= 6.7.0`

## Setup & Development

Using `uv`:

```powershell
uv sync --extra dev
uv run pytest
```

Or with `pip`:

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
pytest
```

## Running

```powershell
python -m tv_remote
```

Or use the silent Windows launcher:

```powershell
wscript.exe launch_tv_remote.vbs
```

To add a minimized Windows Startup shortcut:

```powershell
.\scripts\install_startup.ps1
```

## Documentation

- [GLOSSARY.md](GLOSSARY.md) — Domain terminology
- [docs/adr/](docs/adr/) — Architecture Decision Records
