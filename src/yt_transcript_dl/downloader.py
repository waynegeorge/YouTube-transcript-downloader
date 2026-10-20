"""The manual-download job body, driven by the web UI."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .file_writer import sanitise_filename, video_id_exists, write_transcript
from .formatter import format_markdown
from .jobs import JobCancelled, JobContext
from .metadata import SignInRequired, fetch_metadata
from .transcript import (
    RateLimited,
    TranscriptFetchFailed,
    TranscriptUnavailable,
    VideoSkipped,
    fetch_transcript,
)
from .url_parser import InputType, parse_input
from .video_lister import iter_video_ids

logger = logging.getLogger("yt_transcript_dl.downloader")

# A long run is normally interrupted by RateLimited, but throttling can also show
# up as a run of plain network failures. Stopping beats burning through hundreds
# of videos that are all going to fail.
MAX_CONSECUTIVE_FAILURES = 5


@dataclass
class DownloadRequest:
    url: str
    output_dir: Path
    language: str = "en"
    limit: int | None = None
    start: int = 1
    sleep: float = 61
    skip_existing: bool = True
    cookie_file: Path | None = None


def run_download(
    ctx: JobContext,
    request: DownloadRequest,
    *,
    on_channel_downloaded: Callable[[str, str], None] | None = None,
) -> str:
    """Download transcripts for *request*, reporting progress through *ctx*.

    *on_channel_downloaded* is called with ``(handle, folder)`` once a channel
    URL has yielded at least one transcript, so it can be added to the watch list.
    """
    parsed = parse_input(request.url)
    ctx.log(f"Input type: {parsed.input_type.name}")
    ctx.status("Listing videos…")

    video_ids = list(iter_video_ids(parsed, limit=request.limit))
    listed_total = len(video_ids)
    if listed_total == 0:
        return "No videos found."

    ctx.check_stop()

    if request.start > 1:
        video_ids = video_ids[request.start - 1:]
        ctx.log(
            f"Starting from video {request.start} of {listed_total} "
            f"({len(video_ids)} remaining)."
        )

    # Mirrors the old GUI prompt: with no explicit limit, let the user cap the run.
    if request.limit is None and len(video_ids) > 1:
        answer = ctx.ask({
            "kind": "limit",
            "total": len(video_ids),
            "message": f"Found {len(video_ids)} video(s). How many would you like to download?",
        })
        if answer is None:
            raise JobCancelled()
        count = answer.get("count")
        if isinstance(count, int) and count > 0:
            video_ids = video_ids[:count]
            ctx.log(f"Downloading {len(video_ids)} of {listed_total} video(s).")
        else:
            ctx.log(f"Downloading all {len(video_ids)} video(s).")
    else:
        ctx.log(f"Found {len(video_ids)} video(s).")

    total = len(video_ids)
    ctx.progress(0, total)

    saved = skipped = failed = 0
    consecutive_failures = 0
    channel_folder: str | None = None

    for idx, video_id in enumerate(video_ids, start=1):
        ctx.check_stop()
        ctx.status(f"Processing video {idx} of {total}…")

        if request.skip_existing and video_id_exists(request.output_dir, video_id):
            ctx.log(f"Skipped (already downloaded): {video_id}")
            skipped += 1
            ctx.counts(skipped=skipped)
            ctx.progress(idx, total)
            continue

        try:
            meta = fetch_metadata(video_id, cookie_file=request.cookie_file)
        except SignInRequired as exc:
            # Not throttling, so it mustn't count towards the consecutive-failure
            # stop: a channel can have long runs of members-only videos.
            ctx.log(f"Skipped {video_id}: {exc}", level="warn")
            skipped += 1
            ctx.counts(skipped=skipped)
            ctx.progress(idx, total)
            ctx.sleep(request.sleep if idx < total else 0)
            continue
        except Exception as exc:
            ctx.log(f"Failed to fetch metadata for {video_id} — skipping ({exc})", level="warn")
            failed += 1
            consecutive_failures += 1
            ctx.counts(failed=failed)
            ctx.progress(idx, total)
            if consecutive_failures >= MAX_CONSECUTIVE_FAILURES:
                ctx.log(
                    f"{consecutive_failures} videos failed in a row — stopping. "
                    f"YouTube is most likely throttling this IP; re-run later and "
                    f"already-downloaded videos will be skipped.",
                    level="error",
                )
                break
            ctx.sleep(request.sleep if idx < total else 0)
            continue

        ctx.check_stop()

        transcript_text: str | None = None
        try:
            transcript_text = fetch_transcript(
                video_id, language=request.language,
                cookie_file=request.cookie_file if meta.signed_in else None,
            )
        except TranscriptUnavailable:
            pass  # a placeholder is written instead
        except VideoSkipped:
            ctx.log(f"Skipping video: {meta.title}", level="warn")
            skipped += 1
            ctx.counts(skipped=skipped)
            ctx.progress(idx, total)
            ctx.sleep(request.sleep if idx < total else 0)
            continue
        except RateLimited as exc:
            ctx.log(
                f"Rate-limited by YouTube — stopping. Try a longer sleep "
                f"(current: {request.sleep:.0f}s). {exc}",
                level="error",
            )
            break
        except TranscriptFetchFailed as exc:
            # Nothing is written, so this video is picked up again on a re-run.
            ctx.log(f"Network error on {meta.title} — will retry next run ({exc})", level="warn")
            failed += 1
            consecutive_failures += 1
            ctx.counts(failed=failed)
            ctx.progress(idx, total)
            if consecutive_failures >= MAX_CONSECUTIVE_FAILURES:
                ctx.log(
                    f"{consecutive_failures} videos failed in a row — stopping. "
                    f"YouTube is most likely throttling this IP; re-run later and "
                    f"already-downloaded videos will be skipped.",
                    level="error",
                )
                break
            ctx.sleep(request.sleep if idx < total else 0)
            continue

        ctx.check_stop()

        markdown = format_markdown(meta, transcript_text)
        write_transcript(
            request.output_dir, meta.channel, meta.title, meta.video_id, markdown
        )
        channel_folder = sanitise_filename(meta.channel)
        saved += 1
        consecutive_failures = 0
        ctx.log(f"[{saved}] {meta.title}" + (" (signed in)" if meta.signed_in else ""))
        ctx.counts(saved=saved)
        ctx.progress(idx, total)

        ctx.sleep(request.sleep if idx < total else 0)

    if (
        on_channel_downloaded is not None
        and parsed.input_type == InputType.CHANNEL
        and channel_folder
    ):
        try:
            on_channel_downloaded(parsed.value, channel_folder)
        except Exception:
            logger.exception("Failed to add %s to the watch list", parsed.value)

    return f"Done — {saved} saved, {skipped} skipped, {failed} failed"
