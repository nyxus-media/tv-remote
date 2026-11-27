"""Background QThreadPool runner helpers for PySide6 UI widgets."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal


class _TaskSignals(QObject):
    finished = Signal(object)
    failed = Signal(str)


class _FunctionTask(QRunnable):
    def __init__(self, fn: Callable[[], Any]) -> None:
        super().__init__()
        self._fn = fn
        self.signals = _TaskSignals()
        self.setAutoDelete(True)

    def run(self) -> None:
        try:
            result = self._fn()
        except Exception as exc:
            self.signals.failed.emit(str(exc))
            return
        self.signals.finished.emit(result)


def run_in_background(
    fn: Callable[[], Any],
    on_success: Callable[[Any], None],
    on_error: Callable[[str], None] | None = None,
    *,
    owner: QObject | None = None,
) -> None:
    """Execute fn on QThreadPool and deliver callbacks safely on the Qt main thread."""
    task = _FunctionTask(fn)
    if owner is not None:
        task.signals.setParent(owner)
        task.signals.finished.connect(on_success)
        if on_error is not None:
            task.signals.failed.connect(on_error)
    else:
        task.signals.finished.connect(on_success)
        if on_error is not None:
            task.signals.failed.connect(on_error)
    QThreadPool.globalInstance().start(task)
