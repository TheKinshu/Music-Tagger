"""The MusicBrainz tab: pick a song, search MusicBrainz, browse the top 10 matches and apply one."""

from __future__ import annotations

import html
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QSortFilterProxyModel, Qt, Signal
from PySide6.QtGui import QStandardItem, QStandardItemModel
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QSplitter,
    QTableView,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..library import MusicFile
from ..models import Settings
from ..musicbrainz import MusicBrainzClient, MusicBrainzMatch
from .common import format_duration, run_in_background

COLUMNS = ("Match", "Title", "Artist", "Album", "Year", "Length", "Genre")
SONG_COLUMNS = ("Title", "Artist", "Album", "Length")
RESULT_LIMIT = 10
SORT_ROLE = Qt.ItemDataRole.UserRole + 1
FILE_ROLE = Qt.ItemDataRole.UserRole + 2


def _song_label(file: MusicFile) -> str:
    meta = file.meta
    label = meta.title or file.path.stem
    if meta.artist:
        label += f" — {meta.artist}"
    return label


class MusicBrainzTab(QWidget):
    apply_requested = Signal(object, object)  # MusicFile, MusicBrainzMatch

    def __init__(self, settings_provider: Callable[[], Settings], parent=None):
        super().__init__(parent)
        self._settings = settings_provider
        self._files: dict[str, MusicFile] = {}
        self._current: Path | None = None
        self.matches: list[MusicBrainzMatch] = []
        self._search_id = 0

        # Songs in the library; double-click one to choose it
        self.song_filter = QLineEdit()
        self.song_filter.setPlaceholderText("Filter your songs…")
        self.song_filter.setClearButtonEnabled(True)
        self.song_model = QStandardItemModel(0, len(SONG_COLUMNS), self)
        self.song_model.setHorizontalHeaderLabels(SONG_COLUMNS)
        self.song_proxy = QSortFilterProxyModel(self)
        self.song_proxy.setSourceModel(self.song_model)
        self.song_proxy.setSortRole(SORT_ROLE)
        self.song_proxy.setFilterCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self.song_proxy.setFilterKeyColumn(-1)
        self.song_filter.textChanged.connect(self.song_proxy.setFilterFixedString)
        self.song_view = QTableView()
        self.song_view.setModel(self.song_proxy)
        self.song_view.setToolTip("Double-click a song to choose it and search MusicBrainz for it")
        self.song_view.setSortingEnabled(True)
        self.song_view.sortByColumn(0, Qt.SortOrder.AscendingOrder)
        self.song_view.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.song_view.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.song_view.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.song_view.setAlternatingRowColors(True)
        self.song_view.verticalHeader().hide()
        song_header = self.song_view.horizontalHeader()
        song_header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        song_header.setStretchLastSection(True)
        for col, width in enumerate((260, 200, 220)):
            self.song_view.setColumnWidth(col, width)
        self.song_view.doubleClicked.connect(self._on_song_double_clicked)

        self.chosen_label = QLabel()
        self.chosen_label.setWordWrap(True)
        self.current_tags = QLabel()
        self.current_tags.setStyleSheet("color: gray;")
        self.current_tags.setWordWrap(True)
        self.current_tags.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

        # Query
        self.title_edit = QLineEdit()
        self.artist_edit = QLineEdit()
        self.title_edit.setPlaceholderText("Title")
        self.artist_edit.setPlaceholderText("Artist (optional)")
        self.title_edit.setClearButtonEnabled(True)
        self.artist_edit.setClearButtonEnabled(True)
        self.query_button = QPushButton("Query")
        self.query_button.setToolTip(f"Search MusicBrainz and show the top {RESULT_LIMIT} matches")
        self.query_button.clicked.connect(self.query)
        self.title_edit.returnPressed.connect(self.query)
        self.artist_edit.returnPressed.connect(self.query)

        query_row = QHBoxLayout()
        query_row.addWidget(QLabel("Title:"))
        query_row.addWidget(self.title_edit, 2)
        query_row.addWidget(QLabel("Artist:"))
        query_row.addWidget(self.artist_edit, 1)
        query_row.addWidget(self.query_button)

        # Results
        self.status = QLabel("Double-click a song above, or type a title and artist and click Query.")
        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(COLUMNS)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().hide()
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        for col, width in enumerate((60, 240, 180, 240, 60, 60)):
            self.table.setColumnWidth(col, width)
        header.setStretchLastSection(True)
        self.table.itemSelectionChanged.connect(self._update_buttons)
        self.table.doubleClicked.connect(self.apply_selected)

        self.apply_button = QPushButton("Apply to song…")
        self.apply_button.setToolTip(
            "Use the selected result's tags for the chosen song (or double-click a result). "
            "You can review them before they are saved."
        )
        self.apply_button.clicked.connect(self.apply_selected)
        hint = QLabel("Fields MusicBrainz doesn't have keep the song's current value.")
        hint.setStyleSheet("color: gray;")
        bottom = QHBoxLayout()
        bottom.addWidget(hint, 1)
        bottom.addWidget(self.apply_button)

        songs = QWidget()
        songs_layout = QVBoxLayout(songs)
        songs_layout.setContentsMargins(0, 0, 0, 0)
        songs_layout.addWidget(QLabel("Your songs — double-click one to look it up:"))
        songs_layout.addWidget(self.song_filter)
        songs_layout.addWidget(self.song_view, 1)

        results = QWidget()
        results_layout = QVBoxLayout(results)
        results_layout.setContentsMargins(0, 0, 0, 0)
        results_layout.addWidget(self.chosen_label)
        results_layout.addWidget(self.current_tags)
        results_layout.addLayout(query_row)
        results_layout.addWidget(self.status)
        results_layout.addWidget(self.table, 1)
        results_layout.addLayout(bottom)

        splitter = QSplitter(Qt.Orientation.Vertical)
        splitter.setChildrenCollapsible(False)
        splitter.addWidget(songs)
        splitter.addWidget(results)
        splitter.setSizes([260, 420])

        layout = QVBoxLayout(self)
        layout.addWidget(splitter)

        self._update_current_tags()
        self._update_buttons()

    # ----- library -------------------------------------------------------

    def set_library(self, files: list[MusicFile]) -> None:
        """Called whenever the Music tab re-scans; keeps the chosen song if it still exists."""
        self._files = {str(f.path): f for f in files}
        if self._current is not None and str(self._current) not in self._files:
            self._current = None
        self.song_view.setSortingEnabled(False)
        self.song_model.removeRows(0, self.song_model.rowCount())
        for f in files:
            meta = f.meta
            values = (meta.title or f.path.stem, meta.artist, meta.album, format_duration(f.duration))
            sort_keys = (*(v.casefold() for v in values[:3]), f.duration or 0)
            row = []
            for value, sort_key in zip(values, sort_keys):
                item = QStandardItem(value)
                item.setData(sort_key, SORT_ROLE)
                item.setData(str(f.path), FILE_ROLE)
                item.setToolTip(str(f.path))
                row.append(item)
            self.song_model.appendRow(row)
        self.song_view.setSortingEnabled(True)
        self._mark_chosen()
        self._update_current_tags()
        self._update_buttons()

    def update_paths(self, moves: dict[Path, Path]) -> None:
        """Follow the chosen song when saving a new album moves it to another folder."""
        if self._current in moves:
            self._current = moves[self._current]

    def select_file(self, path: Path, query: bool = True) -> None:
        """Choose `path` (resetting the query fields from its tags) and optionally search for it."""
        file = self._files.get(str(path))
        if file is None:
            return
        self._current = file.path
        self.title_edit.setText(file.meta.title or file.path.stem)
        self.artist_edit.setText(file.meta.artist)
        self._mark_chosen()
        self._update_current_tags()
        self._update_buttons()
        if query:
            self.query()

    def current_file(self) -> MusicFile | None:
        return self._files.get(str(self._current)) if self._current else None

    def _on_song_double_clicked(self, index) -> None:
        self.select_file(Path(index.data(FILE_ROLE)), query=True)

    def _mark_chosen(self) -> None:
        """Show the chosen song in bold and select it in the list."""
        chosen = str(self._current) if self._current else None
        for row in range(self.song_model.rowCount()):
            is_chosen = self.song_model.item(row, 0).data(FILE_ROLE) == chosen
            for col in range(self.song_model.columnCount()):
                item = self.song_model.item(row, col)
                font = item.font()
                if font.bold() != is_chosen:
                    font.setBold(is_chosen)
                    item.setFont(font)
            if is_chosen:
                index = self.song_proxy.mapFromSource(self.song_model.index(row, 0))
                if index.isValid():
                    self.song_view.selectRow(index.row())
                    self.song_view.scrollTo(index)

    def _update_current_tags(self) -> None:
        file = self.current_file()
        if file is None:
            self.chosen_label.setText("<b>No song chosen</b>")
            self.current_tags.setText("You can still query, but double-click a song above to apply a result to it.")
            return
        self.chosen_label.setText(f"<b>Chosen song:</b> {html.escape(_song_label(file))}")
        meta = file.meta
        parts = [
            f"Album: {meta.album or '—'}",
            f"Year: {meta.year or '—'}",
            f"Genre: {meta.genre or '—'}",
            f"Length: {format_duration(file.duration) or '—'}",
        ]
        self.current_tags.setText("Current tags · " + "  ·  ".join(parts))

    # ----- query ---------------------------------------------------------

    def query(self) -> None:
        title, artist = self.title_edit.text(), self.artist_edit.text()
        if not title.strip():
            self.status.setText("Enter a title to search for.")
            return
        self._search_id += 1
        search_id = self._search_id
        client = MusicBrainzClient(self._settings().musicbrainz_contact)
        self.query_button.setEnabled(False)
        self.status.setText("Searching MusicBrainz…")
        run_in_background(
            lambda: client.search(title, artist, limit=RESULT_LIMIT),
            lambda matches: self._show(search_id, matches),
            lambda error: self._failed(search_id, error),
        )

    def _show(self, search_id: int, matches: list[MusicBrainzMatch]) -> None:
        if search_id != self._search_id:
            return  # an older search finished after a newer one started
        self.query_button.setEnabled(True)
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
            file = self.current_file()
            length = format_duration(file.duration) if file else ""
            self.status.setText(
                f"Top {len(matches)} matches" + (f" (your song is {length} long)" if length else "") + ":"
            )
            self.table.selectRow(0)
        else:
            self.status.setText("No matches found. Try a shorter title or remove the artist.")
        self._update_buttons()

    def _failed(self, search_id: int, error: str) -> None:
        if search_id != self._search_id:
            return
        self.query_button.setEnabled(True)
        self.status.setText(f"<span style='color:#d9534f'>{error}</span>")

    # ----- apply ---------------------------------------------------------

    def selected_match(self) -> MusicBrainzMatch | None:
        rows = self.table.selectionModel().selectedRows()
        if not rows or rows[0].row() >= len(self.matches):
            return None
        return self.matches[rows[0].row()]

    def _update_buttons(self) -> None:
        self.apply_button.setEnabled(self.selected_match() is not None and self.current_file() is not None)

    def apply_selected(self) -> None:
        file, match = self.current_file(), self.selected_match()
        if file is not None and match is not None:
            self.apply_requested.emit(file, match)
