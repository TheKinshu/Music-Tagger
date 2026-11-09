from music_tagger.filenames import MAX_NAME_BYTES, NO_ALBUM, album_dir_name, sanitize_filename, track_file_stem
from music_tagger.models import TrackMetadata


def test_illegal_characters_replaced():
    assert sanitize_filename('AC/DC: "Back" <in> Black?*|\\') == "AC_DC_ _Back_ _in_ Black____"


def test_unicode_kept():
    assert sanitize_filename("Beyoncé – 残酷な天使のテーゼ") == "Beyoncé – 残酷な天使のテーゼ"


def test_leading_trailing_dots_and_empty():
    assert sanitize_filename("  ..hidden.  ") == "hidden"
    assert sanitize_filename("...") == "Untitled"


def test_windows_reserved_names():
    assert sanitize_filename("CON") == "CON_"
    assert sanitize_filename("nul.txt") == "nul.txt_"


def test_long_names_truncated_on_character_boundary():
    name = sanitize_filename("あ" * 200)
    assert len(name.encode("utf-8")) <= MAX_NAME_BYTES
    assert set(name) == {"あ"}


def test_album_dir_name():
    assert album_dir_name("") == NO_ALBUM
    assert album_dir_name("   ") == NO_ALBUM
    assert album_dir_name("AC/DC Live") == "AC_DC Live"


def test_track_file_stem():
    assert track_file_stem(TrackMetadata(artist="Queen", title="Bohemian Rhapsody")) == "Bohemian Rhapsody - Queen"
    assert track_file_stem(TrackMetadata(title="Only Title")) == "Only Title"
    assert track_file_stem(TrackMetadata()) == "Untitled"
