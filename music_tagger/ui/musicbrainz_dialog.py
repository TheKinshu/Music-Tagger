"""Dialog that searches MusicBrainz and lets the user pick one of the top matches."""

from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from ..library import MusicFile
from ..musicbrainz import MusicBrainzClient, MusicBrainzMatch
from .common import format_duration, run_in_background

COLUMNS = ("Match", "Title", "Artist", "Album", "Year", "Length", "Genre")


class MusicBrainzDialog(QDialog):
    def __init__(self, file: MusicFile, contact: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Look up on MusicBrainz — {file.path.name}")
        self.setMinimumSize(820, 440)
        self.client = MusicBrainzClient(contact)
        self.file = file
        self.matches: list[MusicBrainzMatch] = []
        self._search_id = 0

        self.title_edit = QLineEdit(file.meta.title or file.path.stem)
        self.artist_edit = QLineEdit(file.meta.artist)
        self.title_edit.setPlaceholderText("Title")
        self.artist_edit.setPlaceholderText("Artist (optional)")
        self.search_button = QPushButton("Search")
        self.search_button.setDefault(True)
        self.search_button.clicked.connect(self.search)
        self.title_edit.returnPressed.connect(self.search)
        self.artist_edit.returnPressed.connect(self.search)
        search_row = QHBoxLayout()
        search_row.addWidget(QLabel("Title:"))
        search_row.addWidget(self.title_edit, 2)
        search_row.addWidget(QLabel("Artist:"))
        search_row.addWidget(self.artist_edit, 1)
        search_row.addWidget(self.search_button)

        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(COLUMNS)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().hide()
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        for col, width in enumerate((60, 200, 160, 200, 50, 60)):
            self.table.setColumnWidth(col, width)
        header.setStretchLastSection(True)
        self.table.itemSelectionChanged.connect(self._update_buttons)
        self.table.doubleClicked.connect(self.accept)

        length = format_duration(file.duration)
        self.status = QLabel()
        hint = QLabel(
            f"Pick the match that fits your song{f' (your file is {length} long)' if length else ''}. "
            "You can review the tags before they are saved."
        )
        hint.setWordWrap(True)
        hint.setStyleSheet("color: gray;")

        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.use_button = self.buttons.addButton("Use selected", QDialogButtonBox.ButtonRole.AcceptRole)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addLayout(search_row)
        layout.addWidget(self.status)
        layout.addWidget(self.table, 1)
        layout.addWidget(hint)
        layout.addWidget(self.buttons)

        self._update_buttons()
        QTimer.singleShot(0, self.search)

    def search(self) -> None:
        title, artist = self.title_edit.text(), self.artist_edit.text()
        if not title.strip():
            self.status.setText("Enter a title to search for.")
            return
        self._search_id += 1
        search_id = self._search_id
        self.search_button.setEnabled(False)
        self.status.setText("Searching MusicBrainz…")
        run_in_background(
            lambda: self.client.search(title, artist, limit=10),
            lambda matches: self._show(search_id, matches),
            lambda error: self._failed(search_id, error),
        )

    def _show(self, search_id: int, matches: list[MusicBrainzMatch]) -> None:
        if search_id != self._search_id:
            return  # an older search finished after a newer one started
        self.search_button.setEnabled(True)
        self.matches = matches
        self.table.setRowCount(0)
        for row, match in enumerate(matches):
            self.table.insertRow(row)
            values = (f"{match.score}%", match.title, match.artist, match.album, match.year, format_duration(match.length), match.genre)
            for col, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setToolTip(value)
                if col in (0, 4, 5):
                    item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self.table.setItem(row, col, item)
        if matches:
            self.status.setText(f"Top {len(matches)} matches:")
            self.table.selectRow(0)
        else:
            self.status.setText("No matches found. Try a shorter title or remove the artist.")
        self._update_buttons()

    def _failed(self, search_id: int, error: str) -> None:
        if search_id != self._search_id:
            return
        self.search_button.setEnabled(True)
        self.status.setText(f"<span style='color:#d9534f'>{error}</span>")

    def _update_buttons(self) -> None:
        self.use_button.setEnabled(self.selected_match() is not None)

    def selected_match(self) -> MusicBrainzMatch | None:
        rows = self.table.selectionModel().selectedRows()
        if not rows or rows[0].row() >= len(self.matches):
            return None
        return self.matches[rows[0].row()]

    def accept(self) -> None:
        if self.selected_match() is not None:
            super().accept()
