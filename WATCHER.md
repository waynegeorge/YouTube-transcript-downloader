# YouTube Transcript Watcher

Polls tracked YouTube channels for new videos and downloads their transcripts. The watcher runs inside the service (`yt-transcript-server`) and is managed from the browser UI.

---

## How it works

1. For each enabled channel, fetch the most recent video IDs via yt-dlp (15 by default)
2. Compare them against the transcripts already on disk, matched by the video ID in each filename
3. Download transcripts for anything new, using the same pipeline as a manual download
4. Wait 61 seconds between requests so YouTube doesn't rate-limit the IP
5. Log which summary files need updating

### The out-of-hours window

Polling is confined to a time window — **01:00 to 06:00** by default — so it never competes with your own downloads during the day. A window whose start is later than its end wraps over midnight (e.g. `22:00`–`04:00`).

Set `watch_window_enabled: false`, or untick the box in **Settings**, to let it poll at any hour.

### Resuming between nights

A full sweep of every channel takes longer than one night: 61 seconds between requests, times the number of channels, plus a further 61 seconds per video downloaded. With several dozen channels a cycle cannot finish inside a five-hour window.

So each cycle **resumes after the last channel the previous cycle finished**, rather than starting from the top. Over successive nights every channel gets its turn. The position is stored in `state/watcher.json` and survives a restart.

When the window closes mid-cycle the service stops the cycle cleanly and the next one continues from there.

### One job at a time

The service runs a single job at a time. While a watcher cycle is in flight, starting a manual download is refused with an explanatory message. Stop the cycle from the **Watcher** tab if you need the slot immediately — it resumes from the same place next time.

### Rate limiting

If YouTube blocks the IP mid-cycle, the watcher logs the error and ends the cycle early. The remaining channels are picked up on the next run.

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
poll_interval_minutes: 120     # How often a cycle becomes due
sleep_between_downloads: 61    # Seconds between YouTube requests
language: "en"                 # Preferred transcript language
check_limit: 15                # Recent videos inspected per channel
watcher_enabled: true          # Master switch
watch_window_enabled: true     # Confine polling to the window below
watch_window_start: "01:00"
watch_window_end: "06:00"
```

> `channels.yaml` is rewritten whenever the UI saves, so comments beyond the generated header are not preserved.

### Adding a channel

Three ways, in order of convenience:

1. **Download it once.** Any channel URL you download through the UI is added to the watch list automatically.
2. **The Channels tab.** Enter the handle and folder; the summary filename is derived if you leave it blank.
3. **Hand-edit `channels.yaml`**, then press **Reload from file**.

The folder must match the directory name under `output/` for existing transcripts to be recognised — otherwise everything looks new and gets downloaded again.

### Disabling a channel

Untick it in the **Channels** tab, or set `enabled: false`. Its transcripts are kept; it's simply skipped when polling.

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

## Running a cycle manually

From the browser UI, use **Run a cycle now** on the Watcher tab — this ignores both the interval and the window.

From a terminal, without the service running:

```bash
yt-transcript-watch                                    # check every enabled channel once
yt-transcript-watch --log-file logs/watcher.log -v     # with a log file and debug output
```

The CLI checks all channels from the top and does not use the resume cursor. `watch.bat` (Windows) and `watch.sh` (macOS/Linux) wrap the same command.

Continuous polling is the service's job — there's no longer a looping CLI mode.

---

## Updating summaries

The watcher downloads transcripts only. After a cycle finds new videos it logs:

```
Summaries needing update: Bgo-Summary.md, Greg-Isenberg-Summary.md
```

To update one, use the incremental update workflow in `output/Summaries/INCREMENTAL-UPDATE-TEMPLATE.md` with Claude Code.
