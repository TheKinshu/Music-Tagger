"""Turning metadata into safe file and folder names.

Only names are sanitized here; the tags themselves keep the original text.
"""

from __future__ import annotations

import re

from .models import TrackMetadata

NO_ALBUM = "No Album"
# Limit in UTF-8 bytes: most filesystems allow 255 bytes per name, and we
# need room for an extension and yt-dlp's temporary suffixes.
MAX_NAME_BYTES = 180

_ILLEGAL = re.compile(r'[/\\:*?"<>|\x00-\x1f\x7f]')
_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}


def sanitize_filename(name: str, fallback: str = "Untitled") -> str:
    cleaned = _ILLEGAL.sub("_", name)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    # Windows drops trailing dots/spaces; leading dots hide files on macOS/Linux.
    cleaned = cleaned.strip(". ")
    if not cleaned:
        cleaned = fallback
    if cleaned.split(".")[0].upper() in _RESERVED:
        cleaned = f"{cleaned}_"
    encoded = cleaned.encode("utf-8")
    if len(encoded) > MAX_NAME_BYTES:
        cleaned = encoded[:MAX_NAME_BYTES].decode("utf-8", errors="ignore").rstrip(". ")
    return cleaned


def album_dir_name(album: str) -> str:
    return sanitize_filename(album, fallback=NO_ALBUM) if album.strip() else NO_ALBUM


def track_file_stem(meta: TrackMetadata) -> str:
    if meta.artist and meta.title:
        stem = f"{meta.title} - {meta.artist}"
    else:
        stem = meta.title or meta.artist
    return sanitize_filename(stem)
