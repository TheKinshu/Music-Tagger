"""Pydantic models for settings, download history and track metadata."""

from __future__ import annotations

import re
from datetime import datetime
from enum import StrEnum
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .lyrics import format_lyrics

MP3_BITRATES = (128, 160, 192, 256, 320)
DEFAULT_MP3_BITRATE = 160
VIDEO_QUALITIES = ("best", "1080", "720", "480", "360")
DEFAULT_VIDEO_QUALITY = "best"
MAX_CONCURRENT_DOWNLOADS = 8

_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")


class MediaFormat(StrEnum):
    MP3 = "mp3"
    MP4 = "mp4"


def default_quality(fmt: MediaFormat) -> str:
    return str(DEFAULT_MP3_BITRATE) if fmt is MediaFormat.MP3 else DEFAULT_VIDEO_QUALITY


class TrackMetadata(BaseModel):
    """Tags stored in an mp3 file.

    Any Unicode text is allowed (special characters, any language). Values are
    trimmed and control characters removed; year must be 4 digits or empty.
    Lyrics keep their line breaks and are put in the Genius layout (see lyrics.py).
    """

    model_config = ConfigDict(frozen=True)

    title: str = ""
    artist: str = ""
    album: str = ""
    genre: str = ""
    year: str = ""
    lyrics: str = ""

    @field_validator("title", "artist", "album", "genre", "year", mode="before")
    @classmethod
    def _clean_text(cls, value: object) -> str:
        if value is None:
            return ""
        if isinstance(value, int):
            value = str(value)
        if not isinstance(value, str):
            raise TypeError("must be text")
        return _CONTROL_CHARS.sub("", value).strip()

    @field_validator("year")
    @classmethod
    def _check_year(cls, value: str) -> str:
        if value and not re.fullmatch(r"\d{4}", value):
            raise ValueError("Year must be a 4-digit number (e.g. 1999) or left empty")
        return value

    @field_validator("lyrics", mode="before")
    @classmethod
    def _format_lyrics(cls, value: object) -> str:
        if value is None:
            return ""
        if not isinstance(value, str):
            raise TypeError("must be text")
        return format_lyrics(value)


class LyricsSource(StrEnum):
    """Where "Find lyrics" looks, in order; the later source is only tried if the earlier one fails."""

    AZLYRICS_THEN_GENIUS = "azlyrics_then_genius"
    GENIUS_THEN_AZLYRICS = "genius_then_azlyrics"
    AZLYRICS_ONLY = "azlyrics_only"
    GENIUS_ONLY = "genius_only"

    @property
    def providers(self) -> list[str]:
        return self.value.replace("_only", "").split("_then_")


class Settings(BaseModel):
    download_dir: Path = Field(default_factory=lambda: Path.home() / "Music" / "Music Tagger")
    default_format: MediaFormat = MediaFormat.MP3
    mp3_bitrate: int = DEFAULT_MP3_BITRATE
    video_quality: str = DEFAULT_VIDEO_QUALITY
    multithread_enabled: bool = False
    max_concurrent_downloads: int = Field(default=2, ge=2, le=MAX_CONCURRENT_DOWNLOADS)
    prefill_tags_from_youtube: bool = True
    embed_thumbnail: bool = True
    # Optional contact (email or URL) sent to MusicBrainz, which asks clients to identify themselves.
    musicbrainz_contact: str = ""
    lyrics_source: LyricsSource = LyricsSource.AZLYRICS_THEN_GENIUS
    # Genius API access token, needed to find lyrics (https://genius.com/api-clients).
    genius_token: str = ""
    # Optional folder (or binary path) for FFmpeg when it is not on PATH.
    ffmpeg_location: str = ""

    @field_validator("mp3_bitrate")
    @classmethod
    def _check_bitrate(cls, value: int) -> int:
        if value not in MP3_BITRATES:
            raise ValueError(f"mp3 bitrate must be one of {MP3_BITRATES}")
        return value

    @field_validator("video_quality")
    @classmethod
    def _check_video_quality(cls, value: str) -> str:
        if value not in VIDEO_QUALITIES:
            raise ValueError(f"video quality must be one of {VIDEO_QUALITIES}")
        return value

    @property
    def music_dir(self) -> Path:
        return self.download_dir / "Music"

    @property
    def videos_dir(self) -> Path:
        return self.download_dir / "Videos"

    @property
    def effective_concurrency(self) -> int:
        return self.max_concurrent_downloads if self.multithread_enabled else 1

    def default_quality_for(self, fmt: MediaFormat) -> str:
        return str(self.mp3_bitrate) if fmt is MediaFormat.MP3 else self.video_quality


class HistoryStatus(StrEnum):
    DONE = "done"
    FAILED = "failed"


class HistoryEntry(BaseModel):
    url: str
    video_id: str = ""
    title: str = ""
    format: MediaFormat
    quality: str
    status: HistoryStatus
    error: str = ""
    file_path: str = ""
    downloaded_at: datetime = Field(default_factory=datetime.now)

    @property
    def key(self) -> tuple[str, MediaFormat]:
        return (self.video_id or self.url, self.format)


class HistoryFile(BaseModel):
    version: int = 1
    entries: list[HistoryEntry] = Field(default_factory=list)
