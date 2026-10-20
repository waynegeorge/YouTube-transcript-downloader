"""Application state: owns the config, the job manager and the watch runner."""

from __future__ import annotations

import logging
import threading
from pathlib import Path

from .config import (
    ChannelConfig,
    WatcherConfig,
    load_config,
    merge_channel,
    save_config,
    summary_name_for,
)
from .cookies import COOKIE_FILENAME, cookie_file_status, save_cookie_file
from .downloader import DownloadRequest, run_download
from .file_writer import sanitise_filename
from .history import add_url, load_history
from .jobs import Job, JobKind, JobManager
from .runner import WatchRunner
from .url_parser import parse_input
from .watcher import existing_video_ids

logger = logging.getLogger("yt_transcript_dl.app")


class App:
    """Everything the HTTP layer needs, with config access serialised."""

    def __init__(
        self,
        config_path: Path,
        output_dir: Path,
        state_path: Path,
    ) -> None:
        self.config_path = Path(config_path)
        self.output_dir = Path(output_dir)
        self.state_path = Path(state_path)
        # Beside the watcher state, so it sits in the git-ignored state/ folder.
        self.cookie_path = self.state_path.parent / COOKIE_FILENAME

        self._config_lock = threading.RLock()
        self._config = self._load()

        self.jobs = JobManager()
        self.watch_runner = WatchRunner(self.jobs, self.get_config, self.state_path)

    # ── config access ─────────────────────────────────────────

    def _load(self) -> WatcherConfig:
        config = load_config(self.config_path, output_dir=self.output_dir)
        config.cookie_file = self.cookie_path if self.cookie_path.is_file() else None
        return config

    def get_config(self) -> WatcherConfig:
        with self._config_lock:
            return self._config

    def reload_config(self) -> WatcherConfig:
        with self._config_lock:
            self._config = self._load()
        self.watch_runner.notify_config_changed()
        return self._config

    def _persist(self) -> None:
        """Save the current config. Caller must hold the config lock."""
        save_config(self.config_path, self._config)
        self.watch_runner.notify_config_changed()

    # ── channels ──────────────────────────────────────────────

    def list_channels(self) -> list[dict]:
        with self._config_lock:
            channels = list(self._config.channels)

        rows = []
        for channel in channels:
            folder = self.output_dir / sanitise_filename(channel.folder)
            rows.append({
                "handle": channel.handle,
                "folder": channel.folder,
                "summary": channel.summary,
                "enabled": channel.enabled,
                "transcriptCount": len(existing_video_ids(folder)),
                "folderExists": folder.exists(),
            })
        return rows

    def upsert_channel(
        self,
        handle: str,
        folder: str,
        summary: str | None = None,
        enabled: bool = True,
        *,
        original_handle: str | None = None,
    ) -> dict:
        """Add a channel, or update the one identified by *original_handle*."""
        handle = handle.strip()
        folder = sanitise_filename(folder.strip())
        if not handle or not folder:
            raise ValueError("Both a handle and a folder are required.")
        if not (handle.startswith("@") or handle.startswith("channel/")):
            raise ValueError('Handle must start with "@" or "channel/".')

        summary = (summary or "").strip() or summary_name_for(folder)

        with self._config_lock:
            key = (original_handle or handle).strip().lower()
            existing = next(
                (ch for ch in self._config.channels if ch.handle.strip().lower() == key),
                None,
            )

            if existing is not None and original_handle is None:
                raise ValueError(f"{handle} is already in the watch list.")

            clash = next(
                (ch for ch in self._config.channels
                 if ch is not existing and ch.handle.strip().lower() == handle.lower()),
                None,
            )
            if clash is not None:
                raise ValueError(f"{handle} is already in the watch list.")

            if existing is None:
                self._config.channels.append(
                    ChannelConfig(handle=handle, folder=folder,
                                  summary=summary, enabled=enabled)
                )
                action = "added"
            else:
                existing.handle = handle
                existing.folder = folder
                existing.summary = summary
                existing.enabled = enabled
                action = "updated"

            self._persist()

        logger.info("Channel %s: %s (%s)", action, handle, folder)
        return {"action": action, "handle": handle}

    def set_channel_enabled(self, handle: str, enabled: bool) -> bool:
        key = handle.strip().lower()
        with self._config_lock:
            for channel in self._config.channels:
                if channel.handle.strip().lower() == key:
                    channel.enabled = enabled
                    self._persist()
                    return True
        return False

    def remove_channel(self, handle: str) -> bool:
        key = handle.strip().lower()
        with self._config_lock:
            before = len(self._config.channels)
            self._config.channels = [
                ch for ch in self._config.channels if ch.handle.strip().lower() != key
            ]
            if len(self._config.channels) == before:
                return False
            self._persist()
        logger.info("Channel removed: %s", handle)
        return True

    def enrol_channel(self, handle: str, folder: str) -> bool:
        """Add a freshly downloaded channel to the watch list, if it's new."""
        channel = ChannelConfig(
            handle=handle.strip(),
            folder=sanitise_filename(folder),
            summary=summary_name_for(folder),
            enabled=True,
        )
        with self._config_lock:
            if not merge_channel(self._config, channel):
                return False
            self._persist()

        self.jobs.log(f"Added {channel.handle} to the watch list")
        return True

    # ── settings ──────────────────────────────────────────────

    def update_settings(self, payload: dict) -> dict:
        """Apply watcher settings from the UI. Unknown keys are ignored."""
        with self._config_lock:
            config = self._config

            if "sleepBetweenDownloads" in payload:
                config.sleep_between_downloads = _positive_number(
                    payload["sleepBetweenDownloads"], "Sleep between downloads",
                )
            if "checkLimit" in payload:
                config.check_limit = _positive_int(
                    payload["checkLimit"], "Videos to check", minimum=1,
                )
            if "language" in payload:
                language = str(payload["language"]).strip()
                if language:
                    config.language = language

            self._persist()

        return self.watch_runner.snapshot()

    # ── sign-in cookies ───────────────────────────────────────

    def _ensure_idle_for_cookies(self) -> None:
        # yt-dlp rewrites the cookie file when a request finishes, so a running
        # job would overwrite a fresh upload with the cookies it started with.
        if self.jobs.is_busy():
            raise ValueError("Stop the running job before changing the cookies.")

    def save_cookies(self, text: str) -> dict:
        self._ensure_idle_for_cookies()
        count = save_cookie_file(self.cookie_path, text)
        with self._config_lock:
            self._config.cookie_file = self.cookie_path
        logger.info("Saved %d YouTube cookie(s) to %s", count, self.cookie_path)
        return {"kept": count, **cookie_file_status(self.cookie_path)}

    def remove_cookies(self) -> dict:
        self._ensure_idle_for_cookies()
        self.cookie_path.unlink(missing_ok=True)
        with self._config_lock:
            self._config.cookie_file = None
        logger.info("Removed YouTube cookies")
        return cookie_file_status(None)

    # ── jobs ──────────────────────────────────────────────────

    def start_download(self, payload: dict) -> Job:
        url = str(payload.get("url", "")).strip()
        if not url:
            raise ValueError("Please enter a YouTube URL.")

        # Fail here rather than inside the job, so the form can show the error.
        parse_input(url)

        config = self.get_config()
        request = DownloadRequest(
            url=url,
            output_dir=self.output_dir,
            language=str(payload.get("language") or config.language).strip() or "en",
            limit=_optional_int(payload.get("limit"), "Limit"),
            start=_optional_int(payload.get("start"), "Start") or 1,
            sleep=_positive_number(
                payload.get("sleep", config.sleep_between_downloads), "Sleep",
            ),
            skip_existing=bool(payload.get("skipExisting", True)),
            cookie_file=config.cookie_file,
        )
        if request.start < 1:
            raise ValueError("Start must be 1 or greater.")

        add_url(url)

        def target(ctx):
            return run_download(ctx, request, on_channel_downloaded=self.enrol_channel)

        return self.jobs.submit(JobKind.DOWNLOAD, url, target)

    def history(self) -> list[str]:
        return load_history()

    # ── snapshot ──────────────────────────────────────────────

    def snapshot(self) -> dict:
        config = self.get_config()
        state = self.jobs.snapshot()
        return {
            "job": state["job"],
            "busy": state["busy"],
            "watcher": self.watch_runner.snapshot(),
            "settings": {
                "language": config.language,
                "sleepBetweenDownloads": config.sleep_between_downloads,
                "checkLimit": config.check_limit,
                "outputDir": str(self.output_dir.resolve()),
                "configPath": str(self.config_path.resolve()),
                "cookies": cookie_file_status(config.cookie_file),
            },
            "history": self.history(),
            "log": self.jobs.recent_log(),
        }


# ── validation helpers ────────────────────────────────────────

def _positive_int(value, label: str, minimum: int = 1) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise ValueError(f"{label} must be a whole number.") from None
    if number < minimum:
        raise ValueError(f"{label} must be {minimum} or greater.")
    return number


def _positive_number(value, label: str) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{label} must be a number.") from None
    if number < 0:
        raise ValueError(f"{label} cannot be negative.")
    return number


def _optional_int(value, label: str) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        raise ValueError(f"{label} must be a whole number.") from None
