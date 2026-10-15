"""Reading/writing ID3 tags and keeping files in the folder that matches their album."""

from __future__ import annotations

import logging
import os
import re
import shutil
from dataclasses import dataclass
from pathlib import Path

from mutagen.id3 import ID3, TALB, TCON, TDRC, TIT2, TPE1, USLT, Encoding, ID3NoHeaderError

from .filenames import album_dir_name
from .models import TrackMetadata

log = logging.getLogger(__name__)

_FRAMES = {"title": TIT2, "artist": TPE1, "album": TALB, "genre": TCON, "year": TDRC}


def read_tags(path: Path) -> TrackMetadata:
    try:
        tags = ID3(path)
    except ID3NoHeaderError:
        return TrackMetadata()
    values: dict[str, str] = {}
    for field, frame_cls in _FRAMES.items():
        frame = tags.get(frame_cls.__name__)
        if frame is None or not frame.text:
            continue
        if frame_cls is TCON:
            values[field] = ", ".join(frame.genres)
        elif frame_cls is TDRC:
            match = re.match(r"\d{4}", str(frame.text[0]))
            values[field] = match.group(0) if match else ""
        else:
            values[field] = ", ".join(str(t) for t in frame.text)
    lyrics = next((frame.text for frame in tags.getall("USLT") if frame.text.strip()), "")
    return TrackMetadata(**values, lyrics=lyrics)


def write_tags(path: Path, meta: TrackMetadata) -> None:
    """Write ID3v2.4 tags, UTF-8 encoded so every language is stored correctly."""
    try:
        tags = ID3(path)
    except ID3NoHeaderError:
        tags = ID3()
    for field, frame_cls in _FRAMES.items():
        tags.delall(frame_cls.__name__)
        value = getattr(meta, field)
        if value:
            tags.add(frame_cls(encoding=Encoding.UTF8, text=[value]))
    # Unsynchronized lyrics; "eng" is what iTunes / Apple Music write and read.
    tags.delall("USLT")
    if meta.lyrics:
        tags.add(USLT(encoding=Encoding.UTF8, lang="eng", desc="", text=meta.lyrics))
    tags.save(path, v2_version=4)


@dataclass(frozen=True)
class TagUpdate:
    old_path: Path
    new_path: Path
    moved: bool = False
    # Set when the file should have moved to another album folder but couldn't.
    move_skipped: str = ""


def _is_within(path: Path, folder: Path) -> bool:
    try:
        path.resolve().relative_to(folder.resolve())
    except ValueError:
        return False
    return True


def _remove_if_empty(folder: Path, music_dir: Path) -> None:
    if folder.resolve() == music_dir.resolve() or not _is_within(folder, music_dir):
        return
    try:
        leftovers = [p for p in folder.iterdir() if p.name != ".DS_Store"]
        if not leftovers:
            (folder / ".DS_Store").unlink(missing_ok=True)
            folder.rmdir()
    except OSError:
        pass


def apply_tags(path: Path, meta: TrackMetadata, music_dir: Path) -> TagUpdate:
    """Write tags, then move the file into the folder for its (possibly new) album."""
    write_tags(path, meta)
    if not _is_within(path, music_dir):
        return TagUpdate(path, path)
    target_dir = music_dir / album_dir_name(meta.album)
    if path.parent.resolve() == target_dir.resolve():
        return TagUpdate(path, path)
    target = target_dir / path.name
    if target.exists():
        if os.path.samefile(target, path):  # case-insensitive filesystem, same folder
            return TagUpdate(path, path)
        return TagUpdate(path, path, move_skipped=f"a file named '{path.name}' already exists in '{target_dir.name}'")
    target_dir.mkdir(parents=True, exist_ok=True)
    shutil.move(path, target)
    log.info("Moved '%s' to album folder '%s'", path.name, target_dir.name)
    _remove_if_empty(path.parent, music_dir)
    return TagUpdate(path, target, moved=True)
