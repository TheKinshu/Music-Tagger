"""Looking up track metadata on MusicBrainz (https://musicbrainz.org/doc/MusicBrainz_API)."""

from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass
from typing import Any

import requests
from pydantic import ValidationError

from . import APP_NAME, __version__
from .models import TrackMetadata

API_URL = "https://musicbrainz.org/ws/2/recording"
# MusicBrainz allows about one request per second per client.
MIN_INTERVAL = 1.0
TIMEOUT = 15

_rate_lock = threading.Lock()
_last_request = 0.0


class MusicBrainzError(Exception):
    pass


@dataclass(frozen=True)
class MusicBrainzMatch:
    score: int  # 0-100, MusicBrainz's own relevance score
    title: str
    artist: str
    album: str
    year: str
    genre: str
    length: float | None  # seconds
    recording_id: str

    def to_metadata(self) -> TrackMetadata:
        try:
            return TrackMetadata(title=self.title, artist=self.artist, album=self.album, genre=self.genre, year=self.year)
        except ValidationError:
            return TrackMetadata(title=self.title, artist=self.artist, album=self.album, genre=self.genre)


def _phrase(text: str) -> str:
    """Quote text as a Lucene phrase."""
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _artist_credit(credits: list[dict[str, Any]]) -> str:
    return "".join(
        (c.get("name") or c.get("artist", {}).get("name", "")) + c.get("joinphrase", "") for c in credits
    ).strip()


def _pick_release(releases: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Prefer the earliest official studio album over singles, compilations and bootlegs."""

    def rank(release: dict[str, Any]) -> tuple:
        group = release.get("release-group") or {}
        return (
            release.get("status") != "Official",
            group.get("primary-type") != "Album",
            bool(group.get("secondary-types")),  # e.g. Compilation, Live
            release.get("date") or "9999",
        )

    return min(releases, key=rank) if releases else None


def _year(*dates: str | None) -> str:
    for date in dates:
        if date and re.match(r"\d{4}", date):
            return date[:4]
    return ""


def parse_recording(rec: dict[str, Any]) -> MusicBrainzMatch:
    release = _pick_release(rec.get("releases") or [])
    tags = sorted(rec.get("tags") or [], key=lambda t: t.get("count", 0), reverse=True)
    length = rec.get("length")
    return MusicBrainzMatch(
        score=int(rec.get("score", 0)),
        title=rec.get("title", ""),
        artist=_artist_credit(rec.get("artist-credit") or []),
        album=(release or {}).get("title", ""),
        year=_year((release or {}).get("date"), rec.get("first-release-date")),
        genre=tags[0]["name"].title() if tags else "",
        length=length / 1000 if length else None,
        recording_id=rec.get("id", ""),
    )


class MusicBrainzClient:
    def __init__(self, contact: str = ""):
        # MusicBrainz asks every client to identify itself, ideally with contact info.
        contact = contact.strip() or "local desktop app"
        self.user_agent = f"{APP_NAME.replace(' ', '')}/{__version__} ( {contact} )"

    def _get(self, query: str, limit: int) -> list[dict[str, Any]]:
        global _last_request
        with _rate_lock:
            wait = MIN_INTERVAL - (time.monotonic() - _last_request)
            if wait > 0:
                time.sleep(wait)
            try:
                response = requests.get(
                    API_URL,
                    params={"query": query, "limit": limit, "fmt": "json"},
                    headers={"User-Agent": self.user_agent, "Accept": "application/json"},
                    timeout=TIMEOUT,
                )
            except requests.RequestException as exc:
                raise MusicBrainzError(f"Could not reach MusicBrainz: {exc}") from exc
            finally:
                _last_request = time.monotonic()
        if response.status_code == 503:
            raise MusicBrainzError("MusicBrainz is busy right now. Please try again in a moment.")
        if not response.ok:
            raise MusicBrainzError(f"MusicBrainz returned an error (HTTP {response.status_code}).")
        try:
            return response.json().get("recordings") or []
        except ValueError as exc:
            raise MusicBrainzError("MusicBrainz returned an unreadable response.") from exc

    def search(self, title: str, artist: str = "", limit: int = 10) -> list[MusicBrainzMatch]:
        """Top matches for a song, best first. Falls back to a looser search if the exact one finds nothing."""
        title, artist = title.strip(), artist.strip()
        if not title:
            raise MusicBrainzError("Enter a title to search for.")
        strict = f"recording:{_phrase(title)}" + (f" AND artist:{_phrase(artist)}" if artist else "")
        recordings = self._get(strict, limit)
        if not recordings:
            loose = " ".join(re.sub(r'[+\-&|!(){}\[\]^"~*?:\\/]', " ", f"{title} {artist}").split())
            recordings = self._get(loose, limit)
        return [parse_recording(r) for r in recordings][:limit]
