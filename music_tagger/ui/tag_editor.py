"""Dialog for editing tags of one or several mp3 files."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QCompleter,
    QDialog,
    QDialogButtonBox,
    QGridLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QVBoxLayout,
)
from pydantic import ValidationError

from ..library import MusicFile
from ..models import TrackMetadata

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
COMMON_GENRES = (
    "Pop", "Rock", "Hip-Hop", "R&B", "Electronic", "Dance", "Jazz", "Classical", "Country", "Folk",
    "Indie", "Metal", "Punk", "Blues", "Soul", "Reggae", "Latin", "K-Pop", "J-Pop", "Soundtrack",
)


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
    ):
        """`initial` pre-fills the fields (single file) instead of the file's tags, e.g. from MusicBrainz."""
        super().__init__(parent)
        self.files = files
        self.multi = len(files) > 1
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
        note = QLabel("Changing the album moves the file into that album's folder.")
        note.setStyleSheet("color: gray;")

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(intro)
        layout.addLayout(grid)
        layout.addWidget(note)
        layout.addWidget(buttons)

    def changes(self) -> dict[str, str]:
        """The fields to write, as typed (validated in accept())."""
        return {
            field: edit.text()
            for field, edit in self.edits.items()
            if not self.multi or self.checks[field].isChecked()
        }

    def accept(self) -> None:
        try:
            TrackMetadata(**self.changes())
        except ValidationError as exc:
            QMessageBox.warning(self, "Invalid tags", validation_message(exc))
            return
        super().accept()
