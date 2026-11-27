"""Main PySide6 tray-resident application entry point."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable

from PySide6.QtCore import QObject, Qt, QTimer
from PySide6.QtGui import QAction, QActionGroup
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from tv_remote.controller import RemoteController
from tv_remote.hotkey import GlobalHotkeyManager
from tv_remote.models import ActionResult, AppShortcut, PowerState, TVProfile
from tv_remote.ui._async import run_in_background
from tv_remote.ui.customize_apps_dialog import CustomizeAppsDialog
from tv_remote.ui.profile_wizard import ProfileWizard
from tv_remote.ui.remote_window import RemoteWindow, format_hhmmss
from tv_remote.ui.settings_dialog import SettingsDialog
from tv_remote.ui.shortcuts_dialog import KeyboardShortcutsDialog
from tv_remote.ui.theme import DARK_QSS, create_app_icon

_SINGLE_INSTANCE_KEY = "tv-remote-single-instance"


class TVRemoteApp(QObject):
    """Coordinates RemoteWindow, QSystemTrayIcon, GlobalHotkeyManager, and background polling."""

    def __init__(
        self,
        qt_app: QApplication,
        controller: RemoteController | None = None,
        *,
        start_minimized: bool = False,
        enable_hotkey: bool = True,
        enable_tray: bool = True,
    ) -> None:
        super().__init__(qt_app)
        self.qt_app = qt_app
        self.controller = controller if controller is not None else RemoteController()
        self._poll_active_in_flight = False
        self._poll_bg_in_flight = False
        self._shortcuts_dialog: KeyboardShortcutsDialog | None = None

        self.window = RemoteWindow()
        self.window.setWindowIcon(create_app_icon())
        self.window.resize(
            self.controller.config.window_width,
            self.controller.config.window_height,
        )
        self._sync_window_from_config()
        self._connect_window_signals()

        self.hotkey_manager = GlobalHotkeyManager(self)
        self.hotkey_manager.triggered.connect(self.toggle_window)
        if enable_hotkey:
            self.qt_app.installNativeEventFilter(self.hotkey_manager.filter)
            ok, msg = self.hotkey_manager.register(self.controller.config.global_hotkey)
            if not ok:
                self.window.show_toast(msg, 5000)

        self.tray: QSystemTrayIcon | None = None
        self._tray_menu: QMenu | None = None
        if enable_tray and QSystemTrayIcon.isSystemTrayAvailable():
            self._setup_tray()

        self._tick_timer = QTimer(self)
        self._tick_timer.timeout.connect(self._on_tick)
        self._tick_timer.start(1000)

        self._active_poll_timer = QTimer(self)
        self._active_poll_timer.timeout.connect(self._poll_active_profile)
        self._active_poll_timer.start(4000)

        self._bg_poll_timer = QTimer(self)
        self._bg_poll_timer.timeout.connect(self._poll_background_profiles)
        self._bg_poll_timer.start(15000)

        # Initial asynchronous state fetch without blocking startup
        QTimer.singleShot(150, self._poll_active_profile)
        QTimer.singleShot(500, self._poll_background_profiles)

        if not start_minimized:
            self.show_and_focus_window()

    def _setup_tray(self) -> None:
        self.tray = QSystemTrayIcon(create_app_icon(), self)
        self.tray.setToolTip("TV Remote")
        self._tray_menu = QMenu()
        self._tray_menu.aboutToShow.connect(self._populate_tray_menu)
        self.tray.setContextMenu(self._tray_menu)
        self.tray.activated.connect(self._on_tray_activated)
        self.tray.messageClicked.connect(self.show_and_focus_window)
        self.tray.show()

    def _populate_tray_menu(self) -> None:
        if self._tray_menu is None:
            return
        self._tray_menu.clear()

        toggle_label = "Hide Remote" if self.window.isVisible() else "Show Remote"
        toggle_act = self._tray_menu.addAction(toggle_label)
        toggle_act.triggered.connect(self.toggle_window)

        active = self.controller.active_profile
        if active is not None:
            off_act = self._tray_menu.addAction(f"Power Off {active.name}")
            off_act.triggered.connect(lambda: self._run_action(self.controller.power_off))

        switch_menu = self._tray_menu.addMenu("Active Profile")
        group = QActionGroup(switch_menu)
        group.setExclusive(True)
        for profile in self.controller.config.profiles:
            act = QAction(profile.name, switch_menu)
            act.setCheckable(True)
            act.setChecked(active is not None and profile.id == active.id)
            act.triggered.connect(
                lambda _c=False, pid=profile.id: self._select_profile(pid)
            )
            group.addAction(act)
            switch_menu.addAction(act)

        self._tray_menu.addSeparator()
        add_act = self._tray_menu.addAction("Add TV Profile...")
        add_act.triggered.connect(self._open_add_profile_wizard)
        settings_act = self._tray_menu.addAction("Edit Profile & Settings...")
        settings_act.triggered.connect(self._open_settings_dialog)

        self._tray_menu.addSeparator()
        quit_act = self._tray_menu.addAction("Quit")
        quit_act.triggered.connect(self.quit)

    def _on_tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            self.toggle_window()

    def _connect_window_signals(self) -> None:
        w = self.window
        w.power_on_requested.connect(
            lambda: self._run_action(
                self.controller.power_on, poll_after_ms=2500, refresh_timer=True
            )
        )
        w.power_off_requested.connect(
            lambda: self._run_action(self.controller.power_off, refresh_timer=True)
        )
        w.command_requested.connect(
            lambda cmd: self._run_action(
                lambda: self.controller.send_command(cmd),
                poll_volume_after=(cmd.name.startswith("VOLUME") or cmd.name == "MUTE"),
            )
        )
        w.volume_changed.connect(
            lambda level: self._run_action(lambda: self.controller.set_volume(level))
        )
        w.input_requested.connect(
            lambda inp: self._run_action(lambda: self.controller.switch_input(inp))
        )
        w.app_requested.connect(
            lambda app: self._run_action(lambda: self.controller.launch_app(app))
        )
        w.text_requested.connect(
            lambda txt: self._run_action(lambda: self.controller.send_text(txt))
        )

        w.timer_set_requested.connect(self._on_timer_set)
        w.timer_adjust_requested.connect(self._on_timer_adjust)
        w.timer_pause_toggled.connect(self._on_timer_pause_toggle)
        w.timer_reset_requested.connect(self._on_timer_reset)
        w.timer_disable_requested.connect(self._on_timer_disable)

        w.profile_selected.connect(self._select_profile)
        w.add_profile_requested.connect(self._open_add_profile_wizard)
        w.settings_requested.connect(self._open_settings_dialog)
        w.customize_apps_requested.connect(self._open_customize_apps_dialog)
        w.remove_app_requested.connect(self._on_remove_app_shortcut)
        w.always_on_top_toggled.connect(self._on_always_on_top_toggled)
        w.shortcuts_requested.connect(self._open_shortcuts_dialog)
        w.window_resized.connect(
            lambda width, height: self.controller.update_app_settings(
                window_width=width, window_height=height
            )
        )

    def _sync_window_from_config(self) -> None:
        cfg = self.controller.config
        self.window.set_profiles(
            cfg.profiles, cfg.active_profile_id, cfg.always_on_top
        )
        self._refresh_active_readouts()

    def _refresh_active_readouts(self) -> None:
        self.window.set_power_state(self.controller.get_power_state())
        self.window.set_volume_state(self.controller.get_volume_state())
        self.window.set_timer_snapshot(self.controller.timer_snapshot())

    def show_and_focus_window(self) -> None:
        """Bring the remote window to the front and focus it in D-pad mode."""
        self.window.showNormal()
        self.window.raise_()
        self.window.activateWindow()
        self.window.text_input.clearFocus()
        self.window.setFocus(Qt.FocusReason.ShortcutFocusReason)
        self._poll_active_profile()

    def toggle_window(self) -> None:
        if self.window.isVisible() and self.window.isActiveWindow():
            self.window.hide()
        else:
            self.show_and_focus_window()

    def _run_action(
        self,
        fn: Callable[[], ActionResult],
        *,
        poll_after_ms: int = 0,
        poll_volume_after: bool = False,
        refresh_timer: bool = False,
    ) -> None:
        def done(res: ActionResult) -> None:
            if not res.ok:
                self.window.show_toast(res.message or "Action failed.")
            elif res.message and res.via.endswith("wol"):
                self.window.show_toast(res.message, 2500)
            if refresh_timer:
                self._refresh_active_readouts()
            if poll_volume_after:
                QTimer.singleShot(250, self._poll_active_profile)
            elif poll_after_ms > 0:
                QTimer.singleShot(poll_after_ms, self._poll_active_profile)

        def err(msg: str) -> None:
            self.window.show_toast(f"Error: {msg}")

        run_in_background(fn, done, err, owner=self)

    def _poll_active_profile(self) -> None:
        if self._poll_active_in_flight:
            return
        active = self.controller.active_profile
        if active is None:
            return
        self._poll_active_in_flight = True
        include_vol = self.window.isVisible()

        def work():
            return self.controller.poll_profile(active.id, include_volume=include_vol)

        def done(_res) -> None:
            self._poll_active_in_flight = False
            self._refresh_active_readouts()

        def err(_msg: str) -> None:
            self._poll_active_in_flight = False

        run_in_background(work, done, err, owner=self)

    def _poll_background_profiles(self) -> None:
        if self._poll_bg_in_flight:
            return
        self._poll_bg_in_flight = True

        def work():
            return self.controller.poll_background_profiles()

        def done(_res) -> None:
            self._poll_bg_in_flight = False

        def err(_msg: str) -> None:
            self._poll_bg_in_flight = False

        run_in_background(work, done, err, owner=self)

    def _on_tick(self) -> None:
        warnings, due_off = self.controller.collect_due_timer_events()
        for profile, rem_sec in warnings:
            mins = max(1, (rem_sec + 59) // 60)
            msg = f"{profile.name} will power off in ~{mins} min. Click to adjust."
            if self.tray is not None:
                self.tray.showMessage(
                    "TV Power-Off Timer Warning",
                    msg,
                    QSystemTrayIcon.MessageIcon.Warning,
                    10000,
                )
            elif self.window.isVisible():
                self.window.show_toast(msg, 8000)

        for profile in due_off:
            self._execute_expired_power_off(profile)

        self.window.set_timer_snapshot(self.controller.timer_snapshot())

    def _execute_expired_power_off(self, profile: TVProfile) -> None:
        def work() -> ActionResult:
            return self.controller.power_off(profile.id)

        def done(res: ActionResult) -> None:
            self._refresh_active_readouts()
            if self.tray is not None:
                text = (
                    f"{profile.name} was powered off by timer."
                    if res.ok
                    else f"Auto power-off failed for {profile.name}: {res.message}"
                )
                self.tray.showMessage(
                    "TV Power-Off Timer",
                    text,
                    QSystemTrayIcon.MessageIcon.Information,
                    6000,
                )

        run_in_background(work, done, owner=self)

    def _on_timer_set(self, seconds: int) -> None:
        snap = self.controller.set_timer_duration(seconds)
        self.window.set_timer_snapshot(snap)
        self.window.show_toast(f"Power-Off Timer set to {format_hhmmss(seconds)}.", 2500)

    def _on_timer_adjust(self, delta_seconds: int) -> None:
        snap = self.controller.adjust_timer(delta_seconds)
        self.window.set_timer_snapshot(snap)

    def _on_timer_pause_toggle(self) -> None:
        snap = self.controller.timer_snapshot()
        if snap is None:
            return
        if snap.status.value == "paused":
            updated = self.controller.resume_timer()
        else:
            updated = self.controller.pause_timer()
        self.window.set_timer_snapshot(updated)

    def _on_timer_reset(self) -> None:
        self.window.set_timer_snapshot(self.controller.reset_timer())

    def _on_timer_disable(self) -> None:
        self.window.set_timer_snapshot(self.controller.disable_timer_for_session())

    def _select_profile(self, profile_id: str) -> None:
        self.controller.set_active_profile(profile_id)
        self._sync_window_from_config()
        self._poll_active_profile()

    def _on_always_on_top_toggled(self, enabled: bool) -> None:
        self.controller.update_app_settings(always_on_top=enabled)
        self.window.set_always_on_top(enabled)

    def _open_add_profile_wizard(self) -> None:
        existing_ids = {p.id for p in self.controller.config.profiles}
        wizard = ProfileWizard(existing_ids, self.window)
        if wizard.exec() == ProfileWizard.DialogCode.Accepted:
            profile = wizard.build_profile()
            self.controller.add_profile(profile, make_active=True)
            self._sync_window_from_config()
            self._poll_active_profile()

    def _open_settings_dialog(self) -> None:
        dlg = SettingsDialog(
            self.controller.config,
            self.controller.active_profile,
            self.window,
        )
        if dlg.exec() != SettingsDialog.DialogCode.Accepted:
            return

        if dlg.deleted_profile_id is not None:
            self.controller.delete_profile(dlg.deleted_profile_id)
        else:
            updated_profile = dlg.updated_profile()
            if updated_profile is not None:
                self.controller.update_profile(updated_profile)

        new_hotkey, always_on_top, start_minimized = dlg.updated_app_settings()
        old_hotkey = self.controller.config.global_hotkey
        self.controller.update_app_settings(
            global_hotkey=new_hotkey,
            always_on_top=always_on_top,
            start_minimized=start_minimized,
        )
        if new_hotkey != old_hotkey:
            ok, msg = self.hotkey_manager.register(new_hotkey)
            self.window.show_toast(msg, 4000)
            if not ok:
                # Revert failed hotkey registration cleanly
                self.controller.update_app_settings(global_hotkey=old_hotkey)
                self.hotkey_manager.register(old_hotkey)

        self._sync_window_from_config()
        self._poll_active_profile()

    def _open_shortcuts_dialog(self) -> None:
        if self._shortcuts_dialog is not None:
            self._shortcuts_dialog.close()
        self._shortcuts_dialog = KeyboardShortcutsDialog(
            self.controller.config.global_hotkey, self.window
        )
        self._shortcuts_dialog.show()

    def _open_customize_apps_dialog(self) -> None:
        active = self.controller.active_profile
        if active is None:
            return
        dlg = CustomizeAppsDialog(active, self.window)
        if dlg.exec() != CustomizeAppsDialog.DialogCode.Accepted:
            return
        active.apps = dlg.apps()
        self.controller.update_profile(active)
        self._sync_window_from_config()
        self.window.show_toast(
            f"Updated app buttons ({len(active.apps)} active).", 2500
        )

    def _on_remove_app_shortcut(self, shortcut: AppShortcut) -> None:
        active = self.controller.active_profile
        if active is None:
            return
        active.apps = [
            a
            for a in active.apps
            if not (a.package == shortcut.package and a.label == shortcut.label)
        ]
        self.controller.update_profile(active)
        self._sync_window_from_config()
        self.window.show_toast(f"Removed {shortcut.label} button.", 2500)

    def quit(self) -> None:
        self.hotkey_manager.unregister()
        if self.tray is not None:
            self.tray.hide()
        self.window.allow_quit = True
        self.window.close()
        self.qt_app.quit()


def _notify_running_instance() -> bool:
    sock = QLocalSocket()
    sock.connectToServer(_SINGLE_INSTANCE_KEY)
    if sock.waitForConnected(250):
        sock.write(b"SHOW\n")
        sock.flush()
        sock.waitForBytesWritten(250)
        sock.disconnectFromServer()
        return True
    return False


def _start_instance_server(app_obj: TVRemoteApp) -> QLocalServer:
    QLocalServer.removeServer(_SINGLE_INSTANCE_KEY)
    server = QLocalServer(app_obj)
    server.listen(_SINGLE_INSTANCE_KEY)

    def _on_conn() -> None:
        conn = server.nextPendingConnection()
        if conn is not None:
            conn.readyRead.connect(lambda: conn.readAll())
            conn.deleteLater()
        app_obj.show_and_focus_window()

    server.newConnection.connect(_on_conn)
    return server


def main(argv: list[str] | None = None) -> int:
    """Launch the tray-resident TV Remote desktop application."""
    parser = argparse.ArgumentParser(description="TV Remote desktop controller")
    parser.add_argument(
        "--minimized",
        action="store_true",
        help="Start hidden in the Windows system tray.",
    )
    args = parser.parse_args(argv)

    qt_app = QApplication(sys.argv[:1])
    qt_app.setApplicationName("TV Remote")
    qt_app.setQuitOnLastWindowClosed(False)
    qt_app.setStyleSheet(DARK_QSS)
    qt_app.setWindowIcon(create_app_icon())

    if _notify_running_instance():
        return 0

    controller = RemoteController()
    start_minimized = bool(args.minimized and controller.config.start_minimized)
    app_obj = TVRemoteApp(qt_app, controller, start_minimized=start_minimized)
    _server = _start_instance_server(app_obj)
    return qt_app.exec()
