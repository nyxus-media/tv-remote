---
status: accepted
---

# Tray-Resident Python and PySide6 Single Process

We will build TV Remote as a single tray-resident desktop application using Python 3.12 and PySide6 (Qt 6) that owns both the compact remote window and the 24/7 background Power-Off Timer, replacing the standalone `tv_sleep_timer.py` script. Folding the watcher into the GUI process keeps live countdown state, timer edits, and status polling synchronized in memory without inter-process plumbing, while PySide6 gives first-class Windows system tray and styling support at roughly 50 MB idle RAM using toolchains already installed on the machine.

## Considered Options

- **Separate Windows service plus GUI**: Rejected because coordinating live timer edits and profile changes across process boundaries adds complexity for a single-user desktop PC.
- **Electron**: Rejected due to ~150 MB idle memory overhead for a process running continuously in the tray.
- **.NET (WPF)**: Rejected because no .NET SDK is installed and the existing automation ecosystem on this PC is Python.

## Consequences

- Closing the remote window minimizes it to the system tray so background watchers keep running; exiting the process requires choosing Quit from the tray menu.
- The Power-Off Timer only runs while the user is signed into Windows, matching the existing Startup-folder watcher behavior.
