"""Load and save the watcher configuration in ``channels.yaml``."""

from __future__ import annotations

import logging
import os
import re
import tempfile
import unicodedata
from dataclasses import dataclass, field, replace
from datetime import datetime, time as dt_time, timedelta
from pathlib import Path

import yaml

logger = logging.getLogger("yt_transcript_dl.config")

DEFAULT_CONFIG_PATH = Path("channels.yaml")

_HEADER = """\
# YouTube channels to watch for new videos.
#
# handle:       YouTube @handle, or "channel/UC..." (used by yt-dlp to list videos)
# folder:       Output subfolder name under output/ (must match existing folder)
# summary:      Summary filename in output/Summaries/
# enabled:      Set to false to temporarily stop watching a channel
#
# This file is rewritten by the web UI, so comments other than this header are lost.
"""

_TIME_RE = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")


@dataclass
class ChannelConfig:
    handle: str
    folder: str
    summary: str = ""
    enabled: bool = True

    def to_dict(self) -> dict:
        return {
            "handle": self.handle,
            "folder": self.folder,
            "summary": self.summary,
            "enabled": self.enabled,
        }


@dataclass
class WatcherConfig:
    channels: list[ChannelConfig] = field(default_factory=list)
    poll_interval_minutes: int = 120
    sleep_between_downloads: float = 61
    language: str = "en"
    output_dir: Path = field(default_factory=lambda: Path("output"))

    # Polling is confined to these hours so it never competes with interactive use.
    # A start later than the end wraps over midnight (the default 01:00–06:00 does not).
    watch_window_start: str = "01:00"
    watch_window_end: str = "06:00"
    watch_window_enabled: bool = True
    watcher_enabled: bool = True

    # How many recent videos to inspect per channel each cycle.
    check_limit: int = 15

    def enabled_channels(self) -> list[ChannelConfig]:
        return [ch for ch in self.channels if ch.enabled]

    def to_dict(self) -> dict:
        """Serialise the settings that live in channels.yaml (not output_dir)."""
        return {
            "channels": [ch.to_dict() for ch in self.channels],
            "poll_interval_minutes": self.poll_interval_minutes,
            "sleep_between_downloads": self.sleep_between_downloads,
            "language": self.language,
            "check_limit": self.check_limit,
            "watcher_enabled": self.watcher_enabled,
            "watch_window_enabled": self.watch_window_enabled,
            "watch_window_start": self.watch_window_start,
            "watch_window_end": self.watch_window_end,
        }


def parse_time(value: str, fallback: str) -> dt_time:
    """Parse ``HH:MM``, falling back to *fallback* when malformed."""
    match = _TIME_RE.match(str(value).strip())
    if not match:
        logger.warning("Invalid time %r — using %s", value, fallback)
        match = _TIME_RE.match(fallback)
    return dt_time(int(match.group(1)), int(match.group(2)))


def load_config(config_path: Path, output_dir: Path | None = None) -> WatcherConfig:
    """Read *config_path*; a missing file yields defaults with no channels."""
    if not Path(config_path).exists():
        logger.warning("Config file not found: %s — starting with defaults", config_path)
        raw: dict = {}
    else:
        raw = yaml.safe_load(Path(config_path).read_text(encoding="utf-8")) or {}

    channels = [
        ChannelConfig(
            handle=ch["handle"],
            folder=ch["folder"],
            summary=ch.get("summary", ""),
            enabled=bool(ch.get("enabled", True)),
        )
        for ch in raw.get("channels", [])
        if ch.get("handle") and ch.get("folder")
    ]

    config = WatcherConfig(
        channels=channels,
        poll_interval_minutes=int(raw.get("poll_interval_minutes", 120)),
        sleep_between_downloads=float(raw.get("sleep_between_downloads", 61)),
        language=raw.get("language", "en"),
        check_limit=int(raw.get("check_limit", 15)),
        watcher_enabled=bool(raw.get("watcher_enabled", True)),
        watch_window_enabled=bool(raw.get("watch_window_enabled", True)),
        watch_window_start=str(raw.get("watch_window_start", "01:00")),
        watch_window_end=str(raw.get("watch_window_end", "06:00")),
    )
    if output_dir is not None:
        config.output_dir = Path(output_dir)

    return config


def save_config(config_path: Path, config: WatcherConfig) -> None:
    """Write *config* to *config_path* atomically, preserving the header comment."""
    path = Path(config_path)
    path.parent.mkdir(parents=True, exist_ok=True)

    body = yaml.safe_dump(
        config.to_dict(),
        sort_keys=False,
        allow_unicode=True,
        default_flow_style=False,
    )

    # Write to a sibling temp file then replace, so a crash mid-write can't
    # truncate the live config (the manager kills us with SIGKILL).
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=".channels-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(_HEADER)
            fh.write("\n")
            fh.write(body)
        os.replace(tmp_name, path)
    except BaseException:
        Path(tmp_name).unlink(missing_ok=True)
        raise

    logger.info("Saved %d channel(s) to %s", len(config.channels), path)


def in_watch_window(config: WatcherConfig, now: datetime | None = None) -> bool:
    """Return True if *now* falls inside the configured polling window."""
    if not config.watch_window_enabled:
        return True

    now = now or datetime.now()
    start = parse_time(config.watch_window_start, "01:00")
    end = parse_time(config.watch_window_end, "06:00")
    current = now.time()

    if start == end:  # zero-width window is treated as always-open
        return True
    if start < end:
        return start <= current < end
    return current >= start or current < end  # wraps midnight


def next_window_start(config: WatcherConfig, now: datetime | None = None) -> datetime:
    """Return the next datetime at which the polling window opens."""
    now = now or datetime.now()
    if not config.watch_window_enabled:
        return now

    start = parse_time(config.watch_window_start, "01:00")
    candidate = now.replace(hour=start.hour, minute=start.minute, second=0, microsecond=0)
    if candidate <= now:
        candidate += timedelta(days=1)
    return candidate


def merge_channel(config: WatcherConfig, channel: ChannelConfig) -> bool:
    """Add *channel* if its handle and folder are both new. Returns True if added."""
    handle = channel.handle.strip().lower()
    for existing in config.channels:
        if existing.handle.strip().lower() == handle or existing.folder == channel.folder:
            return False
    config.channels.append(channel)
    return True


def summary_name_for(folder: str) -> str:
    """Derive the conventional summary filename for a channel folder.

    Accents are folded to ASCII so "Dr Gabor Maté" gives "Dr-Gabor-Mate-Summary.md",
    matching the naming already used in output/Summaries.
    """
    folded = unicodedata.normalize("NFKD", folder)
    ascii_only = "".join(ch for ch in folded if not unicodedata.combining(ch))
    slug = re.sub(r"[^A-Za-z0-9]+", "-", ascii_only).strip("-")
    return f"{slug}-Summary.md" if slug else "Summary.md"


__all__ = [
    "ChannelConfig",
    "WatcherConfig",
    "DEFAULT_CONFIG_PATH",
    "load_config",
    "save_config",
    "in_watch_window",
    "next_window_start",
    "merge_channel",
    "summary_name_for",
    "parse_time",
    "replace",
]
