"""Settings dialog for editing the Active Profile, global hotkey, and Startup."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from tv_remote.hotkey import is_hotkey_available
from tv_remote.models import AppConfig, TVProfile
from tv_remote.startup import (
    install_startup_shortcut,
    legacy_sleep_timer_shortcut_path,
    remove_startup_shortcut,
    tv_remote_shortcut_path,
)
from tv_remote.ui._profile_widgets import (
    IdentityNetworkSection,
    TimerAndShortcutsSection,
    TransportSection,
    WakeSection,
)


class SettingsDialog(QDialog):
    """Tabbed editor for the Active Profile and global application settings."""

    def __init__(
        self,
        config: AppConfig,
        active_profile: TVProfile | None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._config = config
        self._profile = active_profile
        self.deleted_profile_id: str | None = None

        self.setWindowTitle("Profile & App Settings")
        self.setModal(True)
        self.resize(560, 620)

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 14, 14, 14)
        root.setSpacing(10)

        self.tabs = QTabWidget()
        root.addWidget(self.tabs, 1)

        if active_profile is not None:
            self.tabs.addTab(self._build_profile_tab(active_profile), "Active TV Profile")
        self.tabs.addTab(self._build_app_tab(config), "App & Hotkey")

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.button(QDialogButtonBox.StandardButton.Save).setObjectName("PrimaryButton")
        buttons.accepted.connect(self._on_save)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

    def _build_profile_tab(self, profile: TVProfile) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)

        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(12)

        self.identity_section = IdentityNetworkSection(container)
        self.identity_section.load_profile(profile)
        layout.addWidget(self.identity_section)

        self.transport_section = TransportSection(container)
        self.transport_section.set_ip_provider(lambda: self.identity_section.ip_edit.text())
        self.transport_section.load_profile(profile)
        layout.addWidget(self.transport_section)

        self.wake_section = WakeSection(container)
        self.wake_section.load_wake(profile.wake)
        layout.addWidget(self.wake_section)

        self.timer_shortcuts_section = TimerAndShortcutsSection(container)
        self.timer_shortcuts_section.set_adb_probe_provider(
            lambda: (
                self.identity_section.ip_edit.text(),
                self.transport_section.adb_port_spin.value(),
            )
        )
        self.timer_shortcuts_section.load_profile(profile)
        layout.addWidget(self.timer_shortcuts_section)

        del_row = QHBoxLayout()
        del_row.addStretch(1)
        delete_btn = QPushButton("Delete This TV Profile")
        delete_btn.setObjectName("PowerOffButton")
        delete_btn.clicked.connect(self._on_delete_profile)
        del_row.addWidget(delete_btn)
        layout.addLayout(del_row)

        scroll.setWidget(container)
        return scroll

    def _build_app_tab(self, config: AppConfig) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(12)

        hotkey_group = QGroupBox("Global Toggle Hotkey")
        hk_layout = QVBoxLayout(hotkey_group)
        form = QFormLayout()
        self.hotkey_edit = QLineEdit(config.global_hotkey)
        self.hotkey_edit.setPlaceholderText("e.g., Alt+Shift+R or Ctrl+Alt+R (blank disables)")
        form.addRow("Shortcut:", self.hotkey_edit)
        hk_layout.addLayout(form)

        preset_row = QHBoxLayout()
        for preset in ("Alt+Shift+R", "Ctrl+Alt+R", "Win+Shift+R"):
            btn = QPushButton(preset)
            btn.clicked.connect(lambda _checked=False, p=preset: self.hotkey_edit.setText(p))
            preset_row.addWidget(btn)
        check_btn = QPushButton("Check Availability")
        check_btn.clicked.connect(self._on_check_hotkey)
        preset_row.addWidget(check_btn)
        hk_layout.addLayout(preset_row)

        self.hotkey_status = QLabel("")
        self.hotkey_status.setWordWrap(True)
        self.hotkey_status.setStyleSheet("color: #94a3b8; font-size: 11px;")
        hk_layout.addWidget(self.hotkey_status)
        layout.addWidget(hotkey_group)

        behavior_group = QGroupBox("Window & Tray Behavior")
        beh_layout = QVBoxLayout(behavior_group)
        self.always_on_top_cb = QCheckBox("Keep remote window always on top")
        self.always_on_top_cb.setChecked(config.always_on_top)
        self.start_minimized_cb = QCheckBox("Start minimized in system tray when --minimized is used")
        self.start_minimized_cb.setChecked(config.start_minimized)
        beh_layout.addWidget(self.always_on_top_cb)
        beh_layout.addWidget(self.start_minimized_cb)
        layout.addWidget(behavior_group)

        startup_group = QGroupBox("Windows Login Startup")
        st_layout = QVBoxLayout(startup_group)
        self.startup_status = QLabel()
        self.startup_status.setWordWrap(True)
        st_layout.addWidget(self.startup_status)

        self.retire_legacy_cb = QCheckBox(
            "Also move legacy SonyTVSleepTimer.lnk to backup folder (nothing deleted)"
        )
        self.retire_legacy_cb.setVisible(legacy_sleep_timer_shortcut_path().exists())
        st_layout.addWidget(self.retire_legacy_cb)

        st_btns = QHBoxLayout()
        install_btn = QPushButton("Install / Update Startup Shortcut")
        remove_btn = QPushButton("Remove Startup Shortcut")
        install_btn.clicked.connect(self._on_install_startup)
        remove_btn.clicked.connect(self._on_remove_startup)
        st_btns.addWidget(install_btn)
        st_btns.addWidget(remove_btn)
        st_layout.addLayout(st_btns)
        layout.addWidget(startup_group)

        layout.addStretch(1)
        self._refresh_startup_label()
        return tab

    def _refresh_startup_label(self) -> None:
        installed = tv_remote_shortcut_path().exists()
        legacy = legacy_sleep_timer_shortcut_path().exists()
        text = (
            "TVRemote.lnk is installed in Windows Startup."
            if installed
            else "TVRemote.lnk is not currently installed in Windows Startup."
        )
        if legacy:
            text += "\nLegacy SonyTVSleepTimer.lnk is still present."
        self.startup_status.setText(text)
        self.retire_legacy_cb.setVisible(legacy)

    def _on_check_hotkey(self) -> None:
        spec = self.hotkey_edit.text().strip()
        if not spec:
            self.hotkey_status.setText("Blank disables the global hotkey.")
            return
        if spec.lower() == self._config.global_hotkey.lower():
            self.hotkey_status.setText(f"{spec} is currently active for TV Remote.")
            return
        _ok, msg = is_hotkey_available(spec)
        self.hotkey_status.setText(msg)

    def _on_install_startup(self) -> None:
        _ok, msg = install_startup_shortcut(retire_legacy=self.retire_legacy_cb.isChecked())
        self._refresh_startup_label()
        self.startup_status.setText(msg)

    def _on_remove_startup(self) -> None:
        _ok, msg = remove_startup_shortcut()
        self._refresh_startup_label()
        self.startup_status.setText(msg)

    def _on_delete_profile(self) -> None:
        if self._profile is None:
            return
        reply = QMessageBox.question(
            self,
            "Delete TV Profile",
            f"Delete '{self._profile.name}'?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply == QMessageBox.StandardButton.Yes:
            self.deleted_profile_id = self._profile.id
            self.accept()

    def _on_save(self) -> None:
        if self._profile is not None:
            if not self.identity_section.name_edit.text().strip():
                QMessageBox.warning(self, "Validation", "Profile Name cannot be empty.")
                return
            if not self.identity_section.ip_edit.text().strip():
                QMessageBox.warning(self, "Validation", "TV IP Address cannot be empty.")
                return
        self.accept()

    def updated_profile(self) -> TVProfile | None:
        if self._profile is None or self.deleted_profile_id is not None:
            return None
        return TVProfile(
            id=self._profile.id,
            name=self.identity_section.name_edit.text().strip(),
            ip=self.identity_section.ip_edit.text().strip(),
            transport=self.transport_section.selected_transport(),
            sony_psk=self.transport_section.psk_edit.text().strip(),
            adb_port=self.transport_section.adb_port_spin.value(),
            wake=self.wake_section.build_wake_config(
                mac_address=self.identity_section.mac_edit.text(),
                bind_ip=self.identity_section.bind_ip_edit.text(),
                broadcast_ip=self.identity_section.broadcast_ip_edit.text(),
            ),
            timer=self.timer_shortcuts_section.build_timer_config(),
            inputs=self.timer_shortcuts_section.read_inputs(),
            apps=self.timer_shortcuts_section.read_apps(),
        )

    def updated_app_settings(self) -> tuple[str, bool, bool]:
        return (
            self.hotkey_edit.text().strip(),
            self.always_on_top_cb.isChecked(),
            self.start_minimized_cb.isChecked(),
        )
