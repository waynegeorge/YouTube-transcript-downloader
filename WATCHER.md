# YouTube Transcript Watcher

Automatically polls tracked YouTube channels for new videos and downloads transcripts.

---

## Quick Start

```bash
# Single check — poll all channels once and exit
yt-transcript-watch --once

# Continuous mode — poll every 2 hours (default)
yt-transcript-watch
```

---

## Commands

| Command | Description |
|---------|-------------|
| `yt-transcript-watch --once` | Single poll cycle, then exit |
| `yt-transcript-watch` | Continuous loop (default: every 2 hours) |
| `yt-transcript-watch --interval 60` | Override poll interval (minutes) |
| `yt-transcript-watch --log-file logs/watcher.log` | Write logs to file |
| `yt-transcript-watch -v` | Verbose/debug output |

Options can be combined:

```bash
yt-transcript-watch --interval 120 --log-file logs/watcher.log -v
```

### Windows Batch Launcher

`watch.bat` runs the watcher from the project root. Any arguments are passed through:

```
watch.bat --once
watch.bat --interval 60 --log-file logs\watcher.log
```

### macOS / Linux Shell Launcher

`watch.sh` is the equivalent for macOS and Linux:

```bash
./watch.sh --once
./watch.sh --interval 60
```

---

## Configuration

All settings live in `channels.yaml` at the project root.

### Channel entries

```yaml
channels:
  - handle: "@GregIsenberg"           # YouTube @handle
    folder: "Greg Isenberg"           # Output subfolder under output/
    summary: "Greg-Isenberg-Summary.md"  # Summary file in output/Summaries/
    enabled: true                     # Set to false to skip this channel
```

### Global settings

```yaml
poll_interval_minutes: 120      # How often to poll (default: 2 hours)
sleep_between_downloads: 61     # Seconds between YouTube requests (avoid rate limiting)
language: "en"                  # Preferred transcript language
```

The 61-second sleep applies both between individual transcript downloads and between channel checks.

### Adding a new channel

1. Find the channel's YouTube `@handle` (visible in the channel URL)
2. Add an entry to `channels.yaml`
3. The output folder will be created automatically on first download

### Disabling a channel

Set `enabled: false` — the channel will be skipped during polling without removing its config.

---

## How It Works

1. For each enabled channel, fetches the 15 most recent video IDs via scrapetube
2. Compares against existing transcript files on disk (matched by video ID in filename)
3. Downloads transcripts for any new videos using the existing `yt-transcript-dl` pipeline
4. Waits 61 seconds between each request to avoid YouTube rate limiting
5. Logs which summary files need updating when new transcripts are found

### Rate Limiting

YouTube blocks IPs that make too many requests. The 61-second gap between all requests prevents this. If you do get rate-limited, the watcher stops downloads for that channel and moves on — the missed videos will be picked up on the next poll cycle.

### Scrapetube Timeout

Channel listing calls have a 30-second timeout. If a channel's page fails to load (network issues, YouTube throttling), it's skipped and retried on the next cycle.

---

## Running as a Scheduled Task (Windows)

For always-on operation without keeping a terminal open:

1. Open **Task Scheduler** (`taskschd.msc`)
2. Create a new task:
   - **Trigger**: On a schedule, repeat every 2 hours
   - **Action**: Start a program
     - Program: `python`
     - Arguments: `-m yt_transcript_dl.watch_cli --config channels.yaml --output output --log-file logs/watcher.log --once`
     - Start in: `B:\repos\YouTube-transcript-downloader`
3. Under **Settings**, enable "Run task as soon as possible after a scheduled start is missed"

Using `--once` with Task Scheduler is more resilient than continuous mode — each run is independent, so crashes don't stop future polls.

---

## Running as a launchd Agent (macOS)

For always-on operation on macOS:

1. Create `~/Library/LaunchAgents/com.yt-transcript-dl.watcher.plist`:

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN"
  "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>com.yt-transcript-dl.watcher</string>
    <key>ProgramArguments</key>
    <array>
        <string>/usr/bin/python3</string>
        <string>-m</string>
        <string>yt_transcript_dl.watch_cli</string>
        <string>--config</string>
        <string>channels.yaml</string>
        <string>--output</string>
        <string>output</string>
        <string>--log-file</string>
        <string>logs/watcher.log</string>
        <string>--once</string>
    </array>
    <key>WorkingDirectory</key>
    <string>/path/to/YouTube-transcript-downloader</string>
    <key>StartInterval</key>
    <integer>7200</integer>
    <key>StandardOutPath</key>
    <string>/tmp/yt-transcript-watcher.stdout.log</string>
    <key>StandardErrorPath</key>
    <string>/tmp/yt-transcript-watcher.stderr.log</string>
</dict>
</plist>
```

2. Update `WorkingDirectory` and the Python path to match your setup
3. Load the agent:

```bash
launchctl load ~/Library/LaunchAgents/com.yt-transcript-dl.watcher.plist
```

4. To stop: `launchctl unload ~/Library/LaunchAgents/com.yt-transcript-dl.watcher.plist`

---

## Updating Summaries

The watcher downloads transcripts only. After a poll cycle finds new videos, it logs:

```
Summaries needing update: Bgo-Summary.md, Greg-Isenberg-Summary.md
```

To update a summary, use the incremental update workflow in `output/Summaries/INCREMENTAL-UPDATE-TEMPLATE.md` with Claude Code.
