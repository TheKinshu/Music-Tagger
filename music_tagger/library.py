"""Scanning the download folders for music and video files."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from mutagen.mp3 import MP3

from .models import TrackMetadata
from .tagging import read_tags

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class MusicFile:
    path: Path
    meta: TrackMetadata
    duration: float | None


@dataclass(frozen=True)
class VideoFile:
    path: Path
    size: int
    modified: datetime


def _files(folder: Path, suffix: str) -> list[Path]:
    if not folder.is_dir():
        return []
    # Skip hidden files such as macOS "._name.mp3" resource forks.
    return sorted(p for p in folder.rglob(f"*{suffix}") if p.is_file() and not p.name.startswith("."))


def scan_music(music_dir: Path) -> list[MusicFile]:
    result = []
    for path in _files(music_dir, ".mp3"):
        try:
            meta = read_tags(path)
        except Exception as exc:
            log.warning("Could not read tags from %s: %s", path, exc)
            meta = TrackMetadata()
        try:
            duration = MP3(path).info.length
        except Exception:
            duration = None
        result.append(MusicFile(path, meta, duration))
    return result


def scan_videos(videos_dir: Path) -> list[VideoFile]:
    result = []
    for path in _files(videos_dir, ".mp4"):
        stat = path.stat()
        result.append(VideoFile(path, stat.st_size, datetime.fromtimestamp(stat.st_mtime)))
    return result
