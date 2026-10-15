"""Main window: wires the tabs, the download queue, settings and the FFmpeg check."""

from __future__ import annotations

import logging
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QAction, QCloseEvent, QKeySequence
from PySide6.QtWidgets import QLabel, QMainWindow, QMessageBox, QTabWidget

from .. import APP_NAME, __version__
from ..config import history_path, settings_path
from ..downloader import DownloadContext
from ..ffmpeg import INSTALL_HELP, FfmpegStatus, check_ffmpeg
from ..models import HistoryEntry, MediaFormat, Settings
from ..storage import HistoryStore, SettingsStore
from .common import open_path
from .download_queue import DownloadQueue, Job, JobState
from .download_tab import DownloadTab
from .history_tab import HistoryTab
from .music_tab import MusicTab
from .settings_dialog import SettingsDialog
from .videos_tab import VideosTab

log = logging.getLogger("music_tagger")


class MainWindow(QMainWindow):
    def __init__(self, debug: bool = False):
        super().__init__()
        self.debug = debug
        self.setWindowTitle(f"{APP_NAME} [DEBUG]" if debug else APP_NAME)
        self.setMinimumSize(900, 600)
        self.resize(1200, 800)

        self.settings_store = SettingsStore(settings_path())
        self.settings = self.settings_store.load()
        self.history = HistoryStore(history_path())
        self.ffmpeg = FfmpegStatus(False, "Not checked yet")

        self.queue = DownloadQueue(self.history, self._download_context, self)
        self.queue.set_max_concurrent(self.settings.effective_concurrency)

        self.download_tab = DownloadTab(self.queue, self.settings)
        self.music_tab = MusicTab(lambda: self.settings)
        self.videos_tab = VideosTab(lambda: self.settings)
        self.history_tab = HistoryTab(self.history)
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        self.tabs.addTab(self.download_tab, "Download")
        self.tabs.addTab(self.music_tab, "Music")
        self.tabs.addTab(self.videos_tab, "Videos")
        self.tabs.addTab(self.history_tab, "History")
        self.tabs.setTabToolTip(0, "Download music (MP3) or videos (MP4) from YouTube")
        self.tabs.setTabToolTip(1, "Your downloaded music: search, sort and edit tags")
        self.tabs.setTabToolTip(2, "Your downloaded videos")
        self.tabs.setTabToolTip(3, "Links you have downloaded; re-download them from here")
        self.setCentralWidget(self.tabs)

        self.ffmpeg_label = QLabel()
        self.statusBar().addPermanentWidget(self.ffmpeg_label)

        self.download_tab.recheck_ffmpeg_requested.connect(lambda: self.check_ffmpeg(show_dialog=True))
        self.queue.history_changed.connect(self.history_tab.refresh)
        self.queue.file_downloaded.connect(self._on_file_downloaded)
        self.queue.batch_finished.connect(self._on_batch_finished)
        self.music_tab.files_moved.connect(self._on_files_moved)
        self.history_tab.redownload_requested.connect(self._redownload)

        self._build_menu()
        self._attach_log_panel()
        self.check_ffmpeg(show_dialog=False)
        self.music_tab.refresh()
        self.videos_tab.refresh()
        if not self.ffmpeg.available:
            QTimer.singleShot(0, lambda: self._show_ffmpeg_missing())
        log.info("%s %s started%s. Saving to %s", APP_NAME, __version__, " in debug mode" if debug else "", self.settings.download_dir)

    # ----- setup ---------------------------------------------------------

    def _build_menu(self) -> None:
        file_menu = self.menuBar().addMenu("&File")
        settings_action = QAction("Settings…", self)
        settings_action.setShortcut(QKeySequence.StandardKey.Preferences)
        settings_action.setMenuRole(QAction.MenuRole.PreferencesRole)
        settings_action.triggered.connect(self.open_settings)
        open_folder = QAction("Open download folder", self)
        open_folder.triggered.connect(self._open_download_folder)
        quit_action = QAction("Quit", self)
        quit_action.setShortcut(QKeySequence.StandardKey.Quit)
        quit_action.setMenuRole(QAction.MenuRole.QuitRole)
        quit_action.triggered.connect(self.close)
        file_menu.addAction(settings_action)
        file_menu.addAction(open_folder)
        file_menu.addSeparator()
        file_menu.addAction(quit_action)

        help_menu = self.menuBar().addMenu("&Help")
        check = QAction("Check for FFmpeg", self)
        check.triggered.connect(lambda: self.check_ffmpeg(show_dialog=True))
        about = QAction(f"About {APP_NAME}", self)
        about.setMenuRole(QAction.MenuRole.AboutRole)
        about.triggered.connect(self._about)
        help_menu.addAction(check)
        help_menu.addAction(about)

    def _attach_log_panel(self) -> None:
        from .log_panel import LogPanelHandler

        handler = LogPanelHandler(self.download_tab.log_panel, logging.DEBUG if self.debug else logging.INFO)
        logging.getLogger("music_tagger").addHandler(handler)
        self._log_handler = handler

    def _download_context(self) -> DownloadContext:
        return DownloadContext(
            music_dir=self.settings.music_dir,
            videos_dir=self.settings.videos_dir,
            ffmpeg_location=self.ffmpeg.location,
            prefill_tags=self.settings.prefill_tags_from_youtube,
            debug=self.debug,
        )

    # ----- FFmpeg --------------------------------------------------------

    def check_ffmpeg(self, show_dialog: bool) -> None:
        self.ffmpeg = check_ffmpeg(self.settings.ffmpeg_location)
        available = self.ffmpeg.available
        self.queue.set_enabled(available)
        self.download_tab.set_ffmpeg_status(self.ffmpeg)
        self.history_tab.set_download_enabled(available)
        self.ffmpeg_label.setText("FFmpeg: ready" if available else "FFmpeg: missing — downloads disabled")
        self.ffmpeg_label.setStyleSheet("" if available else "color: #d9534f;")
        self.ffmpeg_label.setToolTip(self.ffmpeg.message)
        if available:
            log.info("FFmpeg: %s (%s)", self.ffmpeg.version, self.ffmpeg.location)
        else:
            log.error("Downloading disabled: %s", self.ffmpeg.message)
        if show_dialog:
            if available:
                QMessageBox.information(self, "FFmpeg", f"FFmpeg is ready.\n\n{self.ffmpeg.version}")
            else:
                self._show_ffmpeg_missing()

    def _show_ffmpeg_missing(self) -> None:
        QMessageBox.warning(
            self,
            "FFmpeg not found",
            f"{self.ffmpeg.message}\n\nFFmpeg is needed to create MP3 files and combine video with audio, "
            f"so downloading is disabled. Tagging and browsing your library still work.\n\n{INSTALL_HELP}",
        )

    # ----- events --------------------------------------------------------

    def _on_file_downloaded(self, fmt: MediaFormat, _path: Path) -> None:
        if fmt is MediaFormat.MP3:
            self.music_tab.schedule_refresh()
        else:
            self.videos_tab.schedule_refresh()

    def _on_files_moved(self, moves: dict[Path, Path]) -> None:
        try:
            self.history.update_paths(moves)
        except OSError as exc:
            log.error("Could not update download history: %s", exc)
        self.history_tab.refresh()

    def _on_batch_finished(self, jobs: list[Job]) -> None:
        counts = {state: sum(1 for j in jobs if j.state is state) for state in JobState}
        failed = [j for j in jobs if j.state is JobState.FAILED]
        parts = [f"{counts[JobState.DONE]} downloaded"]
        for state, word in ((JobState.SKIPPED, "skipped (already downloaded)"), (JobState.FAILED, "failed"), (JobState.CANCELLED, "cancelled")):
            if counts[state]:
                parts.append(f"{counts[state]} {word}")
        summary = ", ".join(parts)
        log.info("Queue finished: %s", summary)
        if not failed:
            self.statusBar().showMessage(f"Queue finished: {summary}", 15000)
            return
        details = "\n".join(f"• {j.title}\n    {j.message}" for j in failed[:15])
        if len(failed) > 15:
            details += f"\n…and {len(failed) - 15} more (see the log)"
        box = QMessageBox(QMessageBox.Icon.Warning, "Downloads finished with errors", f"Queue finished: {summary}.", parent=self)
        box.setInformativeText("Use \"Retry all failed\" to try them again.")
        box.setDetailedText(details)
        box.setWindowModality(Qt.WindowModality.NonModal)
        box.show()

    def _redownload(self, entries: list[HistoryEntry]) -> None:
        if not self.ffmpeg.available:
            self._show_ffmpeg_missing()
            return
        for entry in entries:
            self.queue.add_urls([entry.url], entry.format, entry.quality, force=True)
        self.tabs.setCurrentWidget(self.download_tab)

    def open_settings(self) -> None:
        dialog = SettingsDialog(self.settings, self)
        if dialog.exec() != SettingsDialog.DialogCode.Accepted:
            return
        new = dialog.result_settings()
        if new is None:
            return
        old, self.settings = self.settings, new
        try:
            self.settings_store.save(new)
        except OSError as exc:
            QMessageBox.warning(self, "Settings", f"Could not save settings: {exc}")
        self.queue.set_max_concurrent(new.effective_concurrency)
        self.download_tab.apply_settings(new)
        if new.ffmpeg_location != old.ffmpeg_location:
            self.check_ffmpeg(show_dialog=True)
        if new.download_dir != old.download_dir:
            self.music_tab.refresh()
            self.videos_tab.refresh()
        log.info("Settings saved")

    def _open_download_folder(self) -> None:
        self.settings.download_dir.mkdir(parents=True, exist_ok=True)
        open_path(self.settings.download_dir)

    def _about(self) -> None:
        QMessageBox.about(
            self,
            f"About {APP_NAME}",
            f"<b>{APP_NAME}</b> {__version__}<br><br>Download music and videos from YouTube and tag your MP3 files.<br><br>"
            "Only download content you have the right to download.",
        )

    def closeEvent(self, event: QCloseEvent) -> None:
        if self.queue.has_pending_work():
            answer = QMessageBox.question(
                self, "Downloads in progress", "Downloads are still running. Cancel them and quit?"
            )
            if answer != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
            self.queue.cancel_all()
        logging.getLogger("music_tagger").removeHandler(self._log_handler)
        event.accept()
