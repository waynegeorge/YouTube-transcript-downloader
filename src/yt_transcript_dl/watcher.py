"""Poll tracked YouTube channels for new videos and download their transcripts."""

from __future__ import annotations

import concurrent.futures
import logging
from datetime import datetime
from pathlib import Path
from typing import Callable

from .config import (  # re-exported for the existing CLI and tools
    ChannelConfig,
    WatcherConfig,
    load_config,
    save_config,
)
from .file_writer import sanitise_filename, write_transcript
from .formatter import format_markdown
from .jobs import JobContext
from .metadata import fetch_metadata
from .transcript import (
    RateLimited,
    TranscriptFetchFailed,
    TranscriptUnavailable,
    VideoSkipped,
    fetch_transcript,
)
from .url_parser import InputType, ParsedInput
from .video_lister import iter_video_ids

logger = logging.getLogger("yt_transcript_dl.watcher")

LIST_TIMEOUT = 60


def existing_video_ids(channel_dir: Path) -> set[str]:
    """Return the video IDs of transcripts already on disk, read from filenames."""
    ids: set[str] = set()
    if not channel_dir.exists():
        return ids
    for path in channel_dir.glob("*.md"):
        name = path.stem
        if name.endswith("]") and "[" in name:
            video_id = name.rsplit("[", 1)[1].rstrip("]")
            if video_id:
                ids.add(video_id)
    return ids


def _recent_video_ids(handle: str, limit: int) -> list[str]:
    """Fetch the most recent video IDs for *handle*, with a hard timeout.

    yt-dlp can hang on a throttled channel page, so the call runs on a worker
    thread that we abandon rather than wait on.
    """
    parsed = ParsedInput(InputType.CHANNEL, handle)

    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(lambda: list(iter_video_ids(parsed, limit=limit)))
        try:
            return future.result(timeout=LIST_TIMEOUT)
        finally:
            # Don't block shutdown on an abandoned yt-dlp call.
            pool.shutdown(wait=False, cancel_futures=True)


def check_channel(
    ctx: JobContext,
    channel: ChannelConfig,
    output_dir: Path,
    *,
    language: str = "en",
    sleep: float = 61,
    check_limit: int = 15,
    cookie_file: Path | None = None,
    on_saved: Callable[[], None] | None = None,
) -> list[str]:
    """Download transcripts for any videos of *channel* not already on disk.

    Returns the list of newly downloaded video IDs.
    """
    channel_dir = output_dir / sanitise_filename(channel.folder)
    known = existing_video_ids(channel_dir)

    ctx.status(f"Checking {channel.handle}…")
    ctx.log(f"Checking {channel.handle} ({len(known)} existing transcripts)")

    try:
        recent = _recent_video_ids(channel.handle, check_limit)
    except concurrent.futures.TimeoutError:
        ctx.log(f"  Timed out listing videos for {channel.handle} — will retry next cycle",
                level="warn")
        return []
    except Exception as exc:
        ctx.log(f"  Failed to list videos for {channel.handle}: {exc}", level="warn")
        return []

    new_ids = [vid for vid in recent if vid not in known]
    if not new_ids:
        ctx.log(f"  No new videos for {channel.handle}")
        return []

    ctx.log(f"  Found {len(new_ids)} new video(s) for {channel.handle}")
    downloaded: list[str] = []

    for index, video_id in enumerate(new_ids, start=1):
        ctx.check_stop()

        try:
            meta = fetch_metadata(video_id, cookie_file=cookie_file)
        except Exception as exc:
            ctx.log(f"  Failed to fetch metadata for {video_id} — skipping ({exc})",
                    level="warn")
            continue

        transcript_text: str | None = None
        try:
            transcript_text = fetch_transcript(
                video_id, language=language,
                cookie_file=cookie_file if meta.signed_in else None,
            )
        except TranscriptUnavailable:
            pass  # a placeholder is written instead
        except VideoSkipped:
            ctx.log(f"  Skipping video: {meta.title}", level="warn")
            continue
        except RateLimited as exc:
            ctx.log(f"  Rate-limited — stopping downloads for {channel.handle} ({exc})",
                    level="error")
            raise
        except TranscriptFetchFailed as exc:
            # Nothing is written, so the next update picks this video up again.
            # Left uncaught, one network blip would end the whole sweep.
            ctx.log(f"  Network error on {meta.title} — will retry next update ({exc})",
                    level="warn")
            if index < len(new_ids):
                ctx.sleep(sleep)
            continue

        markdown = format_markdown(meta, transcript_text)
        write_transcript(output_dir, channel.folder, meta.title, meta.video_id, markdown)
        downloaded.append(video_id)
        ctx.log(f"  Downloaded: {meta.title}" + (" (signed in)" if meta.signed_in else ""))
        if on_saved is not None:
            on_saved()

        if index < len(new_ids):
            ctx.sleep(sleep)

    return downloaded


