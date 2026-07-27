"""Decide when the watcher may poll, and submit cycles to the job runner."""

from __future__ import annotations

import json
import logging
import threading
from datetime import datetime, timedelta
from pathlib import Path

from .config import WatcherConfig, in_watch_window, next_window_start
from .jobs import Job, JobBusy, JobKind, JobManager, JobStatus
from .watcher import watch_job

logger = logging.getLogger("yt_transcript_dl.scheduler")

TICK_SECONDS = 20


class WatchScheduler:
    """Runs poll cycles on an interval, confined to the configured hours.

    The last poll time is persisted so a restart doesn't trigger a fresh cycle —
    the manager may restart us at any moment and YouTube would notice.
    """

    def __init__(
        self,
        jobs: JobManager,
        config_provider,
        state_path: Path,
    ) -> None:
        self._jobs = jobs
        self._config_provider = config_provider  # callable returning current WatcherConfig
        self._state_path = Path(state_path)

        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None
        self._shutdown = False

        self._last_poll_at: datetime | None = None
        self._last_result: str | None = None
        self._auto_job_id: str | None = None  # set while a scheduled (not manual) cycle runs
        # Handle of the last channel fully checked, so the next cycle resumes there.
        self._cursor: str | None = None

        self._load_state()

    # ── persistence ───────────────────────────────────────────

    def _load_state(self) -> None:
        try:
            raw = json.loads(self._state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        stamp = raw.get("last_poll_at")
        if stamp:
            try:
                self._last_poll_at = datetime.fromisoformat(stamp)
            except ValueError:
                pass
        self._last_result = raw.get("last_result")
        self._cursor = raw.get("cursor")

    def _save_state(self) -> None:
        payload = {
            "last_poll_at": self._last_poll_at.isoformat() if self._last_poll_at else None,
            "last_result": self._last_result,
            "cursor": self._cursor,
        }
        try:
            self._state_path.parent.mkdir(parents=True, exist_ok=True)
            self._state_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        except OSError as exc:
            logger.warning("Could not save watcher state: %s", exc)

    # ── scheduling maths ──────────────────────────────────────

    def due_at(self, config: WatcherConfig) -> datetime | None:
        """When the next cycle becomes due, ignoring whether the slot is free."""
        if not config.watcher_enabled:
            return None

        now = datetime.now()
        if self._last_poll_at is None:
            earliest = now
        else:
            earliest = self._last_poll_at + timedelta(minutes=config.poll_interval_minutes)
        earliest = max(earliest, now)

        if in_watch_window(config, earliest):
            return earliest
        return next_window_start(config, earliest)

    def _should_run(self, config: WatcherConfig, now: datetime) -> bool:
        if not config.watcher_enabled or not config.enabled_channels():
            return False
        if not in_watch_window(config, now):
            return False
        if self._last_poll_at is not None:
            next_due = self._last_poll_at + timedelta(minutes=config.poll_interval_minutes)
            if now < next_due:
                return False
        return True

    # ── lifecycle ─────────────────────────────────────────────

    def start(self) -> None:
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._loop, name="watch-scheduler", daemon=True)
        self._thread.start()
        logger.info("Watcher scheduler started")

    def shutdown(self) -> None:
        self._shutdown = True
        self._wake.set()

    def _loop(self) -> None:
        while not self._shutdown:
            try:
                self._tick()
            except Exception:
                logger.exception("Scheduler tick failed")
            self._wake.wait(TICK_SECONDS)
            self._wake.clear()

    def _tick(self) -> None:
        config = self._config_provider()
        now = datetime.now()

        # A scheduled cycle that overruns its window is stopped, so daytime use
        # is never slowed by background polling.
        with self._lock:
            auto_job_id = self._auto_job_id
        if auto_job_id and not in_watch_window(config, now):
            current = self._jobs.current
            if current and current.id == auto_job_id and current.is_active:
                self._jobs.log(
                    "Watch window closed — stopping this cycle; it resumes next window",
                    level="warn", job_id=auto_job_id,
                )
                self._jobs.request_stop(auto_job_id)
            return

        if self._jobs.is_busy():
            return
        if not self._should_run(config, now):
            return

        self._launch(config, manual=False)

    # ── launching cycles ──────────────────────────────────────

    def run_now(self) -> Job:
        """Start a cycle immediately, ignoring the interval and the window."""
        return self._launch(self._config_provider(), manual=True)

    def _launch(self, config: WatcherConfig, *, manual: bool) -> Job:
        label = "Watcher cycle (manual)" if manual else "Watcher cycle"

        with self._lock:
            cursor = self._cursor

        def target(ctx):
            return watch_job(
                ctx, config, start_after=cursor, on_channel_done=self._advance_cursor,
            )

        job = self._jobs.submit(
            JobKind.WATCH, label, target, on_finish=self._on_finish,
        )
        with self._lock:
            self._auto_job_id = None if manual else job.id
            self._last_poll_at = datetime.now()
        self._save_state()
        self._publish()
        return job

    def _advance_cursor(self, handle: str) -> None:
        """Record that *handle* has been checked, so a stopped cycle resumes after it."""
        with self._lock:
            self._cursor = handle
        self._save_state()

    def _on_finish(self, job: Job) -> None:
        with self._lock:
            self._auto_job_id = None
            self._last_poll_at = datetime.now()
            if job.status == JobStatus.DONE:
                self._last_result = job.message
            elif job.status == JobStatus.STOPPED:
                self._last_result = "Cycle stopped before finishing"
            else:
                self._last_result = f"Cycle failed: {job.message}"
        self._save_state()
        self._publish()

    # ── state for the UI ──────────────────────────────────────

    def _publish(self) -> None:
        self._jobs.publish({"type": "scheduler", "scheduler": self.snapshot()})

    def snapshot(self) -> dict:
        config = self._config_provider()
        now = datetime.now()
        due = self.due_at(config)
        with self._lock:
            last_poll = self._last_poll_at
            last_result = self._last_result
            cursor = self._cursor
        return {
            "resumeAfter": cursor,
            "enabled": config.watcher_enabled,
            "channelCount": len(config.enabled_channels()),
            "totalChannels": len(config.channels),
            "inWindow": in_watch_window(config, now),
            "windowEnabled": config.watch_window_enabled,
            "windowStart": config.watch_window_start,
            "windowEnd": config.watch_window_end,
            "pollIntervalMinutes": config.poll_interval_minutes,
            "lastPollAt": last_poll.isoformat(timespec="seconds") if last_poll else None,
            "lastResult": last_result,
            "nextRunAt": due.isoformat(timespec="seconds") if due else None,
        }

    def notify_config_changed(self) -> None:
        """Re-evaluate immediately after the config is edited in the UI."""
        self._wake.set()
        self._publish()
