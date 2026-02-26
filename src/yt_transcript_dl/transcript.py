"""Fetch video transcripts via youtube-transcript-api."""

from __future__ import annotations

import logging

from youtube_transcript_api import YouTubeTranscriptApi
from youtube_transcript_api._errors import (
    AgeRestricted,
    IpBlocked,
    NoTranscriptFound,
    RequestBlocked,
    TranscriptsDisabled,
    VideoUnavailable,
)

logger = logging.getLogger(__name__)

_api = YouTubeTranscriptApi()


class TranscriptUnavailable(Exception):
    """Raised when a transcript cannot be fetched but the video is otherwise fine."""


class VideoSkipped(Exception):
    """Raised when the video itself should be skipped entirely."""


class RateLimited(Exception):
    """Raised when YouTube is blocking requests due to rate limiting."""


def fetch_transcript(video_id: str, language: str = "en") -> str:
    """Return the transcript as a single plain-text string.

    Raises TranscriptUnavailable if no transcript exists.
    Raises VideoSkipped for age-restricted or unavailable videos.
    Raises RateLimited when YouTube blocks the IP.
    """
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
