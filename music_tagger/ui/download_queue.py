"""The download queue: runs jobs on worker threads and reports to the UI thread."""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path

from PySide6.QtCore import QObject, Signal

from ..downloader import (
    ControlFlags,
    DownloadContext,
    DownloadRequest,
    DownloadResult,
    Outcome,
    Progress,
    cleanup_partial_files,
    clean_error,
    download,
    expand_url,
    is_single_video_url,
    is_youtube_url,
)
from ..models import HistoryEntry, HistoryStatus, MediaFormat
from ..storage import HistoryStore
from ..ytdlp_updater import with_update_hint
from .common import call_on_ui_thread

log = logging.getLogger("music_tagger.queue")

PROGRESS_INTERVAL = 0.2  # seconds between progress updates sent to the UI


class JobState(StrEnum):
    RESOLVING = "Reading playlist"
    QUEUED = "Queued"
    FETCHING = "Fetching info"
    DOWNLOADING = "Downloading"
    CONVERTING = "Converting"
    PAUSED = "Paused"
    DONE = "Done"
    SKIPPED = "Skipped"
    FAILED = "Failed"
    CANCELLED = "Cancelled"


BUSY_STATES = {JobState.RESOLVING, JobState.FETCHING, JobState.DOWNLOADING, JobState.CONVERTING}
FINISHED_STATES = {JobState.DONE, JobState.SKIPPED, JobState.FAILED, JobState.CANCELLED}
_OUTCOME_STATE = {
    Outcome.DONE: JobState.DONE,
    Outcome.SKIPPED: JobState.SKIPPED,
    Outcome.FAILED: JobState.FAILED,
    Outcome.CANCELLED: JobState.CANCELLED,
    Outcome.PAUSED: JobState.PAUSED,
}
_PHASE_STATE = {"fetching": JobState.FETCHING, "downloading": JobState.DOWNLOADING, "converting": JobState.CONVERTING}


@dataclass
class Job:
    id: int
    url: str
    fmt: MediaFormat
    quality: str
    title: str
    force: bool = False
    state: JobState = JobState.QUEUED
    percent: float | None = None
    speed: float | None = None
    eta: int | None = None
    message: str = ""
    video_id: str = ""
    file_path: Path | None = None
    partial_base: Path | None = None
    flags: ControlFlags = field(default_factory=ControlFlags)

    @property
    def label(self) -> str:
        return self.title if len(self.title) <= 60 else self.title[:57] + "..."


