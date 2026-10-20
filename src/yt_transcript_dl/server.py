"""HTTP server exposing the downloader and watcher to a browser.

Deliberately stdlib-only: the app already depends on yt-dlp and this needs no
more than a threading HTTP server, JSON and server-sent events.
"""

from __future__ import annotations

import json
import logging
import mimetypes
import os
import queue
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

from .app import App
from .jobs import JobBusy, JobKind

logger = logging.getLogger("yt_transcript_dl.server")

WEBAPP_DIR = Path(__file__).parent / "webapp"
ASSETS_DIR = Path(__file__).parent / "assets"

SSE_KEEPALIVE_SECONDS = 20


class RequestHandler(BaseHTTPRequestHandler):
    server_version = "YTTranscriptService"
    protocol_version = "HTTP/1.1"

    app: App  # injected via the server instance

    # ── plumbing ──────────────────────────────────────────────

    def log_message(self, fmt: str, *args) -> None:
        # BaseHTTPRequestHandler writes to stderr; route through logging so the
        # server manager's log file gets one consistent format.
        logger.debug("%s - %s", self.address_string(), fmt % args)

    def _send(self, status: HTTPStatus, body: bytes, content_type: str,
              extra_headers: dict[str, str] | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for key, value in (extra_headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, payload, status: HTTPStatus = HTTPStatus.OK) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send(status, body, "application/json; charset=utf-8")

    def _error(self, message: str, status: HTTPStatus = HTTPStatus.BAD_REQUEST,
               **extra) -> None:
        self._json({"error": message, **extra}, status=status)

    def _read_json(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return {}
        raw = self.rfile.read(length)
        try:
            payload = json.loads(raw.decode("utf-8"))
        except ValueError:
            raise ValueError("Request body was not valid JSON.") from None
        if not isinstance(payload, dict):
            raise ValueError("Request body must be a JSON object.")
        return payload

    # ── routing ───────────────────────────────────────────────

    def do_GET(self) -> None:  # noqa: N802 - stdlib naming
        path = urlparse(self.path).path

        try:
            if path == "/health":
                return self._json({"status": "ok", "busy": self.app.jobs.is_busy()})
            if path == "/api/state":
                return self._json(self.app.snapshot())
            if path == "/api/channels":
                return self._json({"channels": self.app.list_channels()})
            if path == "/api/events":
                return self._stream_events()
            if path in ("/", "/index.html"):
                return self._serve_file(WEBAPP_DIR / "index.html")
            if path == "/assets/notify.mp3":
                return self._serve_file(ASSETS_DIR / "WindowsLogon.mp3")
            if path.startswith("/static/"):
                return self._serve_static(path[len("/static/"):])
        except BrokenPipeError:
            return
        except Exception as exc:
            logger.exception("GET %s failed", path)
            return self._error(str(exc), HTTPStatus.INTERNAL_SERVER_ERROR)

        self._error("Not found", HTTPStatus.NOT_FOUND)

    def do_HEAD(self) -> None:  # noqa: N802
        self.do_GET()

    def do_POST(self) -> None:  # noqa: N802
        path = urlparse(self.path).path

        try:
            payload = self._read_json()
        except ValueError as exc:
            return self._error(str(exc))

        try:
            handler = {
                "/api/download": self._start_download,
                "/api/job/stop": self._stop_job,
                "/api/job/answer": self._answer_job,
                "/api/watcher/run": self._run_watcher,
                "/api/settings": self._update_settings,
                "/api/channels": self._upsert_channel,
                "/api/channels/enabled": self._toggle_channel,
                "/api/channels/update": self._update_channel_now,
                "/api/channels/delete": self._delete_channel,
                "/api/config/reload": self._reload_config,
                "/api/cookies": self._save_cookies,
                "/api/cookies/delete": self._delete_cookies,
            }.get(path)

            if handler is None:
                return self._error("Not found", HTTPStatus.NOT_FOUND)
            return handler(payload)
        except ValueError as exc:
            return self._error(str(exc))
        except BrokenPipeError:
            return
        except Exception as exc:
            logger.exception("POST %s failed", path)
            return self._error(str(exc), HTTPStatus.INTERNAL_SERVER_ERROR)

    # ── endpoint handlers ─────────────────────────────────────

    def _start_download(self, payload: dict) -> None:
        try:
            job = self.app.start_download(payload)
        except JobBusy as busy:
            return self._error(self._busy_message(busy), HTTPStatus.CONFLICT,
                               job=busy.current.to_dict())
        self._json({"job": job.to_dict()})

    def _run_watcher(self, payload: dict) -> None:
        try:
            job = self.app.watch_runner.run_all()
        except JobBusy as busy:
            return self._error(self._busy_message(busy), HTTPStatus.CONFLICT,
                               job=busy.current.to_dict())
        self._json({"job": job.to_dict()})

    def _update_channel_now(self, payload: dict) -> None:
        handle = str(payload.get("handle", ""))
        try:
            job = self.app.watch_runner.run_channel(handle)
        except LookupError as exc:
            return self._error(str(exc), HTTPStatus.NOT_FOUND)
        except JobBusy as busy:
            return self._error(self._busy_message(busy), HTTPStatus.CONFLICT,
                               job=busy.current.to_dict())
        self._json({"job": job.to_dict()})

    @staticmethod
    def _busy_message(busy: JobBusy) -> str:
        if busy.current.kind == JobKind.WATCH:
            return (
                "The watcher is updating channels right now. Downloads are blocked "
                "until it finishes — wait for it, or stop the cycle first."
            )
        return f"A download is already running: {busy.current.label}"

    def _stop_job(self, payload: dict) -> None:
        stopped = self.app.jobs.request_stop(payload.get("jobId"))
        self._json({"stopped": stopped})

    def _answer_job(self, payload: dict) -> None:
        if payload.get("cancel"):
            answer = {"__cancelled__": True}
        else:
            count = payload.get("count")
            answer = {"count": int(count) if count not in (None, "") else 0}
        delivered = self.app.jobs.answer(answer)
        self._json({"delivered": delivered})

    def _update_settings(self, payload: dict) -> None:
        self._json({"watcher": self.app.update_settings(payload)})

    def _upsert_channel(self, payload: dict) -> None:
        result = self.app.upsert_channel(
            handle=str(payload.get("handle", "")),
            folder=str(payload.get("folder", "")),
            summary=payload.get("summary"),
            enabled=bool(payload.get("enabled", True)),
            original_handle=payload.get("originalHandle"),
        )
        self._json({**result, "channels": self.app.list_channels()})

    def _toggle_channel(self, payload: dict) -> None:
        handle = str(payload.get("handle", ""))
        found = self.app.set_channel_enabled(handle, bool(payload.get("enabled", True)))
        if not found:
            return self._error(f"Unknown channel: {handle}", HTTPStatus.NOT_FOUND)
        self._json({"channels": self.app.list_channels()})

    def _delete_channel(self, payload: dict) -> None:
        handle = str(payload.get("handle", ""))
        if not self.app.remove_channel(handle):
            return self._error(f"Unknown channel: {handle}", HTTPStatus.NOT_FOUND)
        self._json({"channels": self.app.list_channels()})

    def _reload_config(self, payload: dict) -> None:
        self.app.reload_config()
        self._json({"state": self.app.snapshot(), "channels": self.app.list_channels()})

    def _save_cookies(self, payload: dict) -> None:
        text = payload.get("text")
        if not isinstance(text, str) or not text.strip():
            return self._error("Choose a cookies.txt file to upload.")
        self._json({"cookies": self.app.save_cookies(text)})

    def _delete_cookies(self, payload: dict) -> None:
        self._json({"cookies": self.app.remove_cookies()})

    # ── static files ──────────────────────────────────────────

    def _serve_static(self, relative: str) -> None:
        candidate = (WEBAPP_DIR / relative).resolve()
        if not candidate.is_relative_to(WEBAPP_DIR.resolve()):
            return self._error("Not found", HTTPStatus.NOT_FOUND)
        self._serve_file(candidate)

    def _serve_file(self, path: Path) -> None:
        if not path.is_file():
            return self._error("Not found", HTTPStatus.NOT_FOUND)
        content_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        if content_type.startswith("text/") or content_type in (
            "application/javascript", "application/json",
        ):
            content_type += "; charset=utf-8"
        self._send(HTTPStatus.OK, path.read_bytes(), content_type)

    # ── server-sent events ────────────────────────────────────

    def _stream_events(self) -> None:
        """Stream job/log/watcher events until the browser disconnects."""
        listener = self.app.jobs.subscribe()

        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        # Chunked would need manual framing; close-delimited keeps this simple.
        self.close_connection = True
        self.end_headers()

        try:
            self._write_event({"type": "snapshot", "state": self.app.snapshot()})
            while True:
                try:
                    event = listener.get(timeout=SSE_KEEPALIVE_SECONDS)
                except queue.Empty:
                    self.wfile.write(b": keepalive\n\n")
                    self.wfile.flush()
                    continue
                self._write_event(event)
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass  # browser navigated away
        finally:
            self.app.jobs.unsubscribe(listener)

    def _write_event(self, event: dict) -> None:
        payload = json.dumps(event, ensure_ascii=False)
        self.wfile.write(f"data: {payload}\n\n".encode("utf-8"))
        self.wfile.flush()


class Server(ThreadingHTTPServer):
    daemon_threads = True
    # On Windows SO_REUSEADDR lets a second instance bind an already-served
    # port, silently splitting requests between processes. Windows doesn't
    # need it to rebind after a restart, so only POSIX gets it.
    allow_reuse_address = os.name != "nt"

    def __init__(self, address: tuple[str, int], app: App) -> None:
        handler = type("BoundHandler", (RequestHandler,), {"app": app})
        super().__init__(address, handler)
        self.app = app


def serve(app: App, host: str, port: int) -> Server:
    """Create and return a bound server. Call serve_forever() to run it."""
    return Server((host, port), app)
