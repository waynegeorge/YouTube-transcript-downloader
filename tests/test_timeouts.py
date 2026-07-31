"""Network calls must be bounded, and a bounded failure must not kill the run.

These guard the bug that wedged a 320-video download at video 67: an untimed
socket read parked the worker thread forever, which also made the job
unstoppable — a stop request is only observed when the job returns to
check_stop(), and it never did.
"""

import pytest
import requests

from yt_transcript_dl import metadata, transcript, video_lister
from yt_transcript_dl.downloader import MAX_CONSECUTIVE_FAILURES


# ── timeouts are actually applied ─────────────────────────────

def _captured_timeout(monkeypatch, **call_kwargs):
    """Run a request through _TimeoutSession and report the timeout it chose."""
    captured = {}

    def fake_send(self, *args, **kwargs):
        captured.update(kwargs)
        return "sent"

    monkeypatch.setattr(requests.Session, "request", fake_send)
    transcript._TimeoutSession().request("GET", "https://example.invalid", **call_kwargs)
    return captured.get("timeout")


def test_session_injects_a_default_timeout(monkeypatch):
    assert _captured_timeout(monkeypatch) == transcript.HTTP_TIMEOUT


def test_caller_supplied_timeout_is_not_overridden(monkeypatch):
    assert _captured_timeout(monkeypatch, timeout=1) == 1


def test_transcript_api_was_given_a_timeout_session():
    # The session reaches requests via the fetcher the API builds around it.
    fetcher = transcript._api._fetcher
    session = getattr(fetcher, "_http_client", None)
    assert isinstance(session, transcript._TimeoutSession), (
        "youtube-transcript-api is not using the timeout-injecting session"
    )


def test_read_timeout_is_set_and_finite():
    connect, read = transcript.HTTP_TIMEOUT
    assert 0 < connect < 120 and 0 < read < 120


def test_yt_dlp_call_sites_set_a_socket_timeout():
    # Both extractors inherit "no timeout" from Python unless told otherwise.
    assert 0 < metadata.SOCKET_TIMEOUT < 120
    assert 0 < video_lister.SOCKET_TIMEOUT < 120


# ── network errors are classified, not fatal ──────────────────

@pytest.mark.parametrize("exc", [
    requests.exceptions.ReadTimeout("stalled mid-body"),
    requests.exceptions.ConnectTimeout("no answer"),
    requests.exceptions.ConnectionError("reset"),
    requests.exceptions.ChunkedEncodingError("truncated"),
])
def test_network_errors_become_retryable_failures(monkeypatch, exc):
    def boom(*args, **kwargs):
        raise exc

    monkeypatch.setattr(transcript._api, "fetch", boom)
    # TranscriptFetchFailed, not TranscriptUnavailable: nothing is written to
    # disk, so a re-run picks the video up instead of skipping a placeholder.
    with pytest.raises(transcript.TranscriptFetchFailed):
        transcript.fetch_transcript("dQw4w9WgXcQ")


def test_fetch_failed_is_distinct_from_unavailable():
    assert not issubclass(
        transcript.TranscriptFetchFailed, transcript.TranscriptUnavailable
    )


def test_consecutive_failure_limit_is_sane():
    # Low enough to stop a doomed run early, high enough to ride out a blip.
    assert 2 <= MAX_CONSECUTIVE_FAILURES <= 20
