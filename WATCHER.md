# YouTube Transcript Watcher

Checks tracked YouTube channels for new videos and downloads their transcripts. The watcher runs inside the service (`yt-transcript-server`) and is driven entirely from the browser UI — **nothing runs automatically**.

---

## How it works

Updates start in one of two ways:

- **Update** next to a channel in the **Channels** tab checks just that channel
- **Update all channels** on the **Watcher** tab sweeps every enabled channel once

For each channel checked, the watcher:

1. Fetches the most recent video IDs via yt-dlp (15 by default)
2. Compares them against the transcripts already on disk, matched by the video ID in each filename
3. Downloads transcripts for anything new, using the same pipeline as a manual download
4. Waits 61 seconds between requests so YouTube doesn't rate-limit the IP
5. Logs which summary files need updating

### Resuming a stopped sweep

A full sweep takes a while: 61 seconds between requests, times the number of channels, plus a further 61 seconds per video downloaded. If you stop a sweep part-way through, the next one **resumes after the last channel it finished** rather than starting from the top. The position is stored in `state/watcher.json` and survives a restart.

Single-channel updates don't move this cursor.

### One job at a time

The service runs a single job at a time. While a watcher update is in flight, starting a manual download is refused with an explanatory message. Stop the update from the **Watcher** tab if you need the slot immediately — a full sweep resumes from the same place next time.

### Rate limiting

If YouTube blocks the IP mid-sweep, the watcher logs the error and ends the sweep early. The remaining channels are picked up on the next run.

Channel listings have a 60-second timeout; a channel that fails to list is skipped and retried next cycle.

---

## Configuration

Everything lives in `channels.yaml` at the project root. The **Settings** and **Channels** tabs write to this file, so hand-edits and UI edits are interchangeable — use **Reload from file** after editing by hand while the service is running.

### Channel entries

```yaml
channels:
  - handle: "@GregIsenberg"              # YouTube @handle, or "channel/UC..."
    folder: "Greg Isenberg"              # Output subfolder under output/
    summary: "Greg-Isenberg-Summary.md"  # Summary file in output/Summaries/
    enabled: true                        # Set to false to skip this channel
```

### Global settings

```yaml
sleep_between_downloads: 61    # Seconds between YouTube requests
language: "en"                 # Preferred transcript language
check_limit: 15                # Recent videos inspected per channel
```

> `channels.yaml` is rewritten whenever the UI saves, so comments beyond the generated header are not preserved.

### Adding a channel

Three ways, in order of convenience:

1. **Download it once.** Any channel URL you download through the UI is added to the watch list automatically.
2. **The Channels tab.** Enter the handle and folder; the summary filename is derived if you leave it blank.
3. **Hand-edit `channels.yaml`**, then press **Reload from file**.

The folder must match the directory name under `output/` for existing transcripts to be recognised — otherwise everything looks new and gets downloaded again.

### Disabling a channel

Untick it in the **Channels** tab, or set `enabled: false`. Its transcripts are kept; it's simply skipped by **Update all channels**. Its own **Update** button still works.

---

## Recovering channel handles

If you have output folders that predate the watch list, `tools/recapture_channels.py` resolves their handles from the video IDs in their filenames:

```bash
# Report only — nothing is written
python tools/recapture_channels.py --report channels-report.json

# Review the report, then append the entries
python tools/recapture_channels.py --from-report channels-report.json --apply
```

| Option | Description |
|--------|-------------|
| `--output` | Output directory to scan (default: `./output`) |
| `--config` | Config to compare against and append to (default: `./channels.yaml`) |
| `--report` | Write results as JSON |
| `--from-report` | Apply a previous report instead of querying YouTube |
| `--sleep` | Seconds between lookups (default: 3) |
| `--apply` | Append the resolved channels to `channels.yaml` |

---

## Running from a terminal

Without the service running:

```bash
yt-transcript-watch                                    # check every enabled channel once
yt-transcript-watch --log-file logs/watcher.log -v     # with a log file and debug output
```

The CLI checks all channels from the top and does not use the resume cursor. `watch.bat` (Windows) and `watch.sh` (macOS/Linux) wrap the same command.

---

## Updating summaries

The watcher downloads transcripts only. After a cycle finds new videos it logs:

```
Summaries needing update: Bgo-Summary.md, Greg-Isenberg-Summary.md
```

To update one, use the incremental update workflow in `output/Summaries/INCREMENTAL-UPDATE-TEMPLATE.md` with Claude Code.
