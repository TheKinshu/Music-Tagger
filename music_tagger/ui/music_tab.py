"""The Music tab: browse, search and tag downloaded mp3 files."""

from __future__ import annotations

import logging
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QSortFilterProxyModel, Qt, QTimer, Signal
from PySide6.QtGui import QStandardItem, QStandardItemModel
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from ..library import MusicFile, scan_music
from ..models import Settings, TrackMetadata
from ..tagging import CoverChange, TagUpdate, apply_tags, write_cover
from ..musicbrainz import MusicBrainzMatch
from .common import format_duration, move_to_trash, open_path, reveal_in_folder, run_in_background
from .tag_editor import TagEditorDialog

log = logging.getLogger("music_tagger.music")

SORT_ROLE = Qt.ItemDataRole.UserRole + 1
FILE_ROLE = Qt.ItemDataRole.UserRole + 2
COLUMNS = ("Title", "Artist", "Album", "Genre", "Year", "Length", "File")


class MusicTab(QWidget):
    files_moved = Signal(object)  # dict {old Path: new Path}
    library_changed = Signal(object)  # list[MusicFile]
    lookup_requested = Signal(object)  # Path

    def __init__(self, settings_provider: Callable[[], Settings], parent=None):
        super().__init__(parent)
        self._settings = settings_provider
        self._files: dict[str, MusicFile] = {}
        self._busy = False

        self.search = QLineEdit()
        self.search.setPlaceholderText("Search…")
        self.search.setClearButtonEnabled(True)
        self.search.setToolTip("Type to filter the list")
        self.search_field = QComboBox()
        self.search_field.addItem("All fields", -1)
        for col, name in enumerate(COLUMNS[:5]):
            self.search_field.addItem(name, col)
        self.search_field.setToolTip("Which field the search looks in")

        self.model = QStandardItemModel(0, len(COLUMNS), self)
        self.model.setHorizontalHeaderLabels(COLUMNS)
        self.proxy = QSortFilterProxyModel(self)
        self.proxy.setSourceModel(self.model)
        self.proxy.setSortRole(SORT_ROLE)
        self.proxy.setFilterCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self.proxy.setFilterKeyColumn(-1)
        self.search.textChanged.connect(self.proxy.setFilterFixedString)
        self.search.textChanged.connect(self._update_count)
        self.search_field.currentIndexChanged.connect(
            lambda: (self.proxy.setFilterKeyColumn(self.search_field.currentData()), self._update_count())
        )

        self.table = QTableView()
        self.table.setModel(self.proxy)
        self.table.setSortingEnabled(True)
        self.table.sortByColumn(1, Qt.SortOrder.AscendingOrder)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().hide()
        self.table.doubleClicked.connect(self.edit_selected)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setStretchLastSection(True)
        for col, width in enumerate((240, 170, 170, 100, 60, 60)):
            self.table.setColumnWidth(col, width)

        self.edit_button = QPushButton("Edit tags…")
        self.edit_button.setToolTip("Edit tags of the selected files (or double-click a row). Select several files to edit them together.")
        self.lookup_button = QPushButton("Look up on MusicBrainz…")
        self.lookup_button.setToolTip("Open the selected song in the MusicBrainz tab and search for its tags")
        self.lookup_button.clicked.connect(self.lookup_selected)
        self.open_button = QPushButton("Play")
        self.open_button.setToolTip("Open the selected file in your default music player")
        self.reveal_button = QPushButton("Show in folder")
        self.delete_button = QPushButton("Move to trash")
        self.delete_button.setToolTip("Move the selected files to the trash / recycle bin")
        self.refresh_button = QPushButton("Refresh")
        self.refresh_button.setToolTip("Re-scan the music folder")
        self.count_label = QLabel()
        self.edit_button.clicked.connect(self.edit_selected)
        self.open_button.clicked.connect(lambda: [open_path(p) for p in self._selected_paths()[:1]])
        self.reveal_button.clicked.connect(lambda: [reveal_in_folder(p) for p in self._selected_paths()[:1]])
        self.delete_button.clicked.connect(self._delete_selected)
        self.refresh_button.clicked.connect(self.refresh)

        top = QHBoxLayout()
        top.addWidget(self.search, 1)
        top.addWidget(QLabel("in"))
        top.addWidget(self.search_field)
        top.addWidget(self.refresh_button)
        buttons = QHBoxLayout()
        for button in (self.edit_button, self.lookup_button, self.open_button, self.reveal_button, self.delete_button):
            buttons.addWidget(button)
        buttons.addStretch(1)
        buttons.addWidget(self.count_label)

        layout = QVBoxLayout(self)
        layout.addLayout(top)
        layout.addWidget(self.table, 1)
        layout.addLayout(buttons)

        self.table.selectionModel().selectionChanged.connect(self._update_buttons)
        self._refresh_timer = QTimer(self, singleShot=True, interval=500)
        self._refresh_timer.timeout.connect(self.refresh)
        self._update_buttons()

    # ----- loading -------------------------------------------------------

    def schedule_refresh(self) -> None:
        """Refresh soon; several downloads finishing together cause a single scan."""
        self._refresh_timer.start()

    def refresh(self) -> None:
        music_dir = self._settings().music_dir
        self.refresh_button.setEnabled(False)
        run_in_background(lambda: scan_music(music_dir), self._populate, self._scan_failed)

    def _scan_failed(self, error: str) -> None:
        self.refresh_button.setEnabled(True)
        log.error("Could not read the music folder: %s", error)

    def _populate(self, files: list[MusicFile]) -> None:
        self.refresh_button.setEnabled(True)
        selected = set(self._selected_paths())
        self.table.setSortingEnabled(False)
        self.model.removeRows(0, self.model.rowCount())
        self._files = {str(f.path): f for f in files}
        music_dir = self._settings().music_dir
        for f in files:
            meta = f.meta
            try:
                relative = str(f.path.relative_to(music_dir))
            except ValueError:
                relative = str(f.path)
            values = (meta.title or f.path.stem, meta.artist, meta.album, meta.genre, meta.year, format_duration(f.duration), relative)
            sort_keys = (*(v.casefold() for v in values[:5]), f.duration or 0, relative.casefold())
            row = []
            for value, sort_key in zip(values, sort_keys):
                item = QStandardItem(value)
                item.setData(sort_key, SORT_ROLE)
                item.setData(str(f.path), FILE_ROLE)
                item.setToolTip(str(f.path))
                row.append(item)
            self.model.appendRow(row)
        self.table.setSortingEnabled(True)
        if selected:
            self._reselect(selected)
        self._update_count()
        self._update_buttons()
        self.library_changed.emit(files)

    def _reselect(self, paths: set[Path]) -> None:
        selection = self.table.selectionModel()
        for row in range(self.proxy.rowCount()):
            index = self.proxy.index(row, 0)
            if Path(index.data(FILE_ROLE)) in paths:
                selection.select(index, selection.SelectionFlag.Select | selection.SelectionFlag.Rows)

    def _update_count(self) -> None:
        total, shown = self.model.rowCount(), self.proxy.rowCount()
        self.count_label.setText(f"{total} songs" if shown == total else f"{shown} of {total} songs")

    def completions(self) -> dict[str, list[str]]:
        result: dict[str, list[str]] = {}
        for field in ("artist", "album", "genre"):
            values = {getattr(f.meta, field) for f in self._files.values()} - {""}
            result[field] = sorted(values, key=str.casefold)
        return result

    # ----- selection & actions -------------------------------------------

    def _selected_paths(self) -> list[Path]:
        rows = self.table.selectionModel().selectedRows()
        return [Path(index.data(FILE_ROLE)) for index in rows]

    def _update_buttons(self, *_args) -> None:
        count = len(self._selected_paths())
        self.edit_button.setEnabled(count > 0 and not self._busy)
        self.edit_button.setText(f"Edit tags ({count} files)…" if count > 1 else "Edit tags…")
        self.lookup_button.setEnabled(count == 1 and not self._busy)
        self.open_button.setEnabled(count == 1)
        self.reveal_button.setEnabled(count == 1)
        self.delete_button.setEnabled(count > 0 and not self._busy)

    def edit_selected(self) -> None:
        if self._busy:
            return
        files = [self._files[str(p)] for p in self._selected_paths() if str(p) in self._files]
        if not files:
            return
        dialog = TagEditorDialog(files, self.completions(), self, lyrics_source=self._settings().lyrics_source, genius_token=self._settings().genius_token)
        if dialog.exec() != TagEditorDialog.DialogCode.Accepted:
            return
        changes = dialog.changes()
        if changes:
            self._save(files, changes, dialog.cover_change())

    def lookup_selected(self) -> None:
        paths = self._selected_paths()
        if self._busy or len(paths) != 1 or str(paths[0]) not in self._files:
            return
        self.lookup_requested.emit(paths[0])

    def apply_match(self, file: MusicFile, match: MusicBrainzMatch) -> None:
        """Review a MusicBrainz match in the tag editor, then save it to `file`."""
        if self._busy:
            QMessageBox.information(self, "Please wait", "Tags are still being saved. Try again in a moment.")
            return
        file = self._files.get(str(file.path), file)  # use the latest tags
        # Keep the file's own value for anything MusicBrainz doesn't have (often genre).
        found = {k: v for k, v in match.to_metadata().model_dump().items() if v}
        merged = TrackMetadata(**{**file.meta.model_dump(), **found})
        dialog = TagEditorDialog(
            [file], self.completions(), self, initial=merged, source="MusicBrainz",
            lyrics_source=self._settings().lyrics_source, genius_token=self._settings().genius_token,
        )
        if dialog.exec() == TagEditorDialog.DialogCode.Accepted:
            log.info("Applying MusicBrainz match '%s' by %s to %s", match.title, match.artist, file.path.name)
            self._save([file], dialog.changes(), dialog.cover_change())

    def _save(self, files: list[MusicFile], changes: dict[str, str], cover: CoverChange | None = None) -> None:
        music_dir = self._settings().music_dir

        def work() -> tuple[list[TagUpdate], list[tuple[Path, str]]]:
            updates, errors = [], []
            for f in files:
                try:
                    meta = TrackMetadata(**{**f.meta.model_dump(), **changes})
                    if cover is not None:
                        write_cover(f.path, cover.data)
                    updates.append(apply_tags(f.path, meta, music_dir))
                except Exception as exc:
                    errors.append((f.path, str(exc)))
            return updates, errors

        self._busy = True
        self._update_buttons()
        run_in_background(work, self._on_saved, self._on_save_failed)

    def _on_save_failed(self, error: str) -> None:
        self._busy = False
        QMessageBox.warning(self, "Could not save tags", error)
        self.refresh()

    def _on_saved(self, result: tuple[list[TagUpdate], list[tuple[Path, str]]]) -> None:
        self._busy = False
        updates, errors = result
        log.info("Saved tags for %d file(s)", len(updates))
        moves = {u.old_path: u.new_path for u in updates if u.moved}
        if moves:
            self.files_moved.emit(moves)
        problems = [f"• {u.old_path.name}: not renamed or moved, {u.move_skipped}" for u in updates if u.move_skipped]
        problems += [f"• {path.name}: {error}" for path, error in errors]
        for line in problems:
            log.warning(line.removeprefix("• "))
        if problems:
            QMessageBox.warning(
                self,
                "Some files need attention",
                "The tags were saved, but:\n\n" + "\n".join(problems) if not errors
                else "Some files could not be updated:\n\n" + "\n".join(problems),
            )
        self.refresh()

    def _delete_selected(self) -> None:
        paths = self._selected_paths()
        if not paths:
            return
        answer = QMessageBox.question(
            self, "Move to trash", f"Move {len(paths)} file(s) to the trash?" if len(paths) > 1 else f"Move '{paths[0].name}' to the trash?"
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        failed = [p.name for p in paths if not move_to_trash(p)]
        if failed:
            QMessageBox.warning(self, "Could not move to trash", "\n".join(failed))
        self.refresh()
