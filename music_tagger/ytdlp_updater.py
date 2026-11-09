"""Updating yt-dlp without reinstalling the app.

YouTube changes break yt-dlp every few weeks. yt-dlp is pure Python, so a newer copy is
downloaded from PyPI into the app-data folder and put in front of the bundled one on
`sys.path`. `activate()` must run before the first `import yt_dlp` (see `main.py`).
A newer copy only takes effect after the app restarts.

Contains no Qt code.
"""

from __future__ import annotations

import hashlib
import importlib
import importlib.metadata
import io
import logging
import re
import shutil
import sys
import zipfile
from dataclasses import dataclass
from pathlib import Path

import requests

from .config import data_dir

log = logging.getLogger(__name__)

PYPI_URL = "https://pypi.org/pypi/yt-dlp/json"
_PACKAGE = "yt_dlp"
_TIMEOUT = 30
_VERSION_RE = re.compile(r"""__version__\s*=\s*['"]([^'"]+)['"]""")


class UpdateError(Exception):
    pass


@dataclass(frozen=True)
class UpdateCheck:
    current: str
    latest: str

    @property
    def update_available(self) -> bool:
        return version_key(self.latest) > version_key(self.current)


def override_dir() -> Path:
    return data_dir() / "ytdlp"


def version_key(version: str) -> tuple[int, ...]:
    """yt-dlp versions look like 2025.01.15 (or 2025.1.15.232000 for nightlies)."""
    return tuple(int(part) for part in re.findall(r"\d+", version))


def _override_version(folder: Path) -> str | None:
    try:
        match = _VERSION_RE.search((folder / _PACKAGE / "version.py").read_text(encoding="utf-8"))
    except OSError:
        return None
    return match.group(1) if match else None


def _bundled_version() -> str | None:
    try:
        return importlib.metadata.version("yt-dlp")
    except importlib.metadata.PackageNotFoundError:
        return None


def _purge_modules() -> None:
    for name in [m for m in sys.modules if m == _PACKAGE or m.startswith(f"{_PACKAGE}.")]:
        del sys.modules[name]


def activate() -> None:
    """Prefer a downloaded yt-dlp over the bundled one, falling back if it is broken or older."""
    if _PACKAGE in sys.modules:
        log.debug("yt-dlp was imported before activate(); keeping it")
        return
    folder = override_dir()
    downloaded = _override_version(folder)
    if downloaded is None:
        return
    bundled = _bundled_version()
    try:
        if bundled is not None and version_key(downloaded) <= version_key(bundled):
            log.info("Bundled yt-dlp %s is not older than downloaded %s; using bundled", bundled, downloaded)
            return
    except ValueError:
        return
    sys.path.insert(0, str(folder))
    try:
        importlib.import_module(_PACKAGE)
        log.info("Using downloaded yt-dlp %s", downloaded)
    except Exception:
        log.warning("Downloaded yt-dlp %s failed to load; using the bundled version", downloaded, exc_info=True)
        sys.path.remove(str(folder))
        _purge_modules()


def current_version() -> str:
    from yt_dlp.version import __version__

    return __version__


def _fetch_release() -> tuple[str, str, str]:
    """Returns (version, wheel url, sha256) of the latest stable release."""
    try:
        response = requests.get(PYPI_URL, timeout=_TIMEOUT)
        response.raise_for_status()
        data = response.json()
        version = data["info"]["version"]
        for entry in data["urls"]:
            if entry["packagetype"] == "bdist_wheel" and entry["filename"].endswith("none-any.whl"):
                return version, entry["url"], entry["digests"]["sha256"]
    except (requests.RequestException, ValueError, KeyError) as exc:
        raise UpdateError(f"Could not check for a yt-dlp update: {exc}") from exc
    raise UpdateError("No yt-dlp wheel was found on PyPI")


def check_for_update() -> UpdateCheck:
    return UpdateCheck(current=current_version(), latest=_fetch_release()[0])


def _extract(wheel: bytes, destination: Path) -> None:
    root = destination.resolve()
    with zipfile.ZipFile(io.BytesIO(wheel)) as archive:
        for member in archive.infolist():
            if not member.filename.startswith(f"{_PACKAGE}/") or member.is_dir():
                continue
            target = (destination / member.filename).resolve()
            if not target.is_relative_to(root):
                raise UpdateError("The downloaded package contains an unsafe path")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(archive.read(member))


def update() -> UpdateCheck:
    """Install the latest yt-dlp for the next start, but only if it is newer than what we have."""
    running = current_version()
    version, url, sha256 = _fetch_release()
    installed = _override_version(override_dir()) or running
    newest_present = max(running, installed, key=version_key)
    if version_key(version) <= version_key(newest_present):
        return UpdateCheck(current=running, latest=newest_present)  # nothing newer: download nothing
    try:
        response = requests.get(url, timeout=_TIMEOUT * 4)
        response.raise_for_status()
    except requests.RequestException as exc:
        raise UpdateError(f"Could not download yt-dlp {version}: {exc}") from exc
    if hashlib.sha256(response.content).hexdigest() != sha256:
        raise UpdateError("The downloaded yt-dlp package failed its integrity check")

    staging = override_dir().with_name("ytdlp.new")
    previous = override_dir().with_name("ytdlp.old")
    shutil.rmtree(staging, ignore_errors=True)
    try:
        _extract(response.content, staging)
        if _override_version(staging) != version:
            raise UpdateError("The downloaded yt-dlp package is not valid")
        shutil.rmtree(previous, ignore_errors=True)
        if override_dir().exists():
            override_dir().rename(previous)
        staging.rename(override_dir())
    except (OSError, zipfile.BadZipFile) as exc:
        raise UpdateError(f"Could not install yt-dlp {version}: {exc}") from exc
    finally:
        shutil.rmtree(staging, ignore_errors=True)
        shutil.rmtree(previous, ignore_errors=True)
    log.info("Installed yt-dlp %s (restart needed; running %s)", version, running)
    return UpdateCheck(current=running, latest=version)


_OUTDATED_MARKERS = (
    "unable to extract",
    "sign in to confirm",
    "requested format is not available",
    "nsig extraction failed",
    "please report this issue",
    "http error 403",
)
UPDATE_HINT = "yt-dlp may be out of date: update it in Settings."


def with_update_hint(message: str) -> str:
    lowered = message.lower()
    if UPDATE_HINT not in message and any(marker in lowered for marker in _OUTDATED_MARKERS):
        return f"{message} ({UPDATE_HINT})"
    return message
