"""Play a notification sound when processing completes."""

from __future__ import annotations

import ctypes
import logging
import subprocess
import sys
from pathlib import Path

logger = logging.getLogger("yt_transcript_dl")

_SOUND_FILE = Path(__file__).parent / "assets" / "WindowsLogon.mp3"


def play_notification() -> None:
    """Play the completion notification sound (Windows only, fails silently)."""
    path = _SOUND_FILE
    if not path.exists():
        logger.debug("Notification sound not found: %s", path)
        return

    try:
        path_str = str(path.resolve())
        if sys.platform == "win32":
            mci = ctypes.windll.winmm.mciSendStringW
            mci(f'open "{path_str}" type mpegvideo alias yt_dl_notify', None, 0, 0)
            mci("play yt_dl_notify", None, 0, 0)
        elif sys.platform == "darwin":
            subprocess.Popen(["afplay", path_str])
    except Exception:
        logger.debug("Failed to play notification sound", exc_info=True)
