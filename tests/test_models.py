import pytest
from pydantic import ValidationError

from music_tagger.models import MediaFormat, Settings, TrackMetadata


@pytest.mark.parametrize("title", ["AC/DC", "Beyoncé", "What's Up?", "残酷な天使のテーゼ", "강남스타일", "Ça va?! <3"])
def test_special_characters_and_languages_are_allowed(title):
    assert TrackMetadata(title=title).title == title


def test_whitespace_trimmed_and_control_chars_removed():
    meta = TrackMetadata(title="  Song\x00 ", artist="\tArtist\n")
    assert meta.title == "Song"
    assert meta.artist == "Artist"


@pytest.mark.parametrize("year", ["", "1999", 2024])
def test_valid_years(year):
    assert TrackMetadata(year=year).year == str(year)


@pytest.mark.parametrize("year", ["99", "19999", "abcd", "1999-01"])
def test_invalid_years(year):
    with pytest.raises(ValidationError):
        TrackMetadata(year=year)


def test_settings_defaults():
    settings = Settings()
    assert settings.mp3_bitrate == 160
    assert settings.video_quality == "best"
    assert settings.effective_concurrency == 1
    assert settings.default_quality_for(MediaFormat.MP3) == "160"
    assert settings.music_dir == settings.download_dir / "Music"


def test_settings_concurrency_only_when_enabled():
    assert Settings(multithread_enabled=False, max_concurrent_downloads=4).effective_concurrency == 1
    assert Settings(multithread_enabled=True, max_concurrent_downloads=4).effective_concurrency == 4


def test_settings_reject_unknown_bitrate():
    with pytest.raises(ValidationError):
        Settings(mp3_bitrate=999)
