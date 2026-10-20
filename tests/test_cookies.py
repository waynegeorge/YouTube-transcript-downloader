import json
import threading

import pytest
import yt_dlp

from yt_transcript_dl import metadata, transcript
from yt_transcript_dl.app import App
from yt_transcript_dl.config import WatcherConfig
from yt_transcript_dl.cookies import (
    CookieFileError,
    clean_cookie_text,
    cookie_file_status,
    save_cookie_file,
    ydl_cookie_opts,
)
from yt_transcript_dl.jobs import JobKind

SECRET = "super-secret-session-value"


def _line(domain: str, name: str, value: str = "v", http_only: bool = False) -> str:
    prefix = "#HttpOnly_" if http_only else ""
    return f"{prefix}{domain}\tTRUE\t/\tTRUE\t1999999999\t{name}\t{value}"


def _export(*lines: str) -> str:
    return "# Netscape HTTP Cookie File\n# exported by an extension\n\n" + "\n".join(lines) + "\n"


SIGNED_IN = _export(
    _line(".youtube.com", "PREF", "f6=40000000"),
    _line(".youtube.com", "__Secure-3PSID", SECRET, http_only=True),
    _line(".google.com", "SID", "google-only"),
    _line("accounts.google.com", "LSID", "google-only"),
    _line(".example.com", "tracker", "x"),
)


# ── validating and trimming an upload ─────────────────────────

def test_only_youtube_cookies_are_kept():
    cleaned, count = clean_cookie_text(SIGNED_IN)
    assert count == 2
    assert "google" not in cleaned
    assert "example.com" not in cleaned


def test_http_only_login_cookies_survive_the_comment_filter():
    # These look like comments but carry the session — dropping them would
    # leave a file that "works" yet never gets past a members-only check.
    cleaned, _ = clean_cookie_text(SIGNED_IN)
    assert f"#HttpOnly_.youtube.com\tTRUE\t/\tTRUE\t1999999999\t__Secure-3PSID\t{SECRET}" in cleaned


def test_crlf_and_bom_are_tolerated():
    _, count = clean_cookie_text("﻿" + SIGNED_IN.replace("\n", "\r\n"))
    assert count == 2


def test_signed_out_export_is_rejected():
    with pytest.raises(CookieFileError, match="aren't signed in"):
        clean_cookie_text(_export(_line(".youtube.com", "PREF"), _line(".youtube.com", "VISITOR_INFO1_LIVE")))


def test_export_without_youtube_is_rejected():
    with pytest.raises(CookieFileError, match="no youtube.com cookies"):
        clean_cookie_text(_export(_line(".google.com", "SID")))


@pytest.mark.parametrize("text", ["hello world", '{"cookies": []}', "# only a comment\n"])
def test_non_cookie_text_is_rejected(text):
    with pytest.raises(CookieFileError, match="doesn't look like a cookies.txt"):
        clean_cookie_text(text)


def test_oversized_upload_is_rejected():
    with pytest.raises(CookieFileError, match="too large"):
        clean_cookie_text("x" * 3_000_000)


def test_saved_file_loads_in_yt_dlp(tmp_path):
    path = tmp_path / "state" / "cookies.txt"
    assert save_cookie_file(path, SIGNED_IN) == 2

    jar = yt_dlp.cookies.YoutubeDLCookieJar(str(path))
    jar.load()
    assert {c.name for c in jar} == {"PREF", "__Secure-3PSID"}
    assert not list(tmp_path.glob("state/.cookies-*.tmp"))


def test_failed_save_leaves_the_existing_file_alone(tmp_path):
    path = tmp_path / "cookies.txt"
    save_cookie_file(path, SIGNED_IN)
    before = path.read_text(encoding="utf-8")
    with pytest.raises(CookieFileError):
        save_cookie_file(path, "not cookies")
    assert path.read_text(encoding="utf-8") == before


def test_status_never_includes_the_cookie_values(tmp_path):
    path = tmp_path / "cookies.txt"
    save_cookie_file(path, SIGNED_IN)
    status = cookie_file_status(path)
    assert status["present"] is True
    assert SECRET not in json.dumps(status)
    assert cookie_file_status(tmp_path / "absent.txt") == {"present": False}


def test_ydl_options_only_name_a_file_that_exists(tmp_path):
    assert ydl_cookie_opts(None) == {}
    assert ydl_cookie_opts(tmp_path / "absent.txt") == {}
    path = tmp_path / "cookies.txt"
    save_cookie_file(path, SIGNED_IN)
    assert ydl_cookie_opts(path) == {"cookiefile": str(path)}


# ── when to sign in ───────────────────────────────────────────

