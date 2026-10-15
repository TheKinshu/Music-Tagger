"""The History tab: every link downloaded (or attempted), with re-download."""

from __future__ import annotations

from PySide6.QtCore import QSortFilterProxyModel, Qt, Signal
from PySide6.QtGui import QColor, QGuiApplication, QStandardItem, QStandardItemModel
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

from ..models import HistoryEntry, HistoryStatus
from ..storage import HistoryStore
from .download_tab import quality_label

SORT_ROLE = Qt.ItemDataRole.UserRole + 1
INDEX_ROLE = Qt.ItemDataRole.UserRole + 2
COLUMNS = ("Date", "Title", "Format", "Status", "URL", "File / error")


class HistoryTab(QWidget):
    redownload_requested = Signal(object)  # list[HistoryEntry]

    def __init__(self, history: HistoryStore, parent=None):
        super().__init__(parent)
        self.history = history
        self._entries: list[HistoryEntry] = []

        self.search = QLineEdit()
        self.search.setPlaceholderText("Search history…")
        self.search.setClearButtonEnabled(True)

        self.model = QStandardItemModel(0, len(COLUMNS), self)
        self.model.setHorizontalHeaderLabels(COLUMNS)
        self.proxy = QSortFilterProxyModel(self)
        self.proxy.setSourceModel(self.model)
        self.proxy.setSortRole(SORT_ROLE)
        self.proxy.setFilterCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self.proxy.setFilterKeyColumn(-1)
        self.search.textChanged.connect(self.proxy.setFilterFixedString)

        self.table = QTableView()
        self.table.setModel(self.proxy)
        self.table.setSortingEnabled(True)
        self.table.sortByColumn(0, Qt.SortOrder.DescendingOrder)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().hide()
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setStretchLastSection(True)
        for col, width in enumerate((130, 260, 120, 70, 260)):
            self.table.setColumnWidth(col, width)

        self.redownload_button = QPushButton("Re-download")
        self.redownload_button.setToolTip("Download the selected links again, even if they were downloaded before")
        self.copy_button = QPushButton("Copy link")
        self.remove_button = QPushButton("Remove from history")
        self.clear_button = QPushButton("Clear history")
        self.redownload_button.clicked.connect(self._redownload)
        self.copy_button.clicked.connect(self._copy)
        self.remove_button.clicked.connect(self._remove)
        self.clear_button.clicked.connect(self._clear)
        self._download_enabled = True

        buttons = QHBoxLayout()
        for button in (self.redownload_button, self.copy_button, self.remove_button):
            buttons.addWidget(button)
        buttons.addStretch(1)
        buttons.addWidget(self.clear_button)

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Every link you have downloaded. Removing an entry here does not delete the file."))
        layout.addWidget(self.search)
        layout.addWidget(self.table, 1)
        layout.addLayout(buttons)

        self.table.selectionModel().selectionChanged.connect(self._update_buttons)
        self.refresh()

    def set_download_enabled(self, enabled: bool) -> None:
        self._download_enabled = enabled
        self._update_buttons()

    def refresh(self) -> None:
        self._entries = self.history.entries()
        self.table.setSortingEnabled(False)
        self.model.removeRows(0, self.model.rowCount())
        for i, entry in enumerate(self._entries):
            failed = entry.status is HistoryStatus.FAILED
            cells = (
                (entry.downloaded_at.strftime("%Y-%m-%d %H:%M"), entry.downloaded_at.timestamp()),
                (entry.title, entry.title.casefold()),
                (f"{entry.format.value.upper()} · {quality_label(entry.format, entry.quality)}", entry.format.value),
                ("Failed" if failed else "Done", entry.status.value),
                (entry.url, entry.url),
                (entry.error if failed else entry.file_path, entry.error if failed else entry.file_path),
            )
            row = []
            for text, sort_key in cells:
                item = QStandardItem(text)
                item.setData(sort_key, SORT_ROLE)
                item.setData(i, INDEX_ROLE)
                item.setToolTip(text)
                row.append(item)
            if failed:
                row[3].setForeground(QColor("#d9534f"))
            self.model.appendRow(row)
        self.table.setSortingEnabled(True)
        self._update_buttons()

    def _selected(self) -> list[HistoryEntry]:
        return [self._entries[i.data(INDEX_ROLE)] for i in self.table.selectionModel().selectedRows()]

    def _update_buttons(self, *_args) -> None:
        count = len(self._selected())
        self.redownload_button.setEnabled(count > 0 and self._download_enabled)
        self.redownload_button.setToolTip(
            "Download the selected links again, even if they were downloaded before"
            if self._download_enabled else "Downloading is disabled until FFmpeg is installed"
        )
        self.copy_button.setEnabled(count > 0)
        self.remove_button.setEnabled(count > 0)
        self.clear_button.setEnabled(bool(self._entries))

    def _redownload(self) -> None:
        entries = self._selected()
        if entries:
            self.redownload_requested.emit(entries)

    def _copy(self) -> None:
        QGuiApplication.clipboard().setText("\n".join(e.url for e in self._selected()))

    def _remove(self) -> None:
        entries = self._selected()
        if entries:
            self.history.remove({e.key for e in entries})
            self.refresh()

    def _clear(self) -> None:
        if QMessageBox.question(self, "Clear history", "Remove all entries from the download history?\nYour files are not deleted.") == QMessageBox.StandardButton.Yes:
            self.history.clear()
            self.refresh()
