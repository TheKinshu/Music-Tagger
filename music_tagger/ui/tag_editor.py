"""Dialog for editing tags of one or several mp3 files."""

from __future__ import annotations

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, Qt
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QCompleter,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
)
from pydantic import ValidationError

from ..azlyrics import find_lyrics as find_azlyrics
from ..genius import GeniusClient, GeniusHit
from ..library import MusicFile
from ..lyrics import format_lyrics
from ..models import LyricsSource, TrackMetadata
from ..tagging import CoverChange, read_cover
from .common import run_in_background

FIELDS = (
    ("title", "Title"),
    ("artist", "Artist"),
    ("album", "Album"),
    ("genre", "Genre"),
    ("year", "Year"),
)
_TOOLTIPS = {
    "title": "Song title. Any characters and languages are allowed.",
    "artist": "Performing artist. Separate several artists with commas.",
    "album": "Album name. The file is moved to a folder with this name; empty means \"No Album\".",
    "genre": "Genre, e.g. Pop, Rock, K-Pop.",
    "year": "Release year: 4 digits, e.g. 1999. Leave empty if unknown.",
}
LYRICS_TOOLTIP = (
    "Lyrics in the Genius layout: section headers such as [Verse 1: Artist] or [Chorus]\n"
    "on their own line, one blank line between sections. Tidied automatically when saved."
)
COMMON_GENRES = (
    "Pop", "Rock", "Hip-Hop", "R&B", "Electronic", "Dance", "Jazz", "Classical", "Country", "Folk",
    "Indie", "Metal", "Punk", "Blues", "Soul", "Reggae", "Latin", "K-Pop", "J-Pop", "Soundtrack",
)


COVER_MAX_SIZE = 1000  # pixels; larger images are scaled down to keep files small
COVER_PREVIEW_SIZE = 110


def image_file_to_jpeg(path: str) -> bytes:
    """Load any image Qt can read and return it as JPEG bytes, at most COVER_MAX_SIZE pixels wide/high."""
    image = QImage(path)
    if image.isNull():
        raise ValueError("That file is not an image that can be read.")
    if max(image.width(), image.height()) > COVER_MAX_SIZE:
        image = image.scaled(
            COVER_MAX_SIZE, COVER_MAX_SIZE, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
        )
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    if not image.convertToFormat(QImage.Format.Format_RGB32).save(buffer, "JPEG", 90):
        raise ValueError("The image could not be converted.")
    return bytes(data)


def validation_message(exc: ValidationError) -> str:
    lines = []
    for error in exc.errors():
        field = str(error["loc"][0]) if error["loc"] else ""
        message = error["msg"].removeprefix("Value error, ")
        lines.append(f"{field.capitalize()}: {message}" if field else message)
    return "\n".join(lines)


