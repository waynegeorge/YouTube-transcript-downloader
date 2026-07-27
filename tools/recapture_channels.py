"""Recover YouTube channel handles for output folders missing from channels.yaml.

Every transcript filename ends in ``[<video_id>].md``, so one metadata lookup per
folder is enough to recover the channel's ``@handle``. Run without ``--apply`` to
produce a report, then re-run with ``--apply`` to append the entries.

    python tools/recapture_channels.py --report out.json
    python tools/recapture_channels.py --report out.json --apply
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path

import yaml
import yt_dlp

REPO_ROOT = Path(__file__).resolve().parent.parent
IGNORED_FOLDERS = {"Summaries"}

# Channel names carry accented characters; the Windows console defaults to cp1252.
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

# Trailing "[dQw4w9WgXcQ]" in a transcript filename.
_VIDEO_ID_RE = re.compile(r"\[([A-Za-z0-9_-]{11})\]$")


def _configured_folders(config_path: Path) -> set[str]:
    if not config_path.exists():
        return set()
    raw = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
    return {ch["folder"] for ch in raw.get("channels", []) if "folder" in ch}


def _sample_video_id(folder: Path) -> str | None:
    """Return a video ID from the folder, preferring the most recently written file."""
    candidates = sorted(folder.glob("*.md"), key=lambda p: p.stat().st_mtime, reverse=True)
    for path in candidates:
        match = _VIDEO_ID_RE.search(path.stem)
        if match:
            return match.group(1)
    return None


def _lookup_channel(video_id: str) -> dict[str, str]:
    """Return handle/channel-id/name for the channel that published *video_id*."""
    opts = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
    }
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(
            f"https://www.youtube.com/watch?v={video_id}", download=False
        )

    # uploader_id is the "@handle" on modern YouTube; channel_id is the stable UC... form.
    handle = (info.get("uploader_id") or "").strip()
    channel_id = (info.get("channel_id") or "").strip()

    if handle.startswith("@"):
        reference = handle
    elif channel_id.startswith("UC"):
        reference = f"channel/{channel_id}"
    else:
        raise ValueError(f"no usable channel reference for video {video_id}")

    return {
        "handle": reference,
        "channel_id": channel_id,
        "name": info.get("channel") or info.get("uploader") or "",
    }


def _summary_name(folder_name: str, summaries_dir: Path) -> str:
    """Pick the summary filename for *folder_name*, reusing an existing file if present."""
    slug = re.sub(r"[^A-Za-z0-9]+", "-", folder_name).strip("-")
    default = f"{slug}-Summary.md"
    if not summaries_dir.exists():
        return default
    existing = {p.name.lower(): p.name for p in summaries_dir.glob("*.md")}
    return existing.get(default.lower(), default)


def discover(output_dir: Path, config_path: Path, sleep: float) -> dict:
    configured = _configured_folders(config_path)
    summaries_dir = output_dir / "Summaries"

    folders = sorted(
        p for p in output_dir.iterdir()
        if p.is_dir()
        and not p.name.startswith(".")  # .git and friends are not channels
        and p.name not in IGNORED_FOLDERS
        and p.name not in configured
    )

    print(f"{len(configured)} channel(s) already configured.")
    print(f"{len(folders)} folder(s) to resolve.\n", flush=True)

    resolved: list[dict] = []
    failed: list[dict] = []

    for idx, folder in enumerate(folders, start=1):
        prefix = f"[{idx}/{len(folders)}] {folder.name}"
        video_id = _sample_video_id(folder)
        if not video_id:
            print(f"{prefix}: SKIP — no video ID in any filename", flush=True)
            failed.append({"folder": folder.name, "reason": "no video ID in filenames"})
            continue

        try:
            info = _lookup_channel(video_id)
        except Exception as exc:  # network, deleted video, private channel…
            print(f"{prefix}: FAILED — {exc}", flush=True)
            failed.append({"folder": folder.name, "video_id": video_id, "reason": str(exc)})
        else:
            entry = {
                "handle": info["handle"],
                "folder": folder.name,
                "summary": _summary_name(folder.name, summaries_dir),
                "enabled": True,
            }
            resolved.append(entry)
            print(f"{prefix}: {info['handle']}  ({info['name']})", flush=True)

        if sleep > 0 and idx < len(folders):
            time.sleep(sleep)

    return {"resolved": resolved, "failed": failed}


def apply_to_config(config_path: Path, entries: list[dict]) -> int:
    """Append *entries* to channels.yaml, skipping handles/folders already present."""
    from yt_transcript_dl.config import load_config, save_config
    from yt_transcript_dl.config import ChannelConfig

    config = load_config(config_path)
    known_handles = {ch.handle.lower() for ch in config.channels}
    known_folders = {ch.folder for ch in config.channels}

    added = 0
    for entry in entries:
        if entry["handle"].lower() in known_handles or entry["folder"] in known_folders:
            continue
        config.channels.append(ChannelConfig(
            handle=entry["handle"],
            folder=entry["folder"],
            summary=entry["summary"],
            enabled=entry.get("enabled", True),
        ))
        known_handles.add(entry["handle"].lower())
        known_folders.add(entry["folder"])
        added += 1

    config.channels.sort(key=lambda ch: ch.folder.lower())
    save_config(config_path, config)
    return added


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=REPO_ROOT / "output")
    parser.add_argument("--config", type=Path, default=REPO_ROOT / "channels.yaml")
    parser.add_argument("--report", type=Path, default=None,
                        help="Write results as JSON here")
    parser.add_argument("--sleep", type=float, default=3.0,
                        help="Seconds between lookups (default: 3)")
    parser.add_argument("--apply", action="store_true",
                        help="Append resolved channels to channels.yaml")
    parser.add_argument("--from-report", type=Path, default=None,
                        help="Apply a previous report instead of querying YouTube")
    args = parser.parse_args(argv)

    if args.from_report:
        results = json.loads(args.from_report.read_text(encoding="utf-8"))
    else:
        if not args.output.exists():
            print(f"Output directory not found: {args.output}", file=sys.stderr)
            return 1
        results = discover(args.output, args.config, args.sleep)

    if args.report and not args.from_report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"\nReport written to {args.report}")

    print(f"\nResolved {len(results['resolved'])}, failed {len(results['failed'])}.")

    if args.apply:
        sys.path.insert(0, str(REPO_ROOT / "src"))
        added = apply_to_config(args.config, results["resolved"])
        print(f"Added {added} channel(s) to {args.config}.")

    return 0


if __name__ == "__main__":
    sys.exit(main())
