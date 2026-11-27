"""Resizable dark vertical remote control window with proportional scaling."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QActionGroup, QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QSizePolicy,
    QSlider,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from tv_remote.models import (
    AppShortcut,
    InputShortcut,
    PowerState,
    RemoteCommand,
    TimerSnapshot,
    TimerStatus,
    TVProfile,
    VolumeState,
)
from tv_remote.ui.custom_adjust_dialog import CustomAdjustDialog
from tv_remote.ui.theme import build_dark_qss

_BASE_WIDTH = 360.0
_BASE_HEIGHT = 620.0


class StatusLightWidget(QWidget):
    """Circular status light showing green (Awake), yellow (Standby), or red (Offline)."""

    _COLORS = {
        PowerState.AWAKE: QColor("#22c55e"),
        PowerState.STANDBY: QColor("#eab308"),
        PowerState.OFFLINE: QColor("#ef4444"),
    }

    _LABELS = {
        PowerState.AWAKE: "Awake",
        PowerState.STANDBY: "Standby",
        PowerState.OFFLINE: "Offline",
    }

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._state = PowerState.OFFLINE
        self._scale = 1.0
        self.set_scale(1.0)
        self.set_state(PowerState.OFFLINE)

    @property
    def state(self) -> PowerState:
        return self._state

    @property
    def color_hex(self) -> str:
        return self._COLORS[self._state].name().lower()

    def set_scale(self, scale: float) -> None:
        self._scale = scale
        box = max(14, round(16 * scale))
        self.setFixedSize(box, box)
        self.update()

    def set_state(self, state: PowerState) -> None:
        self._state = state
        self.setToolTip(f"TV Status: {self._LABELS[state]}")
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        color = self._COLORS[self._state]
        painter.setBrush(color)
        painter.setPen(QPen(color.darker(140), max(1.0, self._scale)))
        pad = max(1.5, self.width() * 0.125)
        painter.drawEllipse(
            QRectF(pad, pad, self.width() - 2 * pad, self.height() - 2 * pad)
        )
        painter.end()


class _EscapeToWindowFilter(QObject):
    """Leaves the text input on Escape and restores focus to the remote window."""

    def __init__(self, line_edit: QLineEdit, window: QWidget) -> None:
        super().__init__(line_edit)
        self._line_edit = line_edit
        self._window = window

    def eventFilter(self, watched, event) -> bool:  # noqa: N802
        if watched is self._line_edit and event.type() == QEvent.Type.KeyPress:
            if event.key() == Qt.Key.Key_Escape:
                self._line_edit.clearFocus()
                self._window.setFocus(Qt.FocusReason.ShortcutFocusReason)
                return True
        return False


def format_hhmmss(seconds: int) -> str:
    """Format non-negative seconds as HH:MM:SS."""
    secs = max(0, int(seconds))
    hours, rem = divmod(secs, 3600)
    minutes, rem_secs = divmod(rem, 60)
    return f"{hours:02d}:{minutes:02d}:{rem_secs:02d}"


class RemoteWindow(QWidget):
    """Diagonally resizable dark remote window with proportional font and button scaling."""

    power_on_requested = Signal()
    power_off_requested = Signal()
    command_requested = Signal(object)  # RemoteCommand
    volume_changed = Signal(int)
    input_requested = Signal(object)    # InputShortcut
    app_requested = Signal(object)      # AppShortcut
    text_requested = Signal(str)

    timer_set_requested = Signal(int)     # seconds
    timer_adjust_requested = Signal(int)  # signed delta_seconds
    timer_pause_toggled = Signal()
    timer_reset_requested = Signal()
    timer_disable_requested = Signal()

    profile_selected = Signal(str)
    add_profile_requested = Signal()
    settings_requested = Signal()
    customize_apps_requested = Signal()
    remove_app_requested = Signal(object)  # AppShortcut
    always_on_top_toggled = Signal(bool)
    shortcuts_requested = Signal()
    window_resized = Signal(int, int)

    _KEY_MAP: dict[int, RemoteCommand] = {
        Qt.Key.Key_Up: RemoteCommand.UP,
        Qt.Key.Key_Down: RemoteCommand.DOWN,
        Qt.Key.Key_Left: RemoteCommand.LEFT,
        Qt.Key.Key_Right: RemoteCommand.RIGHT,
        Qt.Key.Key_Return: RemoteCommand.SELECT,
        Qt.Key.Key_Enter: RemoteCommand.SELECT,
        Qt.Key.Key_Escape: RemoteCommand.BACK,
        Qt.Key.Key_Backspace: RemoteCommand.BACK,
        Qt.Key.Key_Space: RemoteCommand.PLAY_PAUSE,
        Qt.Key.Key_Plus: RemoteCommand.VOLUME_UP,
        Qt.Key.Key_Equal: RemoteCommand.VOLUME_UP,
        Qt.Key.Key_Minus: RemoteCommand.VOLUME_DOWN,
        Qt.Key.Key_M: RemoteCommand.MUTE,
    }

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.allow_quit = False
        self._profiles: list[TVProfile] = []
        self._active_profile_id = ""
        self._always_on_top = False
        self._slider_dragging = False
        self._last_timer_status = TimerStatus.IDLE
        self._current_scale = 1.0
        self._card_layouts: list[QVBoxLayout] = []

        self.setWindowTitle("TV Remote")
        self.setMinimumSize(310, 520)
        self.resize(int(_BASE_WIDTH), int(_BASE_HEIGHT))
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        self._toast_timer = QTimer(self)
        self._toast_timer.setSingleShot(True)
        self._toast_timer.timeout.connect(self._hide_toast)

        self._resize_save_timer = QTimer(self)
        self._resize_save_timer.setSingleShot(True)
        self._resize_save_timer.timeout.connect(
            lambda: self.window_resized.emit(self.width(), self.height())
        )

        self._build_ui()
        self._apply_scale(1.0)

    @property
    def current_scale(self) -> float:
        return self._current_scale

    def _make_button(self, text: str, object_name: str = "") -> QPushButton:
        btn = QPushButton(text)
        btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        if object_name:
            btn.setObjectName(object_name)
        return btn

    def _build_ui(self) -> None:
        self._root_layout = QVBoxLayout(self)
        self._root_layout.setContentsMargins(12, 12, 12, 12)
        self._root_layout.setSpacing(10)

        # Header: Hamburger Menu | Active Profile Name | Status Light
        header = QHBoxLayout()
        header.setSpacing(8)

        self.menu_btn = QToolButton()
        self.menu_btn.setObjectName("HamburgerButton")
        self.menu_btn.setText("☰")
        self.menu_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.menu_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.hamburger_menu = QMenu(self.menu_btn)
        self.hamburger_menu.aboutToShow.connect(self._populate_hamburger_menu)
        self.menu_btn.setMenu(self.hamburger_menu)
        header.addWidget(self.menu_btn)

        self.profile_label = QLabel("TV Remote")
        self.profile_label.setObjectName("ProfileTitle")
        self.profile_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        header.addWidget(self.profile_label, 1)

        self.status_light = StatusLightWidget(self)
        header.addWidget(self.status_light)
        self._root_layout.addLayout(header, 0)

        # Transient feedback banner (hidden by default)
        self.toast_label = QLabel("")
        self.toast_label.setObjectName("ToastBanner")
        self.toast_label.setWordWrap(True)
        self.toast_label.setVisible(False)
        self._root_layout.addWidget(self.toast_label, 0)

        # Power + Navigation + Media Card
        ctrl_card = QFrame()
        ctrl_card.setObjectName("Card")
        ctrl_layout = QVBoxLayout(ctrl_card)
        ctrl_layout.setContentsMargins(10, 10, 10, 10)
        ctrl_layout.setSpacing(8)
        self._card_layouts.append(ctrl_layout)

        power_row = QHBoxLayout()
        power_row.setSpacing(8)
        self.power_on_btn = self._make_button("Power On", "PowerOnButton")
        self.power_off_btn = self._make_button("Power Off", "PowerOffButton")
        self.power_on_btn.clicked.connect(self.power_on_requested.emit)
        self.power_off_btn.clicked.connect(self.power_off_requested.emit)
        power_row.addWidget(self.power_on_btn)
        power_row.addWidget(self.power_off_btn)
        ctrl_layout.addLayout(power_row, 1)

        nav_row = QHBoxLayout()
        nav_row.setSpacing(8)
        self.back_btn = self._make_button("Back")
        self.home_btn = self._make_button("Home")
        self.back_btn.clicked.connect(lambda: self.command_requested.emit(RemoteCommand.BACK))
        self.home_btn.clicked.connect(lambda: self.command_requested.emit(RemoteCommand.HOME))
        nav_row.addWidget(self.back_btn)
        nav_row.addWidget(self.home_btn)
        ctrl_layout.addLayout(nav_row, 1)

        media_row = QHBoxLayout()
        media_row.setSpacing(5)
        media_specs = [
            ("⏮", RemoteCommand.PREV, "Previous"),
            ("⏪", RemoteCommand.REWIND, "Rewind"),
            ("⏯", RemoteCommand.PLAY_PAUSE, "Play / Pause"),
            ("⏩", RemoteCommand.FAST_FORWARD, "Fast-Forward"),
            ("⏭", RemoteCommand.NEXT, "Next"),
        ]
        for label, cmd, tip in media_specs:
            btn = self._make_button(label)
            btn.setToolTip(tip)
            btn.clicked.connect(lambda _c=False, c=cmd: self.command_requested.emit(c))
            media_row.addWidget(btn)
        ctrl_layout.addLayout(media_row, 1)
        self._root_layout.addWidget(ctrl_card, 3)

        # Volume Card
        vol_card = QFrame()
        vol_card.setObjectName("Card")
        vol_layout = QVBoxLayout(vol_card)
        vol_layout.setContentsMargins(10, 8, 10, 10)
        vol_layout.setSpacing(6)
        self._card_layouts.append(vol_layout)

        vol_top = QHBoxLayout()
        vol_top.setSpacing(6)
        self.vol_down_btn = self._make_button("Vol -")
        self.mute_btn = self._make_button("Mute")
        self.vol_up_btn = self._make_button("Vol +")
        self.vol_readout = QLabel("--")
        self.vol_readout.setObjectName("VolumeReadout")
        self.vol_readout.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.vol_readout.setMinimumWidth(34)

        self.vol_down_btn.clicked.connect(lambda: self.command_requested.emit(RemoteCommand.VOLUME_DOWN))
        self.mute_btn.clicked.connect(lambda: self.command_requested.emit(RemoteCommand.MUTE))
        self.vol_up_btn.clicked.connect(lambda: self.command_requested.emit(RemoteCommand.VOLUME_UP))

        vol_top.addWidget(self.vol_down_btn, 1)
        vol_top.addWidget(self.mute_btn, 1)
        vol_top.addWidget(self.vol_up_btn, 1)
        vol_top.addWidget(self.vol_readout)
        vol_layout.addLayout(vol_top, 1)

        self.vol_slider = QSlider(Qt.Orientation.Horizontal)
        self.vol_slider.setRange(0, 100)
        self.vol_slider.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.vol_slider.sliderPressed.connect(self._on_slider_pressed)
        self.vol_slider.sliderReleased.connect(self._on_slider_released)
        self.vol_slider.valueChanged.connect(self._on_slider_moved_label)
        vol_layout.addWidget(self.vol_slider)
        self._root_layout.addWidget(vol_card, 2)

        # Inputs & Quick-Launch Apps Card (rebuilt per profile)
        self.shortcuts_card = QFrame()
        self.shortcuts_card.setObjectName("Card")
        self.shortcuts_layout = QVBoxLayout(self.shortcuts_card)
        self.shortcuts_layout.setContentsMargins(10, 8, 10, 10)
        self.shortcuts_layout.setSpacing(8)
        self._card_layouts.append(self.shortcuts_layout)
        self._root_layout.addWidget(self.shortcuts_card, 3)

        # PC-to-TV Text Input
        text_row = QHBoxLayout()
        text_row.setSpacing(6)
        self.text_input = QLineEdit()
        self.text_input.setPlaceholderText("Type text for TV (Esc = D-Pad)...")
        self.text_input.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.text_input.returnPressed.connect(self._submit_text)
        self._esc_filter = _EscapeToWindowFilter(self.text_input, self)
        self.text_input.installEventFilter(self._esc_filter)

        self.send_text_btn = self._make_button("Send", "PrimaryButton")
        self.send_text_btn.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.send_text_btn.clicked.connect(self._submit_text)
        text_row.addWidget(self.text_input, 1)
        text_row.addWidget(self.send_text_btn)
        self._root_layout.addLayout(text_row, 0)

        # Unified Power-Off Timer Card
        timer_card = QFrame()
        timer_card.setObjectName("Card")
        timer_layout = QVBoxLayout(timer_card)
        timer_layout.setContentsMargins(10, 8, 10, 10)
        timer_layout.setSpacing(6)
        self._card_layouts.append(timer_layout)

        timer_hdr = QHBoxLayout()
        timer_title = QLabel("POWER-OFF TIMER")
        timer_title.setObjectName("SectionLabel")
        self.timer_mode_label = QLabel("Idle")
        self.timer_mode_label.setObjectName("TimerModeLabel")
        timer_hdr.addWidget(timer_title)
        timer_hdr.addStretch(1)
        timer_hdr.addWidget(self.timer_mode_label)
        timer_layout.addLayout(timer_hdr)

        self.timer_readout = QLabel("--:--:--")
        self.timer_readout.setObjectName("TimerReadout")
        self.timer_readout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        timer_layout.addWidget(self.timer_readout)

        timer_row1 = QHBoxLayout()
        timer_row1.setSpacing(5)
        self.set_timer_btn = QToolButton()
        self.set_timer_btn.setText("Set Timer ▾")
        self.set_timer_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.set_timer_btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.set_timer_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.set_timer_menu = QMenu(self.set_timer_btn)
        for minutes in (15, 30, 45, 60, 90, 120):
            act = self.set_timer_menu.addAction(f"{minutes} min")
            act.triggered.connect(
                lambda _c=False, m=minutes: self.timer_set_requested.emit(m * 60)
            )
        self.set_timer_menu.addSeparator()
        custom_act = self.set_timer_menu.addAction("Custom...")
        custom_act.triggered.connect(self._prompt_custom_timer)
        self.set_timer_btn.setMenu(self.set_timer_menu)

        self.sub_15_btn = self._make_button("-15m")
        self.add_15_btn = self._make_button("+15m")
        self.custom_adjust_btn = self._make_button("+/- X")
        self.sub_15_btn.clicked.connect(lambda: self.timer_adjust_requested.emit(-900))
        self.add_15_btn.clicked.connect(lambda: self.timer_adjust_requested.emit(900))
        self.custom_adjust_btn.clicked.connect(self._open_custom_adjust)

        timer_row1.addWidget(self.set_timer_btn)
        timer_row1.addWidget(self.sub_15_btn)
        timer_row1.addWidget(self.add_15_btn)
        timer_row1.addWidget(self.custom_adjust_btn)
        timer_layout.addLayout(timer_row1, 1)

        timer_row2 = QHBoxLayout()
        timer_row2.setSpacing(5)
        self.pause_timer_btn = self._make_button("Pause")
        self.reset_timer_btn = self._make_button("Reset")
        self.disable_timer_btn = self._make_button("Disable")
        self.pause_timer_btn.clicked.connect(self.timer_pause_toggled.emit)
        self.reset_timer_btn.clicked.connect(self.timer_reset_requested.emit)
        self.disable_timer_btn.clicked.connect(self.timer_disable_requested.emit)
        timer_row2.addWidget(self.pause_timer_btn)
        timer_row2.addWidget(self.reset_timer_btn)
        timer_row2.addWidget(self.disable_timer_btn)
        timer_layout.addLayout(timer_row2, 1)

        self._root_layout.addWidget(timer_card, 3)

    def _compute_scale_for_size(self, width: int, height: int) -> float:
        raw = min(width / _BASE_WIDTH, height / _BASE_HEIGHT)
        clamped = max(0.85, min(2.6, raw))
        return round(clamped * 20) / 20

    def _apply_scale(self, scale: float) -> None:
        self._current_scale = scale
        self.setStyleSheet(build_dark_qss(scale))
        self.status_light.set_scale(scale)
        self.vol_readout.setMinimumWidth(max(30, round(34 * scale)))

        margin = max(8, round(12 * scale))
        spacing = max(6, round(10 * scale))
        self._root_layout.setContentsMargins(margin, margin, margin, margin)
        self._root_layout.setSpacing(spacing)

        card_pad = max(7, round(10 * scale))
        card_sp = max(4, round(7 * scale))
        for lay in self._card_layouts:
            lay.setContentsMargins(card_pad, max(6, round(8 * scale)), card_pad, card_pad)
            lay.setSpacing(card_sp)

    def set_profiles(
        self,
        profiles: list[TVProfile],
        active_profile_id: str,
        always_on_top: bool,
    ) -> None:
        """Update available profiles, Active Profile header, and shortcut buttons."""
        self._profiles = list(profiles)
        self._active_profile_id = active_profile_id
        self.set_always_on_top(always_on_top)

        active = next((p for p in profiles if p.id == active_profile_id), None)
        self.profile_label.setText(active.name if active else "No TV Profile")
        self._rebuild_shortcuts(active)

    def set_always_on_top(self, enabled: bool) -> None:
        self._always_on_top = enabled
        was_visible = self.isVisible()
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, enabled)
        if was_visible:
            self.show()

    def set_power_state(self, state: PowerState) -> None:
        self.status_light.set_state(state)

    def set_volume_state(self, volume: VolumeState | None) -> None:
        if volume is None:
            if not self._slider_dragging:
                self.vol_readout.setText("--")
            self.mute_btn.setObjectName("")
            self.mute_btn.style().unpolish(self.mute_btn)
            self.mute_btn.style().polish(self.mute_btn)
            return

        if not self._slider_dragging:
            self.vol_slider.setRange(volume.min_volume, volume.max_volume)
            self.vol_slider.blockSignals(True)
            self.vol_slider.setValue(volume.level)
            self.vol_slider.blockSignals(False)
            self.vol_readout.setText(str(volume.level))

        target_name = "MuteActiveButton" if volume.muted else ""
        if self.mute_btn.objectName() != target_name:
            self.mute_btn.setObjectName(target_name)
            self.mute_btn.style().unpolish(self.mute_btn)
            self.mute_btn.style().polish(self.mute_btn)

    def set_timer_snapshot(self, snapshot: TimerSnapshot | None) -> None:
        if snapshot is None:
            self._last_timer_status = TimerStatus.IDLE
            self.timer_readout.setText("--:--:--")
            self.timer_mode_label.setText("No profile")
            for b in (
                self.sub_15_btn,
                self.add_15_btn,
                self.custom_adjust_btn,
                self.pause_timer_btn,
                self.reset_timer_btn,
                self.disable_timer_btn,
            ):
                b.setEnabled(False)
            return

        self._last_timer_status = snapshot.status
        active_or_paused = snapshot.status in (TimerStatus.RUNNING, TimerStatus.PAUSED)

        if snapshot.status is TimerStatus.RUNNING:
            self.timer_readout.setText(format_hhmmss(snapshot.remaining_seconds))
            self.timer_mode_label.setText(
                f"Auto {snapshot.default_minutes}m" if snapshot.enabled else "Manual"
            )
            self.pause_timer_btn.setText("Pause")
        elif snapshot.status is TimerStatus.PAUSED:
            self.timer_readout.setText(format_hhmmss(snapshot.remaining_seconds))
            self.timer_mode_label.setText("Paused")
            self.pause_timer_btn.setText("Resume")
        elif snapshot.status is TimerStatus.DISABLED_FOR_SESSION:
            self.timer_readout.setText("--:--:--")
            self.timer_mode_label.setText("Disabled (session)")
            self.pause_timer_btn.setText("Pause")
        else:
            self.timer_readout.setText("--:--:--")
            self.timer_mode_label.setText(
                f"Idle (Auto {snapshot.default_minutes}m)" if snapshot.enabled else "Idle (Auto Off)"
            )
            self.pause_timer_btn.setText("Pause")

        self.sub_15_btn.setEnabled(active_or_paused)
        self.add_15_btn.setEnabled(active_or_paused)
        self.custom_adjust_btn.setEnabled(active_or_paused)
        self.pause_timer_btn.setEnabled(active_or_paused)
        self.reset_timer_btn.setEnabled(True)
        self.disable_timer_btn.setEnabled(snapshot.status is not TimerStatus.DISABLED_FOR_SESSION)

    def show_toast(self, message: str, duration_ms: int = 3500) -> None:
        if not message:
            return
        self.toast_label.setText(message)
        self.toast_label.setVisible(True)
        self._toast_timer.start(duration_ms)

    def _hide_toast(self) -> None:
        self.toast_label.setVisible(False)

    def _rebuild_shortcuts(self, profile: TVProfile | None) -> None:
        self._clear_layout(self.shortcuts_layout)

        if profile is None or (not profile.inputs and not profile.apps):
            self.shortcuts_card.setVisible(False)
            return

        self.shortcuts_card.setVisible(True)
        if profile.inputs:
            lbl = QLabel("INPUTS")
            lbl.setObjectName("SectionLabel")
            self.shortcuts_layout.addWidget(lbl)
            in_grid = QGridLayout()
            in_grid.setSpacing(5)
            for idx, inp in enumerate(profile.inputs):
                btn = self._make_button(inp.label)
                btn.clicked.connect(
                    lambda _c=False, item=inp: self.input_requested.emit(item)
                )
                in_grid.addWidget(btn, idx // 4, idx % 4)
            self.shortcuts_layout.addLayout(in_grid, 1)

        if profile.apps:
            apps_hdr = QHBoxLayout()
            lbl = QLabel("APPS")
            lbl.setObjectName("SectionLabel")
            customize_btn = QPushButton("Customize")
            customize_btn.setObjectName("SubtleActionButton")
            customize_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            customize_btn.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
            customize_btn.clicked.connect(self.customize_apps_requested.emit)
            apps_hdr.addWidget(lbl)
            apps_hdr.addStretch(1)
            apps_hdr.addWidget(customize_btn)
            self.shortcuts_layout.addLayout(apps_hdr)

            app_grid = QGridLayout()
            app_grid.setSpacing(5)
            for idx, app in enumerate(profile.apps):
                btn = self._make_button(app.label)
                btn.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
                btn.clicked.connect(
                    lambda _c=False, item=app: self.app_requested.emit(item)
                )
                btn.customContextMenuRequested.connect(
                    lambda pos, b=btn, item=app: self._open_app_context_menu(b, pos, item)
                )
                app_grid.addWidget(btn, idx // 3, idx % 3)
            self.shortcuts_layout.addLayout(app_grid, 2)

    def _open_app_context_menu(self, button: QPushButton, pos, app: AppShortcut) -> None:
        menu = QMenu(button)
        rem_act = menu.addAction(f'Remove "{app.label}"')
        rem_act.triggered.connect(lambda: self.remove_app_requested.emit(app))
        cust_act = menu.addAction("Customize Apps...")
        cust_act.triggered.connect(self.customize_apps_requested.emit)
        menu.exec(button.mapToGlobal(pos))

    @staticmethod
    def _clear_layout(layout) -> None:
        while layout.count():
            child = layout.takeAt(0)
            widget = child.widget()
            if widget is not None:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()
            elif child.layout() is not None:
                RemoteWindow._clear_layout(child.layout())

    def _populate_hamburger_menu(self) -> None:
        self.hamburger_menu.clear()

        switch_menu = self.hamburger_menu.addMenu("Switch Profile")
        group = QActionGroup(switch_menu)
        group.setExclusive(True)
        for profile in self._profiles:
            act = QAction(profile.name, switch_menu)
            act.setCheckable(True)
            act.setChecked(profile.id == self._active_profile_id)
            act.triggered.connect(
                lambda _c=False, pid=profile.id: self.profile_selected.emit(pid)
            )
            group.addAction(act)
            switch_menu.addAction(act)

        add_act = self.hamburger_menu.addAction("Add TV Profile...")
        add_act.triggered.connect(self.add_profile_requested.emit)

        settings_act = self.hamburger_menu.addAction("Edit Profile & Settings...")
        settings_act.triggered.connect(self.settings_requested.emit)

        apps_act = self.hamburger_menu.addAction("Customize Apps...")
        apps_act.triggered.connect(self.customize_apps_requested.emit)

        self.hamburger_menu.addSeparator()

        pin_act = self.hamburger_menu.addAction("Always on Top")
        pin_act.setCheckable(True)
        pin_act.setChecked(self._always_on_top)
        pin_act.toggled.connect(self.always_on_top_toggled.emit)

        shortcuts_act = self.hamburger_menu.addAction("Keyboard Shortcuts...")
        shortcuts_act.triggered.connect(self.shortcuts_requested.emit)

    def _on_slider_pressed(self) -> None:
        self._slider_dragging = True

    def _on_slider_released(self) -> None:
        self._slider_dragging = False
        self.volume_changed.emit(self.vol_slider.value())

    def _on_slider_moved_label(self, val: int) -> None:
        self.vol_readout.setText(str(val))
        if not self._slider_dragging:
            self.volume_changed.emit(val)

    def _submit_text(self) -> None:
        text = self.text_input.text()
        if not text:
            return
        self.text_requested.emit(text)
        self.text_input.clear()

    def _prompt_custom_timer(self) -> None:
        minutes, ok = QInputDialog.getInt(
            self, "Set Power-Off Timer", "Duration in minutes:", 45, 1, 720, 5
        )
        if ok:
            self.timer_set_requested.emit(minutes * 60)

    def _open_custom_adjust(self) -> None:
        dlg = CustomAdjustDialog(self)
        if dlg.exec() == CustomAdjustDialog.DialogCode.Accepted:
            delta = dlg.delta_seconds()
            if delta != 0:
                self.timer_adjust_requested.emit(delta)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        new_scale = self._compute_scale_for_size(self.width(), self.height())
        if new_scale != self._current_scale:
            self._apply_scale(new_scale)
        self._resize_save_timer.start(400)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if self.text_input.hasFocus():
            super().keyPressEvent(event)
            return
        cmd = self._KEY_MAP.get(event.key())
        if cmd is not None:
            self.command_requested.emit(cmd)
            event.accept()
            return
        super().keyPressEvent(event)

    def closeEvent(self, event) -> None:  # noqa: N802
        if not self.allow_quit:
            event.ignore()
            self.hide()
            return
        super().closeEvent(event)
