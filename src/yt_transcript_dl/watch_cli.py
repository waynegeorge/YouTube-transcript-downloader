"""CLI entry point for the channel watcher."""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from .watcher import load_config, run_poll_cycle, run_watcher


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="yt-transcript-watch",
        description="Watch YouTube channels for new videos and download transcripts automatically.",
    )
    parser.add_argument(
        "--config", "-c",
        type=Path,
        default=Path("channels.yaml"),
        help="Path to channels.yaml config file (default: ./channels.yaml)",
    )
    parser.add_argument(
        "--output", "-o",
        type=Path,
        default=Path("output"),
        help="Output directory (default: ./output)",
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="Run a single poll cycle and exit (don't loop)",
    )
    parser.add_argument(
        "--interval",
        type=int,
        default=None,
        help="Override poll interval in minutes",
    )
    parser.add_argument(
        "--log-file",
        type=Path,
        default=None,
        help="Write logs to file (in addition to console)",
    )
    parser.add_argument(
        "--verbose", "-v",
        action="store_true",
        help="Enable debug logging",
    )
    return parser


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(argv)

    level = logging.DEBUG if args.verbose else logging.INFO
    fmt = "%(asctime)s %(levelname)s: %(message)s"
    datefmt = "%Y-%m-%d %H:%M:%S"

    handlers: list[logging.Handler] = [logging.StreamHandler()]
    if args.log_file:
        args.log_file.parent.mkdir(parents=True, exist_ok=True)
        handlers.append(logging.FileHandler(args.log_file, encoding="utf-8"))

    logging.basicConfig(level=level, format=fmt, datefmt=datefmt, handlers=handlers)

    if not args.config.exists():
        logging.error("Config file not found: %s", args.config)
        sys.exit(1)

    config = load_config(args.config, output_dir=args.output)

    if args.interval is not None:
        config.poll_interval_minutes = args.interval

    if args.once:
        results = run_poll_cycle(config)
        if results:
            total = sum(len(v) for v in results.values())
            print(f"\nDownloaded {total} new transcript(s).")
        else:
            print("\nNo new videos found.")
    else:
        run_watcher(config)