class TagEditorDialog(QDialog):
    """Single file: every field is saved. Several files: only ticked fields change."""

    def __init__(
        self,
        files: list[MusicFile],
        completions: dict[str, list[str]],
        parent=None,
        initial: TrackMetadata | None = None,
        source: str = "",
        genius_token: str = "",
        lyrics_source: LyricsSource = LyricsSource.AZLYRICS_THEN_GENIUS,
    ):
        """`initial` pre-fills the fields (single file) instead of the file's tags, e.g. from MusicBrainz."""
        super().__init__(parent)
        self.files = files
        self.multi = len(files) > 1
        self.genius_token = genius_token
        self.lyrics_source = lyrics_source
        self.setWindowTitle(f"Edit tags — {len(files)} files" if self.multi else f"Edit tags — {files[0].path.name}")
        self.setMinimumWidth(520)

        grid = QGridLayout()
        self.edits: dict[str, QLineEdit] = {}
        self.checks: dict[str, QCheckBox] = {}
        for row, (field, label) in enumerate(FIELDS):
            values = {getattr(initial, field)} if initial else {getattr(f.meta, field) for f in files}
            edit = QLineEdit()
            edit.setToolTip(_TOOLTIPS[field])
            if len(values) == 1:
                edit.setText(values.pop())
            else:
                edit.setPlaceholderText("(multiple values — tick the box to change)")
            words = list(completions.get(field, []))
            if field == "genre":
                words = sorted(set(words) | set(COMMON_GENRES), key=str.casefold)
            if words:
                completer = QCompleter(words, edit)
                completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
                completer.setFilterMode(Qt.MatchFlag.MatchContains)
                edit.setCompleter(completer)
            if field == "year":
                edit.setMaxLength(4)
                edit.setMaximumWidth(80)
            grid.addWidget(QLabel(f"{label}:"), row, 0)
            grid.addWidget(edit, row, 1)
            self.edits[field] = edit
            if self.multi:
                check = QCheckBox("Change")
                check.setToolTip(f"Apply this {label.lower()} to all {len(files)} files (empty clears it)")
                edit.textEdited.connect(lambda _text, c=check: c.setChecked(True))
                grid.addWidget(check, row, 2)
                self.checks[field] = check

        intro = QLabel(
            f"Editing {len(files)} files. Only ticked fields are changed." if self.multi
            else str(files[0].path) + (f"\n\nValues from {source}. Review them, then click Save." if source else "")
        )
        intro.setWordWrap(True)
        intro.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        note = QLabel("Saving renames the file to \"Title - Artist\" and moves it into the album's folder.")
        note.setStyleSheet("color: gray;")

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(intro)
        layout.addLayout(grid)
        layout.addWidget(note)
        # Lyrics differ per song, so they are only edited one file at a time.
        self.lyrics_edit: QPlainTextEdit | None = None
        self._cover_change: CoverChange | None = None
        if not self.multi:
            layout.addLayout(self._cover_section(files[0]))
            layout.addLayout(self._lyrics_section((initial or files[0].meta).lyrics), 1)
            self.resize(620, 680)
        layout.addWidget(buttons)

    # ----- cover art -------------------------------------------------------

    def _cover_section(self, file: MusicFile) -> QHBoxLayout:
        self._cover_data: bytes | None = None
        try:
            self._cover_data = read_cover(file.path)
        except Exception:
            pass
        self.cover_preview = QLabel()
        self.cover_preview.setFixedSize(COVER_PREVIEW_SIZE, COVER_PREVIEW_SIZE)
        self.cover_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.cover_preview.setStyleSheet("border: 1px solid gray; color: gray;")
        choose = QPushButton("Choose image…")
        choose.setToolTip("Use a JPEG, PNG or other image file as this song's cover art")
        choose.clicked.connect(self._choose_cover)
        self.cover_remove = QPushButton("Remove")
        self.cover_remove.clicked.connect(self._remove_cover)
        buttons = QVBoxLayout()
        buttons.addWidget(QLabel("Cover art:"))
        buttons.addWidget(choose)
        buttons.addWidget(self.cover_remove)
        buttons.addStretch(1)
        section = QHBoxLayout()
        section.addWidget(self.cover_preview)
        section.addLayout(buttons)
        section.addStretch(1)
        self._show_cover()
        return section

    def _show_cover(self) -> None:
        pixmap = QPixmap()
        if self._cover_data and pixmap.loadFromData(self._cover_data):
            self.cover_preview.setPixmap(
                pixmap.scaled(COVER_PREVIEW_SIZE, COVER_PREVIEW_SIZE, Qt.AspectRatioMode.KeepAspectRatio,
                              Qt.TransformationMode.SmoothTransformation)
            )
        else:
            self.cover_preview.setPixmap(QPixmap())
            self.cover_preview.setText("No cover")
        self.cover_remove.setEnabled(self._cover_data is not None)

    def _choose_cover(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Choose cover art", "", "Images (*.jpg *.jpeg *.png *.webp *.bmp *.gif);;All files (*)"
        )
        if not path:
            return
        try:
            data = image_file_to_jpeg(path)
        except ValueError as exc:
            QMessageBox.warning(self, "Cover art", str(exc))
            return
        self._cover_data = data
        self._cover_change = CoverChange(data)
        self._show_cover()

    def _remove_cover(self) -> None:
        self._cover_data = None
        self._cover_change = CoverChange(None)
        self._show_cover()

    def cover_change(self) -> CoverChange | None:
        """Set when the user chose or removed cover art; None means leave it as is."""
        return self._cover_change

    # ----- lyrics ----------------------------------------------------------

    def _lyrics_section(self, lyrics: str) -> QVBoxLayout:
        self.lyrics_edit = QPlainTextEdit(lyrics)
        self.lyrics_edit.setToolTip(LYRICS_TOOLTIP)
        self.lyrics_edit.setPlaceholderText("[Verse 1: Artist]\nFirst line\nSecond line\n\n[Chorus]\n…")
        self.lyrics_edit.setMinimumHeight(220)
        self.genius_button = QPushButton("Find lyrics…")
        self.genius_button.setToolTip("Search for this title and artist (sources are set in Settings) and fill in the lyrics")
        self.genius_button.clicked.connect(self._find_lyrics)
        tidy_button = QPushButton("Tidy")
        tidy_button.setToolTip("Put the lyrics in the Genius layout now (this also happens when you save)")
        tidy_button.clicked.connect(lambda: self.lyrics_edit.setPlainText(format_lyrics(self.lyrics_edit.toPlainText())))
        self.lyrics_status = QLabel()
        self.lyrics_status.setStyleSheet("color: gray;")

        header = QHBoxLayout()
        header.addWidget(QLabel("Lyrics:"))
        header.addWidget(self.lyrics_status, 1)
        header.addWidget(self.genius_button)
        header.addWidget(tidy_button)
        section = QVBoxLayout()
        section.addLayout(header)
        section.addWidget(self.lyrics_edit, 1)
        return section

    def _set_lyrics_busy(self, message: str) -> None:
        self.genius_button.setEnabled(not message)
        self.lyrics_status.setText(message)

    def _find_lyrics(self) -> None:
        self._lyrics_errors: list[str] = []
        self._try_provider(0)

    def _try_provider(self, index: int) -> None:
        """Try the configured sources in order; a source that fails passes on to the next one."""
        providers = self.lyrics_source.providers
        if index >= len(providers):
            self._set_lyrics_busy("")
            QMessageBox.warning(self, "Lyrics", "\n".join(self._lyrics_errors) or "No lyrics found.")
            return
        title, artist = self.edits["title"].text(), self.edits["artist"].text()
        if providers[index] == "azlyrics":
            self._set_lyrics_busy("Searching AZLyrics…")
            run_in_background(
                lambda: find_azlyrics(title, artist),
                lambda text: self._on_lyrics_found("AZLyrics", text),
                lambda error: self._on_provider_failed(index, error),
            )
            return
        try:
            client = GeniusClient(self.genius_token)
        except Exception as exc:
            self._on_provider_failed(index, str(exc))
            return
        self._set_lyrics_busy("Searching Genius…")
        run_in_background(
            lambda: client.search(title, artist),
            lambda hits: self._on_genius_hits(client, hits, index),
            lambda error: self._on_provider_failed(index, error),
        )

    def _on_provider_failed(self, index: int, error: str) -> None:
        if not self.isVisible():
            return
        self._lyrics_errors.append(error)
        self._try_provider(index + 1)

    def _on_genius_hits(self, client: GeniusClient, hits: list[GeniusHit], index: int) -> None:
        if not self.isVisible():
            return
        if not hits:
            self._on_provider_failed(index, "No songs found on Genius. Check the title and artist.")
            return
        hit = hits[0]
        if len(hits) > 1:
            label, ok = QInputDialog.getItem(
                self, "Choose the song", "Genius found several songs:", [h.label for h in hits], 0, False
            )
            if not ok:
                self._set_lyrics_busy("")
                return
            hit = next(h for h in hits if h.label == label)
        self._set_lyrics_busy(f"Loading lyrics for {hit.label}…")
        run_in_background(
            lambda: client.lyrics(hit.url),
            lambda text: self._on_lyrics_found("Genius", text, hit.label),
            lambda error: self._on_provider_failed(index, error),
        )

    def _on_lyrics_found(self, source: str, text: str, detail: str = "") -> None:
        if not self.isVisible():
            return
        self._set_lyrics_busy("")
        name = f"{source} ({detail})" if detail else source
        current = self.lyrics_edit.toPlainText().strip()
        if current and format_lyrics(current) != text and QMessageBox.question(
            self, "Replace lyrics?", f"Replace the current lyrics with the ones from {name}?"
        ) != QMessageBox.StandardButton.Yes:
            return
        self.lyrics_edit.setPlainText(text)
        self.lyrics_status.setText(f"From {name}")

    def changes(self) -> dict[str, str]:
        """The fields to write, as typed (validated in accept())."""
        changes = {
            field: edit.text()
            for field, edit in self.edits.items()
            if not self.multi or self.checks[field].isChecked()
        }
        if self.lyrics_edit is not None:
            changes["lyrics"] = self.lyrics_edit.toPlainText()
        return changes

    def accept(self) -> None:
        try:
            TrackMetadata(**self.changes())
        except ValidationError as exc:
            QMessageBox.warning(self, "Invalid tags", validation_message(exc))
            return
        super().accept()
