"""Fetch video transcripts via youtube-transcript-api."""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path

import requests
import yt_dlp
from yt_dlp.networking.exceptions import HTTPError, RequestError
from youtube_transcript_api import YouTubeTranscriptApi
from youtube_transcript_api._errors import (
    AgeRestricted,
    IpBlocked,
    NoTranscriptFound,
    RequestBlocked,
    TranscriptsDisabled,
    VideoUnavailable,
)

from .cookies import ydl_cookie_opts
from .metadata import SOCKET_TIMEOUT, YDL_LOGGER, needs_sign_in

logger = logging.getLogger(__name__)

# (connect, read) in seconds. The read timeout is what matters: YouTube can
# answer with headers and then stall mid-body, and an untimed socket read
# blocks forever — a job wedged that way cannot even be stopped, because the
# worker thread never returns to check for a stop request.
HTTP_TIMEOUT = (10, 30)


class _TimeoutSession(requests.Session):
    """A Session that applies HTTP_TIMEOUT unless a caller overrides it.

    youtube-transcript-api makes its own requests calls without a timeout, so
    the only way to bound them is to hand it a session that supplies one.
    """

    def request(self, *args, **kwargs):
        kwargs.setdefault("timeout", HTTP_TIMEOUT)
        return super().request(*args, **kwargs)


_api = YouTubeTranscriptApi(http_client=_TimeoutSession())


class TranscriptUnavailable(Exception):
    """Raised when a transcript cannot be fetched but the video is otherwise fine."""


class VideoSkipped(Exception):
    """Raised when the video itself should be skipped entirely."""


class RateLimited(Exception):
    """Raised when YouTube is blocking requests due to rate limiting."""


class TranscriptFetchFailed(Exception):
    """Raised when the network call failed and the video should be retried later.

    Distinct from TranscriptUnavailable: nothing is written to disk, so a
    subsequent run picks the video up again instead of skipping it.
    """


def fetch_transcript(
    video_id: str, language: str = "en", cookie_file: Path | None = None,
) -> str:
    """Return the transcript as a single plain-text string.

    With *cookie_file* the captions are fetched signed in through yt-dlp, for
    members-only videos: youtube-transcript-api has no working cookie support.

    Raises TranscriptUnavailable if no transcript exists.
    Raises VideoSkipped for age-restricted or unavailable videos.
    Raises RateLimited when YouTube blocks the IP.
    """
    if cookie_file is not None:
        return _fetch_with_yt_dlp(video_id, language, cookie_file)

    try:
        snippets = _api.fetch(video_id, languages=[language])
        return " ".join(s.text for s in snippets)
    except (TranscriptsDisabled, NoTranscriptFound):
        logger.warning("No transcript available for %s", video_id)
        raise TranscriptUnavailable(video_id)
    except (AgeRestricted, VideoUnavailable):
        logger.warning("Video %s is age-restricted or unavailable — skipping", video_id)
        raise VideoSkipped(video_id)
    except (IpBlocked, RequestBlocked) as exc:
        logger.error("Rate-limited by YouTube: %s", exc)
        raise RateLimited(str(exc))
    except requests.exceptions.RequestException as exc:
        logger.warning("Network error fetching transcript for %s: %s", video_id, exc)
        raise TranscriptFetchFailed(str(exc))


# ── signed-in captions via yt-dlp ─────────────────────────────

def _pick_track(info: dict, language: str) -> dict | None:
    """Choose the json3 caption track for *language*, preferring manual ones.

    Mirrors youtube-transcript-api: an uploaded track beats an auto-generated
    one, and "en" also accepts regional variants such as "en-GB".
    """
    for source in ("subtitles", "automatic_captions"):
        tracks = info.get(source) or {}
        candidates = [language, f"{language}-orig"] + sorted(
            key for key in tracks if key.startswith(f"{language}-")
        )
        for key in candidates:
            for fmt in tracks.get(key) or []:
                if fmt.get("ext") == "json3" and fmt.get("url"):
                    return fmt
    return None


def _json3_to_text(raw: str) -> str:
    """Flatten YouTube's json3 caption format into one line of plain text."""
    events = json.loads(raw).get("events") or []
    lines = []
    for event in events:
        text = "".join(seg.get("utf8", "") for seg in event.get("segs") or [])
        if text.strip():
            lines.append(text.strip())
    return re.sub(r"\s+", " ", " ".join(lines)).strip()


def _fetch_with_yt_dlp(video_id: str, language: str, cookie_file: Path | None) -> str:
    url = f"https://www.youtube.com/watch?v={video_id}"
    opts = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "socket_timeout": SOCKET_TIMEOUT,
        "logger": YDL_LOGGER,
        **ydl_cookie_opts(cookie_file),
    }
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            # process=False for the same reason as in metadata._extract_info.
            info = ydl.extract_info(url, download=False, process=False)
            track = _pick_track(info, language)
            if track is None:
                logger.warning("No transcript available for %s", video_id)
                raise TranscriptUnavailable(video_id)
            # urlopen rather than requests, so the caption request carries the
            # same cookies and headers as the page request did.
            with ydl.urlopen(track["url"]) as response:
                raw = response.read().decode("utf-8")
    except HTTPError as exc:
        if exc.status == 429:
            logger.error("Rate-limited by YouTube: %s", exc)
            raise RateLimited(str(exc))
        logger.warning("HTTP error fetching transcript for %s: %s", video_id, exc)
        raise TranscriptFetchFailed(str(exc))
    except RequestError as exc:
        logger.warning("Network error fetching transcript for %s: %s", video_id, exc)
        raise TranscriptFetchFailed(str(exc))
    except yt_dlp.utils.DownloadError as exc:
        if needs_sign_in(exc):
            logger.warning("Video %s refused even when signed in — skipping", video_id)
            raise VideoSkipped(video_id)
        logger.warning("yt-dlp failed fetching transcript for %s: %s", video_id, exc)
        raise TranscriptFetchFailed(str(exc))

    try:
        text = _json3_to_text(raw)
    except ValueError:
        logger.warning("Unreadable caption data for %s", video_id)
        raise TranscriptFetchFailed(f"unreadable caption data for {video_id}")
    if not text:
        raise TranscriptUnavailable(video_id)
    return text
