from music_tagger.genius import DEFAULT_TOKEN, GeniusClient, parse_lyrics_page, parse_search
from music_tagger.lyrics import format_lyrics
from music_tagger.models import TrackMetadata

GENIUS_LAYOUT = "[Intro]\nOh, oh\n\n[Verse 1: Artist]\nLine one\nLine two\n\n[Chorus]\nHook line\nHook line"


def test_already_formatted_lyrics_are_unchanged():
    assert format_lyrics(GENIUS_LAYOUT) == GENIUS_LAYOUT


def test_messy_lyrics_are_put_in_genius_layout():
    messy = (
        "\r\n\r\n[ Intro ]\r\n\r\nOh,   oh  \r\n[Verse 1: Artist]\r\nLine one\r\nLine two\r\n\r\n\r\n\r\n"
        "[Chorus]\r\n\r\nHook line \r\nHook​ line\r\n\r\n"
    )
    assert format_lyrics(messy) == GENIUS_LAYOUT


def test_blank_lines_inside_a_section_are_kept_once():
    assert format_lyrics("[Verse]\nA\n\n\n\nB") == "[Verse]\nA\n\nB"


def test_brackets_inside_a_line_are_not_headers():
    assert format_lyrics("A line [with a note]\nnext") == "A line [with a note]\nnext"


def test_model_formats_lyrics_and_keeps_line_breaks():
    meta = TrackMetadata(lyrics="[Chorus]\n\nHook\x00 line\n")
    assert meta.lyrics == "[Chorus]\nHook line"
    assert TrackMetadata(lyrics=None).lyrics == ""


PAGE = """
<html><body>
<div data-lyrics-container="true" class="Lyrics__Container">
  <div data-exclude-from-selection="true"><div>12 Contributors</div>Song Lyrics<div>Read More</div></div>[Intro]<br/>Oh, oh<br/><br/>[Verse 1: <a href="/artists/x">Artist</a>]<br/><a href="/annotation"><span>Line one</span></a><br>Line two &amp; more
</div>
<div class="RightSidebar">Ad</div>
<div data-lyrics-container="true" class="Lyrics__Container"><br/>[Chorus]<br/><i>Hook</i> line<br/>Hook line</div>
</body></html>
"""


def test_parse_lyrics_page():
    assert parse_lyrics_page(PAGE) == (
        "[Intro]\nOh, oh\n\n[Verse 1: Artist]\nLine one\nLine two & more\n\n[Chorus]\nHook line\nHook line"
    )


def test_parse_lyrics_page_without_lyrics():
    assert parse_lyrics_page("<html><body><div>Nothing</div></body></html>") == ""


def test_parse_search_keeps_only_songs():
    data = {
        "response": {
            "hits": [
                {"type": "song", "result": {"title": "Song", "artist_names": "A & B", "url": "https://genius.com/a-song-lyrics"}},
                {"type": "album", "result": {"title": "Album", "url": "https://genius.com/albums/x"}},
                {"type": "song", "result": {"title": "Other", "primary_artist": {"name": "C"}, "url": "https://genius.com/c-other-lyrics"}},
            ]
        }
    }
    hits = parse_search(data)
    assert [(h.title, h.artist) for h in hits] == [("Song", "A & B"), ("Other", "C")]
    assert hits[0].label == "Song — A & B"


def test_client_falls_back_to_built_in_token():
    assert GeniusClient("  ").token == DEFAULT_TOKEN
    assert GeniusClient(" mine ").token == "mine"


def test_azlyrics_url_and_page():
    from music_tagger.azlyrics import build_url, parse_lyrics_page as parse_az

    assert build_url("Yesterday (Remastered)", "The Beatles") == "https://www.azlyrics.com/lyrics/beatles/yesterday.html"
    page = "<div><!-- Usage of azlyrics.com content by any third-party lyrics provider is prohibited -->\nLine one<br>\nLine &amp; two<br><br>\n<i>Hook</i>\n</div>"
    assert parse_az(page) == "Line one\nLine & two\n\nHook"
    assert parse_az("<html>captcha</html>") == ""


def test_lyrics_source_order():
    from music_tagger.models import LyricsSource, Settings

    assert Settings().lyrics_source.providers == ["azlyrics", "genius"]
    assert LyricsSource.GENIUS_THEN_AZLYRICS.providers == ["genius", "azlyrics"]
    assert LyricsSource.GENIUS_ONLY.providers == ["genius"]
