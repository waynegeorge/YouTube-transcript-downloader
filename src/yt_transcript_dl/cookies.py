"""Signed-in access for members-only videos, via a browser-exported cookies.txt.

The cookies are effectively a live Google login, so they are trimmed to
youtube.com on the way in and only ever stored under the git-ignored state
directory. They are used only for videos that refuse an anonymous request.
"""

from __future__ import annotations

import os
import tempfile
from datetime import datetime
from pathlib import Path

COOKIE_FILENAME = "cookies.txt"

_HEADER = "# Netscape HTTP Cookie File\n# Trimmed to youtube.com by yt-transcript-dl.\n"
_HTTPONLY_PREFIX = "#HttpOnly_"

# Any one of these shows the export came from a signed-in session. Without
# them the file would "work" but every members-only video would still fail.
_LOGIN_COOKIES = {
    "SID", "__Secure-1PSID", "__Secure-3PSID", "SAPISID", "__Secure-3PAPISID", "LOGIN_INFO",
}

# A full-browser export is a few hundred KB at most; anything bigger is not a cookie file.
MAX_UPLOAD_BYTES = 2_000_000


class CookieFileError(ValueError):
    """The uploaded text is not a usable signed-in YouTube cookies.txt."""


def _is_youtube_domain(domain: str) -> bool:
    domain = domain.lstrip(".").lower()
    return domain == "youtube.com" or domain.endswith(".youtube.com")


def clean_cookie_text(text: str) -> tuple[str, int]:
    """Validate a Netscape cookies.txt and keep only its youtube.com cookies.

    Returns the trimmed file contents and the number of cookies kept. Raises
    CookieFileError if the text isn't a cookie file or isn't signed in.
    """
    if len(text) > MAX_UPLOAD_BYTES:
        raise CookieFileError("That file is far too large to be a cookies.txt export.")

    kept: list[str] = []
    names: set[str] = set()
    saw_cookie_line = False

    for raw in text.lstrip("﻿").splitlines():
        line = raw.strip("\r\n")
        if not line.strip():
            continue
        # HttpOnly cookies are written with this prefix, so they look like
        # comments — and they include the login cookies, so they must be kept.
        body = line[len(_HTTPONLY_PREFIX):] if line.startswith(_HTTPONLY_PREFIX) else line
        if body.startswith("#"):
            continue

        fields = body.split("\t")
        if len(fields) != 7:
            continue
        saw_cookie_line = True

        if _is_youtube_domain(fields[0]):
            kept.append(line)
            names.add(fields[5])

    if not saw_cookie_line:
        raise CookieFileError(
            "This doesn't look like a cookies.txt file. Export it in Netscape "
            "format with a browser extension such as \"Get cookies.txt LOCALLY\"."
        )
    if not kept:
        raise CookieFileError(
            "The file has no youtube.com cookies. Export it while a youtube.com tab is open."
        )
    if not names & _LOGIN_COOKIES:
        raise CookieFileError(
            "The youtube.com cookies aren't signed in. Sign in to YouTube, then export again."
        )

    return _HEADER + "\n".join(kept) + "\n", len(kept)


def save_cookie_file(path: Path, text: str) -> int:
    """Clean *text* and write it to *path* atomically. Returns the cookie count."""
    cleaned, count = clean_cookie_text(text)

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=".cookies-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(cleaned)
        os.replace(tmp_name, path)
    except BaseException:
        Path(tmp_name).unlink(missing_ok=True)
        raise
    return count


def cookie_file_status(path: Path | None) -> dict:
    """Describe the stored cookie file for the UI, without exposing its contents."""
    if path is None or not Path(path).is_file():
        return {"present": False}
    stat = Path(path).stat()
    return {
        "present": True,
        "updated": datetime.fromtimestamp(stat.st_mtime).isoformat(timespec="seconds"),
    }


def ydl_cookie_opts(cookie_file: Path | None) -> dict:
    """yt-dlp options that sign requests in with *cookie_file*, if there is one.

    yt-dlp writes the jar back on exit, which keeps the file current as YouTube
    rotates its session cookies.
    """
    if cookie_file is None or not Path(cookie_file).is_file():
        return {}
    return {"cookiefile": str(cookie_file)}
