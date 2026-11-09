"""Downloading from YouTube with yt-dlp.

Contains no Qt code: the GUI runs `download()` on a worker thread and receives
progress through a callback.
"""

from __future__ import annotations

import logging
import re
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import requests
from pydantic import ValidationError
from yt_dlp import YoutubeDL

from .filenames import album_dir_name, sanitize_filename, track_file_stem
from .models import MediaFormat, TrackMetadata
from .storage import HistoryStore
from .tagging import image_mime, write_cover, write_tags
from .ytdlp_updater import with_update_hint

log = logging.getLogger(__name__)

# YouTube now needs a JavaScript runtime to unlock all formats; yt-dlp uses
# whichever of these is installed.
JS_RUNTIMES = {"deno": {}, "node": {}, "bun": {}}

_ANSI = re.compile(r"\x1b\[[0-9;]*m")
_TITLE_NOISE = re.compile(
    r"\s*[(\[][^)\]]*\b(?:official|lyrics?|lyric|visuali[sz]er|audio|video|mv|hd|hq|4k)\b[^)\]]*[)\]]",
    re.IGNORECASE,
)


class Outcome(StrEnum):
    DONE = "done"
    SKIPPED = "skipped"
    FAILED = "failed"
    CANCELLED = "cancelled"
    PAUSED = "paused"


@dataclass
class ControlFlags:
    cancel: threading.Event = field(default_factory=threading.Event)
    pause: threading.Event = field(default_factory=threading.Event)


@dataclass(frozen=True)
class DownloadContext:
    music_dir: Path
    videos_dir: Path
    ffmpeg_location: str
    prefill_tags: bool
    debug: bool = False
    embed_thumbnail: bool = True


@dataclass(frozen=True)
class DownloadRequest:
    url: str
    fmt: MediaFormat
    quality: str
    # Re-download even if it was downloaded before (used by History > Re-download).
    force: bool = False


@dataclass(frozen=True)
class Progress:
    phase: str  # "fetching", "downloading", "converting"
    percent: float | None = None
    speed: float | None = None  # bytes/second
    eta: int | None = None  # seconds


@dataclass(frozen=True)
class DownloadResult:
    outcome: Outcome
    message: str = ""
    title: str = ""
    video_id: str = ""
    file_path: Path | None = None
    # For a paused download: where its partial files are, so a later cancel can delete them.
    partial_base: Path | None = None


class _Stop(Exception):
    """Raised from a progress hook to abort yt-dlp when the user cancels or pauses."""


def thumbnail_urls(info: dict[str, Any]) -> list[str]:
    """JPEG/PNG thumbnail URLs from YouTube's data, best first (yt-dlp lists them worst to best)."""
    urls = [
        t["url"]
        for t in info.get("thumbnails") or []
        if t.get("url") and urlparse(t["url"]).path.lower().endswith((".jpg", ".jpeg", ".png"))
    ]
    urls.reverse()
    if info.get("thumbnail") and info["thumbnail"] not in urls:
        urls.append(info["thumbnail"])
    return urls[:4]


def fetch_thumbnail(info: dict[str, Any]) -> bytes | None:
    for url in thumbnail_urls(info):
        try:
            response = requests.get(url, timeout=15)
            response.raise_for_status()
        except requests.RequestException:
            continue
        if image_mime(response.content):
            return response.content
    return None


def clean_error(exc: BaseException | str) -> str:
    text = _ANSI.sub("", str(exc)).strip()
    return re.sub(r"^ERROR:\s*", "", text) or exc.__class__.__name__


class _YtdlpLogger:
    """Routes yt-dlp output into Python logging, prefixed with the job's name."""

    def __init__(self, prefix: str):
        self.prefix = prefix

    def debug(self, msg: str) -> None:
        if msg.startswith("[debug] "):
            log.debug("%s%s", self.prefix, msg)
        else:
            log.info("%s%s", self.prefix, msg)

    def info(self, msg: str) -> None:
        log.info("%s%s", self.prefix, msg)

    def warning(self, msg: str) -> None:
        log.warning("%s%s", self.prefix, clean_error(msg))

    def error(self, msg: str) -> None:
        # The failure is reported once by the queue; keep yt-dlp's copy for debugging.
        log.debug("%s%s", self.prefix, clean_error(msg))


def is_youtube_url(url: str) -> bool:
    try:
        parsed = urlparse(url.strip())
    except ValueError:
        return False
    host = (parsed.hostname or "").lower()
    return parsed.scheme in ("http", "https") and (
        host == "youtu.be" or host == "youtube.com" or host.endswith(".youtube.com")
    )


def is_single_video_url(url: str) -> bool:
    """True when the URL names one video, so no playlist expansion is needed.

    A watch URL that also carries a playlist (watch?v=...&list=...) counts as a
    single video; paste the playlist page URL to download the whole playlist.
    """
    parsed = urlparse(url.strip())
    if parsed.hostname == "youtu.be":
        return True
    path = parsed.path.rstrip("/")
    if path == "/watch":
        return "v" in parse_qs(parsed.query)
    return path.startswith(("/shorts/", "/live/", "/embed/"))


