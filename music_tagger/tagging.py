"""Reading/writing ID3 tags and keeping files in the folder that matches their album."""

from __future__ import annotations

import logging
import os
import re
import shutil
from dataclasses import dataclass
from pathlib import Path

from mutagen.id3 import APIC, ID3, TALB, TCON, TDRC, TIT2, TPE1, USLT, Encoding, ID3NoHeaderError, PictureType

from .filenames import album_dir_name, track_file_stem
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
class CoverChange:
    """A requested cover-art edit; `data` None removes the cover."""

    data: bytes | None


def image_mime(data: bytes) -> str | None:
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    return None


def read_cover(path: Path) -> bytes | None:
    try:
        tags = ID3(path)
    except ID3NoHeaderError:
        return None
    pictures = tags.getall("APIC")
    if not pictures:
        return None
    front = next((p for p in pictures if p.type == PictureType.COVER_FRONT), pictures[0])
    return bytes(front.data)


def write_cover(path: Path, data: bytes | None) -> None:
    """Set the front cover (JPEG or PNG bytes), or remove all cover art when `data` is None."""
    mime = None
    if data is not None:
        mime = image_mime(data)
        if mime is None:
            raise ValueError("Cover art must be a JPEG or PNG image")
    try:
        tags = ID3(path)
    except ID3NoHeaderError:
        tags = ID3()
    tags.delall("APIC")
    if data is not None:
        tags.add(APIC(encoding=Encoding.UTF8, mime=mime, type=PictureType.COVER_FRONT, desc="Cover", data=data))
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
    """Write tags, then move/rename the file to match them ("Title - Artist" in its album's folder)."""
    write_tags(path, meta)
    if not _is_within(path, music_dir):
        return TagUpdate(path, path)
    target_dir = music_dir / album_dir_name(meta.album)
    # With no title and no artist there is nothing to name the file after, so keep its name.
    name = f"{track_file_stem(meta)}{path.suffix}" if (meta.title or meta.artist) else path.name
    target = target_dir / name
    if target == path:
        return TagUpdate(path, path)
    if target.exists():
        if os.path.samefile(target, path):  # case-insensitive filesystem, same file
            if target.name == path.name:
                return TagUpdate(path, path)
        else:
            return TagUpdate(
                path, path, move_skipped=f"a file named '{name}' already exists in '{target_dir.name}'"
            )
    target_dir.mkdir(parents=True, exist_ok=True)
    shutil.move(path, target)
    log.info("Moved '%s' to '%s/%s'", path.name, target_dir.name, name)
    if path.parent.resolve() != target_dir.resolve():
        _remove_if_empty(path.parent, music_dir)
    return TagUpdate(path, target, moved=True)
