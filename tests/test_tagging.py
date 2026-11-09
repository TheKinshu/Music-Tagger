import pytest
import shutil
from pathlib import Path

from music_tagger.filenames import NO_ALBUM
from music_tagger.library import scan_music
from music_tagger.models import TrackMetadata
from music_tagger.tagging import apply_tags, read_tags, write_tags


def _place(mp3_file: Path, music_dir: Path, album: str, name: str = "song.mp3") -> Path:
    folder = music_dir / album
    folder.mkdir(parents=True, exist_ok=True)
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
    assert update.new_path == music / "Greatest_Hits" / "Song.mp3"
    assert update.new_path.exists()
    assert not (music / NO_ALBUM).exists(), "empty old album folder is removed"
    assert read_tags(update.new_path).album == "Greatest/Hits"


def test_clearing_album_moves_to_no_album(mp3_file, tmp_path):
    music = tmp_path / "Music"
    song = _place(mp3_file, music, "Old")
    update = apply_tags(song, TrackMetadata(title="Song"), music)
    assert update.new_path == music / NO_ALBUM / "Song.mp3"


def test_same_album_does_not_move(mp3_file, tmp_path):
    music = tmp_path / "Music"
    song = _place(mp3_file, music, "Album")
    update = apply_tags(song, TrackMetadata(title="song", album="Album"), music)
    assert not update.moved and update.new_path == song


def test_move_skipped_when_name_taken(mp3_file, tmp_path):
    music = tmp_path / "Music"
    song = _place(mp3_file, music, "A")
    _place(mp3_file, music, "B", name="Song.mp3")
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


PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 20


def test_cover_roundtrip_survives_tag_edits_and_can_be_removed(mp3_file):
    from music_tagger.models import TrackMetadata
    from music_tagger.tagging import read_cover, write_cover, write_tags

    assert read_cover(mp3_file) is None
    write_cover(mp3_file, PNG)
    write_tags(mp3_file, TrackMetadata(title="Song"))
    assert read_cover(mp3_file) == PNG
    write_cover(mp3_file, None)
    assert read_cover(mp3_file) is None


def test_write_cover_rejects_non_images(mp3_file):
    from music_tagger.tagging import write_cover

    with pytest.raises(ValueError):
        write_cover(mp3_file, b"not an image")


def test_title_and_artist_change_renames_file(mp3_file, tmp_path):
    music = tmp_path / "Music"
    song = _place(mp3_file, music, "Album", name="old name.mp3")
    update = apply_tags(song, TrackMetadata(title="Bohemian Rhapsody", artist="Queen", album="Album"), music)
    assert update.moved
    assert update.new_path == music / "Album" / "Bohemian Rhapsody - Queen.mp3"
    assert update.new_path.exists() and not song.exists()
    assert (music / "Album").exists()


def test_rename_skipped_when_name_taken(mp3_file, tmp_path):
    music = tmp_path / "Music"
    song = _place(mp3_file, music, "Album", name="a.mp3")
    _place(mp3_file, music, "Album", name="Song - Band.mp3")
    update = apply_tags(song, TrackMetadata(title="Song", artist="Band", album="Album"), music)
    assert not update.moved and song.exists()
    assert "already exists" in update.move_skipped


def test_no_title_or_artist_keeps_file_name(mp3_file, tmp_path):
    music = tmp_path / "Music"
    song = _place(mp3_file, music, "Album", name="keep.mp3")
    update = apply_tags(song, TrackMetadata(album="Album"), music)
    assert not update.moved and update.new_path == song


def test_files_outside_music_folder_are_not_renamed(mp3_file, tmp_path):
    update = apply_tags(mp3_file, TrackMetadata(title="Song"), tmp_path / "Music")
    assert not update.moved and mp3_file.exists()
