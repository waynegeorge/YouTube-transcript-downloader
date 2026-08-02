"""Launch watcher cycles on demand and remember how the last one went.

Nothing here runs on a timer — updates start only when the user asks, either
for every enabled channel or for a single one.
"""

from __future__ import annotations

import json
import logging
import threading
from datetime import datetime
from pathlib import Path

from .jobs import Job, JobKind, JobManager, JobStatus
from .watcher import update_channel_job, watch_job

logger = logging.getLogger("yt_transcript_dl.runner")


class WatchRunner:
    """Submits manual watcher jobs and persists last-run state across restarts."""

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
        self._last_run_at: datetime | None = None
        self._last_result: str | None = None
        # Handle of the last channel fully checked, so a stopped full sweep
        # resumes there instead of re-checking the channels before it.
        self._cursor: str | None = None

        self._load_state()

    # ── persistence ───────────────────────────────────────────

    def _load_state(self) -> None:
        try:
            raw = json.loads(self._state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        stamp = raw.get("last_run_at") or raw.get("last_poll_at")  # old key
        if stamp:
            try:
                self._last_run_at = datetime.fromisoformat(stamp)
            except ValueError:
                pass
        self._last_result = raw.get("last_result")
        self._cursor = raw.get("cursor")

    def _save_state(self) -> None:
        payload = {
            "last_run_at": self._last_run_at.isoformat() if self._last_run_at else None,
            "last_result": self._last_result,
            "cursor": self._cursor,
        }
        try:
            self._state_path.parent.mkdir(parents=True, exist_ok=True)
            self._state_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        except OSError as exc:
            logger.warning("Could not save watcher state: %s", exc)

    # ── launching cycles ──────────────────────────────────────

    def run_all(self) -> Job:
        """Check every enabled channel once, resuming after the last one checked."""
        config = self._config_provider()
        with self._lock:
            cursor = self._cursor

        def target(ctx):
            return watch_job(
                ctx, config, start_after=cursor, on_channel_done=self._advance_cursor,
            )

        return self._submit("Update all channels", target)

    def run_channel(self, handle: str) -> Job:
        """Check a single channel, whether or not it is enabled."""
        config = self._config_provider()
        key = handle.strip().lower()
        channel = next(
            (ch for ch in config.channels if ch.handle.strip().lower() == key),
            None,
        )
        if channel is None:
            raise LookupError(f"Unknown channel: {handle}")

        def target(ctx):
            return update_channel_job(ctx, config, channel)

        return self._submit(f"Update {channel.handle}", target)

    def _submit(self, label: str, target) -> Job:
        job = self._jobs.submit(JobKind.WATCH, label, target, on_finish=self._on_finish)
        with self._lock:
            self._last_run_at = datetime.now()
        self._save_state()
        self._publish()
        return job

    def _advance_cursor(self, handle: str) -> None:
        """Record that *handle* has been checked, so a stopped sweep resumes after it."""
        with self._lock:
            self._cursor = handle
        self._save_state()

    def _on_finish(self, job: Job) -> None:
        with self._lock:
            self._last_run_at = datetime.now()
            if job.status == JobStatus.DONE:
                self._last_result = job.message
            elif job.status == JobStatus.STOPPED:
                self._last_result = "Update stopped before finishing"
            else:
                self._last_result = f"Update failed: {job.message}"
        self._save_state()
        self._publish()

    # ── state for the UI ──────────────────────────────────────

    def _publish(self) -> None:
        self._jobs.publish({"type": "watcher", "watcher": self.snapshot()})

    def snapshot(self) -> dict:
        config = self._config_provider()
        with self._lock:
            last_run = self._last_run_at
            last_result = self._last_result
            cursor = self._cursor
        return {
            "resumeAfter": cursor,
            "channelCount": len(config.enabled_channels()),
            "totalChannels": len(config.channels),
            "lastRunAt": last_run.isoformat(timespec="seconds") if last_run else None,
            "lastResult": last_result,
        }

    def notify_config_changed(self) -> None:
        """Refresh the UI's watcher card after the config is edited."""
        self._publish()
