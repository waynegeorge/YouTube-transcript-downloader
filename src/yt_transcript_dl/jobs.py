"""Single-slot job runner shared by the web UI and the watcher.

Only one job may run at a time. YouTube rate-limits aggressively, so a manual
download and a watcher cycle must never be in flight together — whichever
starts first holds the slot and the other is refused.
"""

from __future__ import annotations

import itertools
import logging
import queue
import threading
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Callable

logger = logging.getLogger("yt_transcript_dl.jobs")

LOG_BUFFER_SIZE = 500
LISTENER_QUEUE_SIZE = 2000


class JobKind(str, Enum):
    DOWNLOAD = "download"
    WATCH = "watch"


class JobStatus(str, Enum):
    RUNNING = "running"
    AWAITING_INPUT = "awaiting_input"
    DONE = "done"
    STOPPED = "stopped"
    ERROR = "error"


class JobBusy(Exception):
    """Raised when a job is requested while another one holds the slot."""

    def __init__(self, current: "Job") -> None:
        self.current = current
        super().__init__(
            f"{current.kind.value} job already running (started {current.started_at})"
        )


@dataclass
class Job:
    id: str
    kind: JobKind
    label: str
    status: JobStatus = JobStatus.RUNNING
    message: str = ""
    current: int = 0
    total: int = 0
    countdown: int = 0
    saved: int = 0
    skipped: int = 0
    failed: int = 0
    started_at: str = field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))
    finished_at: str | None = None
    prompt: dict | None = None  # set while status is AWAITING_INPUT

    @property
    def is_active(self) -> bool:
        return self.status in (JobStatus.RUNNING, JobStatus.AWAITING_INPUT)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "kind": self.kind.value,
            "label": self.label,
            "status": self.status.value,
            "message": self.message,
            "current": self.current,
            "total": self.total,
            "countdown": self.countdown,
            "saved": self.saved,
            "skipped": self.skipped,
            "failed": self.failed,
            "startedAt": self.started_at,
            "finishedAt": self.finished_at,
            "prompt": self.prompt,
            "active": self.is_active,
        }


@dataclass
class LogEntry:
    seq: int
    time: str
    level: str
    text: str
    job_id: str | None

    def to_dict(self) -> dict:
        return {
            "seq": self.seq,
            "time": self.time,
            "level": self.level,
            "text": self.text,
            "jobId": self.job_id,
        }


class JobCancelled(Exception):
    """Raised inside a job body when the user asks it to stop."""


class JobContext:
    """Handle passed to a job body for reporting progress and checking for stop."""

    def __init__(self, manager: "JobManager", job: Job) -> None:
        self._manager = manager
        self.job = job

    # ── reporting ─────────────────────────────────────────────

    def log(self, text: str, level: str = "info") -> None:
        self._manager.log(text, level=level, job_id=self.job.id)

    def status(self, message: str) -> None:
        self.job.message = message
        self._manager.publish_job()

    def progress(self, current: int, total: int) -> None:
        self.job.current = current
        self.job.total = total
        self._manager.publish_job()

    def counts(self, *, saved: int | None = None, skipped: int | None = None,
               failed: int | None = None) -> None:
        if saved is not None:
            self.job.saved = saved
        if skipped is not None:
            self.job.skipped = skipped
        if failed is not None:
            self.job.failed = failed
        self._manager.publish_job()

    # ── cooperative stopping ──────────────────────────────────

    def stopped(self) -> bool:
        return self._manager.stop_requested(self.job.id)

    def check_stop(self) -> None:
        if self.stopped():
            raise JobCancelled()

    def sleep(self, seconds: float, *, show_countdown: bool = True) -> None:
        """Sleep in small slices so a stop request is honoured promptly.

        Publishes a per-second countdown so the UI can show the wait.
        """
        if seconds <= 0:
            return
        end = time.monotonic() + seconds
        last_shown = -1
        try:
            while True:
                remaining = end - time.monotonic()
                if remaining <= 0:
                    break
                self.check_stop()
                if show_countdown:
                    whole = int(remaining) + 1
                    if whole != last_shown:
                        self.job.countdown = whole
                        self._manager.publish_job()
                        last_shown = whole
                time.sleep(min(0.25, remaining))
        finally:
            if self.job.countdown:
                self.job.countdown = 0
                self._manager.publish_job()

    # ── asking the browser a question ─────────────────────────

    def ask(self, prompt: dict, timeout: float = 600) -> dict | None:
        """Pause the job and wait for the UI to answer. None means cancelled."""
        return self._manager.ask(self.job, prompt, timeout=timeout)


