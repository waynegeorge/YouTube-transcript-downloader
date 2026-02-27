"""CLI entry point and main processing loop."""

from __future__ import annotations

import argparse
import logging
import sys
import time
from pathlib import Path

from .file_writer import transcript_exists, write_transcript
from .formatter import format_markdown
from .metadata import fetch_metadata
from .transcript import RateLimited, TranscriptUnavailable, VideoSkipped, fetch_transcript
from .sound import play_notification
from .url_parser import parse_input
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
        "--sleep",
        type=float,
        default=20,
        help="Delay in seconds between requests (default: 20)",
    )
    parser.add_argument(
        "--skip-existing",
        action="store_true",
        help="Skip videos that already have a transcript file",
    )
    parser.add_argument(
        "--verbose", "-v",
        action="store_true",
        help="Enable debug logging",
    )
    return parser


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(argv)

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(levelname)s: %(message)s",
    )

    try:
        parsed = parse_input(args.url)
    except ValueError as exc:
        logger.error("%s", exc)
        sys.exit(1)

    logger.info("Input type: %s", parsed.input_type.name)

    processed = 0
    skipped = 0
    failed = 0

    for video_id in iter_video_ids(parsed, limit=args.limit):
        # Fetch metadata first — needed for skip-existing check and formatting
        try:
            meta = fetch_metadata(video_id)
        except Exception:
            logger.error("Failed to fetch metadata for %s — skipping", video_id)
            failed += 1
            continue

        if args.skip_existing and transcript_exists(
            args.output, meta.channel, meta.title, meta.video_id
        ):
            logger.info("Skipping existing: %s", meta.title)
            skipped += 1
            continue

        # Fetch transcript
        transcript_text: str | None = None
        try:
            transcript_text = fetch_transcript(video_id, language=args.language)
        except TranscriptUnavailable:
            pass  # will write placeholder
        except VideoSkipped:
            logger.warning("Skipping video: %s", meta.title)
            skipped += 1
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
        logger.info("[%d] %s", processed, meta.title)

        if args.sleep > 0:
            time.sleep(args.sleep)

    logger.info(
        "Done — %d saved, %d skipped, %d failed", processed, skipped, failed
    )
    play_notification()
