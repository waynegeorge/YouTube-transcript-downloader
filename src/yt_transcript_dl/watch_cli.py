"""CLI entry point for a one-off watcher cycle.

The watcher never runs on its own — updates are triggered from the web UI or
by this command, which checks every enabled channel once and exits.
"""

from __future__ import annotations

import argparse
import logging
import sys
import threading
from pathlib import Path

from .config import load_config
from .jobs import JobKind, JobManager, JobStatus
from .watcher import watch_job


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="yt-transcript-watch",
        description="Check every watched channel once and download new transcripts.",
    )
    parser.add_argument(
        "--config", "-c", type=Path, default=Path("channels.yaml"),
        help="Path to channels.yaml (default: ./channels.yaml)",
    )
    parser.add_argument(
        "--output", "-o", type=Path, default=Path("output"),
        help="Output directory (default: ./output)",
    )
    parser.add_argument(
        "--cookies", type=Path, default=None,
        help="Signed-in cookies.txt, used only for members-only videos "
             "(the web service uses state/cookies.txt)",
    )
    parser.add_argument(
        "--log-file", type=Path, default=None,
        help="Write logs to a file as well as the console",
    )
    parser.add_argument(
        "--verbose", "-v", action="store_true",
        help="Enable debug logging",
    )
    # Accepted for compatibility with existing scheduled tasks and watch.bat.
    parser.add_argument("--once", action="store_true", help=argparse.SUPPRESS)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    handlers: list[logging.Handler] = [logging.StreamHandler(sys.stdout)]
    if args.log_file:
        args.log_file.parent.mkdir(parents=True, exist_ok=True)
        handlers.append(logging.FileHandler(args.log_file, encoding="utf-8"))

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
        handlers=handlers,
    )

    if not args.config.exists():
        logging.error("Config file not found: %s", args.config)
        return 1

    config = load_config(args.config, output_dir=args.output)
    config.cookie_file = args.cookies
    if not config.enabled_channels():
        logging.warning("No enabled channels in %s — nothing to do.", args.config)
        return 0

    jobs = JobManager()
    finished = threading.Event()

    job = jobs.submit(
        JobKind.WATCH,
        "Watcher cycle (CLI)",
        lambda ctx: watch_job(ctx, config),
        on_finish=lambda _job: finished.set(),
    )

    try:
        while not finished.wait(0.5):
            pass
    except KeyboardInterrupt:
        jobs.request_stop(job.id)
        finished.wait(30)
        return 130

    print(f"\n{job.message}")
    return 0 if job.status == JobStatus.DONE else 2


if __name__ == "__main__":
    sys.exit(main())
