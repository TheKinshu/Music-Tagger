"""Downloader logic that doesn't need the network."""

from pathlib import Path

import pytest

from music_tagger.downloader import (
    ControlFlags,
    DownloadContext,
    DownloadRequest,
    Outcome,
    cleanup_partial_files,
    download,
    is_single_video_url,
    is_youtube_url,
    metadata_from_info,
)
from music_tagger.models import MediaFormat
from music_tagger.storage import HistoryStore


@pytest.mark.parametrize("url", [
    "https://www.youtube.com/watch?v=abc",
    "https://youtu.be/abc",
    "https://music.youtube.com/watch?v=abc",
    "https://m.youtube.com/playlist?list=PL1",
])
def test_youtube_urls(url):
    assert is_youtube_url(url)


@pytest.mark.parametrize("url", ["", "not a url", "ftp://youtube.com/x", "https://vimeo.com/1", "https://notyoutube.com/watch?v=a"])
def test_non_youtube_urls(url):
    assert not is_youtube_url(url)


def test_single_video_detection():
    assert is_single_video_url("https://www.youtube.com/watch?v=abc")
    assert is_single_video_url("https://www.youtube.com/watch?v=abc&list=PL1")
    assert is_single_video_url("https://youtu.be/abc")
    assert is_single_video_url("https://www.youtube.com/shorts/abc")
    assert not is_single_video_url("https://www.youtube.com/playlist?list=PL1")
    assert not is_single_video_url("https://www.youtube.com/@channel/videos")


def test_metadata_uses_music_fields():
    info = {"title": "Ignored (Official Video)", "track": "Song", "artist": "Artist", "album": "Album", "release_year": 2001}
    meta = metadata_from_info(info, prefill=True)
    assert (meta.title, meta.artist, meta.album, meta.year) == ("Song", "Artist", "Album", "2001")


def test_metadata_splits_artist_from_title_and_strips_noise():
    meta = metadata_from_info({"title": "Queen - Bohemian Rhapsody (Official Video Remastered)", "channel": "Queen Official"}, prefill=True)
    assert (meta.artist, meta.title) == ("Queen", "Bohemian Rhapsody")


def test_metadata_falls_back_to_topic_channel():
    meta = metadata_from_info({"title": "Song", "channel": "Some Band - Topic"}, prefill=True)
    assert meta.artist == "Some Band"


def test_metadata_prefill_off_only_title():
    meta = metadata_from_info({"title": "X", "artist": "A", "album": "B"}, prefill=False)
    assert (meta.title, meta.artist, meta.album) == ("X", "", "")


def test_cleanup_partial_files(tmp_path):
    keep = ["Song.mp3", "Other.part", "Song - Live.webm.part"]
    remove = ["Song.webm.part", "Song.f140.m4a", "Song.f137.mp4.part", "Song.webm.ytdl", "Song.temp.mp4"]
    for name in keep + remove:
        (tmp_path / name).write_bytes(b"x")
    cleanup_partial_files(tmp_path / "Song")
    assert sorted(p.name for p in tmp_path.iterdir()) == sorted(keep)


def test_invalid_video_fails_without_raising(tmp_path, monkeypatch):
    class FakeYDL:
        def __init__(self, opts): pass
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def extract_info(self, url, download): raise RuntimeError("ERROR: [youtube] xyz: Video unavailable")

    monkeypatch.setattr("music_tagger.downloader.YoutubeDL", FakeYDL)
    ctx = DownloadContext(tmp_path / "Music", tmp_path / "Videos", "", True)
    result = download(
        DownloadRequest("https://youtu.be/xyz", MediaFormat.MP3, "160"),
        ctx, HistoryStore(tmp_path / "h.json"), ControlFlags(), lambda p: None,
    )
    assert result.outcome is Outcome.FAILED
    assert result.message == "[youtube] xyz: Video unavailable"


def test_existing_file_is_skipped(tmp_path, monkeypatch):
    class FakeYDL:
        def __init__(self, opts): pass
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def extract_info(self, url, download): return {"id": "xyz", "title": "Song", "channel": "Band - Topic"}
        def process_ie_result(self, *a, **k): raise AssertionError("should not download")

    monkeypatch.setattr("music_tagger.downloader.YoutubeDL", FakeYDL)
    existing = tmp_path / "Music" / "No Album" / "Song - Band.mp3"
    existing.parent.mkdir(parents=True)
    existing.write_bytes(b"x")
    ctx = DownloadContext(tmp_path / "Music", tmp_path / "Videos", "", True)
    result = download(
        DownloadRequest("https://youtu.be/xyz", MediaFormat.MP3, "160"),
        ctx, HistoryStore(tmp_path / "h.json"), ControlFlags(), lambda p: None,
    )
    assert result.outcome is Outcome.SKIPPED
    assert result.file_path == existing


def test_thumbnail_urls_prefers_best_jpeg_and_skips_webp():
    from music_tagger.downloader import thumbnail_urls

    info = {"thumbnails": [
        {"url": "https://i.ytimg.com/vi/x/default.jpg"},
        {"url": "https://i.ytimg.com/vi_webp/x/maxres.webp"},
        {"url": "https://i.ytimg.com/vi/x/maxresdefault.jpg?sqp=1"},
        {"url": "https://i.ytimg.com/vi/x/hq720.jpg"},
    ]}
    assert thumbnail_urls(info) == [
        "https://i.ytimg.com/vi/x/hq720.jpg",
        "https://i.ytimg.com/vi/x/maxresdefault.jpg?sqp=1",
        "https://i.ytimg.com/vi/x/default.jpg",
    ]
