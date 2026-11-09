"""Detecting FFmpeg, which yt-dlp needs to create mp3 files and merge mp4 video/audio."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

_EXE = ".exe" if sys.platform == "win32" else ""
# GUI apps on macOS don't always inherit the shell PATH, so check common install spots too.
_FALLBACK_DIRS = ("/opt/homebrew/bin", "/usr/local/bin", "/usr/bin")

INSTALL_HELP = (
    "Install FFmpeg, then click \"Check again\":\n"
    "  • macOS: brew install ffmpeg\n"
    "  • Windows: winget install Gyan.FFmpeg\n"
    "  • Linux: sudo apt install ffmpeg (or your distribution's package manager)\n"
    "If FFmpeg is installed but not found, set its folder in Settings."
)


@dataclass(frozen=True)
class FfmpegStatus:
    available: bool
    message: str
    # Folder containing ffmpeg/ffprobe, passed to yt-dlp as ffmpeg_location.
    location: str = ""
    version: str = ""


def _bundled_dir() -> Path | None:
    """The `ffmpeg` folder shipped inside a PyInstaller build, if any."""
    root = getattr(sys, "_MEIPASS", None)
    return Path(root) / "ffmpeg" if root else None


def _find(name: str, configured: str) -> Path | None:
    if configured:
        base = Path(configured).expanduser()
        candidate = base / f"{name}{_EXE}" if base.is_dir() else base.parent / f"{name}{_EXE}"
        return candidate if candidate.is_file() else None
    bundled = _bundled_dir()
    if bundled is not None:
        candidate = bundled / f"{name}{_EXE}"
        if candidate.is_file():
            return candidate
    found = shutil.which(name)
    if found:
        return Path(found)
    for folder in _FALLBACK_DIRS:
        candidate = Path(folder) / f"{name}{_EXE}"
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return candidate
    return None


def check_ffmpeg(configured_location: str = "") -> FfmpegStatus:
    configured_location = configured_location.strip()
    ffmpeg = _find("ffmpeg", configured_location)
    if ffmpeg is None:
        where = f"in '{configured_location}'" if configured_location else "on this computer"
        return FfmpegStatus(False, f"FFmpeg was not found {where}.")
    ffprobe = _find("ffprobe", configured_location)
    if ffprobe is None:
        return FfmpegStatus(False, f"ffprobe (part of FFmpeg) was not found next to {ffmpeg}.")
    try:
        result = subprocess.run(
            [str(ffmpeg), "-version"], capture_output=True, text=True, timeout=15, check=True
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return FfmpegStatus(False, f"FFmpeg at {ffmpeg} could not be run: {exc}")
    first_line = result.stdout.splitlines()[0] if result.stdout else "ffmpeg"
    return FfmpegStatus(True, f"Found {first_line}", location=str(ffmpeg.parent), version=first_line)
