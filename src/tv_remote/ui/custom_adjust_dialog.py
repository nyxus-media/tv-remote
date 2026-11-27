"""Custom +/- X timer adjustment pop-out with Android-style sign scroll wheel."""

from __future__ import annotations

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QIntValidator, QPainter, QPen
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QVBoxLayout,
    QWidget,
)


class SignWheelWidget(QWidget):
    """Vertical scroll-wheel selector snapping between '+' (+1) and '-' (-1)."""

    sign_changed = Signal(int)

    _ITEMS = ("+", "-")

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._index = 0  # 0 => '+', 1 => '-'
        self._drag_start_y: float | None = None
        self._drag_offset = 0.0
        self.setFixedSize(56, 86)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.SizeVerCursor)
        self.setToolTip("Scroll, drag, or click to switch between + (add) and - (subtract)")

    @property
    def sign(self) -> int:
        return 1 if self._index == 0 else -1

    def set_sign(self, sign: int) -> None:
        target = 0 if sign >= 0 else 1
        if target != self._index:
            self._index = target
            self._drag_offset = 0.0
            self.update()
            self.sign_changed.emit(self.sign)

    def paintEvent(self, _event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        w = float(self.width())
        h = float(self.height())
        center_y = h / 2.0
        step = 28.0

        # Outer wheel container
        painter.setBrush(QColor("#12151c"))
        painter.setPen(QPen(QColor("#2f3646"), 1.0))
        painter.drawRoundedRect(QRectF(1.0, 1.0, w - 2.0, h - 2.0), 8.0, 8.0)

        # Center highlight slot
        slot = QRectF(5.0, center_y - 14.0, w - 10.0, 28.0)
        painter.setBrush(QColor("#242c3c"))
        painter.setPen(QPen(QColor("#4f8cff"), 1.2))
        painter.drawRoundedRect(slot, 6.0, 6.0)

        # Draw '+' and '-' positioned around the active index + drag offset
        for idx, glyph in enumerate(self._ITEMS):
            rel = (idx - self._index) * step + self._drag_offset
            y = center_y + rel
            if y < 6.0 or y > h - 6.0:
                continue

            is_selected = abs(rel) < step * 0.45
            font = QFont(self.font())
            font.setBold(is_selected)
            font.setPointSize(16 if is_selected else 12)
            painter.setFont(font)

            if is_selected:
                color = QColor("#22c55e") if glyph == "+" else QColor("#f59e0b")
            else:
                color = QColor("#64748b")
            painter.setPen(color)
            painter.drawText(
                QRectF(0.0, y - 14.0, w, 28.0),
                Qt.AlignmentFlag.AlignCenter,
                glyph,
            )

        painter.end()

    def wheelEvent(self, event) -> None:  # noqa: N802
        delta = event.angleDelta().y()
        if delta < 0:
            self.set_sign(-1)
        elif delta > 0:
            self.set_sign(1)
        event.accept()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_start_y = event.position().y()
            self._drag_offset = 0.0
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._drag_start_y is not None:
            dy = event.position().y() - self._drag_start_y
            self._drag_offset = max(-28.0, min(28.0, dy))
            self.update()
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if self._drag_start_y is not None:
            dy = event.position().y() - self._drag_start_y
            self._drag_start_y = None
            self._drag_offset = 0.0
            if abs(dy) >= 10.0:
                self.set_sign(1 if dy > 0 else -1)
            else:
                # Click on top half favors +, bottom half favors -, or toggle if clicking center
                y = event.position().y()
                h = self.height()
                if y < h * 0.35:
                    self.set_sign(1)
                elif y > h * 0.65:
                    self.set_sign(-1)
                else:
                    self.set_sign(-self.sign)
            self.update()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        key = event.key()
        if key in (Qt.Key.Key_Up, Qt.Key.Key_Plus, Qt.Key.Key_Equal):
            self.set_sign(1)
            event.accept()
            return
        if key in (Qt.Key.Key_Down, Qt.Key.Key_Minus):
            self.set_sign(-1)
            event.accept()
            return
        super().keyPressEvent(event)


class CustomAdjustDialog(QDialog):
    """Pop-out dialog to add or subtract custom Hours / Minutes / Seconds."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Adjust Power-Off Timer (+/- X)")
        self.setModal(True)
        self.setMinimumWidth(330)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(12)

        hint = QLabel("Scroll or click +/- and enter hours, minutes, and seconds:")
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #94a3b8;")
        root.addWidget(hint)

        picker_row = QHBoxLayout()
        picker_row.setSpacing(10)

        self.sign_wheel = SignWheelWidget(self)
        picker_row.addWidget(self.sign_wheel, alignment=Qt.AlignmentFlag.AlignCenter)

        self.hours_input = self._make_unit_box(23, "0")
        self.minutes_input = self._make_unit_box(59, "15")
        self.seconds_input = self._make_unit_box(59, "0")

        picker_row.addLayout(self._wrap_unit("Hours", self.hours_input))
        picker_row.addLayout(self._wrap_unit("Minutes", self.minutes_input))
        picker_row.addLayout(self._wrap_unit("Seconds", self.seconds_input))
        root.addLayout(picker_row)

        self.preview_label = QLabel()
        self.preview_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview_label.setStyleSheet("color: #cbd5e1; font-weight: 500;")
        root.addWidget(self.preview_label)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Apply")
        buttons.button(QDialogButtonBox.StandardButton.Ok).setObjectName("PrimaryButton")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

        self.sign_wheel.sign_changed.connect(lambda _s: self._refresh_preview())
        self.hours_input.textChanged.connect(lambda _t: self._refresh_preview())
        self.minutes_input.textChanged.connect(lambda _t: self._refresh_preview())
        self.seconds_input.textChanged.connect(lambda _t: self._refresh_preview())
        self._refresh_preview()

    @staticmethod
    def _make_unit_box(max_val: int, default_text: str) -> QLineEdit:
        box = QLineEdit(default_text)
        box.setValidator(QIntValidator(0, max_val, box))
        box.setAlignment(Qt.AlignmentFlag.AlignCenter)
        box.setFixedSize(62, 36)
        box.setStyleSheet("font-size: 16px; font-weight: 600;")
        return box

    @staticmethod
    def _wrap_unit(label_text: str, box: QLineEdit) -> QVBoxLayout:
        col = QVBoxLayout()
        col.setSpacing(4)
        lbl = QLabel(label_text)
        lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lbl.setStyleSheet("font-size: 11px; color: #94a3b8;")
        col.addWidget(box, alignment=Qt.AlignmentFlag.AlignCenter)
        col.addWidget(lbl, alignment=Qt.AlignmentFlag.AlignCenter)
        return col

    def _read_units(self) -> tuple[int, int, int]:
        h = int(self.hours_input.text() or "0")
        m = int(self.minutes_input.text() or "0")
        s = int(self.seconds_input.text() or "0")
        return min(23, max(0, h)), min(59, max(0, m)), min(59, max(0, s))

    def delta_seconds(self) -> int:
        """Return the signed delta in seconds represented by the wheel and fields."""
        h, m, s = self._read_units()
        total = h * 3600 + m * 60 + s
        return self.sign_wheel.sign * total

    def _refresh_preview(self) -> None:
        h, m, s = self._read_units()
        if self.sign_wheel.sign >= 0:
            self.preview_label.setText(f"Add {h}h {m}m {s}s to remaining time")
        else:
            self.preview_label.setText(
                f"Subtract {h}h {m}m {s}s (clamped safely to 01:00 minimum)"
            )