class JobManager:
    """Owns the single job slot, the log buffer and the event fan-out."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._job: Job | None = None
        self._thread: threading.Thread | None = None
        self._stop_job_id: str | None = None

        self._log: deque[LogEntry] = deque(maxlen=LOG_BUFFER_SIZE)
        self._seq = itertools.count(1)

        self._listeners: set[queue.Queue] = set()
        self._answer: queue.Queue = queue.Queue()

    # ── event fan-out ─────────────────────────────────────────

    def subscribe(self) -> queue.Queue:
        q: queue.Queue = queue.Queue(maxsize=LISTENER_QUEUE_SIZE)
        with self._lock:
            self._listeners.add(q)
        return q

    def unsubscribe(self, q: queue.Queue) -> None:
        with self._lock:
            self._listeners.discard(q)

    def _publish(self, event: dict) -> None:
        with self._lock:
            listeners = list(self._listeners)
        for q in listeners:
            try:
                q.put_nowait(event)
            except queue.Full:
                # A stalled browser tab must not block the worker thread.
                self.unsubscribe(q)

    def publish_job(self) -> None:
        with self._lock:
            job = self._job.to_dict() if self._job else None
        self._publish({"type": "job", "job": job})

    def publish(self, event: dict) -> None:
        """Publish an arbitrary event (used by the watch runner for its own state)."""
        self._publish(event)

    # ── logging ───────────────────────────────────────────────

    def log(self, text: str, level: str = "info", job_id: str | None = None) -> None:
        entry = LogEntry(
            seq=next(self._seq),
            time=datetime.now().strftime("%H:%M:%S"),
            level=level,
            text=text,
            job_id=job_id,
        )
        with self._lock:
            self._log.append(entry)
        logger.log(
            {"error": logging.ERROR, "warn": logging.WARNING}.get(level, logging.INFO),
            "%s", text,
        )
        self._publish({"type": "log", "entry": entry.to_dict()})

    def recent_log(self, limit: int = LOG_BUFFER_SIZE) -> list[dict]:
        with self._lock:
            entries = list(self._log)[-limit:]
        return [e.to_dict() for e in entries]

    # ── job lifecycle ─────────────────────────────────────────

    @property
    def current(self) -> Job | None:
        with self._lock:
            return self._job

    def is_busy(self) -> bool:
        with self._lock:
            return self._job is not None and self._job.is_active

    def submit(
        self,
        kind: JobKind,
        label: str,
        target: Callable[[JobContext], str],
        *,
        on_finish: Callable[[Job], None] | None = None,
    ) -> Job:
        """Start *target* on a worker thread. Raises JobBusy if the slot is taken.

        *target* receives a JobContext and returns the completion message.
        """
        with self._lock:
            if self._job is not None and self._job.is_active:
                raise JobBusy(self._job)

            job = Job(id=uuid.uuid4().hex[:12], kind=kind, label=label)
            self._job = job
            self._stop_job_id = None
            # Drain any stale answer left by a job that was stopped mid-prompt.
            while not self._answer.empty():
                try:
                    self._answer.get_nowait()
                except queue.Empty:
                    break

            thread = threading.Thread(
                target=self._run, args=(job, target, on_finish),
                name=f"job-{kind.value}", daemon=True,
            )
            self._thread = thread

        self.publish_job()
        thread.start()
        return job

    def _run(
        self,
        job: Job,
        target: Callable[[JobContext], str],
        on_finish: Callable[[Job], None] | None,
    ) -> None:
        ctx = JobContext(self, job)
        try:
            message = target(ctx)
            job.status = JobStatus.DONE
            job.message = message or "Done"
        except JobCancelled:
            job.status = JobStatus.STOPPED
            job.message = (
                f"Stopped — {job.saved} saved, {job.skipped} skipped, {job.failed} failed"
            )
            self.log(job.message, level="warn", job_id=job.id)
        except Exception as exc:
            logger.exception("Job %s (%s) failed", job.id, job.kind.value)
            job.status = JobStatus.ERROR
            job.message = f"{type(exc).__name__}: {exc}"
            self.log(job.message, level="error", job_id=job.id)
        finally:
            job.countdown = 0
            job.prompt = None
            job.finished_at = datetime.now().isoformat(timespec="seconds")
            self.publish_job()
            self._publish({"type": "finished", "job": job.to_dict()})
            if on_finish is not None:
                try:
                    on_finish(job)
                except Exception:
                    logger.exception("on_finish hook failed for job %s", job.id)

    def request_stop(self, job_id: str | None = None) -> bool:
        """Ask the running job to stop. Returns False if nothing was running."""
        with self._lock:
            job = self._job
            if job is None or not job.is_active:
                return False
            if job_id is not None and job_id != job.id:
                return False
            self._stop_job_id = job.id
            if job.status == JobStatus.AWAITING_INPUT:
                # Unblock a job parked on ask() so it can observe the stop.
                try:
                    self._answer.put_nowait({"__cancelled__": True})
                except queue.Full:
                    pass
        self.log("Stop requested", level="warn", job_id=job.id)
        return True

    def stop_requested(self, job_id: str) -> bool:
        with self._lock:
            return self._stop_job_id == job_id

    # ── prompts ───────────────────────────────────────────────

    def ask(self, job: Job, prompt: dict, timeout: float = 600) -> dict | None:
        with self._lock:
            job.prompt = prompt
            job.status = JobStatus.AWAITING_INPUT
        self.publish_job()
        try:
            answer = self._answer.get(timeout=timeout)
        except queue.Empty:
            answer = None
            self.log("No answer received — cancelling", level="warn", job_id=job.id)
        finally:
            with self._lock:
                job.prompt = None
                if job.status == JobStatus.AWAITING_INPUT:
                    job.status = JobStatus.RUNNING
            self.publish_job()

        if answer is not None and answer.get("__cancelled__"):
            return None
        return answer

    def answer(self, payload: dict) -> bool:
        """Deliver an answer to a job parked in ask(). False if none is waiting."""
        with self._lock:
            job = self._job
            if job is None or job.status != JobStatus.AWAITING_INPUT:
                return False
        self._answer.put(payload)
        return True

    # ── snapshot ──────────────────────────────────────────────

    def snapshot(self) -> dict:
        with self._lock:
            return {
                "job": self._job.to_dict() if self._job else None,
                "busy": self._job is not None and self._job.is_active,
            }
