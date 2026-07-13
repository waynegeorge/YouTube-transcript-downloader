"""Persistent store of previously requested YouTube URLs."""

from __future__ import annotations

import json
import logging
import os
import sys
from pathlib import Path

logger = logging.getLogger("yt_transcript_dl")

_MAX_ENTRIES = 50


def _history_path() -> Path:
    """Return the per-user location of the URL history file."""
    if sys.platform == "win32":
        base = os.environ.get("APPDATA")
        root = Path(base) if base else Path.home()
    else:
        base = os.environ.get("XDG_CONFIG_HOME")
        root = Path(base) if base else Path.home() / ".config"
    return root / "YouTube Transcript Downloader" / "url_history.json"


def load_history() -> list[str]:
    """Load saved URLs, most-recent first. Returns an empty list on any error."""
    path = _history_path()
    try:
        with path.open("r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return []
    if not isinstance(data, list):
        return []
    return [str(item) for item in data if isinstance(item, str) and item.strip()]


def add_url(url: str) -> list[str]:
    """Add ``url`` to the front of the history (de-duplicated) and persist it.

    Returns the updated history list.
    """
    url = url.strip()
    if not url:
        return load_history()

    history = load_history()
    # Drop any existing occurrence so the URL moves to the front.
    history = [u for u in history if u != url]
    history.insert(0, url)
    del history[_MAX_ENTRIES:]

    path = _history_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8") as fh:
            json.dump(history, fh, indent=2)
    except OSError as exc:
        logger.warning("Could not save URL history: %s", exc)

    return history
