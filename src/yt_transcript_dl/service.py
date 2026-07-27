"""Entry point for the long-running service.

Meets the Local Server Manager contract: one non-interactive command, runs in
the foreground, binds a fixed port, logs unbuffered to stdout, exits non-zero
with a reason on failure, and needs no cleanup on a hard kill.
"""

from __future__ import annotations

import argparse
import errno
import logging
import os
import socket
import sys
from pathlib import Path

from .app import App
from .server import serve

DEFAULT_PORT = 8733
DEFAULT_HOST = "127.0.0.1"

logger = logging.getLogger("yt_transcript_dl.service")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="yt-transcript-server",
        description="Run the YouTube Transcript Downloader as a local web service.",
    )
    parser.add_argument(
        "--host", default=os.environ.get("HOST", DEFAULT_HOST),
        help=f"Interface to bind (default: {DEFAULT_HOST})",
    )
    parser.add_argument(
        "--port", type=int, default=int(os.environ.get("PORT", DEFAULT_PORT)),
        help=f"Port to listen on (default: {DEFAULT_PORT})",
    )
    parser.add_argument(
        "--config", "-c", type=Path, default=Path("channels.yaml"),
        help="Path to the channels config (default: ./channels.yaml)",
    )
    parser.add_argument(
        "--output", "-o", type=Path, default=Path("output"),
        help="Transcript output directory (default: ./output)",
    )
    parser.add_argument(
        "--state", type=Path, default=Path("state/watcher.json"),
        help="Where watcher state is persisted (default: ./state/watcher.json)",
    )
    parser.add_argument(
        "--no-watcher", action="store_true",
        help="Start without the background watcher (it can be enabled in the UI)",
    )
    parser.add_argument(
        "--verbose", "-v", action="store_true",
        help="Enable debug logging",
    )
    return parser


def configure_logging(verbose: bool) -> None:
    # No colour or spinners — this output lands in the manager's log file.
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
        stream=sys.stdout,
    )
    logging.getLogger("yt_dlp").setLevel(logging.WARNING)


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    configure_logging(args.verbose)

    # Unbuffered stdout so the manager's log viewer stays live.
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(line_buffering=True, encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(line_buffering=True, encoding="utf-8", errors="replace")

    output_dir = args.output.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)

    app = App(
        config_path=args.config.resolve(),
        output_dir=output_dir,
        state_path=args.state.resolve(),
    )

    if args.no_watcher:
        logger.info("Watcher suppressed by --no-watcher")
    else:
        app.scheduler.start()

    try:
        httpd = serve(app, args.host, args.port)
    except OSError as exc:
        if exc.errno in (errno.EADDRINUSE, getattr(errno, "WSAEADDRINUSE", 10048)):
            print(
                f"Port {args.port} is already in use — is the service already running?",
                file=sys.stderr,
            )
        else:
            print(f"Could not bind {args.host}:{args.port}: {exc}", file=sys.stderr)
        return 1

    config = app.get_config()
    logger.info("Listening on http://%s:%d", args.host, args.port)
    logger.info("Output directory: %s", output_dir)
    logger.info("Config: %s", app.config_path)
    logger.info(
        "Watching %d of %d channel(s); window %s",
        len(config.enabled_channels()), len(config.channels),
        f"{config.watch_window_start}–{config.watch_window_end}"
        if config.watch_window_enabled else "any time",
    )

    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        logger.info("Shutting down")
    finally:
        app.scheduler.shutdown()
        httpd.server_close()

    return 0


if __name__ == "__main__":
    sys.exit(main())
