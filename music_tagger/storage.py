"""JSON persistence for settings and download history."""

from __future__ import annotations

import logging
import os
import shutil
import tempfile
import threading
from pathlib import Path

from pydantic import BaseModel, ValidationError

from .models import HistoryEntry, HistoryFile, HistoryStatus, MediaFormat, Settings

log = logging.getLogger(__name__)


def atomic_write_text(path: Path, text: str) -> None:
    """Write via a temp file + rename so a crash never leaves a half-written file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _load[M: BaseModel](path: Path, model: type[M]) -> M:
    if not path.exists():
        return model()
    try:
        return model.model_validate_json(path.read_text(encoding="utf-8"))
    except (ValidationError, ValueError, OSError) as exc:
        backup = path.with_suffix(path.suffix + ".bak")
        log.warning("Could not read %s (%s). Starting fresh; old file kept as %s", path, exc, backup)
        try:
            shutil.copy2(path, backup)
        except OSError:
            pass
        return model()


class SettingsStore:
    def __init__(self, path: Path):
        self.path = path

    def load(self) -> Settings:
        return _load(self.path, Settings)

    def save(self, settings: Settings) -> None:
        atomic_write_text(self.path, settings.model_dump_json(indent=2))


class HistoryStore:
    """Thread-safe: download workers query it while the UI thread updates it."""

    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.Lock()
        self._data = _load(path, HistoryFile)

    def _save(self) -> None:
        atomic_write_text(self.path, self._data.model_dump_json(indent=2))

    def entries(self) -> list[HistoryEntry]:
        with self._lock:
            return list(self._data.entries)

    def upsert(self, entry: HistoryEntry) -> None:
        """Insert, replacing an existing entry for the same video and format."""
        with self._lock:
            self._data.entries = [e for e in self._data.entries if e.key != entry.key]
            self._data.entries.append(entry)
            self._save()

    def remove(self, keys: set[tuple[str, MediaFormat]]) -> None:
        with self._lock:
            self._data.entries = [e for e in self._data.entries if e.key not in keys]
            self._save()

    def clear(self) -> None:
        with self._lock:
            self._data.entries = []
            self._save()

    def find_completed(self, video_id: str, fmt: MediaFormat) -> HistoryEntry | None:
        with self._lock:
            for entry in self._data.entries:
                if entry.video_id == video_id and entry.format == fmt and entry.status == HistoryStatus.DONE:
                    return entry
        return None

    def update_paths(self, moves: dict[Path, Path]) -> None:
        """Keep history pointing at files after they were moved to another album folder."""
        if not moves:
            return
        lookup = {str(old): str(new) for old, new in moves.items()}
        with self._lock:
            changed = False
            for entry in self._data.entries:
                if entry.file_path in lookup:
                    entry.file_path = lookup[entry.file_path]
                    changed = True
            if changed:
                self._save()
