"""Shared UI helpers: running work off the UI thread, opening files, formatting."""

from __future__ import annotations

import logging
import subprocess
import sys
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from PySide6.QtCore import QFile, QObject, QUrl, Signal, Slot
from PySide6.QtGui import QDesktopServices

log = logging.getLogger(__name__)


class _Dispatcher(QObject):
    """Runs callables on the UI thread. Safe to call `call_soon` from any thread."""

    _call = Signal(object)

    def __init__(self) -> None:
        super().__init__()
        self._call.connect(self._invoke)

    @Slot(object)
    def _invoke(self, fn: Callable[[], None]) -> None:
        try:
            fn()
        except Exception:
            log.exception("Error in UI callback")

    def call_soon(self, fn: Callable[[], None]) -> None:
        self._call.emit(fn)


_dispatcher: _Dispatcher | None = None


def init_dispatcher() -> None:
    """Must be called once from the UI thread after QApplication is created."""
    global _dispatcher
    _dispatcher = _Dispatcher()


def call_on_ui_thread(fn: Callable[[], None]) -> None:
    assert _dispatcher is not None, "init_dispatcher() was not called"
    _dispatcher.call_soon(fn)


def run_in_background(
    fn: Callable[[], Any],
    on_success: Callable[[Any], None] | None = None,
    on_error: Callable[[str], None] | None = None,
) -> None:
    """Run `fn` on a daemon thread; callbacks run on the UI thread."""

    def worker() -> None:
        try:
            result = fn()
        except Exception as exc:
            log.debug("Background task failed", exc_info=True)
            if on_error:
                message = str(exc) or exc.__class__.__name__
                call_on_ui_thread(lambda: on_error(message))
            return
        if on_success:
            call_on_ui_thread(lambda: on_success(result))

    threading.Thread(target=worker, daemon=True).start()


def open_path(path: Path) -> None:
    QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))


def reveal_in_folder(path: Path) -> None:
    if sys.platform == "darwin":
        subprocess.Popen(["open", "-R", str(path)])
    elif sys.platform == "win32":
        subprocess.Popen(["explorer", "/select,", str(path)])
    else:
        open_path(path.parent if path.is_file() else path)


def move_to_trash(path: Path) -> bool:
    return QFile.moveToTrash(str(path))[0]


def format_duration(seconds: float | None) -> str:
    if seconds is None:
        return ""
    seconds = int(round(seconds))
    hours, rem = divmod(seconds, 3600)
    minutes, secs = divmod(rem, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes}:{secs:02d}"


def format_size(num_bytes: float | None) -> str:
    if num_bytes is None:
        return ""
    size = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return ""


def format_speed(bytes_per_second: float | None) -> str:
    return f"{format_size(bytes_per_second)}/s" if bytes_per_second else ""
