"""Pop-out Keyboard Shortcuts reference dialog."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFrame,
    QGridLayout,
    QLabel,
    QVBoxLayout,
    QWidget,
)


class KeyboardShortcutsDialog(QDialog):
    """Reference pop-out opened from the hamburger menu."""

    def __init__(self, global_hotkey: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Keyboard Shortcuts")
        self.setModal(False)
        self.setMinimumWidth(340)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(12)

        sections = [
            (
                "GLOBAL HOTKEY",
                [
                    (global_hotkey or "Disabled", "Show / hide and focus TV Remote"),
                ],
            ),
            (
                "FOCUSED REMOTE (D-PAD MODE)",
                [
                    ("Arrow Keys", "Navigate Up / Down / Left / Right"),
                    ("Enter / Return", "Select (D-Pad Center)"),
                    ("Esc / Backspace", "Back"),
                    ("Space", "Play / Pause"),
                    ("+ / =", "Volume Up"),
                    ("-", "Volume Down"),
                    ("M", "Mute / Unmute"),
                ],
            ),
            (
                "TEXT INPUT BOX",
                [
                    ("Enter", "Send typed text to TV"),
                    ("Esc", "Leave text box (return to D-Pad mode)"),
                ],
            ),
        ]

        for title, rows in sections:
            card = QFrame()
            card.setObjectName("Card")
            card_layout = QVBoxLayout(card)
            card_layout.setContentsMargins(12, 10, 12, 10)
            card_layout.setSpacing(6)

            heading = QLabel(title)
            heading.setObjectName("SectionLabel")
            card_layout.addWidget(heading)

            grid = QGridLayout()
            grid.setHorizontalSpacing(14)
            grid.setVerticalSpacing(5)
            for row_idx, (keys, desc) in enumerate(rows):
                key_lbl = QLabel(keys)
                key_lbl.setStyleSheet(
                    "font-family: 'Cascadia Mono', 'Consolas', monospace; "
                    "color: #93c5fd; font-weight: 600; background: transparent;"
                )
                desc_lbl = QLabel(desc)
                desc_lbl.setStyleSheet("color: #dbe2ef; background: transparent;")
                grid.addWidget(key_lbl, row_idx, 0, Qt.AlignmentFlag.AlignLeft)
                grid.addWidget(desc_lbl, row_idx, 1, Qt.AlignmentFlag.AlignLeft)
            grid.setColumnStretch(1, 1)
            card_layout.addLayout(grid)
            root.addWidget(card)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.close)
        buttons.accepted.connect(self.close)
        root.addWidget(buttons)
