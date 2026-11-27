"""Reusable form editors shared by ProfileWizard and SettingsDialog."""

from __future__ import annotations

import json
import re
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QRadioButton,
    QSpinBox,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from tv_remote.models import (
    AppShortcut,
    InputShortcut,
    PowerState,
    TimerConfig,
    TransportKind,
    TVProfile,
    WakeConfig,
    WakeKind,
)
from tv_remote.transport import AdbTransportAdapter, SonyBraviaHybridAdapter
from tv_remote.ui._async import run_in_background
from tv_remote.wake import auto_detect_network_context


def slugify_profile_id(name: str, existing_ids: set[str]) -> str:
    """Generate a unique slug ID for a new TV Profile."""
    base = re.sub(r"[^a-z0-9]+", "-", name.strip().lower()).strip("-") or "tv"
    candidate = base
    suffix = 2
    while candidate in existing_ids:
        candidate = f"{base}-{suffix}"
        suffix += 1
    return candidate


def probe_connection_summary(
    ip: str,
    transport: TransportKind,
    sony_psk: str,
    adb_port: int,
) -> str:
    """Run a non-destructive read-only connectivity probe against a TV."""
    ip = ip.strip()
    if not ip:
        return "Enter a TV IP address first."

    probe_profile = TVProfile(
        id="probe",
        name="Probe",
        ip=ip,
        transport=transport,
        sony_psk=sony_psk.strip(),
        adb_port=adb_port,
    )
    if transport is TransportKind.SONY_BRAVIA_HYBRID:
        adapter: Any = SonyBraviaHybridAdapter(profile=probe_profile)
    else:
        adapter = AdbTransportAdapter(profile=probe_profile)

    state = adapter.probe_state()
    vol = adapter.get_volume() if state is PowerState.AWAKE else None
    parts = [f"Power State: {state.value.upper()}"]
    if vol is not None:
        parts.append(f"Volume: {vol.level}% ({'muted' if vol.muted else 'unmuted'})")

    if transport is TransportKind.SONY_BRAVIA_HYBRID:
        if sony_psk.strip():
            code, data = adapter._sony_rpc("system", "getSystemInformation")
            if code == 200 and "result" in data:
                parts.append("Sony PSK: Verified")
            elif code == 403:
                parts.append("Sony PSK: Rejected (HTTP 403) — check Pre-Shared Key on TV")
            else:
                parts.append("Sony HTTP: Unreachable or standby (ADB fallback active)")
        else:
            parts.append("Sony PSK: Blank (using automatic ADB fallback)")

    return " | ".join(parts)


