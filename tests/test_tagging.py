import shutil
from pathlib import Path

from music_tagger.filenames import NO_ALBUM
from music_tagger.library import scan_music
from music_tagger.models import TrackMetadata
from music_tagger.tagging import apply_tags, read_tags, write_tags


def _place(mp3_file: Path, music_dir: Path, album: str, name: str = "song.mp3") -> Path:
    folder = music_dir / album
    folder.mkdir(parents=True)
    return Path(shutil.copy(mp3_file, folder / name))


def test_roundtrip_unicode(mp3_file):
    meta = TrackMetadata(title="残酷な天使のテーゼ", artist="Beyoncé, AC/DC", album="What's Up?", genre="J-Pop", year="1995")
    write_tags(mp3_file, meta)
    assert read_tags(mp3_file) == meta


def test_clearing_a_field(mp3_file):
    write_tags(mp3_file, TrackMetadata(title="A", genre="Rock"))
    write_tags(mp3_file, TrackMetadata(title="A"))
    assert read_tags(mp3_file).genre == ""


def test_album_change_moves_file(mp3_file, tmp_path):
    music = tmp_path / "Music"
    song = _place(mp3_file, music, NO_ALBUM)
    update = apply_tags(song, TrackMetadata(title="Song", album="Greatest/Hits"), music)
    assert update.moved
    assert update.new_path == music / "Greatest_Hits" / "song.mp3"
    assert update.new_path.exists()
    assert not (music / NO_ALBUM).exists(), "empty old album folder is removed"
    assert read_tags(update.new_path).album == "Greatest/Hits"


def test_clearing_album_moves_to_no_album(mp3_file, tmp_path):
    music = tmp_path / "Music"
    song = _place(mp3_file, music, "Old")
    update = apply_tags(song, TrackMetadata(title="Song"), music)
    assert update.new_path == music / NO_ALBUM / "song.mp3"


def test_same_album_does_not_move(mp3_file, tmp_path):
    music = tmp_path / "Music"
    song = _place(mp3_file, music, "Album")
    update = apply_tags(song, TrackMetadata(title="New title", album="Album"), music)
    assert not update.moved and update.new_path == song


def test_move_skipped_when_name_taken(mp3_file, tmp_path):
    music = tmp_path / "Music"
    song = _place(mp3_file, music, "A")
    _place(mp3_file, music, "B")
    update = apply_tags(song, TrackMetadata(title="Song", album="B"), music)
    assert not update.moved
    assert "already exists" in update.move_skipped
    assert song.exists()
    assert read_tags(song).album == "B", "tags are still saved"


def test_scan_music(mp3_file, tmp_path):
    music = tmp_path / "Music"
    song = _place(mp3_file, music, "Album")
    write_tags(song, TrackMetadata(title="T", album="Album"))
    (music / "Album" / "._song.mp3").write_bytes(b"")  # macOS junk file is ignored
    files = scan_music(music)
    assert [f.path for f in files] == [song]
    assert files[0].meta.title == "T"
    assert files[0].duration and files[0].duration > 0.5


def test_lyrics_roundtrip(mp3_file):
    lyrics = "[Verse 1: 아이유]\n첫 번째 줄\nSecond line\n\n[Chorus]\nHook"
    write_tags(mp3_file, TrackMetadata(title="A", lyrics=lyrics))
    assert read_tags(mp3_file).lyrics == lyrics
    write_tags(mp3_file, TrackMetadata(title="A"))
    assert read_tags(mp3_file).lyrics == ""
