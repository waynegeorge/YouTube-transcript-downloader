#!/usr/bin/env bash
# Start the YouTube transcript watcher.
# Run this directly, or set up as a launchd agent on macOS.

cd "$(dirname "$0")"
python -m yt_transcript_dl.watch_cli --config channels.yaml --output output --log-file logs/watcher.log "$@"
