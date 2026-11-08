"""Finding song lyrics on Genius (https://docs.genius.com).

The API finds the song; the lyrics themselves are only on the song's web page,
so they are read from its HTML.
"""

from __future__ import annotations

from dataclasses import dataclass
from html.parser import HTMLParser
from typing import Any

import requests

from . import APP_NAME, __version__
from .lyrics import format_lyrics

SEARCH_URL = "https://api.genius.com/search"
TOKEN_HELP_URL = "https://genius.com/api-clients"
# Built-in access token, used when none is set in Settings. Temporary: remove before sharing the code.
DEFAULT_TOKEN = "EGfhcAiazFUA3SPJvv-chTOYENUOWtlXRQPeOidrmPR7mAp-iYDRj8UQF7y39HXl"
TIMEOUT = 15
# Genius blocks some non-browser clients from its web pages.
_PAGE_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36",
    "Accept-Language": "en-US,en;q=0.9",
}


class GeniusError(Exception):
    pass


@dataclass(frozen=True)
class GeniusHit:
    title: str
    artist: str
    url: str

    @property
    def label(self) -> str:
        return f"{self.title} — {self.artist}" if self.artist else self.title


class _LyricsParser(HTMLParser):
    """Collects the text of every <div data-lyrics-container="true">, turning <br> into newlines.

    Parts marked data-exclude-from-selection (the "N Contributors … Lyrics" header,
    "Read More" blurbs) are skipped.
    """

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.containers: list[list[str]] = []
        self._depth = 0  # <div> nesting inside the current lyrics container; 0 = outside
        self._skip_depth = 0  # <div> nesting inside an excluded part; 0 = not skipping

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = dict(attrs)
        if not self._depth:
            if tag == "div" and attributes.get("data-lyrics-container") == "true":
                self._depth = 1
                self.containers.append([])
            return
        if tag == "div":
            self._depth += 1
            if self._skip_depth:
                self._skip_depth += 1
            elif attributes.get("data-exclude-from-selection") == "true":
                self._skip_depth = 1
        elif tag == "br" and not self._skip_depth:
            self.containers[-1].append("\n")

    def handle_endtag(self, tag: str) -> None:
        if self._depth and tag == "div":
            self._depth -= 1
            if self._skip_depth:
                self._skip_depth -= 1

    def handle_data(self, data: str) -> None:
        if self._depth and not self._skip_depth:
            self.containers[-1].append(data)


def parse_lyrics_page(html: str) -> str:
    """The lyrics from a Genius song page, formatted; empty if the page has none."""
    parser = _LyricsParser()
    parser.feed(html)
    parser.close()
    # The lyrics are split into several containers around ads; each ends at a line break.
    return format_lyrics("\n".join("".join(parts) for parts in parser.containers))


def parse_search(data: dict[str, Any]) -> list[GeniusHit]:
    hits = []
    for hit in (data.get("response") or {}).get("hits") or []:
        song = hit.get("result") or {}
        if hit.get("type") != "song" or not song.get("url"):
            continue
        artist = song.get("artist_names") or (song.get("primary_artist") or {}).get("name", "")
        hits.append(GeniusHit(title=song.get("title", ""), artist=artist, url=song["url"]))
    return hits


class GeniusClient:
    def __init__(self, token: str = ""):
        self.token = token.strip() or DEFAULT_TOKEN
        if not self.token:
            raise GeniusError(
                f"A Genius access token is needed to find lyrics. Create one (free) at {TOKEN_HELP_URL}, "
                "then paste it in Settings."
            )

    def search(self, title: str, artist: str = "") -> list[GeniusHit]:
        query = f"{title.strip()} {artist.strip()}".strip()
        if not query:
            raise GeniusError("Enter a title to search for.")
        try:
            response = requests.get(
                SEARCH_URL,
                params={"q": query},
                headers={
                    "Authorization": f"Bearer {self.token}",
                    "User-Agent": f"{APP_NAME.replace(' ', '')}/{__version__}",
                    "Accept": "application/json",
                },
                timeout=TIMEOUT,
            )
        except requests.RequestException as exc:
            raise GeniusError(f"Could not reach Genius: {exc}") from exc
        if response.status_code == 401:
            raise GeniusError("Genius did not accept the access token. Check it in Settings.")
        if not response.ok:
            raise GeniusError(f"Genius returned an error (HTTP {response.status_code}).")
        try:
            return parse_search(response.json())
        except ValueError as exc:
            raise GeniusError("Genius returned an unreadable response.") from exc

    def lyrics(self, url: str) -> str:
        try:
            response = requests.get(url, headers=_PAGE_HEADERS, timeout=TIMEOUT)
        except requests.RequestException as exc:
            raise GeniusError(f"Could not reach Genius: {exc}") from exc
        if not response.ok:
            raise GeniusError(f"Genius returned an error (HTTP {response.status_code}) for the lyrics page.")
        text = parse_lyrics_page(response.text)
        if not text:
            raise GeniusError("No lyrics found on that Genius page (it may be an instrumental or not transcribed yet).")
        return text
