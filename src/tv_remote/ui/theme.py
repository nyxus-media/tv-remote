"""Scalable dark charcoal theme and programmatic application icon."""

from __future__ import annotations

from string import Template

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap

_DARK_QSS_TEMPLATE = Template("""
QWidget {
    background-color: #14161b;
    color: #e6eaf2;
    font-family: "Segoe UI", "Inter", sans-serif;
    font-size: ${base_font}px;
}

QDialog, QWizard {
    background-color: #14161b;
}

QFrame#Card {
    background-color: #1c2029;
    border: 1px solid #2b3140;
    border-radius: ${card_radius}px;
}

QLabel#ProfileTitle {
    font-size: ${title_font}px;
    font-weight: 600;
    color: #f3f6fc;
}

QLabel#SectionLabel {
    font-size: ${section_font}px;
    font-weight: 700;
    letter-spacing: 0.8px;
    color: #8b95aa;
    background: transparent;
}

QLabel#TimerModeLabel {
    font-size: ${mode_font}px;
    color: #94a3b8;
    background: transparent;
}

QLabel#TimerReadout {
    font-family: "Cascadia Mono", "Consolas", monospace;
    font-size: ${timer_font}px;
    font-weight: 700;
    color: #f8fafc;
    background: transparent;
}

QLabel#VolumeReadout {
    font-family: "Cascadia Mono", "Consolas", monospace;
    font-size: ${vol_font}px;
    font-weight: 600;
    color: #cbd5e1;
    background: transparent;
}

QLabel#ToastBanner {
    background-color: #232938;
    border: 1px solid #3c4760;
    border-radius: ${toast_radius}px;
    padding: ${input_pad_v}px ${input_pad_h}px;
    color: #dbeafe;
    font-size: ${toast_font}px;
}

QPushButton, QToolButton {
    background-color: #262c38;
    border: 1px solid #353d4e;
    border-radius: ${btn_radius}px;
    padding: ${pad_v}px ${pad_h}px;
    min-height: ${btn_min_h}px;
    color: #edf1f7;
    font-size: ${btn_font}px;
    font-weight: 500;
}

QPushButton:hover, QToolButton:hover {
    background-color: #323a4a;
    border-color: #4b556b;
}

QPushButton:pressed, QToolButton:pressed {
    background-color: #1e2430;
}

QPushButton:disabled, QToolButton:disabled {
    background-color: #1a1e26;
    border-color: #232834;
    color: #5a6375;
}

QPushButton#PowerOnButton {
    background-color: #173626;
    border: 1px solid #22c55e;
    color: #dcfce7;
    font-weight: 600;
}

QPushButton#PowerOnButton:hover {
    background-color: #1d4731;
}

QPushButton#PowerOffButton {
    background-color: #3a1a21;
    border: 1px solid #ef4444;
    color: #fee2e2;
    font-weight: 600;
}

QPushButton#PowerOffButton:hover {
    background-color: #4d222b;
}

QPushButton#PrimaryButton {
    background-color: #2563eb;
    border: 1px solid #3b82f6;
    color: #ffffff;
    font-weight: 600;
}

QPushButton#PrimaryButton:hover {
    background-color: #1d4ed8;
}

QPushButton#MuteActiveButton {
    background-color: #433214;
    border: 1px solid #eab308;
    color: #fef08a;
    font-weight: 600;
}

QToolButton#HamburgerButton {
    background-color: #1c2029;
    border: 1px solid #2b3140;
    border-radius: ${btn_radius}px;
    font-size: ${burger_font}px;
    padding: ${burger_pad_v}px ${burger_pad_h}px;
    min-height: ${burger_min_h}px;
}

QPushButton#SubtleActionButton {
    background-color: transparent;
    border: 1px solid #2f3748;
    border-radius: ${toast_radius}px;
    padding: ${subtle_pad_v}px ${subtle_pad_h}px;
    min-height: 0px;
    font-size: ${section_font}px;
    color: #93c5fd;
    font-weight: 600;
}

QPushButton#SubtleActionButton:hover {
    background-color: #252c3b;
    border-color: #4f8cff;
}

QLineEdit, QSpinBox, QComboBox, QPlainTextEdit {
    background-color: #12151c;
    border: 1px solid #303747;
    border-radius: ${toast_radius}px;
    padding: ${input_pad_v}px ${input_pad_h}px;
    font-size: ${base_font}px;
    color: #f1f5f9;
    selection-background-color: #3b82f6;
}

QLineEdit:focus, QSpinBox:focus, QComboBox:focus, QPlainTextEdit:focus {
    border: 1px solid #4f8cff;
    background-color: #151923;
}

QSlider::groove:horizontal {
    height: ${groove_h}px;
    background: #2b3242;
    border-radius: ${groove_radius}px;
}

QSlider::sub-page:horizontal {
    background: #4f8cff;
    border-radius: ${groove_radius}px;
}

QSlider::handle:horizontal {
    background: #e2e8f0;
    border: 1px solid #4f8cff;
    width: ${handle_d}px;
    height: ${handle_d}px;
    margin: -${handle_margin}px 0;
    border-radius: ${handle_radius}px;
}

QMenu {
    background-color: #1c2029;
    border: 1px solid #32394a;
    border-radius: 8px;
    padding: 4px;
    font-size: ${base_font}px;
}

QMenu::item {
    padding: 6px 20px 6px 12px;
    border-radius: 5px;
}

QMenu::item:selected {
    background-color: #2d3748;
}

QTableWidget, QListWidget {
    background-color: #12151c;
    border: 1px solid #2b3140;
    gridline-color: #252b38;
    border-radius: 6px;
}

QListWidget::item {
    padding: 5px 8px;
    border-radius: 4px;
}

QListWidget::item:selected {
    background-color: #26344d;
    color: #ffffff;
}

QHeaderView::section {
    background-color: #1c2029;
    color: #94a3b8;
    border: none;
    border-bottom: 1px solid #2b3140;
    padding: 4px 6px;
}

QTabWidget::pane {
    border: 1px solid #2b3140;
    border-radius: 8px;
    background-color: #181c24;
}

QTabBar::tab {
    background-color: #1c2029;
    border: 1px solid #2b3140;
    padding: 6px 14px;
    margin-right: 4px;
    border-top-left-radius: 6px;
    border-top-right-radius: 6px;
}

QTabBar::tab:selected {
    background-color: #262e3d;
    border-bottom-color: #4f8cff;
    color: #ffffff;
}
""")


