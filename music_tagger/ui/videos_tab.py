"""The Videos tab: downloaded mp4 files, kept separate from the music library."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QSortFilterProxyModel, Qt, QTimer
from PySide6.QtGui import QStandardItem, QStandardItemModel
from PySide6.QtWidgets import (
    QAbstractItemView,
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

from ..library import VideoFile, scan_videos
from ..models import Settings
from .common import format_size, move_to_trash, open_path, reveal_in_folder, run_in_background

SORT_ROLE = Qt.ItemDataRole.UserRole + 1
FILE_ROLE = Qt.ItemDataRole.UserRole + 2
COLUMNS = ("Name", "Size", "Downloaded")


class VideosTab(QWidget):
    def __init__(self, settings_provider: Callable[[], Settings], parent=None):
        super().__init__(parent)
        self._settings = settings_provider

        self.search = QLineEdit()
        self.search.setPlaceholderText("Search videos…")
        self.search.setClearButtonEnabled(True)
        self.refresh_button = QPushButton("Refresh")
        self.refresh_button.setToolTip("Re-scan the videos folder")
        self.refresh_button.clicked.connect(self.refresh)

        self.model = QStandardItemModel(0, len(COLUMNS), self)
        self.model.setHorizontalHeaderLabels(COLUMNS)
        self.proxy = QSortFilterProxyModel(self)
        self.proxy.setSourceModel(self.model)
        self.proxy.setSortRole(SORT_ROLE)
        self.proxy.setFilterCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self.proxy.setFilterKeyColumn(0)
        self.search.textChanged.connect(self.proxy.setFilterFixedString)
        self.search.textChanged.connect(self._update_count)

        self.table = QTableView()
        self.table.setModel(self.proxy)
        self.table.setSortingEnabled(True)
        self.table.sortByColumn(2, Qt.SortOrder.DescendingOrder)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().hide()
        self.table.doubleClicked.connect(lambda: [open_path(p) for p in self._selected_paths()[:1]])
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.setColumnWidth(1, 100)
        self.table.setColumnWidth(2, 160)

        self.open_button = QPushButton("Play")
        self.open_button.setToolTip("Open the selected video in your default video player (or double-click)")
        self.reveal_button = QPushButton("Show in folder")
        self.delete_button = QPushButton("Move to trash")
        self.count_label = QLabel()
        self.open_button.clicked.connect(lambda: [open_path(p) for p in self._selected_paths()[:1]])
        self.reveal_button.clicked.connect(lambda: [reveal_in_folder(p) for p in self._selected_paths()[:1]])
        self.delete_button.clicked.connect(self._delete_selected)

        top = QHBoxLayout()
        top.addWidget(self.search, 1)
        top.addWidget(self.refresh_button)
        buttons = QHBoxLayout()
        for button in (self.open_button, self.reveal_button, self.delete_button):
            buttons.addWidget(button)
        buttons.addStretch(1)
        buttons.addWidget(self.count_label)

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Videos (MP4) are kept separately from your music and are not tagged."))
        layout.addLayout(top)
        layout.addWidget(self.table, 1)
        layout.addLayout(buttons)

        self.table.selectionModel().selectionChanged.connect(self._update_buttons)
        self._refresh_timer = QTimer(self, singleShot=True, interval=500)
        self._refresh_timer.timeout.connect(self.refresh)
        self._update_buttons()

    def schedule_refresh(self) -> None:
        self._refresh_timer.start()

    def refresh(self) -> None:
        videos_dir = self._settings().videos_dir
        self.refresh_button.setEnabled(False)
        run_in_background(lambda: scan_videos(videos_dir), self._populate, lambda _e: self.refresh_button.setEnabled(True))

    def _populate(self, videos: list[VideoFile]) -> None:
        self.refresh_button.setEnabled(True)
        self.table.setSortingEnabled(False)
        self.model.removeRows(0, self.model.rowCount())
        for video in videos:
            cells = (
                (video.path.stem, video.path.stem.casefold()),
                (format_size(video.size), video.size),
                (video.modified.strftime("%Y-%m-%d %H:%M"), video.modified.timestamp()),
            )
            row = []
            for text, sort_key in cells:
                item = QStandardItem(text)
                item.setData(sort_key, SORT_ROLE)
                item.setData(str(video.path), FILE_ROLE)
                item.setToolTip(str(video.path))
                row.append(item)
            self.model.appendRow(row)
        self.table.setSortingEnabled(True)
        self._update_count()
        self._update_buttons()

    def _update_count(self) -> None:
        total, shown = self.model.rowCount(), self.proxy.rowCount()
        self.count_label.setText(f"{total} videos" if shown == total else f"{shown} of {total} videos")

    def _selected_paths(self) -> list[Path]:
        return [Path(i.data(FILE_ROLE)) for i in self.table.selectionModel().selectedRows()]

    def _update_buttons(self, *_args) -> None:
        count = len(self._selected_paths())
        self.open_button.setEnabled(count == 1)
        self.reveal_button.setEnabled(count == 1)
        self.delete_button.setEnabled(count > 0)

    def _delete_selected(self) -> None:
        paths = self._selected_paths()
        if not paths:
            return
        if QMessageBox.question(self, "Move to trash", f"Move {len(paths)} video(s) to the trash?") != QMessageBox.StandardButton.Yes:
            return
        failed = [p.name for p in paths if not move_to_trash(p)]
        if failed:
            QMessageBox.warning(self, "Could not move to trash", "\n".join(failed))
        self.refresh()
