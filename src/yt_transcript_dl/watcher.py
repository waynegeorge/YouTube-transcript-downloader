"""Watch YouTube channels for new videos and download transcripts automatically."""

from __future__ import annotations

import concurrent.futures
import logging
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import scrapetube
import yaml

from .file_writer import sanitise_filename, write_transcript
from .formatter import format_markdown
from .metadata import fetch_metadata
from .transcript import RateLimited, TranscriptUnavailable, VideoSkipped, fetch_transcript

logger = logging.getLogger("yt_transcript_dl.watcher")

SCRAPETUBE_TIMEOUT = 30


@dataclass
class ChannelConfig:
    handle: str
    folder: str
    summary: str
    enabled: bool = True


@dataclass
class WatcherConfig:
    channels: list[ChannelConfig] = field(default_factory=list)
    poll_interval_minutes: int = 120
    sleep_between_downloads: float = 61
    language: str = "en"
    output_dir: Path = field(default_factory=lambda: Path("output"))


def load_config(config_path: Path, output_dir: Path | None = None) -> WatcherConfig:
    with open(config_path, encoding="utf-8") as f:
        raw = yaml.safe_load(f)

    channels = []
    for ch in raw.get("channels", []):
        channels.append(ChannelConfig(
            handle=ch["handle"],
            folder=ch["folder"],
            summary=ch.get("summary", ""),
            enabled=ch.get("enabled", True),
        ))

    config = WatcherConfig(
        channels=channels,
        poll_interval_minutes=raw.get("poll_interval_minutes", 120),
        sleep_between_downloads=raw.get("sleep_between_downloads", 61),
        language=raw.get("language", "en"),
    )
    if output_dir is not None:
        config.output_dir = output_dir

    return config


def _get_existing_video_ids(channel_dir: Path) -> set[str]:
    """Scan existing transcript files and extract video IDs from filenames."""
    ids = set()
    if not channel_dir.exists():
        return ids
    for f in channel_dir.glob("*.md"):
        name = f.stem
        if name.endswith("]") and "[" in name:
            vid = name.rsplit("[", 1)[1].rstrip("]")
            if vid:
                ids.add(vid)
    return ids


def _get_recent_video_ids(handle: str, limit: int = 15) -> list[str]:
    """Fetch the most recent video IDs from a channel using scrapetube.

    Uses a thread-based timeout to avoid hanging indefinitely.
    """
    channel_url = f"https://www.youtube.com/{handle}"

    def _fetch():
        videos = scrapetube.get_channel(channel_url=channel_url, limit=limit)
        return [v["videoId"] for v in videos]

    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(_fetch)
        return future.result(timeout=SCRAPETUBE_TIMEOUT)


def check_channel(
    channel: ChannelConfig,
    output_dir: Path,
    language: str = "en",
    sleep: float = 61,
    check_limit: int = 15,
) -> list[str]:
    """Check a single channel for new videos and download any new transcripts.

    Returns a list of newly downloaded video IDs.
    """
    channel_dir = output_dir / sanitise_filename(channel.folder)
    existing_ids = _get_existing_video_ids(channel_dir)

    logger.info("Checking %s (%d existing transcripts)", channel.handle, len(existing_ids))

    try:
        recent_ids = _get_recent_video_ids(channel.handle, limit=check_limit)
    except Exception:
        logger.exception("Failed to list videos for %s", channel.handle)
        return []

    new_ids = [vid for vid in recent_ids if vid not in existing_ids]
    if not new_ids:
        logger.info("  No new videos for %s", channel.handle)
        return []

    logger.info("  Found %d new video(s) for %s", len(new_ids), channel.handle)
    downloaded = []

    for video_id in new_ids:
        try:
            meta = fetch_metadata(video_id)
        except Exception:
            logger.error("  Failed to fetch metadata for %s — skipping", video_id)
            continue

        transcript_text: str | None = None
        try:
            transcript_text = fetch_transcript(video_id, language=language)
        except TranscriptUnavailable:
            pass
        except VideoSkipped:
            logger.warning("  Skipping video: %s", meta.title)
            continue
        except RateLimited:
            logger.error("  Rate-limited — stopping downloads for %s", channel.handle)
            break

        markdown = format_markdown(meta, transcript_text)
        write_transcript(output_dir, channel.folder, meta.title, meta.video_id, markdown)
        downloaded.append(video_id)
        logger.info("  Downloaded: %s", meta.title)

        if sleep > 0 and len(downloaded) < len(new_ids):
            time.sleep(sleep)

    return downloaded


def run_poll_cycle(config: WatcherConfig) -> dict[str, list[str]]:
    """Run one complete poll cycle across all enabled channels.

    Returns a dict mapping channel handle to list of newly downloaded video IDs.
    """
    results: dict[str, list[str]] = {}
    enabled = [ch for ch in config.channels if ch.enabled]

    logger.info("=== Poll cycle starting: %s (%d channels) ===",
                datetime.now().strftime("%Y-%m-%d %H:%M:%S"), len(enabled))

    for i, channel in enumerate(enabled):
        new_ids = check_channel(
            channel,
            config.output_dir,
            language=config.language,
            sleep=config.sleep_between_downloads,
        )
        if new_ids:
            results[channel.handle] = new_ids
        if i < len(enabled) - 1:
            time.sleep(config.sleep_between_downloads)

    if results:
        total = sum(len(v) for v in results.values())
        logger.info("=== Poll cycle complete: %d new transcript(s) ===", total)
        summaries_needing_update = set()
        for ch in config.channels:
            if ch.handle in results:
                summaries_needing_update.add(ch.summary)
        if summaries_needing_update:
            logger.info("Summaries needing update: %s", ", ".join(sorted(summaries_needing_update)))
    else:
        logger.info("=== Poll cycle complete: no new videos ===")

    return results


def run_watcher(config: WatcherConfig) -> None:
    """Run the watcher loop indefinitely, polling at the configured interval."""
    logger.info("Watcher started — polling every %d minutes", config.poll_interval_minutes)
    logger.info("Output directory: %s", config.output_dir.resolve())
    logger.info("Watching %d channel(s)", sum(1 for ch in config.channels if ch.enabled))

    while True:
        try:
            run_poll_cycle(config)
        except KeyboardInterrupt:
            raise
        except Exception:
            logger.exception("Error during poll cycle")

        next_poll = datetime.now().strftime("%H:%M:%S")
        logger.info("Next poll in %d minutes (sleeping until ~%s)",
                     config.poll_interval_minutes, next_poll)
        try:
            time.sleep(config.poll_interval_minutes * 60)
        except KeyboardInterrupt:
            logger.info("Watcher stopped by user")
            break