MEMBERS_ONLY = yt_dlp.utils.DownloadError(
    "ERROR: [youtube] abc: Join this channel to get access to members-only content "
    "like this video, and other exclusive perks."
)


@pytest.mark.parametrize("message, expected", [
    (str(MEMBERS_ONLY), True),
    ("This video is available to this channel's members on level: Tier 1", True),
    ("Sign in to confirm your age. This video may be inappropriate for some users.", True),
    # IP throttling: answering it with the account risks getting it flagged.
    ("Sign in to confirm you’re not a bot", False),
    ("Video unavailable. This video has been removed by the uploader", False),
    ("Unable to download webpage: timed out", False),
])
def test_needs_sign_in(message, expected):
    assert metadata.needs_sign_in(Exception(message)) is expected


@pytest.fixture
def cookie_file(tmp_path):
    path = tmp_path / "cookies.txt"
    save_cookie_file(path, SIGNED_IN)
    return path


def _fake_extract(monkeypatch, outcomes):
    """Replace metadata._extract_info; *outcomes* maps signed-in? → result."""
    calls = []

    def fake(video_id, cookie_file):
        signed_in = cookie_file is not None
        calls.append(signed_in)
        outcome = outcomes[signed_in]
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    monkeypatch.setattr(metadata, "_extract_info", fake)
    return calls


INFO = {"title": "Members video", "channel": "Chan", "upload_date": "20260101", "duration": 60}


def test_public_videos_never_use_the_cookies(monkeypatch, cookie_file):
    calls = _fake_extract(monkeypatch, {False: INFO, True: AssertionError("signed in")})
    meta = metadata.fetch_metadata("abc", cookie_file=cookie_file)
    assert calls == [False]
    assert meta.signed_in is False


def test_members_only_video_is_retried_signed_in(monkeypatch, cookie_file):
    calls = _fake_extract(monkeypatch, {False: MEMBERS_ONLY, True: INFO})
    meta = metadata.fetch_metadata("abc", cookie_file=cookie_file)
    assert calls == [False, True]
    assert meta.signed_in is True
    assert meta.title == "Members video"


def test_members_only_without_cookies_says_how_to_fix_it(monkeypatch):
    _fake_extract(monkeypatch, {False: MEMBERS_ONLY, True: AssertionError("signed in")})
    with pytest.raises(metadata.SignInRequired, match="upload a cookies.txt"):
        metadata.fetch_metadata("abc", cookie_file=None)


def test_refused_when_signed_in_points_at_expired_cookies(monkeypatch, cookie_file):
    _fake_extract(monkeypatch, {False: MEMBERS_ONLY, True: MEMBERS_ONLY})
    with pytest.raises(metadata.SignInRequired, match="expired"):
        metadata.fetch_metadata("abc", cookie_file=cookie_file)


def test_other_errors_are_not_retried_signed_in(monkeypatch, cookie_file):
    removed = yt_dlp.utils.DownloadError("Video unavailable")
    calls = _fake_extract(monkeypatch, {False: removed, True: AssertionError("signed in")})
    with pytest.raises(yt_dlp.utils.DownloadError):
        metadata.fetch_metadata("abc", cookie_file=cookie_file)
    assert calls == [False]


def test_sign_in_required_is_not_a_network_failure():
    # The downloader must skip these without counting towards its throttle stop.
    assert not issubclass(metadata.SignInRequired, yt_dlp.utils.DownloadError)


# ── signed-in captions ────────────────────────────────────────

def _track(lang_url: str, ext: str = "json3") -> dict:
    return {"ext": ext, "url": lang_url}


def test_manual_track_beats_auto_generated():
    info = {
        "subtitles": {"en-GB": [_track("vtt", "vtt"), _track("manual-gb")]},
        "automatic_captions": {"en": [_track("auto")]},
    }
    assert transcript._pick_track(info, "en")["url"] == "manual-gb"


def test_exact_language_beats_regional_variant():
    info = {"subtitles": {"en-US": [_track("us")], "en": [_track("plain")]}}
    assert transcript._pick_track(info, "en")["url"] == "plain"


def test_falls_back_to_auto_generated_captions():
    info = {"subtitles": {"de": [_track("de")]}, "automatic_captions": {"en-orig": [_track("orig")]}}
    assert transcript._pick_track(info, "en")["url"] == "orig"


def test_no_track_in_the_language():
    info = {"subtitles": {"de": [_track("de")]}, "automatic_captions": {"fr": [_track("fr")]}}
    assert transcript._pick_track(info, "en") is None
    # "english" must not match "en" by prefix.
    assert transcript._pick_track({"subtitles": {"enx": [_track("x")]}}, "en") is None


