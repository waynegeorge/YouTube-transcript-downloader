@echo off
REM Start the YouTube transcript watcher.
REM Run this directly, or set up as a Windows Scheduled Task.

cd /d "%~dp0"
python -m yt_transcript_dl.watch_cli --config channels.yaml --output output --log-file logs\watcher.log %*