class IdentityNetworkSection(QWidget):
    """Identity, IP, optional MAC, and LAN binding fields with ARP auto-detect."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        form = QFormLayout()
        form.setSpacing(8)

        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("e.g., Bedroom TV")

        self.ip_edit = QLineEdit()
        self.ip_edit.setPlaceholderText("e.g., 192.168.1.44")

        self.mac_edit = QLineEdit()
        self.mac_edit.setPlaceholderText("Optional — leave blank to auto-resolve via ARP")

        self.bind_ip_edit = QLineEdit()
        self.bind_ip_edit.setPlaceholderText("Auto-matched LAN adapter (e.g., 192.168.1.92)")

        self.broadcast_ip_edit = QLineEdit()
        self.broadcast_ip_edit.setPlaceholderText("Auto-matched subnet broadcast (e.g., 192.168.1.255)")

        detect_row = QHBoxLayout()
        self.detect_btn = QPushButton("Auto-Detect MAC && LAN")
        self.detect_status = QLabel("")
        self.detect_status.setWordWrap(True)
        self.detect_status.setStyleSheet("color: #94a3b8; font-size: 11px;")
        detect_row.addWidget(self.detect_btn)
        detect_row.addWidget(self.detect_status, 1)

        form.addRow("Profile Name:", self.name_edit)
        form.addRow("TV IP Address:", self.ip_edit)
        form.addRow("MAC Address (Optional):", self.mac_edit)
        form.addRow("Bind Local IP:", self.bind_ip_edit)
        form.addRow("Broadcast IP:", self.broadcast_ip_edit)
        layout.addLayout(form)
        layout.addLayout(detect_row)

        self.detect_btn.clicked.connect(self._on_auto_detect)

    def load_profile(self, profile: TVProfile) -> None:
        self.name_edit.setText(profile.name)
        self.ip_edit.setText(profile.ip)
        self.mac_edit.setText(profile.wake.mac_address)
        self.bind_ip_edit.setText(profile.wake.bind_ip)
        self.broadcast_ip_edit.setText(profile.wake.broadcast_ip)

    def _on_auto_detect(self) -> None:
        ip = self.ip_edit.text().strip()
        if not ip:
            self.detect_status.setText("Enter the TV IP address first.")
            return
        self.detect_btn.setEnabled(False)
        self.detect_status.setText("Probing local LAN adapters and ARP table...")

        def work():
            return auto_detect_network_context(ip)

        def done(ctx) -> None:
            self.detect_btn.setEnabled(True)
            if ctx.mac_address:
                self.mac_edit.setText(ctx.mac_address)
            if ctx.bind_ip:
                self.bind_ip_edit.setText(ctx.bind_ip)
            if ctx.broadcast_ip:
                self.broadcast_ip_edit.setText(ctx.broadcast_ip)
            if ctx.mac_address and ctx.bind_ip:
                self.detect_status.setText(
                    f"Detected MAC {ctx.mac_address} on {ctx.bind_ip} ({ctx.broadcast_ip})."
                )
            elif ctx.bind_ip:
                self.detect_status.setText(
                    f"Matched LAN {ctx.bind_ip} -> {ctx.broadcast_ip}; MAC not in ARP (TV may be asleep)."
                )
            else:
                self.detect_status.setText("Could not match TV IP to an active LAN adapter.")

        def err(msg: str) -> None:
            self.detect_btn.setEnabled(True)
            self.detect_status.setText(f"Auto-detect failed: {msg}")

        run_in_background(work, done, err, owner=self)


class TransportSection(QWidget):
    """Transport Adapter selection, Sony PSK, ADB port, and live connection test."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._ip_provider = lambda: ""
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        group = QGroupBox("Transport Adapter")
        group_layout = QVBoxLayout(group)
        self.sony_radio = QRadioButton("Sony BRAVIA Hybrid (HTTP/IRCC + ADB fallback)")
        self.adb_radio = QRadioButton("Generic Android TV / Google TV (ADB)")
        self.sony_radio.setChecked(True)
        self._btn_group = QButtonGroup(self)
        self._btn_group.addButton(self.sony_radio)
        self._btn_group.addButton(self.adb_radio)
        group_layout.addWidget(self.sony_radio)
        group_layout.addWidget(self.adb_radio)
        layout.addWidget(group)

        form = QFormLayout()
        self.psk_edit = QLineEdit()
        self.psk_edit.setPlaceholderText("Optional Pre-Shared Key (leave blank for ADB fallback)")
        self.adb_port_spin = QSpinBox()
        self.adb_port_spin.setRange(1, 65535)
        self.adb_port_spin.setValue(5555)
        form.addRow("Sony Pre-Shared Key:", self.psk_edit)
        form.addRow("ADB TCP Port:", self.adb_port_spin)
        layout.addLayout(form)

        self.sony_hint = QLabel(
            "On Sony BRAVIA: Settings > Network & Internet > Home Network Setup > "
            "IP Control > Authentication = Normal and Pre-Shared Key. Keep Simple IP "
            "Control and Remote Start OFF to preserve 0.5 W deep sleep."
        )
        self.sony_hint.setWordWrap(True)
        self.sony_hint.setStyleSheet("color: #94a3b8; font-size: 11px;")
        layout.addWidget(self.sony_hint)

        test_row = QHBoxLayout()
        self.test_btn = QPushButton("Test Connection")
        self.test_status = QLabel("")
        self.test_status.setWordWrap(True)
        self.test_status.setStyleSheet("color: #cbd5e1; font-size: 11px;")
        test_row.addWidget(self.test_btn)
        test_row.addWidget(self.test_status, 1)
        layout.addLayout(test_row)

        self.sony_radio.toggled.connect(self._update_visibility)
        self.test_btn.clicked.connect(self._on_test)
        self._update_visibility()

    def set_ip_provider(self, fn) -> None:
        self._ip_provider = fn

    def selected_transport(self) -> TransportKind:
        if self.sony_radio.isChecked():
            return TransportKind.SONY_BRAVIA_HYBRID
        return TransportKind.ANDROID_ADB

    def load_profile(self, profile: TVProfile) -> None:
        if profile.transport is TransportKind.SONY_BRAVIA_HYBRID:
            self.sony_radio.setChecked(True)
        else:
            self.adb_radio.setChecked(True)
        self.psk_edit.setText(profile.sony_psk)
        self.adb_port_spin.setValue(profile.adb_port)
        self._update_visibility()

    def _update_visibility(self) -> None:
        is_sony = self.sony_radio.isChecked()
        self.psk_edit.setEnabled(is_sony)
        self.sony_hint.setVisible(is_sony)

    def _on_test(self) -> None:
        ip = self._ip_provider().strip()
        if not ip:
            self.test_status.setText("Enter the TV IP address first.")
            return
        self.test_btn.setEnabled(False)
        self.test_status.setText("Testing connection...")
        transport = self.selected_transport()
        psk = self.psk_edit.text().strip()
        adb_port = self.adb_port_spin.value()

        run_in_background(
            lambda: probe_connection_summary(ip, transport, psk, adb_port),
            self._on_test_done,
            self._on_test_err,
            owner=self,
        )

    def _on_test_done(self, summary: str) -> None:
        self.test_btn.setEnabled(True)
        self.test_status.setText(summary)

    def _on_test_err(self, msg: str) -> None:
        self.test_btn.setEnabled(True)
        self.test_status.setText(f"Test failed: {msg}")


