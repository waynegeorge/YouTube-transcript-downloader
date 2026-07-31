# YouTube Transcript Downloader

Download YouTube video transcripts as Markdown files — from a single video, a playlist, or an entire channel. It runs as a permanently available local service with a browser UI, and quietly watches your channels overnight for anything new.

## Why?

LLMs are trained on old data and will only find data that it believes is relevant. Having transcripts from trusted channels gives you real-time data to reference. Gives you an offline copy to work with as you see fit.

## Features

- **Always available** — runs as a background service under Local Server Manager and starts with Windows
- **Browser UI** — open it in a tab; no desktop app to launch
- **Whole channels, playlists, or single videos** — paste any YouTube URL (or a bare video ID) and it works out what to fetch
- **Markdown output** — each video becomes a tidy `.md` file with title, channel, date, and the full transcript
- **Overnight watcher** — polls every watched channel for new videos inside a configured out-of-hours window
- **Automatic enrolment** — download a channel once and it joins the watch list on its own
- **Never competes with itself** — one job at a time; manual downloads are blocked while the watcher is updating
- **Rate-limit friendly** — configurable delay between requests (default 61 seconds) with a live countdown

## Installation

Requires Python 3.10+.

```bash
git clone https://github.com/waynegeorge/YouTube-transcript-downloader.git
cd YouTube-transcript-downloader
pip install -e .
```

## Running the service

```bash
yt-transcript-server
```

Then open <http://127.0.0.1:8733>.

| Option | Description |
|--------|-------------|
| `--port` | Port to listen on (default: `8733`, or the `PORT` env var) |
| `--host` | Interface to bind (default: `127.0.0.1`) |
| `--config`, `-c` | Path to the channels config (default: `./channels.yaml`) |
| `--output`, `-o` | Transcript output directory (default: `./output`) |
| `--state` | Where watcher state is persisted (default: `./state/watcher.json`) |
| `--no-watcher` | Start without the background watcher |
| `--verbose`, `-v` | Enable debug logging |

### Starting with Windows

The service is designed to run under [Local Server Manager](SERVER-CONTRACT.md). Add this entry to its `servers.json`, then restart the manager:

```jsonc
{
  "id": "yt-transcript",
  "name": "YouTube Transcript Downloader",
  "command": "python -u -m yt_transcript_dl.service",
  "cwd": "B:/repos/YouTube-transcript-downloader",
  "port": 8733,
  "autostart": true,
  "env": { "PYTHONUNBUFFERED": "1" }
}
```

Register the manager itself to launch at login and the downloader comes up with your machine. **Open in browser** goes straight to the UI, and `GET /health` returns `200` for a quick check.

### The browser UI

| Tab | What it does |
|-----|--------------|
| **Download** | Paste a URL and start a job; live log, progress bar and countdown |
| **Watcher** | Current status, last and next run, and a *Run a cycle now* button |
| **Channels** | Add, edit, enable/disable or remove watched channels, with transcript counts |
| **Settings** | Watch window, poll interval, request delay and language |

If you start a channel or playlist without setting a limit, the UI asks how many videos to take before it begins.

## The watcher

The watcher checks each enabled channel for videos you don't already have and downloads their transcripts. It runs **only inside the out-of-hours window** (01:00–06:00 by default), so background polling never competes with your own downloads during the day.

Because a full sweep of every channel takes longer than one night — 61 seconds between requests adds up — each cycle **resumes after the last channel it finished**. Over successive nights every channel gets its turn. If the window closes mid-cycle, the cycle stops cleanly and picks up where it left off.

See [WATCHER.md](WATCHER.md) for configuration details.

### One job at a time

YouTube rate-limits aggressively, so the service runs a single job at a time. Starting a download while a watcher cycle is running is refused with a clear message — wait for the cycle, or stop it from the Watcher tab.

## Command line

The CLI still works for one-off jobs, independently of the service.

```bash
yt-transcript-dl <url> [options]
```

| Option | Description |
|--------|-------------|
| `--output`, `-o` | Output directory (default: `./output`) |
| `--language`, `-l` | Preferred transcript language (default: `en`) |
| `--limit` | Maximum number of videos to process |
| `--start` | Start from the Nth video in the list (1-indexed) |
| `--sleep` | Delay in seconds between requests (default: 61) |
| `--skip-existing` | Skip videos that already have a transcript file |
| `--log-file` | Write log output to a file as well as the console |
| `--verbose`, `-v` | Enable debug logging |

Examples:

```bash
# Download every transcript from a channel, skipping ones you already have
yt-transcript-dl https://www.youtube.com/@SomeChannel --skip-existing

# Grab the 50 most recent videos from a playlist
yt-transcript-dl "https://www.youtube.com/playlist?list=PL..." --limit 50

# A single video
yt-transcript-dl https://www.youtube.com/watch?v=dQw4w9WgXcQ
```

To check every watched channel once without the service running:

```bash
yt-transcript-watch
```

## Recovering channel handles

`tools/recapture_channels.py` rebuilds watch-list entries for output folders that aren't in `channels.yaml` yet. It reads a video ID from each folder's filenames and resolves the channel handle via yt-dlp.

```bash
# See what it would add
python tools/recapture_channels.py --report channels-report.json

# Append the resolved entries to channels.yaml
python tools/recapture_channels.py --from-report channels-report.json --apply
```

## Development

```bash
pip install -e ".[dev]"
pytest
```