def _base_opts(ctx: DownloadContext, prefix: str) -> dict[str, Any]:
    return {
        "logger": _YtdlpLogger(prefix),
        "quiet": True,
        "noprogress": True,
        "no_color": True,
        "noplaylist": True,
        "verbose": ctx.debug,
        "ffmpeg_location": ctx.ffmpeg_location or None,
        "js_runtimes": JS_RUNTIMES,
        "socket_timeout": 30,
        "retries": 5,
        "fragment_retries": 5,
    }


def expand_url(url: str, ctx: DownloadContext) -> list[tuple[str, str]]:
    """Resolve a playlist (or channel) URL into (video_url, title) pairs."""
    opts = {**_base_opts(ctx, ""), "extract_flat": "in_playlist", "noplaylist": False}
    with YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=False)
    if not info:
        return []
    if info.get("_type") not in ("playlist", "multi_video"):
        return [(info.get("webpage_url") or url, info.get("title") or url)]
    items = []
    for entry in info.get("entries") or []:
        if not entry:
            continue
        entry_url = entry.get("url") or entry.get("webpage_url")
        if not entry_url and entry.get("id"):
            entry_url = f"https://www.youtube.com/watch?v={entry['id']}"
        if entry_url:
            items.append((entry_url, entry.get("title") or entry_url))
    return items


def metadata_from_info(info: dict[str, Any], prefill: bool) -> TrackMetadata:
    """Best-effort tags from YouTube's data. The user can correct them later."""
    raw_title = (info.get("title") or "").strip()
    track = (info.get("track") or "").strip()
    if not prefill:
        return TrackMetadata(title=track or raw_title)

    artist = info.get("artist") or ", ".join(info.get("artists") or []) or info.get("creator") or ""
    title = track
    if not title:
        title = _TITLE_NOISE.sub("", raw_title).strip()
        if not artist and " - " in title:
            left, right = (part.strip() for part in title.split(" - ", 1))
            if left and right:
                artist, title = left, right
    if not artist:
        channel = info.get("channel") or info.get("uploader") or ""
        artist = re.sub(r"(\s*-\s*Topic|VEVO)$", "", channel).strip()

    genre = info.get("genre") or ", ".join(info.get("genres") or [])
    year = str(info.get("release_year") or "")
    if not re.fullmatch(r"\d{4}", year):
        year = ""
    try:
        return TrackMetadata(
            title=title or raw_title, artist=artist, album=info.get("album") or "", genre=genre, year=year
        )
    except ValidationError:
        return TrackMetadata(title=title or raw_title)


def _format_selector(fmt: MediaFormat, quality: str) -> str:
    if fmt is MediaFormat.MP3:
        return "bestaudio/best"
    h = "" if quality == "best" else f"[height<={int(quality)}]"
    # Separate video + audio streams first: YouTube's old combined streams (e.g. format 18)
    # often fail with HTTP 403. Prefer mp4/m4a so the result plays everywhere.
    return f"bv{h}[ext=mp4]+ba[ext=m4a]/bv{h}+ba/b{h}/bv+ba/b"


def _postprocessing_opts(fmt: MediaFormat, quality: str) -> dict[str, Any]:
    if fmt is MediaFormat.MP3:
        return {
            "postprocessors": [
                {"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": quality}
            ]
        }
    return {
        # Highest resolution first; at equal resolution prefer H.264/AAC, which every player supports.
        "format_sort": ["res", "vcodec:h264", "acodec:aac"],
        "merge_output_format": "mp4",
        "postprocessors": [{"key": "FFmpegVideoRemuxer", "preferedformat": "mp4"}],
    }


def cleanup_partial_files(output_base: Path) -> None:
    """Delete yt-dlp's temporary files for a cancelled download."""
    folder, stem = output_base.parent, output_base.name
    if not folder.is_dir():
        return
    for path in folder.iterdir():
        name = path.name
        if not name.startswith(f"{stem}."):
            continue
        rest = name[len(stem):]
        temporary = (
            ".part" in rest
            or rest.endswith(".ytdl")
            or ".temp." in rest
            or re.match(r"^\.f[\w-]+\.\w+$", rest)
            or rest in (".webm", ".m4a", ".opus", ".mkv")
        )
        if temporary:
            path.unlink(missing_ok=True)


def download(
    request: DownloadRequest,
    ctx: DownloadContext,
    history: HistoryStore,
    flags: ControlFlags,
    on_progress: Callable[[Progress], None],
    label: str = "",
) -> DownloadResult:
    """Download one video. Never raises: every problem becomes a FAILED result."""
    prefix = f"[{label}] " if label else ""
    try:
        result = _download(request, ctx, history, flags, on_progress, prefix)
        if result.outcome is Outcome.FAILED and "403" in result.message and not flags.cancel.is_set():
            # Stream URLs sometimes get rejected; a fresh lookup usually gets working ones.
            log.info("%sGot HTTP 403, retrying once with fresh video information", prefix)
            result = _download(request, ctx, history, flags, on_progress, prefix)
        return result
    except Exception as exc:  # last-resort guard so one bad video never stops the queue
        log.debug("%sUnexpected error", prefix, exc_info=True)
        return DownloadResult(Outcome.FAILED, with_update_hint(clean_error(exc)))