class WakeSection(QWidget):
    """Wake Strategy selector and per-strategy configuration."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        group = QGroupBox("Wake Strategy (Power On)")
        group_layout = QVBoxLayout(group)
        self.eth_radio = QRadioButton("Ethernet Wake-on-LAN (wired LAN magic packet)")
        self.wifi_radio = QRadioButton("Wi-Fi Wake-on-LAN (3-packet broadcast + unicast burst)")
        self.webhook_radio = QRadioButton("HTTP Webhook (HDMI-CEC bridge / Wi-Fi IR blaster)")
        self.eth_radio.setChecked(True)
        self._group = QButtonGroup(self)
        for btn in (self.eth_radio, self.wifi_radio, self.webhook_radio):
            self._group.addButton(btn)
            group_layout.addWidget(btn)
        layout.addWidget(group)

        self.stack = QStackedWidget()

        wol_page = QWidget()
        wol_form = QFormLayout(wol_page)
        self.wol_port_spin = QSpinBox()
        self.wol_port_spin.setRange(1, 65535)
        self.wol_port_spin.setValue(9)
        self.wol_note = QLabel(
            "Deep sleep note: Many TVs (including Sony X830F) only accept WoL during "
            "brief shallow standby unless Remote Start is enabled."
        )
        self.wol_note.setWordWrap(True)
        self.wol_note.setStyleSheet("color: #94a3b8; font-size: 11px;")
        wol_form.addRow("WoL UDP Port:", self.wol_port_spin)
        wol_form.addRow(self.wol_note)
        self.stack.addWidget(wol_page)

        hook_page = QWidget()
        hook_form = QFormLayout(hook_page)
        self.webhook_url_edit = QLineEdit()
        self.webhook_url_edit.setPlaceholderText("e.g., http://192.168.1.88:5000/wake")
        self.webhook_method_combo = QComboBox()
        self.webhook_method_combo.addItems(["POST", "PUT", "GET"])
        self.webhook_headers_edit = QLineEdit()
        self.webhook_headers_edit.setPlaceholderText('Optional JSON object, e.g. {"X-Key": "abc"}')
        self.webhook_body_edit = QPlainTextEdit()
        self.webhook_body_edit.setFixedHeight(58)
        self.webhook_body_edit.setPlaceholderText('Optional payload, e.g. {"action": "wake"}')
        hook_form.addRow("Webhook URL:", self.webhook_url_edit)
        hook_form.addRow("HTTP Method:", self.webhook_method_combo)
        hook_form.addRow("Headers (JSON):", self.webhook_headers_edit)
        hook_form.addRow("Body:", self.webhook_body_edit)
        self.stack.addWidget(hook_page)

        layout.addWidget(self.stack)

        self.eth_radio.toggled.connect(self._sync_stack)
        self.wifi_radio.toggled.connect(self._sync_stack)
        self.webhook_radio.toggled.connect(self._sync_stack)
        self._sync_stack()

    def selected_kind(self) -> WakeKind:
        if self.wifi_radio.isChecked():
            return WakeKind.WIFI_WOL
        if self.webhook_radio.isChecked():
            return WakeKind.HTTP_WEBHOOK
        return WakeKind.ETHERNET_WOL

    def load_wake(self, wake: WakeConfig) -> None:
        if wake.kind is WakeKind.WIFI_WOL:
            self.wifi_radio.setChecked(True)
        elif wake.kind is WakeKind.HTTP_WEBHOOK:
            self.webhook_radio.setChecked(True)
        else:
            self.eth_radio.setChecked(True)
        self.wol_port_spin.setValue(wake.wol_port)
        self.webhook_url_edit.setText(wake.webhook_url)
        idx = self.webhook_method_combo.findText(wake.webhook_method.upper())
        self.webhook_method_combo.setCurrentIndex(max(0, idx))
        self.webhook_headers_edit.setText(
            json.dumps(wake.webhook_headers) if wake.webhook_headers else ""
        )
        self.webhook_body_edit.setPlainText(wake.webhook_body)
        self._sync_stack()

    def build_wake_config(
        self, *, mac_address: str, bind_ip: str, broadcast_ip: str
    ) -> WakeConfig:
        headers: dict[str, str] = {}
        raw_headers = self.webhook_headers_edit.text().strip()
        if raw_headers:
            try:
                parsed = json.loads(raw_headers)
                if isinstance(parsed, dict):
                    headers = {str(k): str(v) for k, v in parsed.items()}
            except ValueError:
                pass
        return WakeConfig(
            kind=self.selected_kind(),
            mac_address=mac_address.strip(),
            bind_ip=bind_ip.strip(),
            broadcast_ip=broadcast_ip.strip(),
            wol_port=self.wol_port_spin.value(),
            webhook_url=self.webhook_url_edit.text().strip(),
            webhook_method=self.webhook_method_combo.currentText(),
            webhook_headers=headers,
            webhook_body=self.webhook_body_edit.toPlainText(),
        )

    def _sync_stack(self) -> None:
        self.stack.setCurrentIndex(1 if self.webhook_radio.isChecked() else 0)


class TimerAndShortcutsSection(QWidget):
    """Power-Off Timer defaults and editable HDMI inputs + Quick-Launch app shortcuts."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._adb_probe_provider = lambda: ("", 5555)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        timer_box = QGroupBox("Automatic Power-Off Timer")
        timer_form = QFormLayout(timer_box)
        self.timer_enabled_cb = QCheckBox("Automatically start countdown when TV wakes")
        self.timer_enabled_cb.setChecked(True)
        self.default_minutes_spin = QSpinBox()
        self.default_minutes_spin.setRange(5, 720)
        self.default_minutes_spin.setValue(90)
        self.warning_minutes_spin = QSpinBox()
        self.warning_minutes_spin.setRange(0, 60)
        self.warning_minutes_spin.setValue(5)
        timer_form.addRow(self.timer_enabled_cb)
        timer_form.addRow("Default Minutes:", self.default_minutes_spin)
        timer_form.addRow("Warning Before Off (min):", self.warning_minutes_spin)
        layout.addWidget(timer_box)

        # Inputs table
        inputs_header = QHBoxLayout()
        inputs_header.addWidget(QLabel("Inputs (Label | Sony IRCC Name):"))
        inputs_header.addStretch(1)
        add_in_btn = QPushButton("+ Input")
        del_in_btn = QPushButton("Remove")
        inputs_header.addWidget(add_in_btn)
        inputs_header.addWidget(del_in_btn)
        layout.addLayout(inputs_header)

        self.inputs_table = QTableWidget(0, 2)
        self.inputs_table.setHorizontalHeaderLabels(["Label", "IRCC Name"])
        self.inputs_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.inputs_table.setMaximumHeight(115)
        layout.addWidget(self.inputs_table)

        # Apps table
        apps_header = QHBoxLayout()
        apps_header.addWidget(QLabel("Quick-Launch Apps (Label | Package):"))
        apps_header.addStretch(1)
        self.scan_apps_btn = QPushButton("Scan TV Apps (ADB)")
        up_app_btn = QPushButton("↑")
        down_app_btn = QPushButton("↓")
        add_app_btn = QPushButton("+ App")
        del_app_btn = QPushButton("Remove")
        apps_header.addWidget(self.scan_apps_btn)
        apps_header.addWidget(up_app_btn)
        apps_header.addWidget(down_app_btn)
        apps_header.addWidget(add_app_btn)
        apps_header.addWidget(del_app_btn)
        layout.addLayout(apps_header)

        self.apps_table = QTableWidget(0, 2)
        self.apps_table.setHorizontalHeaderLabels(["Label", "Android Package"])
        self.apps_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.apps_table.setMaximumHeight(140)
        layout.addWidget(self.apps_table)

        self.scan_status = QLabel("")
        self.scan_status.setStyleSheet("color: #94a3b8; font-size: 11px;")
        layout.addWidget(self.scan_status)

        add_in_btn.clicked.connect(lambda: self._add_row(self.inputs_table, "HDMI 1", "Hdmi1"))
        del_in_btn.clicked.connect(lambda: self._remove_selected_row(self.inputs_table))
        up_app_btn.clicked.connect(lambda: self._move_selected_row(self.apps_table, -1))
        down_app_btn.clicked.connect(lambda: self._move_selected_row(self.apps_table, 1))
        add_app_btn.clicked.connect(lambda: self._add_row(self.apps_table, "App", ""))
        del_app_btn.clicked.connect(lambda: self._remove_selected_row(self.apps_table))
        self.scan_apps_btn.clicked.connect(self._on_scan_apps)

    def set_adb_probe_provider(self, fn) -> None:
        self._adb_probe_provider = fn

    def load_defaults_for_transport(self, transport: TransportKind) -> None:
        if self.inputs_table.rowCount() == 0 and transport is TransportKind.SONY_BRAVIA_HYBRID:
            self.set_inputs(
                [
                    InputShortcut("HDMI 1", "Hdmi1"),
                    InputShortcut("HDMI 2", "Hdmi2"),
                    InputShortcut("HDMI 3", "Hdmi3"),
                    InputShortcut("HDMI 4", "Hdmi4"),
                ]
            )

    def load_profile(self, profile: TVProfile) -> None:
        self.timer_enabled_cb.setChecked(profile.timer.enabled)
        self.default_minutes_spin.setValue(profile.timer.default_minutes)
        self.warning_minutes_spin.setValue(profile.timer.warning_minutes)
        self.set_inputs(profile.inputs)
        self.set_apps(profile.apps)

    def set_inputs(self, inputs: list[InputShortcut]) -> None:
        self.inputs_table.setRowCount(0)
        for item in inputs:
            self._add_row(self.inputs_table, item.label, item.ircc_name)

    def set_apps(self, apps: list[AppShortcut]) -> None:
        self.apps_table.setRowCount(0)
        for item in apps:
            self._add_row(self.apps_table, item.label, item.package)

    def build_timer_config(self) -> TimerConfig:
        return TimerConfig(
            enabled=self.timer_enabled_cb.isChecked(),
            default_minutes=self.default_minutes_spin.value(),
            warning_minutes=self.warning_minutes_spin.value(),
        )

    def read_inputs(self) -> list[InputShortcut]:
        result: list[InputShortcut] = []
        for row in range(self.inputs_table.rowCount()):
            label_item = self.inputs_table.item(row, 0)
            ircc_item = self.inputs_table.item(row, 1)
            label = label_item.text().strip() if label_item else ""
            ircc = ircc_item.text().strip() if ircc_item else ""
            if label:
                result.append(InputShortcut(label=label, ircc_name=ircc))
        return result

    def read_apps(self) -> list[AppShortcut]:
        result: list[AppShortcut] = []
        for row in range(self.apps_table.rowCount()):
            label_item = self.apps_table.item(row, 0)
            pkg_item = self.apps_table.item(row, 1)
            label = label_item.text().strip() if label_item else ""
            pkg = pkg_item.text().strip() if pkg_item else ""
            if label and pkg:
                result.append(AppShortcut(label=label, package=pkg))
        return result

    @staticmethod
    def _add_row(table: QTableWidget, col0: str, col1: str) -> None:
        row = table.rowCount()
        table.insertRow(row)
        table.setItem(row, 0, QTableWidgetItem(col0))
        table.setItem(row, 1, QTableWidgetItem(col1))

    @staticmethod
    def _remove_selected_row(table: QTableWidget) -> None:
        row = table.currentRow()
        if row >= 0:
            table.removeRow(row)

    @staticmethod
    def _move_selected_row(table: QTableWidget, offset: int) -> None:
        row = table.currentRow()
        target = row + offset
        if row < 0 or not (0 <= target < table.rowCount()):
            return
        for col in range(table.columnCount()):
            src_item = table.takeItem(row, col)
            dst_item = table.takeItem(target, col)
            table.setItem(row, col, dst_item)
            table.setItem(target, col, src_item)
        table.setCurrentCell(target, max(0, table.currentColumn()))

    def _on_scan_apps(self) -> None:
        ip, adb_port = self._adb_probe_provider()
        if not ip.strip():
            self.scan_status.setText("Enter the TV IP address before scanning.")
            return
        self.scan_apps_btn.setEnabled(False)
        self.scan_status.setText("Scanning installed TV apps over ADB...")

        def work() -> list[AppShortcut]:
            adapter = AdbTransportAdapter(
                profile=TVProfile(id="scan", name="Scan", ip=ip.strip(), adb_port=adb_port)
            )
            return adapter.list_installed_apps()

        def done(apps: list[AppShortcut]) -> None:
            self.scan_apps_btn.setEnabled(True)
            existing = {a.package for a in self.read_apps()}
            added = 0
            for app in apps:
                if app.package not in existing:
                    self._add_row(self.apps_table, app.label, app.package)
                    existing.add(app.package)
                    added += 1
            if apps:
                self.scan_status.setText(f"Found {len(apps)} apps ({added} newly added).")
            else:
                self.scan_status.setText("No ADB apps found (ensure TV is awake and ADB is reachable).")

        def err(msg: str) -> None:
            self.scan_apps_btn.setEnabled(True)
            self.scan_status.setText(f"Scan failed: {msg}")

        run_in_background(work, done, err, owner=self)
