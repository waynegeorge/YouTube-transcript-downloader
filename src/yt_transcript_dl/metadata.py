"""Fetch video metadata via yt-dlp."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import yt_dlp

from .cookies import ydl_cookie_opts

logger = logging.getLogger(__name__)

# Without this yt-dlp inherits Python's global default of "no timeout", so a
# stalled connection parks the worker thread indefinitely.
SOCKET_TIMEOUT = 30

# Phrases in YouTube's refusal that a signed-in request can get past. "Sign in to
# confirm you're not a bot" is deliberately absent: that is IP throttling, and
# answering it with an account is how accounts get flagged.
_SIGN_IN_REASONS = ("member", "confirm your age")


class _YdlLogger:
    """Send yt-dlp's console output to debug logging.

    "quiet" doesn't silence errors, and the anonymous attempt at every
    members-only video is expected to fail; the caller logs what matters.
    """

    def debug(self, msg: str) -> None:
        logger.debug("yt-dlp: %s", msg)

    info = warning = error = debug


YDL_LOGGER = _YdlLogger()


class SignInRequired(Exception):
    """The video is members-only (or age-restricted) and we couldn't get in."""


@dataclass
class VideoMetadata:
    video_id: str
    title: str
    channel: str
    upload_date: date | None
    duration_seconds: int
    description: str
    # True when the video was only reachable signed in, so its transcript must
    # be fetched the same way.
    signed_in: bool = False


def needs_sign_in(error: Exception) -> bool:
    """True if *error* is YouTube refusing an anonymous request for this video."""
    message = str(error).lower()
    return any(reason in message for reason in _SIGN_IN_REASONS)


def _format_duration(seconds: int) -> str:
    """Convert seconds to H:MM:SS or M:SS string."""
    hours, remainder = divmod(seconds, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def _extract_info(video_id: str, cookie_file: Path | None) -> dict:
    """Run the YouTube extractor only, skipping yt-dlp's format selection.

    Nothing here downloads video, and choosing a format can fail outright when
    signed in ("Requested format is not available"): those clients' streams need
    a JavaScript runtime to unlock. Title, dates and captions don't, and
    YouTube's own refusals (members-only, age) are still raised by the extractor.
    """
    url = f"https://www.youtube.com/watch?v={video_id}"
    opts = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "extract_flat": False,
        "socket_timeout": SOCKET_TIMEOUT,
        "logger": YDL_LOGGER,
        **ydl_cookie_opts(cookie_file),
    }
    with yt_dlp.YoutubeDL(opts) as ydl:
        return ydl.extract_info(url, download=False, process=False)


def fetch_metadata(video_id: str, cookie_file: Path | None = None) -> VideoMetadata:
    """Retrieve metadata for a single video using yt-dlp.

    The first attempt is always anonymous. Only if YouTube says the video is
    members-only or age-restricted is it retried signed in with *cookie_file*.

    Raises SignInRequired if the video needs a sign-in that isn't available or
    didn't work, and re-raises anything else so the caller can skip the video.
    """
    signed_in = False
    try:
        info = _extract_info(video_id, None)
    except yt_dlp.utils.DownloadError as exc:
        if not needs_sign_in(exc):
            raise
        if not ydl_cookie_opts(cookie_file):
            raise SignInRequired(
                "members-only or age-restricted — upload a cookies.txt in Settings "
                "to download videos your account can watch"
            ) from None
        logger.info("%s needs sign-in — retrying with cookies", video_id)
        try:
            info = _extract_info(video_id, cookie_file)
        except yt_dlp.utils.DownloadError as retry_exc:
            if needs_sign_in(retry_exc):
                raise SignInRequired(
                    "still refused when signed in — the cookies may have expired "
                    "(export them again), or this account isn't a member of the channel"
                ) from None
            raise
        signed_in = True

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
        signed_in=signed_in,
    )
