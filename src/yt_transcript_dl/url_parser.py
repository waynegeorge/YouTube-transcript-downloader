"""Parse YouTube URLs to determine input type and extract identifiers."""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum, auto
from urllib.parse import parse_qs, urlparse


class InputType(Enum):
    VIDEO = auto()
    PLAYLIST = auto()
    CHANNEL = auto()


@dataclass(frozen=True)
class ParsedInput:
    input_type: InputType
    value: str  # video ID, playlist ID, or channel identifier


# Patterns for bare IDs (no URL)
_VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
_PLAYLIST_ID_RE = re.compile(r"^PL[A-Za-z0-9_-]{16,}$")


def parse_input(raw: str) -> ParsedInput:
    """Classify *raw* as a video, playlist, or channel and return a ParsedInput."""
    raw = raw.strip()

    # Bare video ID
    if _VIDEO_ID_RE.match(raw):
        return ParsedInput(InputType.VIDEO, raw)

    # Bare playlist ID
    if _PLAYLIST_ID_RE.match(raw):
        return ParsedInput(InputType.PLAYLIST, raw)

    parsed = urlparse(raw)
    host = parsed.hostname or ""
    path = parsed.path.rstrip("/")
    qs = parse_qs(parsed.query)

    # youtu.be short links → video
    if host in ("youtu.be", "www.youtu.be"):
        video_id = path.lstrip("/")
        if video_id:
            return ParsedInput(InputType.VIDEO, video_id)

    # Playlist URL (even if it also contains a video ID, the playlist takes priority
    # when the path is /playlist)
    if path == "/playlist" and "list" in qs:
        return ParsedInput(InputType.PLAYLIST, qs["list"][0])

    # Standard /watch?v= video URL
    if path == "/watch" and "v" in qs:
        return ParsedInput(InputType.VIDEO, qs["v"][0])

    # /shorts/ and /live/ URLs
    for prefix in ("/shorts/", "/live/"):
        if path.startswith(prefix):
            video_id = path[len(prefix):]
            if video_id:
                return ParsedInput(InputType.VIDEO, video_id)

    # Channel URLs: /@handle, /c/name, /channel/UC..., /user/name
    channel_patterns = (
        re.compile(r"^/(@[^/]+)$"),
        re.compile(r"^/(c/[^/]+)$"),
        re.compile(r"^/(channel/[^/]+)$"),
        re.compile(r"^/(user/[^/]+)$"),
    )
    for pattern in channel_patterns:
        m = pattern.match(path)
        if m:
            return ParsedInput(InputType.CHANNEL, m.group(1))

    raise ValueError(f"Could not parse YouTube URL: {raw}")
