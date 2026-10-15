"""The Download tab: URL input, the download queue and the activity log."""

from __future__ import annotations

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionProgressBar,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from ..ffmpeg import INSTALL_HELP, FfmpegStatus
from ..models import MP3_BITRATES, VIDEO_QUALITIES, MediaFormat, Settings
from .common import format_speed
from .download_queue import BUSY_STATES, FINISHED_STATES, DownloadQueue, Job, JobState
from .log_panel import LogPanel

PROGRESS_ROLE = Qt.ItemDataRole.UserRole + 1

_STATE_COLORS = {
    JobState.DONE: QColor("#2e9e44"),
    JobState.FAILED: QColor("#d9534f"),
    JobState.SKIPPED: QColor("#888888"),
    JobState.CANCELLED: QColor("#888888"),
    JobState.PAUSED: QColor("#e69500"),
}


def format_eta(seconds: int | None) -> str:
    if seconds is None:
        return ""
    minutes, secs = divmod(int(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes}:{secs:02d}"


def quality_label(fmt: MediaFormat, quality: str) -> str:
    if fmt is MediaFormat.MP3:
        return f"{quality} kbps"
    return "Best available" if quality == "best" else f"{quality}p"


class QueueModel(QAbstractTableModel):
    COLUMNS = ("Title", "Format", "Status", "Progress", "Speed", "Time left", "Details")
    PROGRESS_COLUMN = 3

    def __init__(self, queue: DownloadQueue, parent=None):
        super().__init__(parent)
        self.queue = queue
        queue.job_added.connect(self._on_added)
        queue.job_changed.connect(self._on_changed)
        queue.jobs_removed.connect(self._on_reset)

    def job_at(self, row: int) -> Job:
        return self.queue.jobs[self.queue.order[row]]

    def rowCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.queue.order)

    def columnCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.COLUMNS)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return self.COLUMNS[section]
        return None

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        job = self.job_at(index.row())
        col = index.column()
        if role == Qt.ItemDataRole.DisplayRole:
            return (
                job.title,
                f"{job.fmt.value.upper()} · {quality_label(job.fmt, job.quality)}",
                job.state.value,
                "",
                format_speed(job.speed) if job.state is JobState.DOWNLOADING else "",
                format_eta(job.eta) if job.state is JobState.DOWNLOADING else "",
                job.message,
            )[col]
        if role == PROGRESS_ROLE and col == self.PROGRESS_COLUMN:
            if job.state in BUSY_STATES or job.state in (JobState.DONE, JobState.PAUSED):
                return job.percent
            return None
        if role == Qt.ItemDataRole.ForegroundRole and col == 2:
            return _STATE_COLORS.get(job.state)
        if role == Qt.ItemDataRole.ToolTipRole:
            return f"{job.title}\n{job.url}" + (f"\n\n{job.message}" if job.message else "")
        return None

    def _row_of(self, job_id: int) -> int:
        return self.queue.order.index(job_id)

    def _on_added(self, job_id: int) -> None:
        row = self._row_of(job_id)
        self.beginInsertRows(QModelIndex(), row, row)
        self.endInsertRows()

    def _on_changed(self, job_id: int) -> None:
        if job_id in self.queue.jobs:
            row = self._row_of(job_id)
            self.dataChanged.emit(self.index(row, 0), self.index(row, len(self.COLUMNS) - 1))

    def _on_reset(self) -> None:
        self.beginResetModel()
        self.endResetModel()


class ProgressDelegate(QStyledItemDelegate):
    def paint(self, painter, option, index):
        value = index.data(PROGRESS_ROLE)
        state = index.siblingAtColumn(2).data()
        if value is None and state not in (s.value for s in BUSY_STATES):
            super().paint(painter, option, index)
            return
        bar = QStyleOptionProgressBar()
        bar.rect = option.rect.adjusted(4, 5, -4, -5)
        bar.minimum, bar.maximum = 0, 100
        if value is None:  # unknown size: show a busy bar
            bar.minimum = bar.maximum = bar.progress = 0
        else:
            bar.progress = int(value)
            bar.text = f"{value:.0f}%"
            bar.textVisible = True
        bar.state = option.state | QStyle.StateFlag.State_Horizontal
        QApplication.style().drawControl(QStyle.ControlElement.CE_ProgressBar, bar, painter)


