"""Finding song lyrics on AZLyrics (https://www.azlyrics.com).

AZLyrics has no API, so the song page URL is built from the artist and title and
the lyrics are read from its HTML. AZLyrics may block automated requests (it can
answer with a captcha page); that is reported as an error so another source can be tried.
"""

from __future__ import annotations

import html
import re
import unicodedata

import requests

from .lyrics import format_lyrics

BASE_URL = "https://www.azlyrics.com/lyrics"
TIMEOUT = 15
_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36",
    "Accept-Language": "en-US,en;q=0.9",
}
_LYRICS_DIV = re.compile(
    r"<!--\s*Usage of azlyrics\.com content.*?-->(.*?)</div>", re.DOTALL | re.IGNORECASE
)


class AZLyricsError(Exception):
    pass


def _slug(text: str) -> str:
    """AZLyrics URL part: lowercase letters and digits only (accents removed)."""
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]", "", text.lower())


def build_url(title: str, artist: str) -> str:
    artist_part = _slug(re.sub(r"^\s*the\s+", "", artist, flags=re.IGNORECASE))
    # Drop "(feat. X)" / "[Official Video]" style suffixes, which are not in AZLyrics titles.
    title_part = _slug(re.sub(r"[\(\[].*?[\)\]]", "", title))
    if not artist_part or not title_part:
        raise AZLyricsError("AZLyrics needs both a title and an artist.")
    return f"{BASE_URL}/{artist_part}/{title_part}.html"


def parse_lyrics_page(page: str) -> str:
    """The lyrics from an AZLyrics song page, formatted; empty if the page has none."""
    match = _LYRICS_DIV.search(page)
    if not match:
        return ""
    # Pages put a real newline after each <br>; only the <br> is a line break.
    body = re.sub(r"<br\s*/?>", "\n", match.group(1).replace("\r", "").replace("\n", ""), flags=re.IGNORECASE)
    body = re.sub(r"<[^>]+>", "", body)  # e.g. <i>…</i> around backing vocals
    return format_lyrics(html.unescape(body))


def find_lyrics(title: str, artist: str) -> str:
    url = build_url(title, artist)
    try:
        response = requests.get(url, headers=_HEADERS, timeout=TIMEOUT)
    except requests.RequestException as exc:
        raise AZLyricsError(f"Could not reach AZLyrics: {exc}") from exc
    if response.status_code == 404:
        raise AZLyricsError("AZLyrics has no page for this title and artist.")
    if not response.ok:
        raise AZLyricsError(f"AZLyrics returned an error (HTTP {response.status_code}).")
    text = parse_lyrics_page(response.text)
    if not text:
        raise AZLyricsError("No lyrics found on the AZLyrics page (it may have blocked the request).")
    return text
