from pathlib import Path

from music_tagger.models import HistoryEntry, HistoryStatus, MediaFormat, Settings
from music_tagger.storage import HistoryStore, SettingsStore


def _entry(video_id="abc", fmt=MediaFormat.MP3, status=HistoryStatus.DONE, path="") -> HistoryEntry:
    return HistoryEntry(url=f"https://youtu.be/{video_id}", video_id=video_id, title="T", format=fmt, quality="160", status=status, file_path=path)


def test_settings_roundtrip(tmp_path):
    store = SettingsStore(tmp_path / "settings.json")
    assert store.load() == Settings()
    settings = Settings(download_dir=tmp_path / "dl", multithread_enabled=True, max_concurrent_downloads=3)
    store.save(settings)
    assert store.load() == settings


def test_corrupt_settings_fall_back_to_defaults(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text("{not json")
    assert SettingsStore(path).load() == Settings()
    assert (tmp_path / "settings.json.bak").exists()


def test_history_upsert_replaces_same_video_and_format(tmp_path):
    store = HistoryStore(tmp_path / "history.json")
    store.upsert(_entry(status=HistoryStatus.FAILED))
    store.upsert(_entry(status=HistoryStatus.DONE))
    store.upsert(_entry(fmt=MediaFormat.MP4))
    entries = HistoryStore(tmp_path / "history.json").entries()  # reload from disk
    assert len(entries) == 2
    assert {e.status for e in entries} == {HistoryStatus.DONE}


def test_find_completed(tmp_path):
    store = HistoryStore(tmp_path / "history.json")
    store.upsert(_entry("a", status=HistoryStatus.FAILED))
    store.upsert(_entry("b"))
    assert store.find_completed("a", MediaFormat.MP3) is None
    assert store.find_completed("b", MediaFormat.MP3) is not None
    assert store.find_completed("b", MediaFormat.MP4) is None


def test_update_paths_after_move(tmp_path):
    store = HistoryStore(tmp_path / "history.json")
    old, new = tmp_path / "No Album" / "s.mp3", tmp_path / "Album" / "s.mp3"
    store.upsert(_entry(path=str(old)))
    store.update_paths({old: new})
    assert Path(store.entries()[0].file_path) == new


def test_remove_and_clear(tmp_path):
    store = HistoryStore(tmp_path / "history.json")
    store.upsert(_entry("a"))
    store.upsert(_entry("b"))
    store.remove({("a", MediaFormat.MP3)})
    assert [e.video_id for e in store.entries()] == ["b"]
    store.clear()
    assert store.entries() == []
