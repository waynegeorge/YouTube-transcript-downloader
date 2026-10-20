"""CLI entry point and main processing loop."""

from __future__ import annotations

import argparse
import logging
import sys
import time
from pathlib import Path

from .file_writer import transcript_exists, video_id_exists, write_transcript
from .formatter import format_markdown
from .metadata import SignInRequired, fetch_metadata
from .transcript import RateLimited, TranscriptUnavailable, VideoSkipped, fetch_transcript
from .sound import play_notification
from .url_parser import InputType, parse_input
from .video_lister import iter_video_ids

logger = logging.getLogger("yt_transcript_dl")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="yt-transcript-dl",
        description="Download YouTube video transcripts as Markdown files.",
    )
    parser.add_argument(
        "url",
        help="YouTube channel, playlist, or video URL/ID",
    )
    parser.add_argument(
        "--output", "-o",
        type=Path,
        default=Path("output"),
        help="Output directory (default: ./output)",
    )
    parser.add_argument(
        "--language", "-l",
        default="en",
        help="Preferred transcript language (default: en)",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Maximum number of videos to process",
    )
    parser.add_argument(
        "--start",
        type=int,
        default=1,
        help="Start from the Nth video in the list (1-indexed, default: 1)",
    )
    parser.add_argument(
        "--sleep",
        type=float,
        default=61,
        help="Delay in seconds between requests (default: 61)",
    )
    parser.add_argument(
        "--skip-existing",
        action="store_true",
        help="Skip videos that already have a transcript file",
    )
    parser.add_argument(
        "--cookies", type=Path, default=None,
        help="Signed-in cookies.txt, used only for members-only videos "
             "(the web service uses state/cookies.txt)",
    )
    parser.add_argument(
        "--verbose", "-v",
        action="store_true",
        help="Enable debug logging",
    )
    parser.add_argument(
        "--log-file",
        type=Path,
        default=None,
        help="Write log output to a file as well as the console",
    )
    return parser


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(argv)

    log_level = logging.DEBUG if args.verbose else logging.INFO
    log_format = "%(asctime)s %(levelname)s: %(message)s"
    handlers: list[logging.Handler] = [logging.StreamHandler()]
    if args.log_file:
        args.log_file.parent.mkdir(parents=True, exist_ok=True)
        handlers.append(logging.FileHandler(args.log_file, encoding="utf-8"))
    logging.basicConfig(level=log_level, format=log_format, handlers=handlers)

    try:
        parsed = parse_input(args.url)
    except ValueError as exc:
        logger.error("%s", exc)
        sys.exit(1)

    logger.info("Input type: %s", parsed.input_type.name)

    if parsed.input_type == InputType.VIDEO:
        video_ids = [parsed.value]
    else:
        logger.info("Listing videos\u2026")
        video_ids = list(iter_video_ids(parsed, limit=args.limit))
        total = len(video_ids)

        if total == 0:
            logger.info("No videos found.")
            return

        # Apply --start to skip earlier videos in the list
        if args.start > 1:
            video_ids = video_ids[args.start - 1:]
            logger.info(
                "Starting from video %d of %d (%d remaining).",
                args.start, total, len(video_ids),
            )

        if args.limit is None and len(video_ids) > 1:
            response = input(
                f"Found {len(video_ids)} video(s). How many would you like to download? "
                "(press Enter for all): "
            ).strip()
            if response:
                try:
                    count = int(response)
                    if count < 1:
                        logger.error("Please enter a positive number.")
                        sys.exit(1)
                except ValueError:
                    logger.error("Please enter a valid number.")
                    sys.exit(1)
                video_ids = video_ids[:count]
        else:
            logger.info("Found %d video(s).", len(video_ids))

    processed = 0
    skipped = 0
    failed = 0

    total = len(video_ids)

    for idx, video_id in enumerate(video_ids, start=1):
        if args.skip_existing and video_id_exists(args.output, video_id):
            logger.info("[%d/%d] Skipping (already downloaded): %s", idx, total, video_id)
            skipped += 1
            continue

        # Fetch metadata — only for videos we actually need to download
        try:
            meta = fetch_metadata(video_id, cookie_file=args.cookies)
        except SignInRequired as exc:
            logger.warning("[%d/%d] Skipping %s: %s", idx, total, video_id, exc)
            skipped += 1
            if args.sleep > 0 and idx < total:
                time.sleep(args.sleep)
            continue
        except Exception:
            logger.error("[%d/%d] Failed to fetch metadata for %s — skipping", idx, total, video_id)
            failed += 1
            if args.sleep > 0 and idx < total:
                time.sleep(args.sleep)
            continue

        # Fetch transcript
        transcript_text: str | None = None
        try:
            transcript_text = fetch_transcript(
                video_id, language=args.language,
                cookie_file=args.cookies if meta.signed_in else None,
            )
        except TranscriptUnavailable:
            pass  # will write placeholder
        except VideoSkipped:
            logger.warning("[%d/%d] Skipping (age-restricted/unavailable): %s", idx, total, meta.title)
            skipped += 1
            if args.sleep > 0 and idx < total:
                time.sleep(args.sleep)
            continue
        except RateLimited:
            logger.error(
                "Rate-limited by YouTube. Try increasing --sleep (current: %.1f).",
                args.sleep,
            )
            sys.exit(2)

        # Format and write
        markdown = format_markdown(meta, transcript_text)
        write_transcript(args.output, meta.channel, meta.title, meta.video_id, markdown)
        processed += 1
        logger.info("[%d/%d] Saved: %s", idx, total, meta.title)

        if args.sleep > 0 and idx < total:
            time.sleep(args.sleep)

    logger.info(
        "Done — %d saved, %d skipped, %d failed", processed, skipped, failed
    )
    play_notification()