class DownloadQueue(QObject):
    job_added = Signal(int)
    job_changed = Signal(int)
    jobs_removed = Signal()
    history_changed = Signal()
    file_downloaded = Signal(object, object)  # MediaFormat, Path
    # Emitted when the queue goes idle, with the jobs handled since it last went idle.
    batch_finished = Signal(object)

    def __init__(self, history: HistoryStore, context_factory: Callable[[], DownloadContext], parent=None):
        super().__init__(parent)
        self.history = history
        self._context_factory = context_factory
        self.jobs: dict[int, Job] = {}
        self.order: list[int] = []
        self._next_id = 1
        self._max_concurrent = 1
        self._running: set[int] = set()
        self._batch: list[int] = []
        self._enabled = True

    # ----- configuration -------------------------------------------------

    def set_enabled(self, enabled: bool) -> None:
        """Disabled (e.g. FFmpeg missing): queued jobs wait instead of starting."""
        self._enabled = enabled
        self._pump()

    def set_max_concurrent(self, count: int) -> None:
        self._max_concurrent = max(1, count)
        self._pump()

    # ----- adding jobs ---------------------------------------------------

    def _new_job(self, url: str, fmt: MediaFormat, quality: str, title: str, force: bool, state: JobState) -> Job:
        job = Job(self._next_id, url, fmt, quality, title, force, state)
        self._next_id += 1
        self.jobs[job.id] = job
        self.order.append(job.id)
        self._batch.append(job.id)
        self.job_added.emit(job.id)
        return job

    def add_urls(self, urls: list[str], fmt: MediaFormat, quality: str, force: bool = False) -> None:
        for url in urls:
            url = url.strip()
            if not url:
                continue
            if not is_youtube_url(url):
                job = self._new_job(url, fmt, quality, url, force, JobState.FAILED)
                job.message = "Not a valid YouTube URL"
                log.error("Failed: %s — not a valid YouTube URL", url)
                self.job_changed.emit(job.id)
            elif is_single_video_url(url):
                self._new_job(url, fmt, quality, url, force, JobState.QUEUED)
            else:
                self._resolve_playlist(self._new_job(url, fmt, quality, url, force, JobState.RESOLVING))
        self._pump()
        self._check_idle()

    def _resolve_playlist(self, job: Job) -> None:
        log.info("Reading playlist %s", job.url)
        ctx = self._context_factory()

        def work() -> None:
            try:
                items = expand_url(job.url, ctx)
                call_on_ui_thread(lambda: self._on_resolved(job.id, items, None))
            except Exception as exc:
                error = with_update_hint(clean_error(exc))
                call_on_ui_thread(lambda: self._on_resolved(job.id, [], error))

        threading.Thread(target=work, daemon=True).start()

    def _on_resolved(self, job_id: int, items: list[tuple[str, str]], error: str | None) -> None:
        job = self.jobs.get(job_id)
        if job is None:
            return
        if job.flags.cancel.is_set():
            job.state, job.message = JobState.CANCELLED, "Cancelled"
        elif error or not items:
            job.state, job.message = JobState.FAILED, error or "The playlist is empty"
            log.error("Failed: %s — %s", job.url, job.message)
        else:
            log.info("Playlist has %d video(s)", len(items))
            # The placeholder becomes the first video; the rest are added after it.
            job.url, job.title = items[0]
            job.state = JobState.QUEUED
            for url, title in items[1:]:
                self._new_job(url, job.fmt, job.quality, title, job.force, JobState.QUEUED)
        self.job_changed.emit(job.id)
        self._pump()
        self._check_idle()

    # ----- running jobs --------------------------------------------------

    def _pump(self) -> None:
        if not self._enabled:
            return
        for job_id in self.order:
            if len(self._running) >= self._max_concurrent:
                break
            job = self.jobs[job_id]
            if job.state is JobState.QUEUED:
                self._start(job)

    def _start(self, job: Job) -> None:
        self._running.add(job.id)
        job.state, job.message, job.percent, job.speed, job.eta = JobState.FETCHING, "", None, None, None
        job.flags = ControlFlags()
        self.job_changed.emit(job.id)
        request = DownloadRequest(job.url, job.fmt, job.quality, job.force)
        ctx = self._context_factory()
        flags = job.flags
        log.info("Starting %s (%s)", job.label, job.fmt.value)

        def work() -> None:
            last = {"time": 0.0, "phase": ""}

            def on_progress(p: Progress) -> None:
                now = time.monotonic()
                if p.phase == last["phase"] and now - last["time"] < PROGRESS_INTERVAL:
                    return
                last["time"], last["phase"] = now, p.phase
                call_on_ui_thread(lambda: self._on_progress(job.id, p))

            result = download(request, ctx, self.history, flags, on_progress, label=job.label)
            call_on_ui_thread(lambda: self._on_finished(job.id, result))

        threading.Thread(target=work, daemon=True).start()

    def _on_progress(self, job_id: int, progress: Progress) -> None:
        job = self.jobs.get(job_id)
        if job is None or job.state not in BUSY_STATES:
            return
        job.state = _PHASE_STATE[progress.phase]
        if progress.percent is not None:
            job.percent = progress.percent
        job.speed, job.eta = progress.speed, progress.eta
        self.job_changed.emit(job_id)

    def _on_finished(self, job_id: int, result: DownloadResult) -> None:
        self._running.discard(job_id)
        job = self.jobs.get(job_id)
        if job is None:
            self._pump()
            return
        job.state = _OUTCOME_STATE[result.outcome]
        job.message = result.message
        job.speed = job.eta = None
        if result.title:
            job.title = result.title
        if result.video_id:
            job.video_id = result.video_id
        if result.file_path:
            job.file_path = result.file_path
        job.partial_base = result.partial_base
        if job.state is JobState.DONE:
            job.percent = 100.0

        match result.outcome:
            case Outcome.DONE:
                log.info("Done: %s → %s", job.label, result.file_path)
            case Outcome.SKIPPED:
                log.info("Skipped (duplicate): %s — %s", job.label, result.message)
            case Outcome.FAILED:
                log.error("Failed: %s — %s", job.label, result.message)
            case Outcome.CANCELLED:
                log.info("Cancelled: %s", job.label)
            case Outcome.PAUSED:
                log.info("Paused: %s", job.label)

        if result.outcome in (Outcome.DONE, Outcome.FAILED):
            self._record_history(job, result)
        if result.outcome is Outcome.DONE and result.file_path:
            self.file_downloaded.emit(job.fmt, result.file_path)
        self.job_changed.emit(job_id)
        self._pump()
        self._check_idle()

    def _record_history(self, job: Job, result: DownloadResult) -> None:
        entry = HistoryEntry(
            url=job.url,
            video_id=job.video_id,
            title=job.title,
            format=job.fmt,
            quality=job.quality,
            status=HistoryStatus.DONE if result.outcome is Outcome.DONE else HistoryStatus.FAILED,
            error=result.message if result.outcome is Outcome.FAILED else "",
            file_path=str(result.file_path or ""),
        )
        try:
            self.history.upsert(entry)
        except OSError as exc:
            log.error("Could not save download history: %s", exc)
            return
        self.history_changed.emit()

    def _check_idle(self) -> None:
        if self.has_pending_work() or not self._batch:
            return
        jobs = [self.jobs[i] for i in self._batch if i in self.jobs]
        if all(j.state is JobState.PAUSED for j in jobs):
            return
        self._batch = [j.id for j in jobs if j.state is JobState.PAUSED]
        self.batch_finished.emit([j for j in jobs if j.state is not JobState.PAUSED])

    # ----- user actions --------------------------------------------------

    def has_pending_work(self) -> bool:
        return bool(self._running) or any(
            j.state is JobState.QUEUED or j.state in BUSY_STATES for j in self.jobs.values()
        )

    def _requeue(self, job: Job) -> None:
        job.state, job.message, job.percent = JobState.QUEUED, "", None
        if job.id not in self._batch:
            self._batch.append(job.id)
        self.job_changed.emit(job.id)

    def cancel(self, job_id: int) -> None:
        job = self.jobs[job_id]
        if job.state in (JobState.QUEUED, JobState.PAUSED):
            if job.state is JobState.PAUSED and job.partial_base:
                cleanup_partial_files(job.partial_base)
            job.state, job.message, job.percent = JobState.CANCELLED, "Cancelled", None
            log.info("Cancelled: %s", job.label)
            self.job_changed.emit(job_id)
            self._check_idle()
        elif job.state in BUSY_STATES:
            job.flags.cancel.set()
            job.message = "Cancelling…"
            self.job_changed.emit(job_id)

    def pause(self, job_id: int) -> None:
        job = self.jobs[job_id]
        if job.state is JobState.QUEUED:
            job.state, job.message = JobState.PAUSED, "Paused"
            self.job_changed.emit(job_id)
            self._check_idle()
        elif job.state in (JobState.FETCHING, JobState.DOWNLOADING):
            job.flags.pause.set()
            job.message = "Pausing…"
            self.job_changed.emit(job_id)

    def resume(self, job_id: int) -> None:
        job = self.jobs[job_id]
        if job.state is JobState.PAUSED:
            self._requeue(job)
            self._pump()

    def retry(self, job_id: int) -> None:
        job = self.jobs[job_id]
        if job.state in (JobState.FAILED, JobState.CANCELLED):
            if job.state is JobState.FAILED and not is_youtube_url(job.url):
                return
            log.info("Retrying %s", job.label)
            self._requeue(job)
            self._pump()

    def retry_all_failed(self) -> None:
        for job_id in self.order:
            if self.jobs[job_id].state is JobState.FAILED:
                self.retry(job_id)

    def cancel_all(self) -> None:
        for job_id in list(self.order):
            self.cancel(job_id)

    def clear_finished(self) -> None:
        self.order = [i for i in self.order if self.jobs[i].state not in FINISHED_STATES]
        self.jobs = {i: self.jobs[i] for i in self.order}
        self._batch = [i for i in self._batch if i in self.jobs]
        self.jobs_removed.emit()