def _px(base: float, scale: float, minimum: int = 1) -> int:
    return max(minimum, round(base * scale))


def build_dark_qss(scale: float = 1.0) -> str:
    """Render the dark charcoal QSS scaled proportionally by scale."""
    clamped = max(0.85, min(2.6, float(scale)))
    groove_h = _px(6, clamped, 4)
    handle_d = _px(14, clamped, 10)
    handle_margin = max(2, (handle_d - groove_h) // 2)
    return _DARK_QSS_TEMPLATE.substitute(
        base_font=_px(12, clamped, 10),
        title_font=_px(13, clamped, 11),
        section_font=_px(10, clamped, 9),
        mode_font=_px(11, clamped, 9),
        timer_font=_px(24, clamped, 18),
        vol_font=_px(12, clamped, 10),
        toast_font=_px(11, clamped, 9),
        btn_font=_px(12, clamped, 10),
        burger_font=_px(15, clamped, 12),
        pad_v=_px(6, clamped, 4),
        pad_h=_px(10, clamped, 6),
        btn_min_h=_px(24, clamped, 18),
        burger_pad_v=_px(3, clamped, 2),
        burger_pad_h=_px(8, clamped, 6),
        burger_min_h=_px(22, clamped, 18),
        subtle_pad_v=_px(2, clamped, 1),
        subtle_pad_h=_px(7, clamped, 5),
        input_pad_v=_px(5, clamped, 3),
        input_pad_h=_px(8, clamped, 6),
        card_radius=_px(10, clamped, 6),
        btn_radius=_px(7, clamped, 5),
        toast_radius=_px(6, clamped, 4),
        groove_h=groove_h,
        groove_radius=max(2, groove_h // 2),
        handle_d=handle_d,
        handle_margin=handle_margin,
        handle_radius=max(4, handle_d // 2),
    )


DARK_QSS = build_dark_qss(1.0)


def create_app_icon() -> QIcon:
    """Paint a crisp vector-like TV Remote icon across standard Windows sizes."""
    icon = QIcon()
    for size in (16, 24, 32, 48, 64):
        pixmap = QPixmap(size, size)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        margin = size * 0.1
        body = QRectF(
            size * 0.24,
            margin,
            size * 0.52,
            size - 2 * margin,
        )
        painter.setBrush(QColor("#1f2633"))
        painter.setPen(QPen(QColor("#4f8cff"), max(1.0, size * 0.06)))
        painter.drawRoundedRect(body, size * 0.14, size * 0.14)

        # Power dot at top of remote
        dot_r = size * 0.075
        painter.setBrush(QColor("#22c55e"))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawEllipse(
            QRectF(
                size * 0.5 - dot_r,
                size * 0.22 - dot_r,
                dot_r * 2,
                dot_r * 2,
            )
        )

        # D-pad ring in middle
        ring_r = size * 0.15
        painter.setBrush(QColor("#2d3648"))
        painter.setPen(QPen(QColor("#64748b"), max(1.0, size * 0.04)))
        painter.drawEllipse(
            QRectF(
                size * 0.5 - ring_r,
                size * 0.56 - ring_r,
                ring_r * 2,
                ring_r * 2,
            )
        )

        painter.end()
        icon.addPixmap(pixmap)
    return icon