def _download(
    request: DownloadRequest,
    ctx: DownloadContext,
    history: HistoryStore,
    flags: ControlFlags,
    on_progress: Callable[[Progress], None],
    prefix: str,
) -> DownloadResult:
    on_progress(Progress("fetching"))
    selector = _format_selector(request.fmt, request.quality)
    try:
        with YoutubeDL({**_base_opts(ctx, prefix), "format": selector}) as ydl:
            info = ydl.extract_info(request.url, download=False)
    except Exception as exc:
        return DownloadResult(Outcome.FAILED, with_update_hint(clean_error(exc)))
    if not info:
        return DownloadResult(Outcome.FAILED, "No video information was returned")
    if info.get("_type") in ("playlist", "multi_video"):
        return DownloadResult(Outcome.FAILED, "This URL is a playlist, not a single video")

    video_id = info.get("id") or ""
    title = info.get("title") or request.url
    if flags.cancel.is_set():
        return DownloadResult(Outcome.CANCELLED, "Cancelled", title, video_id)

    meta = metadata_from_info(info, ctx.prefill_tags)
    if request.fmt is MediaFormat.MP3:
        folder = ctx.music_dir / album_dir_name(meta.album)
        stem = track_file_stem(meta)
    else:
        folder = ctx.videos_dir
        stem = sanitize_filename(title)
    output_base = folder / stem
    final_path = output_base.with_name(f"{stem}.{request.fmt.value}")

    if not request.force:
        previous = history.find_completed(video_id, request.fmt)
        if previous and previous.file_path and Path(previous.file_path).exists():
            return DownloadResult(
                Outcome.SKIPPED, f"Already downloaded: {previous.file_path}", title, video_id, Path(previous.file_path)
            )
        if final_path.exists():
            return DownloadResult(Outcome.SKIPPED, f"File already exists: {final_path}", title, video_id, final_path)

    folder.mkdir(parents=True, exist_ok=True)
    formats = info.get("requested_formats") or [info]
    state = {"part": 0}

    def progress_hook(d: dict[str, Any]) -> None:
        if flags.cancel.is_set():
            raise _Stop("cancel")
        if d["status"] == "downloading":
            if flags.pause.is_set():
                raise _Stop("pause")
            total = d.get("total_bytes") or d.get("total_bytes_estimate")
            percent = None
            if total:
                part_fraction = min(d.get("downloaded_bytes", 0) / total, 1.0)
                percent = (state["part"] + part_fraction) / len(formats) * 100
            on_progress(Progress("downloading", percent, d.get("speed"), d.get("eta")))
        elif d["status"] == "finished":
            state["part"] = min(state["part"] + 1, len(formats))

    def postprocessor_hook(d: dict[str, Any]) -> None:
        if flags.cancel.is_set():
            raise _Stop("cancel")
        if d["status"] == "started" and d.get("postprocessor") in ("ExtractAudio", "Merger", "VideoRemuxer"):
            on_progress(Progress("converting", 100.0))

    opts = {
        **_base_opts(ctx, prefix),
        "format": selector,
        # Escape % so yt-dlp doesn't treat parts of the title as template fields.
        "outtmpl": str(output_base).replace("%", "%%") + ".%(ext)s",
        "progress_hooks": [progress_hook],
        "postprocessor_hooks": [postprocessor_hook],
        "overwrites": request.force,
        **_postprocessing_opts(request.fmt, request.quality),
    }
    try:
        with YoutubeDL(opts) as ydl:
            ydl.process_ie_result(info, download=True)
    except Exception as exc:
        if flags.cancel.is_set():
            cleanup_partial_files(output_base)
            return DownloadResult(Outcome.CANCELLED, "Cancelled", title, video_id)
        if flags.pause.is_set():
            return DownloadResult(Outcome.PAUSED, "Paused", title, video_id, partial_base=output_base)
        return DownloadResult(Outcome.FAILED, with_update_hint(clean_error(exc)), title, video_id)

    if not final_path.exists():
        return DownloadResult(Outcome.FAILED, f"Download finished but {final_path.name} was not created", title, video_id)

    if request.fmt is MediaFormat.MP3:
        try:
            write_tags(final_path, meta)
        except Exception as exc:
            log.warning("%sDownloaded, but writing tags failed: %s", prefix, exc)
        if ctx.embed_thumbnail:
            try:
                cover = fetch_thumbnail(info)
                if cover:
                    write_cover(final_path, cover)
                else:
                    log.info("%sNo usable thumbnail found; saved without cover art", prefix)
            except Exception as exc:  # cover art is optional; never fail the download for it
                log.warning("%sDownloaded, but embedding the thumbnail failed: %s", prefix, exc)
    return DownloadResult(Outcome.DONE, f"Saved to {final_path}", title, video_id, final_path)