def rotate_channels(
    channels: list[ChannelConfig], start_after: str | None
) -> list[ChannelConfig]:
    """Order *channels* so the one after *start_after* comes first.

    A full sweep of every channel takes longer than one night's watch window,
    so each cycle picks up after the last channel the previous cycle finished.
    Without this, channels near the end of the list would never be reached.
    """
    if not start_after or not channels:
        return list(channels)

    key = start_after.strip().lower()
    for index, channel in enumerate(channels):
        if channel.handle.strip().lower() == key:
            return channels[index + 1:] + channels[: index + 1]
    return list(channels)  # the cursor channel is gone; start from the top


def run_poll_cycle(
    ctx: JobContext,
    config: WatcherConfig,
    *,
    start_after: str | None = None,
    on_channel_done: Callable[[str], None] | None = None,
) -> dict[str, list[str]]:
    """Check every enabled channel once. Returns handle → new video IDs."""
    results: dict[str, list[str]] = {}
    channels = rotate_channels(config.enabled_channels(), start_after)

    if start_after and channels:
        ctx.log(f"Resuming after {start_after} — {len(channels)} channel(s) to check")
    else:
        ctx.log(f"Poll cycle starting — {len(channels)} channel(s)")
    ctx.progress(0, len(channels))

    saved_total = 0

    for index, channel in enumerate(channels, start=1):
        ctx.check_stop()
        try:
            new_ids = check_channel(
                ctx, channel, config.output_dir,
                language=config.language,
                sleep=config.sleep_between_downloads,
                check_limit=config.check_limit,
                cookie_file=config.cookie_file,
                on_saved=lambda: ctx.counts(saved=saved_total + 1),
            )
        except RateLimited:
            ctx.log("Rate-limited by YouTube — ending this cycle early", level="error")
            ctx.progress(index, len(channels))
            break
        finally:
            # Advance the cursor even on failure, so one bad channel can't
            # stall the rotation and starve everything behind it.
            if on_channel_done is not None:
                on_channel_done(channel.handle)

        if new_ids:
            results[channel.handle] = new_ids
        saved_total += len(new_ids)
        ctx.counts(saved=saved_total)
        ctx.progress(index, len(channels))

        if index < len(channels):
            ctx.sleep(config.sleep_between_downloads)

    return results


def summarise_results(config: WatcherConfig, results: dict[str, list[str]]) -> str:
    """Build the completion message, naming the summaries that need updating."""
    if not results:
        return "No new videos found."

    total = sum(len(ids) for ids in results.values())
    summaries = sorted({
        ch.summary for ch in config.channels if ch.handle in results and ch.summary
    })
    message = f"{total} new transcript(s) across {len(results)} channel(s)."
    if summaries:
        message += f" Summaries needing update: {', '.join(summaries)}"
    return message


def update_channel_job(ctx: JobContext, config: WatcherConfig, channel: ChannelConfig) -> str:
    """Job body for a manual, single-channel update."""
    ctx.progress(0, 1)
    saved = 0

    def on_saved() -> None:
        nonlocal saved
        saved += 1
        ctx.counts(saved=saved)

    try:
        new_ids = check_channel(
            ctx, channel, config.output_dir,
            language=config.language,
            sleep=config.sleep_between_downloads,
            check_limit=config.check_limit,
            cookie_file=config.cookie_file,
            on_saved=on_saved,
        )
    except RateLimited:
        ctx.log("Rate-limited by YouTube — stopping this update", level="error")
        ctx.progress(1, 1)
        return f"Rate-limited after {saved} download(s) for {channel.handle}."

    ctx.progress(1, 1)
    if not new_ids:
        return f"No new videos for {channel.handle}."
    message = f"{len(new_ids)} new transcript(s) for {channel.handle}."
    if channel.summary:
        message += f" Summary needing update: {channel.summary}"
    return message


def watch_job(
    ctx: JobContext,
    config: WatcherConfig,
    *,
    start_after: str | None = None,
    on_channel_done: Callable[[str], None] | None = None,
) -> str:
    """Job body for one watcher poll cycle."""
    started = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    ctx.log(f"=== Watcher cycle {started} ===")
    results = run_poll_cycle(
        ctx, config, start_after=start_after, on_channel_done=on_channel_done,
    )
    message = summarise_results(config, results)
    ctx.log(f"=== Watcher cycle complete: {message} ===")
    return message


__all__ = [
    "ChannelConfig",
    "WatcherConfig",
    "load_config",
    "save_config",
    "check_channel",
    "run_poll_cycle",
    "rotate_channels",
    "summarise_results",
    "update_channel_job",
    "watch_job",
    "existing_video_ids",
]
