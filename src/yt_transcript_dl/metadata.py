"""Fetch video metadata via yt-dlp."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date

import yt_dlp

logger = logging.getLogger(__name__)

# Without this yt-dlp inherits Python's global default of "no timeout", so a
# stalled connection parks the worker thread indefinitely.
SOCKET_TIMEOUT = 30


@dataclass
class VideoMetadata:
    video_id: str
    title: str
    channel: str
    upload_date: date | None
    duration_seconds: int
    description: str


def _format_duration(seconds: int) -> str:
    """Convert seconds to H:MM:SS or M:SS string."""
    hours, remainder = divmod(seconds, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def fetch_metadata(video_id: str) -> VideoMetadata:
    """Retrieve metadata for a single video using yt-dlp.

    Raises on failure so the caller can skip the video.
    """
    url = f"https://www.youtube.com/watch?v={video_id}"
    opts = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "extract_flat": False,
        "socket_timeout": SOCKET_TIMEOUT,
    }

    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=False)

    upload_date = None
    raw_date = info.get("upload_date")  # YYYYMMDD string
    if raw_date and len(raw_date) == 8:
        upload_date = date(int(raw_date[:4]), int(raw_date[4:6]), int(raw_date[6:8]))

    return VideoMetadata(
        video_id=video_id,
        title=info.get("title", "Untitled"),
        channel=info.get("channel", info.get("uploader", "Unknown")),
        upload_date=upload_date,
        duration_seconds=int(info.get("duration", 0)),
        description=info.get("description", ""),
    )