class DownloadTab(QWidget):
    recheck_ffmpeg_requested = Signal()

    def __init__(self, queue: DownloadQueue, settings: Settings, parent=None):
        super().__init__(parent)
        self.queue = queue
        self._settings = settings

        # --- FFmpeg banner (shown only when FFmpeg is missing) ---
        self.banner = QFrame()
        self.banner.setObjectName("ffmpegBanner")
        self.banner.setStyleSheet(
            "#ffmpegBanner { background: #fdecea; border: 1px solid #d9534f; border-radius: 6px; }"
            "#ffmpegBanner QLabel { color: #611a15; }"
        )
        self.banner_label = QLabel()
        self.banner_label.setWordWrap(True)
        self.banner_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        recheck = QPushButton("Check again")
        recheck.setToolTip("Look for FFmpeg again after installing it")
        recheck.clicked.connect(self.recheck_ffmpeg_requested)
        banner_layout = QHBoxLayout(self.banner)
        banner_layout.addWidget(self.banner_label, 1)
        banner_layout.addWidget(recheck, 0, Qt.AlignmentFlag.AlignTop)
        self.banner.hide()

        # --- URL input ---
        intro = QLabel(
            "Paste one or more YouTube links below, one per line. Video links download a single video; "
            "playlist links download every video in the playlist."
        )
        intro.setWordWrap(True)
        self.url_input = QPlainTextEdit()
        self.url_input.setPlaceholderText(
            "https://www.youtube.com/watch?v=...\nhttps://www.youtube.com/playlist?list=..."
        )
        self.url_input.setToolTip("One YouTube link per line. Links to a video inside a playlist download just that video.")
        self.url_input.setMaximumHeight(90)

        self.format_combo = QComboBox()
        self.format_combo.addItem("MP3 (audio only)", MediaFormat.MP3)
        self.format_combo.addItem("MP4 (video)", MediaFormat.MP4)
        self.format_combo.setToolTip("MP3 files go to your music library and can be tagged.\nMP4 files are full videos and go to the Videos tab.")
        self.quality_combo = QComboBox()
        self.quality_combo.setToolTip(
            "For MP3, YouTube's audio is usually about 160 kbps, so higher bitrates only make the file bigger."
        )
        self.format_combo.currentIndexChanged.connect(self._fill_quality)

        self.add_button = QPushButton("Add to queue")
        self.add_button.setDefault(True)
        self.add_button.setToolTip("Add the links to the download queue (Ctrl+Enter)")
        self.add_button.clicked.connect(self._add)
        self.add_button.setShortcut("Ctrl+Return")

        options = QHBoxLayout()
        options.addWidget(QLabel("Format:"))
        options.addWidget(self.format_combo)
        options.addWidget(QLabel("Quality:"))
        options.addWidget(self.quality_combo)
        options.addStretch(1)
        options.addWidget(self.add_button)

        # --- queue ---
        self.model = QueueModel(queue, self)
        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.setItemDelegateForColumn(QueueModel.PROGRESS_COLUMN, ProgressDelegate(self.table))
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().hide()
        self.table.setAlternatingRowColors(True)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(6, QHeaderView.ResizeMode.Stretch)
        for col, width in ((1, 140), (2, 110), (3, 140), (4, 90), (5, 80)):
            self.table.setColumnWidth(col, width)

        self.pause_button = QPushButton("Pause")
        self.pause_button.setToolTip("Pause the selected downloads, or resume them if they are paused")
        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.setToolTip("Cancel the selected downloads and delete their partial files")
        self.retry_button = QPushButton("Retry")
        self.retry_button.setToolTip("Try the selected failed or cancelled downloads again")
        self.retry_all_button = QPushButton("Retry all failed")
        self.cancel_all_button = QPushButton("Cancel all")
        self.clear_button = QPushButton("Clear finished")
        self.clear_button.setToolTip("Remove finished, skipped, failed and cancelled items from the list")
        self.pause_button.clicked.connect(self._pause_or_resume)
        self.cancel_button.clicked.connect(lambda: self._for_selected(queue.cancel))
        self.retry_button.clicked.connect(lambda: self._for_selected(queue.retry))
        self.retry_all_button.clicked.connect(queue.retry_all_failed)
        self.cancel_all_button.clicked.connect(queue.cancel_all)
        self.clear_button.clicked.connect(queue.clear_finished)
        queue_buttons = QHBoxLayout()
        for button in (self.pause_button, self.cancel_button, self.retry_button):
            queue_buttons.addWidget(button)
        queue_buttons.addStretch(1)
        for button in (self.retry_all_button, self.cancel_all_button, self.clear_button):
            queue_buttons.addWidget(button)

        queue_box = QWidget()
        queue_layout = QVBoxLayout(queue_box)
        queue_layout.setContentsMargins(0, 0, 0, 0)
        queue_layout.addWidget(QLabel("<b>Queue</b>"))
        queue_layout.addWidget(self.table)
        queue_layout.addLayout(queue_buttons)

        # --- log ---
        self.log_panel = LogPanel()
        clear_log = QPushButton("Clear log")
        clear_log.clicked.connect(self.log_panel.clear)
        log_header = QHBoxLayout()
        log_header.addWidget(QLabel("<b>Log</b>"))
        log_header.addStretch(1)
        log_header.addWidget(clear_log)
        log_box = QWidget()
        log_layout = QVBoxLayout(log_box)
        log_layout.setContentsMargins(0, 0, 0, 0)
        log_layout.addLayout(log_header)
        log_layout.addWidget(self.log_panel)

        splitter = QSplitter(Qt.Orientation.Vertical)
        splitter.addWidget(queue_box)
        splitter.addWidget(log_box)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)
        splitter.setChildrenCollapsible(False)

        layout = QVBoxLayout(self)
        layout.addWidget(self.banner)
        layout.addWidget(intro)
        layout.addWidget(self.url_input)
        layout.addLayout(options)
        layout.addWidget(splitter, 1)

        self.table.selectionModel().selectionChanged.connect(self._update_buttons)
        queue.job_changed.connect(self._update_buttons)
        queue.job_added.connect(self._update_buttons)
        queue.jobs_removed.connect(self._update_buttons)
        self.apply_settings(settings)
        self._update_buttons()

    # ----- settings / ffmpeg ---------------------------------------------

    def apply_settings(self, settings: Settings) -> None:
        self._settings = settings
        self.format_combo.setCurrentIndex(self.format_combo.findData(settings.default_format))
        self._fill_quality()

    def _fill_quality(self) -> None:
        fmt = MediaFormat(self.format_combo.currentData())
        self.quality_combo.clear()
        options = [str(b) for b in MP3_BITRATES] if fmt is MediaFormat.MP3 else list(VIDEO_QUALITIES)
        for quality in options:
            self.quality_combo.addItem(quality_label(fmt, quality), quality)
        self.quality_combo.setCurrentIndex(self.quality_combo.findData(self._settings.default_quality_for(fmt)))

    def set_ffmpeg_status(self, status: FfmpegStatus) -> None:
        self.banner.setVisible(not status.available)
        self.banner_label.setText(
            f"<b>Downloading is disabled: {status.message}</b><br>" + INSTALL_HELP.replace("\n", "<br>")
        )
        self.add_button.setEnabled(status.available)
        self.add_button.setToolTip(
            "Add the links to the download queue (Ctrl+Enter)" if status.available
            else "Downloading is disabled until FFmpeg is installed"
        )

    # ----- actions -------------------------------------------------------

    def _add(self) -> None:
        lines = [line.strip() for line in self.url_input.toPlainText().splitlines()]
        urls = list(dict.fromkeys(line for line in lines if line))
        if not urls:
            self.url_input.setFocus()
            return
        self.queue.add_urls(urls, MediaFormat(self.format_combo.currentData()), self.quality_combo.currentData())
        self.url_input.clear()

    def _selected_jobs(self) -> list[Job]:
        rows = sorted({index.row() for index in self.table.selectionModel().selectedRows()})
        return [self.model.job_at(row) for row in rows if row < len(self.queue.order)]

    def _for_selected(self, action) -> None:
        for job in self._selected_jobs():
            action(job.id)

    def _pause_or_resume(self) -> None:
        jobs = self._selected_jobs()
        if jobs and all(job.state is JobState.PAUSED for job in jobs):
            for job in jobs:
                self.queue.resume(job.id)
        else:
            for job in jobs:
                self.queue.pause(job.id)

    def _update_buttons(self, *_args) -> None:
        jobs = self._selected_jobs()
        states = {job.state for job in jobs}
        all_states = {job.state for job in self.queue.jobs.values()}
        pausable = {JobState.QUEUED, JobState.FETCHING, JobState.DOWNLOADING}
        resumable = bool(states) and states == {JobState.PAUSED}
        self.pause_button.setText("Resume" if resumable else "Pause")
        self.pause_button.setEnabled(resumable or bool(states & pausable))
        self.cancel_button.setEnabled(bool(states - FINISHED_STATES))
        self.retry_button.setEnabled(bool(states & {JobState.FAILED, JobState.CANCELLED}))
        self.retry_all_button.setEnabled(JobState.FAILED in all_states)
        self.cancel_all_button.setEnabled(bool(all_states - FINISHED_STATES))
        self.clear_button.setEnabled(bool(all_states & FINISHED_STATES))