def test_json3_is_flattened_to_plain_text():
    raw = json.dumps({"events": [
        {"tStartMs": 0, "id": 1, "wpWinPosId": 1},  # window definition, no text
        {"tStartMs": 10, "segs": [{"utf8": "hello"}, {"utf8": " there"}]},
        {"tStartMs": 20, "aAppend": 1, "segs": [{"utf8": "\n"}]},
        {"tStartMs": 30, "segs": [{"utf8": "second\nline "}]},
    ]})
    assert transcript._json3_to_text(raw) == "hello there second line"


def test_cookie_file_routes_through_yt_dlp(monkeypatch, cookie_file):
    seen = {}

    def fake(video_id, language, path):
        seen.update(video_id=video_id, language=language, path=path)
        return "text"

    monkeypatch.setattr(transcript, "_fetch_with_yt_dlp", fake)
    monkeypatch.setattr(transcript._api, "fetch", lambda *a, **k: pytest.fail("used the anonymous API"))

    assert transcript.fetch_transcript("abc", "en", cookie_file=cookie_file) == "text"
    assert seen == {"video_id": "abc", "language": "en", "path": cookie_file}


# ── the service keeps the cookies private ─────────────────────

@pytest.fixture
def app(tmp_path):
    return App(
        config_path=tmp_path / "channels.yaml",
        output_dir=tmp_path / "output",
        state_path=tmp_path / "state" / "watcher.json",
    )


def test_cookies_live_beside_the_watcher_state(app, tmp_path):
    assert app.cookie_path == tmp_path / "state" / "cookies.txt"


def test_upload_enables_cookies_without_touching_channels_yaml(app):
    result = app.save_cookies(SIGNED_IN)
    assert result["kept"] == 2
    assert app.get_config().cookie_file == app.cookie_path

    # Saving settings afterwards must not leak the cookie path or values into the YAML.
    app.update_settings({"language": "en"})
    written = app.config_path.read_text(encoding="utf-8")
    assert "cookie" not in written
    assert SECRET not in written


def test_snapshot_reports_status_but_never_the_values(app):
    app.save_cookies(SIGNED_IN)
    snapshot = json.dumps(app.snapshot())
    assert '"present": true' in snapshot
    assert SECRET not in snapshot


def test_stored_cookies_are_picked_up_on_start_and_reload(app, tmp_path):
    app.save_cookies(SIGNED_IN)
    fresh = App(app.config_path, app.output_dir, app.state_path)
    assert fresh.get_config().cookie_file == fresh.cookie_path
    assert fresh.reload_config().cookie_file == fresh.cookie_path


def test_remove_deletes_the_file(app):
    app.save_cookies(SIGNED_IN)
    assert app.remove_cookies() == {"present": False}
    assert not app.cookie_path.exists()
    assert app.get_config().cookie_file is None


def test_cookies_cannot_change_while_a_job_runs(app):
    release = threading.Event()
    app.jobs.submit(JobKind.DOWNLOAD, "busy", lambda ctx: release.wait(5) and "done")
    try:
        with pytest.raises(ValueError, match="Stop the running job"):
            app.save_cookies(SIGNED_IN)
        with pytest.raises(ValueError, match="Stop the running job"):
            app.remove_cookies()
    finally:
        release.set()


def test_gitignore_covers_the_cookie_file():
    import subprocess
    from pathlib import Path

    repo = Path(__file__).resolve().parent.parent
    for candidate in ("state/cookies.txt", "cookies.txt", "youtube-cookies.txt"):
        result = subprocess.run(
            ["git", "check-ignore", "-q", candidate], cwd=repo, capture_output=True,
        )
        assert result.returncode == 0, f"{candidate} is not git-ignored"


@pytest.mark.parametrize("call", [
    lambda: metadata._extract_info("abc", None),
    lambda: transcript._fetch_with_yt_dlp("abc", "en", None),
])
def test_yt_dlp_skips_format_selection(monkeypatch, call):
    # Signed-in clients often have no usable video formats without a JS
    # runtime, and format selection then fails the whole request with
    # "Requested format is not available" — though we never download video.
    seen = {}

    def fake_extract_info(self, url, download=True, process=True, **kwargs):
        seen.update(download=download, process=process, logger=self.params.get("logger"))
        return {"title": "t", "subtitles": {}, "automatic_captions": {}}

    monkeypatch.setattr(yt_dlp.YoutubeDL, "extract_info", fake_extract_info)
    try:
        call()
    except transcript.TranscriptUnavailable:
        pass  # the fake info has no captions
    assert seen == {"download": False, "process": False, "logger": metadata.YDL_LOGGER}
