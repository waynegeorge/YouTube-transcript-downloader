"""List video IDs from a YouTube channel or playlist using yt-dlp."""

from __future__ import annotations

import logging
from typing import Iterator

from yt_dlp import YoutubeDL

from .url_parser import InputType, ParsedInput

logger = logging.getLogger(__name__)

# Listing a large channel is slow but must still be bounded — see metadata.py.
SOCKET_TIMEOUT = 30


def iter_video_ids(parsed: ParsedInput, limit: int | None = None) -> Iterator[str]:
    """Yield video IDs for the given parsed input.

    For a single video, yields just that ID.
    For channels/playlists, delegates to yt-dlp's flat extraction.
    """
    if parsed.input_type == InputType.VIDEO:
        yield parsed.value
        return

    if parsed.input_type == InputType.PLAYLIST:
        url = f"https://www.youtube.com/playlist?list={parsed.value}"
        logger.info("Listing videos from playlist %s", parsed.value)
    elif parsed.input_type == InputType.CHANNEL:
        url = f"https://www.youtube.com/{parsed.value}/videos"
        logger.info("Listing videos from %s", url)
    else:
        raise ValueError(f"Unexpected input type: {parsed.input_type}")

    ydl_opts: dict = {
        "extract_flat": True,
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "ignoreerrors": True,
        "socket_timeout": SOCKET_TIMEOUT,
    }
    if limit:
        ydl_opts["playlistend"] = limit

    with YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(url, download=False)

    for entry in (info or {}).get("entries") or []:
        if entry and entry.get("id"):
            yield entry["id"]
