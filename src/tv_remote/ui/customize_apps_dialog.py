"""Dialog for adding, editing, reordering, scanning, and removing Quick-Launch App buttons."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from tv_remote.models import AppShortcut, TVProfile
from tv_remote.transport import KNOWN_TV_APP_LABELS, create_transport_adapter
from tv_remote.ui._async import run_in_background


class _AppShortcutEditorDialog(QDialog):
    """Add or edit a single Quick-Launch App shortcut."""

    def __init__(
        self,
        shortcut: AppShortcut | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Edit App Button" if shortcut else "Add App Button")
        self.setModal(True)
        self.setMinimumWidth(360)

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 14, 14, 14)
        root.setSpacing(10)

        form = QFormLayout()
        form.setSpacing(8)

        self.preset_combo: QComboBox | None = None
        if shortcut is None:
            self.preset_combo = QComboBox()
            self.preset_combo.addItem("Custom package...", "")
            for pkg, label in sorted(
                KNOWN_TV_APP_LABELS.items(), key=lambda kv: kv[1].lower()
            ):
                self.preset_combo.addItem(f"{label} ({pkg})", pkg)
            self.preset_combo.currentIndexChanged.connect(self._on_preset_changed)
            form.addRow("Quick Preset:", self.preset_combo)

        self.label_edit = QLineEdit(shortcut.label if shortcut else "")
        self.label_edit.setPlaceholderText("e.g., Disney+")
        self.package_edit = QLineEdit(shortcut.package if shortcut else "")
        self.package_edit.setPlaceholderText("e.g., com.disney.disneyplus")
        self.sony_uri_edit = QLineEdit(shortcut.sony_uri if shortcut else "")
        self.sony_uri_edit.setPlaceholderText("Optional Sony app URI")

        form.addRow("Button Label:", self.label_edit)
        form.addRow("Android Package:", self.package_edit)
        form.addRow("Sony URI (Optional):", self.sony_uri_edit)
        root.addLayout(form)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.button(QDialogButtonBox.StandardButton.Ok).setObjectName("PrimaryButton")
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

    def _on_preset_changed(self) -> None:
        if self.preset_combo is None:
            return
        pkg = self.preset_combo.currentData()
        if not pkg:
            return
        self.package_edit.setText(pkg)
        self.label_edit.setText(KNOWN_TV_APP_LABELS.get(pkg, pkg))

    def _on_accept(self) -> None:
        if not self.label_edit.text().strip():
            QMessageBox.warning(self, "Validation", "Button Label cannot be empty.")
            return
        if not self.package_edit.text().strip():
            QMessageBox.warning(self, "Validation", "Android Package cannot be empty.")
            return
        self.accept()

    def build_shortcut(self) -> AppShortcut:
        return AppShortcut(
            label=self.label_edit.text().strip(),
            package=self.package_edit.text().strip(),
            sony_uri=self.sony_uri_edit.text().strip(),
        )


class CustomizeAppsDialog(QDialog):
    """Manage quick-launch app buttons (add, edit, reorder, scan TV, remove, remove all)."""

    def __init__(self, profile: TVProfile, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._profile = profile
        self._discovered_apps: list[AppShortcut] = []

        self.setWindowTitle(f"Customize Apps — {profile.name}")
        self.setModal(True)
        self.resize(500, 580)

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 14, 14, 14)
        root.setSpacing(12)

        # Current App Buttons Group
        current_group = QGroupBox("App Buttons on Remote")
        current_layout = QVBoxLayout(current_group)
        current_layout.setSpacing(8)

        self.current_list = QListWidget()
        self.current_list.itemDoubleClicked.connect(lambda _item: self.edit_selected())
        current_layout.addWidget(self.current_list, 1)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(6)
        self.move_up_btn = QPushButton("↑")
        self.move_down_btn = QPushButton("↓")
        self.add_custom_btn = QPushButton("Add Custom...")
        self.edit_btn = QPushButton("Edit...")
        self.remove_btn = QPushButton("Remove")
        self.remove_all_btn = QPushButton("Remove All")
        self.remove_all_btn.setObjectName("PowerOffButton")

        self.move_up_btn.clicked.connect(lambda: self.move_selected(-1))
        self.move_down_btn.clicked.connect(lambda: self.move_selected(1))
        self.add_custom_btn.clicked.connect(self.add_custom_app)
        self.edit_btn.clicked.connect(self.edit_selected)
        self.remove_btn.clicked.connect(self.remove_selected)
        self.remove_all_btn.clicked.connect(self.remove_all_apps)

        for b in (
            self.move_up_btn,
            self.move_down_btn,
            self.add_custom_btn,
            self.edit_btn,
            self.remove_btn,
            self.remove_all_btn,
        ):
            btn_row.addWidget(b)
        current_layout.addLayout(btn_row)
        root.addWidget(current_group, 3)

        # Discover Apps from TV Group
        scan_group = QGroupBox("Discover Installed Apps on TV (ADB)")
        scan_layout = QVBoxLayout(scan_group)
        scan_layout.setSpacing(8)

        scan_top = QHBoxLayout()
        self.scan_btn = QPushButton("Scan TV for Apps")
        self.scan_btn.clicked.connect(self._on_scan_tv)
        self.scan_status = QLabel("Scan while the TV is awake to browse installed apps.")
        self.scan_status.setWordWrap(True)
        self.scan_status.setStyleSheet("color: #94a3b8; font-size: 11px;")
        scan_top.addWidget(self.scan_btn)
        scan_top.addWidget(self.scan_status, 1)
        scan_layout.addLayout(scan_top)

        filter_row = QHBoxLayout()
        self.filter_edit = QLineEdit()
        self.filter_edit.setPlaceholderText("Filter discovered apps...")
        self.filter_edit.textChanged.connect(lambda _t: self._refresh_discovered_list())
        self.add_scanned_btn = QPushButton("Add Selected")
        self.add_scanned_btn.clicked.connect(self.add_selected_discovered)
        filter_row.addWidget(self.filter_edit, 1)
        filter_row.addWidget(self.add_scanned_btn)
        scan_layout.addLayout(filter_row)

        self.discovered_list = QListWidget()
        self.discovered_list.itemDoubleClicked.connect(
            lambda _item: self.add_selected_discovered()
        )
        scan_layout.addWidget(self.discovered_list, 2)
        root.addWidget(scan_group, 2)

        dialog_buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        dialog_buttons.button(QDialogButtonBox.StandardButton.Save).setObjectName("PrimaryButton")
        dialog_buttons.accepted.connect(self.accept)
        dialog_buttons.rejected.connect(self.reject)
        root.addWidget(dialog_buttons)

        for app in profile.apps:
            self._append_current_item(app)
        self.current_list.currentRowChanged.connect(lambda _r: self._sync_buttons())
        self.discovered_list.currentRowChanged.connect(lambda _r: self._sync_buttons())
        self._sync_buttons()

    def apps(self) -> list[AppShortcut]:
        """Return the customized list of AppShortcut buttons in display order."""
        result: list[AppShortcut] = []
        for idx in range(self.current_list.count()):
            data = self.current_list.item(idx).data(Qt.ItemDataRole.UserRole)
            if isinstance(data, AppShortcut):
                result.append(
                    AppShortcut(
                        label=data.label,
                        package=data.package,
                        sony_uri=data.sony_uri,
                    )
                )
        return result

    def add_app(self, shortcut: AppShortcut) -> None:
        """Append or focus an AppShortcut in the current buttons list."""
        for idx in range(self.current_list.count()):
            existing = self.current_list.item(idx).data(Qt.ItemDataRole.UserRole)
            if isinstance(existing, AppShortcut) and existing.package == shortcut.package:
                self.current_list.setCurrentRow(idx)
                return
        self._append_current_item(shortcut)
        self.current_list.setCurrentRow(self.current_list.count() - 1)
        self._refresh_discovered_list()
        self._sync_buttons()

    def add_custom_app(self) -> None:
        dlg = _AppShortcutEditorDialog(None, self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.add_app(dlg.build_shortcut())

    def edit_selected(self) -> None:
        row = self.current_list.currentRow()
        if row < 0:
            return
        item = self.current_list.item(row)
        existing = item.data(Qt.ItemDataRole.UserRole)
        if not isinstance(existing, AppShortcut):
            return
        dlg = _AppShortcutEditorDialog(existing, self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            updated = dlg.build_shortcut()
            item.setData(Qt.ItemDataRole.UserRole, updated)
            item.setText(f"{updated.label}  ({updated.package})")
            self._refresh_discovered_list()

    def move_selected(self, offset: int) -> None:
        row = self.current_list.currentRow()
        target = row + offset
        if row < 0 or not (0 <= target < self.current_list.count()):
            return
        item = self.current_list.takeItem(row)
        self.current_list.insertItem(target, item)
        self.current_list.setCurrentRow(target)
        self._sync_buttons()

    def remove_selected(self) -> None:
        row = self.current_list.currentRow()
        if row < 0:
            return
        self.current_list.takeItem(row)
        self._refresh_discovered_list()
        self._sync_buttons()

    def remove_all_apps(self) -> None:
        self.current_list.clear()
        self._refresh_discovered_list()
        self._sync_buttons()

    def add_selected_discovered(self) -> None:
        item = self.discovered_list.currentItem()
        if item is None:
            return
        shortcut = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(shortcut, AppShortcut):
            self.add_app(shortcut)

    def _append_current_item(self, shortcut: AppShortcut) -> None:
        item = QListWidgetItem(f"{shortcut.label}  ({shortcut.package})")
        item.setData(Qt.ItemDataRole.UserRole, shortcut)
        self.current_list.addItem(item)

    def _sync_buttons(self) -> None:
        row = self.current_list.currentRow()
        count = self.current_list.count()
        has_sel = row >= 0
        self.move_up_btn.setEnabled(has_sel and row > 0)
        self.move_down_btn.setEnabled(has_sel and row < count - 1)
        self.edit_btn.setEnabled(has_sel)
        self.remove_btn.setEnabled(has_sel)
        self.remove_all_btn.setEnabled(count > 0)
        self.add_scanned_btn.setEnabled(self.discovered_list.currentItem() is not None)

    def _on_scan_tv(self) -> None:
        self.scan_btn.setEnabled(False)
        self.scan_status.setText("Scanning TV for installed apps...")

        def work() -> list[AppShortcut]:
            return create_transport_adapter(self._profile).list_installed_apps()

        def done(apps: list[AppShortcut]) -> None:
            self.scan_btn.setEnabled(True)
            self._discovered_apps = apps
            self._refresh_discovered_list()
            if apps:
                self.scan_status.setText(f"Found {len(apps)} apps on {self._profile.name}.")
            else:
                self.scan_status.setText(
                    "No apps found (ensure the TV is awake and ADB is reachable)."
                )

        def err(msg: str) -> None:
            self.scan_btn.setEnabled(True)
            self.scan_status.setText(f"Scan failed: {msg}")

        run_in_background(work, done, err, owner=self)

    def _refresh_discovered_list(self) -> None:
        query = self.filter_edit.text().strip().lower()
        existing_pkgs = {a.package for a in self.apps()}
        self.discovered_list.clear()
        for app in self._discovered_apps:
            if query and query not in app.label.lower() and query not in app.package.lower():
                continue
            suffix = "  [added]" if app.package in existing_pkgs else ""
            item = QListWidgetItem(f"{app.label}  ({app.package}){suffix}")
            item.setData(Qt.ItemDataRole.UserRole, app)
            self.discovered_list.addItem(item)
        self._sync_buttons()
