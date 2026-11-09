"""Settings dialog."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)
from pydantic import ValidationError

from ..genius import TOKEN_HELP_URL
from .. import ytdlp_updater
from ..models import MAX_CONCURRENT_DOWNLOADS, MP3_BITRATES, VIDEO_QUALITIES, LyricsSource, MediaFormat, Settings
from .common import run_in_background
from .download_tab import quality_label
from .tag_editor import validation_message

THROTTLE_WARNING = (
    "Downloading several videos at the same time is faster, but YouTube may slow down "
    "or temporarily block downloads from your connection if too many run at once.\n\n"
    "Keep the number low (2–3) to stay safe. Enable multiple downloads?"
)


def _path_row(edit: QLineEdit, browse: QPushButton) -> QWidget:
    row = QWidget()
    layout = QHBoxLayout(row)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.addWidget(edit, 1)
    layout.addWidget(browse)
    return row


class SettingsDialog(QDialog):
    def __init__(self, settings: Settings, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Settings")
        self.setMinimumWidth(560)
        self._result: Settings | None = None

        # --- downloads ---
        self.dir_edit = QLineEdit(str(settings.download_dir))
        self.dir_edit.setToolTip("Music goes into a \"Music\" folder here (one subfolder per album); videos into \"Videos\".")
        browse_dir = QPushButton("Browse…")
        browse_dir.clicked.connect(self._browse_dir)

        self.format_combo = QComboBox()
        self.format_combo.addItem("MP3 (audio only)", MediaFormat.MP3)
        self.format_combo.addItem("MP4 (video)", MediaFormat.MP4)
        self.format_combo.setCurrentIndex(self.format_combo.findData(settings.default_format))

        self.bitrate_combo = QComboBox()
        for bitrate in MP3_BITRATES:
            self.bitrate_combo.addItem(quality_label(MediaFormat.MP3, str(bitrate)), bitrate)
        self.bitrate_combo.setCurrentIndex(self.bitrate_combo.findData(settings.mp3_bitrate))
        self.bitrate_combo.setToolTip("YouTube's audio is usually about 160 kbps; higher values only make files bigger.")

        self.video_combo = QComboBox()
        for quality in VIDEO_QUALITIES:
            self.video_combo.addItem(quality_label(MediaFormat.MP4, quality), quality)
        self.video_combo.setCurrentIndex(self.video_combo.findData(settings.video_quality))

        self.multi_check = QCheckBox("Download several videos at the same time")
        self.multi_check.setChecked(settings.multithread_enabled)
        self.multi_check.setToolTip("Off by default: one download at a time is the most reliable.")
        self.multi_check.toggled.connect(self._on_multi_toggled)
        self.concurrent_spin = QSpinBox()
        self.concurrent_spin.setRange(2, MAX_CONCURRENT_DOWNLOADS)
        self.concurrent_spin.setValue(settings.max_concurrent_downloads)
        self.concurrent_spin.setEnabled(settings.multithread_enabled)
        self.concurrent_spin.setToolTip("More simultaneous downloads increase the risk of YouTube throttling you.")

        downloads = QGroupBox("Downloads")
        form = QFormLayout(downloads)
        form.addRow("Download folder:", _path_row(self.dir_edit, browse_dir))
        form.addRow("Default format:", self.format_combo)
        form.addRow("MP3 quality:", self.bitrate_combo)
        form.addRow("Video quality:", self.video_combo)
        form.addRow(self.multi_check)
        form.addRow("Simultaneous downloads:", self.concurrent_spin)

        # --- tagging ---
        self.prefill_check = QCheckBox("Fill in tags from YouTube when downloading")
        self.prefill_check.setChecked(settings.prefill_tags_from_youtube)
        self.prefill_check.setToolTip(
            "Guess title, artist, album and year from the video's information.\n"
            "When off, only the title is filled in."
        )
        self.thumbnail_check = QCheckBox("Add the YouTube thumbnail as cover art to downloaded MP3s")
        self.thumbnail_check.setChecked(settings.embed_thumbnail)
        self.thumbnail_check.setToolTip("You can also add or change cover art for any song from its Edit tags window.")
        self.mb_contact_edit = QLineEdit(settings.musicbrainz_contact)
        self.mb_contact_edit.setPlaceholderText("Optional: your email or website")
        self.mb_contact_edit.setToolTip(
            "Sent to MusicBrainz with each lookup so they can contact you if something goes wrong.\n"
            "Optional, but MusicBrainz recommends it."
        )
        self.genius_token_edit = QLineEdit(settings.genius_token)
        self.genius_token_edit.setEchoMode(QLineEdit.EchoMode.PasswordEchoOnEdit)
        self.genius_token_edit.setPlaceholderText("Optional: the built-in token is used when empty")
        self.genius_token_edit.setToolTip(
            f"Free: sign in at {TOKEN_HELP_URL}, create an API client (any name and website),\n"
            "click \"Generate Access Token\" and paste the token here."
        )
        self.lyrics_source_combo = QComboBox()
        for source, label in (
            (LyricsSource.AZLYRICS_THEN_GENIUS, "AZLyrics, then Genius if not found"),
            (LyricsSource.GENIUS_THEN_AZLYRICS, "Genius, then AZLyrics if not found"),
            (LyricsSource.AZLYRICS_ONLY, "AZLyrics only"),
            (LyricsSource.GENIUS_ONLY, "Genius only"),
        ):
            self.lyrics_source_combo.addItem(label, source.value)
        self.lyrics_source_combo.setCurrentIndex(max(0, self.lyrics_source_combo.findData(settings.lyrics_source.value)))
        self.lyrics_source_combo.setToolTip("Which sites \"Find lyrics\" searches, and in what order")
        tagging = QGroupBox("Tagging")
        tagging_form = QFormLayout(tagging)
        tagging_form.addRow(self.prefill_check)
        tagging_form.addRow(self.thumbnail_check)
        tagging_form.addRow("MusicBrainz contact:", self.mb_contact_edit)
        tagging_form.addRow("Find lyrics on:", self.lyrics_source_combo)
        tagging_form.addRow("Genius access token:", self.genius_token_edit)

        # --- ffmpeg ---
        self.ffmpeg_edit = QLineEdit(settings.ffmpeg_location)
        self.ffmpeg_edit.setPlaceholderText("Automatic (search PATH)")
        self.ffmpeg_edit.setToolTip("Only needed if FFmpeg is installed somewhere it can't be found automatically.")
        browse_ffmpeg = QPushButton("Browse…")
        browse_ffmpeg.clicked.connect(self._browse_ffmpeg)
        ffmpeg_box = QGroupBox("FFmpeg")
        ffmpeg_form = QFormLayout(ffmpeg_box)
        ffmpeg_form.addRow("FFmpeg folder:", _path_row(self.ffmpeg_edit, browse_ffmpeg))

        # --- yt-dlp ---
        self.ytdlp_label = QLabel(f"Version in use: {ytdlp_updater.current_version()}")
        self.ytdlp_button = QPushButton("Check for updates")
        self.ytdlp_button.setToolTip("YouTube changes often; if downloads start failing, update yt-dlp here.")
        self.ytdlp_button.clicked.connect(self._update_ytdlp)
        ytdlp_box = QGroupBox("yt-dlp (YouTube downloader)")
        ytdlp_form = QFormLayout(ytdlp_box)
        ytdlp_form.addRow(self.ytdlp_label)
        ytdlp_form.addRow(self.ytdlp_button)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(downloads)
        layout.addWidget(tagging)
        layout.addWidget(ffmpeg_box)
        layout.addWidget(ytdlp_box)
        layout.addWidget(buttons)

    def _on_multi_toggled(self, checked: bool) -> None:
        if checked and QMessageBox.warning(
            self, "Multiple downloads", THROTTLE_WARNING,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        ) != QMessageBox.StandardButton.Yes:
            self.multi_check.blockSignals(True)
            self.multi_check.setChecked(False)
            self.multi_check.blockSignals(False)
            checked = False
        self.concurrent_spin.setEnabled(checked)

    def _update_ytdlp(self) -> None:
        self.ytdlp_button.setEnabled(False)
        self.ytdlp_label.setText("Updating yt-dlp…")

        def done(result: ytdlp_updater.UpdateCheck) -> None:
            self.ytdlp_button.setEnabled(True)
            if result.update_available:
                self.ytdlp_label.setText(f"Version {result.latest} installed. Restart the app to use it.")
            else:
                self.ytdlp_label.setText(f"Version in use: {result.current} (up to date)")

        def failed(message: str) -> None:
            self.ytdlp_button.setEnabled(True)
            self.ytdlp_label.setText(f"Version in use: {ytdlp_updater.current_version()}")
            QMessageBox.warning(self, "yt-dlp update", message)

        run_in_background(ytdlp_updater.update, done, failed)

    def _browse_dir(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Choose download folder", self.dir_edit.text())
        if folder:
            self.dir_edit.setText(folder)

    def _browse_ffmpeg(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Choose the folder containing ffmpeg", self.ffmpeg_edit.text())
        if folder:
            self.ffmpeg_edit.setText(folder)

    def accept(self) -> None:
        directory = self.dir_edit.text().strip()
        if not directory:
            QMessageBox.warning(self, "Invalid settings", "Please choose a download folder.")
            return
        try:
            self._result = Settings(
                download_dir=Path(directory).expanduser(),
                default_format=MediaFormat(self.format_combo.currentData()),
                mp3_bitrate=self.bitrate_combo.currentData(),
                video_quality=self.video_combo.currentData(),
                multithread_enabled=self.multi_check.isChecked(),
                max_concurrent_downloads=self.concurrent_spin.value(),
                prefill_tags_from_youtube=self.prefill_check.isChecked(),
                embed_thumbnail=self.thumbnail_check.isChecked(),
                musicbrainz_contact=self.mb_contact_edit.text().strip(),
                lyrics_source=LyricsSource(self.lyrics_source_combo.currentData()),
                genius_token=self.genius_token_edit.text().strip(),
                ffmpeg_location=self.ffmpeg_edit.text().strip(),
            )
        except ValidationError as exc:
            QMessageBox.warning(self, "Invalid settings", validation_message(exc))
            return
        super().accept()

    def result_settings(self) -> Settings | None:
        return self._result
