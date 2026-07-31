"""Fetch video transcripts via youtube-transcript-api."""

from __future__ import annotations

import logging

import requests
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
    except requests.exceptions.RequestException as exc:
        logger.warning("Network error fetching transcript for %s: %s", video_id, exc)
        raise TranscriptFetchFailed(str(exc))
