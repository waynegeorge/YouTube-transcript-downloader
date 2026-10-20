"""Load and save the watcher configuration in ``channels.yaml``."""

from __future__ import annotations

import logging
import os
import re
import tempfile
import unicodedata
from dataclasses import dataclass, field, replace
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
    sleep_between_downloads: float = 61
    language: str = "en"
    output_dir: Path = field(default_factory=lambda: Path("output"))
    # Signed-in cookies for members-only videos. Like output_dir this is never
    # written to channels.yaml; the file itself lives in the state directory.
    cookie_file: Path | None = None

    # How many recent videos to inspect per channel each cycle.
    check_limit: int = 15

    def enabled_channels(self) -> list[ChannelConfig]:
        return [ch for ch in self.channels if ch.enabled]

    def to_dict(self) -> dict:
        """Serialise the settings that live in channels.yaml (not output_dir)."""
        return {
            "channels": [ch.to_dict() for ch in self.channels],
            "sleep_between_downloads": self.sleep_between_downloads,
            "language": self.language,
            "check_limit": self.check_limit,
        }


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
        sleep_between_downloads=float(raw.get("sleep_between_downloads", 61)),
        language=raw.get("language", "en"),
        check_limit=int(raw.get("check_limit", 15)),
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
    "merge_channel",
    "summary_name_for",
    "replace",
]
