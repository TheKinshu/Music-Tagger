"""Locations of the application's own data files (settings, history, logs)."""

from pathlib import Path

from platformdirs import user_data_dir

APP_DIR_NAME = "MusicTagger"


def data_dir() -> Path:
    path = Path(user_data_dir(APP_DIR_NAME, appauthor=False))
    path.mkdir(parents=True, exist_ok=True)
    return path


def settings_path() -> Path:
    return data_dir() / "settings.json"


def history_path() -> Path:
    return data_dir() / "history.json"


def log_dir() -> Path:
    path = data_dir() / "logs"
    path.mkdir(parents=True, exist_ok=True)
    return path
