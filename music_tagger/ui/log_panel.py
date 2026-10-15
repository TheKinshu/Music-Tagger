"""Log view that shows the application's log messages (from any thread)."""

from __future__ import annotations

import html
import logging
from datetime import datetime

from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import QPlainTextEdit

from .common import call_on_ui_thread

_COLORS = {logging.ERROR: "#d9534f", logging.WARNING: "#e69500", logging.DEBUG: "#888888"}


class LogPanel(QPlainTextEdit):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setReadOnly(True)
        self.setMaximumBlockCount(5000)
        self.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        self.setPlaceholderText("Download activity, warnings and errors will appear here.")

    def append_message(self, level: int, message: str) -> None:
        stamp = datetime.now().strftime("%H:%M:%S")
        text = html.escape(f"{stamp}  {message}")
        color = _COLORS.get(level)
        self.appendHtml(f'<span style="color:{color}">{text}</span>' if color else text)


class LogPanelHandler(logging.Handler):
    """Logging handler that forwards records to a LogPanel on the UI thread."""

    def __init__(self, panel: LogPanel, level: int):
        super().__init__(level)
        self.panel = panel

    def emit(self, record: logging.LogRecord) -> None:
        try:
            message = record.getMessage()
            if record.levelno >= logging.WARNING and record.levelno < logging.ERROR:
                message = f"Warning: {message}"
        except Exception:
            self.handleError(record)
            return
        call_on_ui_thread(lambda: self.panel.append_message(record.levelno, message))
