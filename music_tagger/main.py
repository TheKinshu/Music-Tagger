"""Entry point: `poetry run music-tagger` or `python -m music_tagger` (add --debug for debug mode)."""

from __future__ import annotations

import argparse
import logging
import os
import sys
from logging.handlers import RotatingFileHandler

from . import APP_NAME, __version__
from . import ytdlp_updater
from .config import log_dir


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="music-tagger", description=f"{APP_NAME} {__version__}")
    parser.add_argument(
        "--debug",
        action="store_true",
        help="debug mode: verbose log in the window and console, plus a log file (or set MUSIC_TAGGER_DEBUG=1)",
    )
    return parser.parse_args(argv)


def _setup_logging(debug: bool) -> None:
    logger = logging.getLogger("music_tagger")
    logger.setLevel(logging.DEBUG if debug else logging.INFO)
    if debug:
        formatter = logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s")
        console = logging.StreamHandler()
        console.setFormatter(formatter)
        file_handler = RotatingFileHandler(log_dir() / "debug.log", maxBytes=2_000_000, backupCount=3, encoding="utf-8")
        file_handler.setFormatter(formatter)
        logger.addHandler(console)
        logger.addHandler(file_handler)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    debug = args.debug or os.environ.get("MUSIC_TAGGER_DEBUG", "").lower() in ("1", "true", "yes")
    _setup_logging(debug)
    ytdlp_updater.activate()  # must precede the first `import yt_dlp`

    from PySide6.QtWidgets import QApplication

    from .ui.common import init_dispatcher
    from .ui.main_window import MainWindow

    app = QApplication(sys.argv[:1])
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(__version__)
    init_dispatcher()
    window = MainWindow(debug=debug)
    window.show()
    if debug:
        logging.getLogger("music_tagger").debug("Debug log file: %s", log_dir() / "debug.log")
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
