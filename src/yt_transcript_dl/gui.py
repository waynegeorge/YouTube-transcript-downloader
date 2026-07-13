"""Tkinter GUI for YouTube Transcript Downloader."""

from __future__ import annotations

import logging
import queue
import sys
import threading
import time
import tkinter as tk
from tkinter import filedialog, simpledialog, ttk
from pathlib import Path

from .file_writer import transcript_exists, video_id_exists, write_transcript
from .formatter import format_markdown
from .history import add_url, load_history
from .metadata import fetch_metadata
from .transcript import RateLimited, TranscriptUnavailable, VideoSkipped, fetch_transcript
from .sound import play_notification
from .url_parser import parse_input
from .video_lister import iter_video_ids

logger = logging.getLogger("yt_transcript_dl")

_POLL_MS = 100  # how often the GUI checks the message queue


def _interruptible_sleep(
    sleep: float, idx: int, total: int, stopped: callable,
    q: "queue.Queue[tuple] | None" = None,
) -> None:
    """Sleep between video iterations, interruptible by the stop event.

    When a message queue is supplied, posts ``("countdown", remaining)``
    updates so the UI can show a live count of the seconds left, and a final
    ``("countdown", 0)`` to clear it.
    """
    if sleep > 0 and idx < total:
        end_time = time.monotonic() + sleep
        last_shown = -1
        while True:
            remaining = end_time - time.monotonic()
            if remaining <= 0 or stopped():
                break
            if q is not None:
                whole = int(remaining) + 1  # ceil, so it starts at full seconds
                if whole != last_shown:
                    q.put(("countdown", whole))
                    last_shown = whole
            time.sleep(min(0.25, remaining))
        if q is not None:
            q.put(("countdown", 0))


class App(tk.Tk):

    def __init__(self) -> None:
        super().__init__()
        self.title("YouTube Transcript Downloader")
        self.minsize(580, 520)
        self.resizable(True, True)

        if sys.platform == "win32":
            icon_path = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent.parent)) / "icon.ico"
            if icon_path.exists():
                self.iconbitmap(icon_path)

        self._msg_queue: queue.Queue[tuple] = queue.Queue()
        self._stop_event = threading.Event()
        self._response_queue: queue.Queue[int | None] = queue.Queue()
        self._worker: threading.Thread | None = None

        self._build_ui()
        self._poll_queue()

    # ── UI construction ──────────────────────────────────────

    def _build_ui(self) -> None:
        pad = {"padx": 8, "pady": 4}

        # URL row
        row_url = ttk.Frame(self)
        row_url.pack(fill="x", **pad)
        ttk.Label(row_url, text="YouTube URL").pack(side="left")
        self._url_var = tk.StringVar()
        self._url_combo = ttk.Combobox(
            row_url, textvariable=self._url_var, values=load_history(),
        )
        self._url_combo.pack(side="left", fill="x", expand=True, padx=(8, 0))

        # Output dir row
        row_dir = ttk.Frame(self)
        row_dir.pack(fill="x", **pad)
        ttk.Label(row_dir, text="Output Dir").pack(side="left")
        self._dir_var = tk.StringVar(value="output")
        ttk.Entry(row_dir, textvariable=self._dir_var).pack(
            side="left", fill="x", expand=True, padx=(8, 0),
        )
        ttk.Button(row_dir, text="Browse\u2026", command=self._browse).pack(
            side="left", padx=(4, 0),
        )

        # Options row
        row_opts = ttk.Frame(self)
        row_opts.pack(fill="x", **pad)

        ttk.Label(row_opts, text="Language").pack(side="left")
        self._lang_var = tk.StringVar(value="en")
        ttk.Entry(row_opts, textvariable=self._lang_var, width=6).pack(
            side="left", padx=(4, 12),
        )

        ttk.Label(row_opts, text="Start").pack(side="left")
        self._start_var = tk.StringVar()
        ttk.Entry(row_opts, textvariable=self._start_var, width=6).pack(
            side="left", padx=(4, 12),
        )

        ttk.Label(row_opts, text="Limit").pack(side="left")
        self._limit_var = tk.StringVar()
        ttk.Entry(row_opts, textvariable=self._limit_var, width=6).pack(
            side="left", padx=(4, 12),
        )

        ttk.Label(row_opts, text="Sleep").pack(side="left")
        self._sleep_var = tk.StringVar(value="61")
        ttk.Entry(row_opts, textvariable=self._sleep_var, width=6).pack(
            side="left", padx=(4, 0),
        )

        # Skip-existing checkbox
        self._skip_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(
            self, text="Skip existing videos", variable=self._skip_var,
        ).pack(anchor="w", **pad)

        # Buttons row
        row_btn = ttk.Frame(self)
        row_btn.pack(fill="x", **pad)
        self._start_btn = ttk.Button(
            row_btn, text="\u25b6  Start", command=self._on_start,
        )
        self._start_btn.pack(side="left")
        self._stop_btn = ttk.Button(
            row_btn, text="\u25a0  Stop", command=self._on_stop, state="disabled",
        )
        self._stop_btn.pack(side="left", padx=(8, 0))

        # Progress
        prog_frame = ttk.LabelFrame(self, text="Progress")
        prog_frame.pack(fill="x", **pad)
        self._progress = ttk.Progressbar(prog_frame, mode="determinate")
        self._progress.pack(fill="x", padx=6, pady=(4, 2))
        info_row = ttk.Frame(prog_frame)
        info_row.pack(fill="x", padx=6, pady=(0, 4))
        self._countdown_label = ttk.Label(info_row, text="")
        self._countdown_label.pack(side="left")
        self._progress_label = ttk.Label(info_row, text="")
        self._progress_label.pack(side="right")

        # Log pane
        log_frame = ttk.LabelFrame(self, text="Log")
        log_frame.pack(fill="both", expand=True, **pad)
        self._log = tk.Text(
            log_frame, height=10, state="disabled", wrap="word",
            font=("Consolas", 9),
        )
        scrollbar = ttk.Scrollbar(log_frame, orient="vertical", command=self._log.yview)
        self._log.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        self._log.pack(side="left", fill="both", expand=True)

        # Status bar
        self._status_var = tk.StringVar(value="Ready")
        ttk.Label(self, textvariable=self._status_var, relief="sunken").pack(
            fill="x", **pad,
        )

    # ── Helpers ───────────────────────────────────────────────

    def _browse(self) -> None:
        path = filedialog.askdirectory(title="Select output folder")
        if path:
            self._dir_var.set(path)

    def _append_log(self, text: str) -> None:
        self._log.configure(state="normal")
        self._log.insert("end", text + "\n")
        self._log.see("end")
        self._log.configure(state="disabled")

    def _set_running(self, running: bool) -> None:
        self._start_btn.configure(state="disabled" if running else "normal")
        self._stop_btn.configure(state="normal" if running else "disabled")

    # ── Queue polling ─────────────────────────────────────────

    def _poll_queue(self) -> None:
        try:
            while True:
                msg = self._msg_queue.get_nowait()
                kind = msg[0]
                if kind == "log":
                    self._append_log(msg[1])
                elif kind == "progress":
                    current, total = msg[1], msg[2]
                    self._progress["maximum"] = total
                    self._progress["value"] = current
                    self._progress_label.configure(text=f"{current} / {total}")
                elif kind == "status":
                    self._status_var.set(msg[1])
                elif kind == "countdown":
                    remaining = msg[1]
                    if remaining > 0:
                        self._countdown_label.configure(
                            text=f"⏳ Next video in {remaining}s…"
                        )
                    else:
                        self._countdown_label.configure(text="")
                elif kind == "done":
                    self._append_log(msg[1])
                    self._status_var.set(msg[1])
                    self._set_running(False)
                    play_notification()
                elif kind == "confirm_limit":
                    total = msg[1]
                    result = simpledialog.askstring(
                        "Video Limit",
                        f"Found {total} video(s) in this channel/playlist.\n"
                        "How many would you like to download?\n"
                        "(Leave blank for all):",
                        parent=self,
                    )
                    if result is None:
                        self._response_queue.put(None)
                    elif result.strip() == "":
                        self._response_queue.put(0)
                    else:
                        try:
                            self._response_queue.put(int(result.strip()))
                        except ValueError:
                            self._response_queue.put(None)
                elif kind == "error":
                    self._append_log(f"ERROR: {msg[1]}")
                    self._status_var.set(f"Error: {msg[1]}")
                    self._set_running(False)
        except queue.Empty:
            pass
        self.after(_POLL_MS, self._poll_queue)

    # ── Start / Stop ──────────────────────────────────────────

    def _on_start(self) -> None:
        url = self._url_var.get().strip()
        if not url:
            self._append_log("ERROR: Please enter a YouTube URL.")
            return

        # Remember this URL for next time and refresh the dropdown.
        self._url_combo.configure(values=add_url(url))

        output_dir = Path(self._dir_var.get().strip() or "output")
        language = self._lang_var.get().strip() or "en"

        start_raw = self._start_var.get().strip()
        start: int = 1
        if start_raw:
            try:
                start = int(start_raw)
                if start < 1:
                    self._append_log("ERROR: Start must be 1 or greater.")
                    return
            except ValueError:
                self._append_log("ERROR: Start must be a whole number.")
                return

        limit_raw = self._limit_var.get().strip()
        limit: int | None = None
        if limit_raw:
            try:
                limit = int(limit_raw)
            except ValueError:
                self._append_log("ERROR: Limit must be a whole number.")
                return

        try:
            sleep = float(self._sleep_var.get().strip() or "1.5")
        except ValueError:
            self._append_log("ERROR: Sleep must be a number.")
            return

        skip_existing = self._skip_var.get()

        # Reset UI
        self._progress["value"] = 0
        self._progress["maximum"] = 1
        self._progress_label.configure(text="")
        self._countdown_label.configure(text="")
        self._log.configure(state="normal")
        self._log.delete("1.0", "end")
        self._log.configure(state="disabled")
        self._stop_event.clear()
        self._set_running(True)

        self._worker = threading.Thread(
            target=self._download_loop,
            args=(url, output_dir, language, limit, sleep, skip_existing, start),
            daemon=True,
        )
        self._worker.start()

    def _on_stop(self) -> None:
        self._stop_event.set()
        self._status_var.set("Stopping\u2026")

    # ── Background download loop ──────────────────────────────

    def _download_loop(
        self,
        url: str,
        output_dir: Path,
        language: str,
        limit: int | None,
        sleep: float,
        skip_existing: bool,
        start: int = 1,
    ) -> None:
        q = self._msg_queue
        stop = self._stop_event

        try:
            self._download_loop_inner(
                url, output_dir, language, limit, sleep, skip_existing, start,
            )
        except Exception as exc:
            q.put(("error", f"Unexpected error: {exc}"))

    def _download_loop_inner(
        self,
        url: str,
        output_dir: Path,
        language: str,
        limit: int | None,
        sleep: float,
        skip_existing: bool,
        start: int = 1,
    ) -> None:
        q = self._msg_queue
        stop = self._stop_event

        def stopped() -> bool:
            return stop.is_set()

        try:
            parsed = parse_input(url)
        except ValueError as exc:
            q.put(("error", str(exc)))
            return

        q.put(("log", f"Input type: {parsed.input_type.name}"))
        q.put(("status", "Listing videos\u2026"))

        video_ids = list(iter_video_ids(parsed, limit=limit))

        total = len(video_ids)
        if total == 0:
            q.put(("done", "No videos found."))
            return

        if start > 1:
            video_ids = video_ids[start - 1:]
            q.put(("log", f"Starting from video {start} of {total} ({len(video_ids)} remaining)."))

        if limit is None and len(video_ids) > 1:
            q.put(("confirm_limit", len(video_ids)))
            response = self._response_queue.get()
            if response is None:
                q.put(("done", "Cancelled."))
                return
            if response > 0:
                video_ids = video_ids[:response]
                q.put(("log", f"Downloading {len(video_ids)} of {total} video(s)."))
            else:
                q.put(("log", f"Downloading all {total} video(s)."))
        else:
            q.put(("log", f"Found {total} video(s)."))

        total = len(video_ids)
        q.put(("progress", 0, total))

        processed = 0
        skipped = 0
        failed = 0

        for idx, video_id in enumerate(video_ids, start=1):
            if stopped():
                q.put(("done", f"Stopped \u2014 {processed} saved, {skipped} skipped, {failed} failed"))
                return

            q.put(("status", f"Processing video {idx} of {total}\u2026"))

            if skip_existing and video_id_exists(output_dir, video_id):
                q.put(("log", f"SKIPPED: {video_id}"))
                skipped += 1
                q.put(("progress", idx, total))
                continue

            try:
                meta = fetch_metadata(video_id)
            except Exception:
                q.put(("log", f"WARNING: Failed to fetch metadata for {video_id} \u2014 skipping"))
                failed += 1
                q.put(("progress", idx, total))
                _interruptible_sleep(sleep, idx, total, stopped, q)
                continue

            if stopped():
                q.put(("done", f"Stopped \u2014 {processed} saved, {skipped} skipped, {failed} failed"))
                return

            transcript_text: str | None = None
            try:
                transcript_text = fetch_transcript(video_id, language=language)
            except TranscriptUnavailable:
                pass
            except VideoSkipped:
                q.put(("log", f"WARNING: Skipping video: {meta.title}"))
                skipped += 1
                q.put(("progress", idx, total))
                _interruptible_sleep(sleep, idx, total, stopped, q)
                continue
            except RateLimited:
                q.put(("error", f"Rate-limited by YouTube. Try increasing sleep (current: {sleep:.1f})."))
                return

            if stopped():
                q.put(("done", f"Stopped \u2014 {processed} saved, {skipped} skipped, {failed} failed"))
                return

            markdown = format_markdown(meta, transcript_text)
            write_transcript(output_dir, meta.channel, meta.title, meta.video_id, markdown)
            processed += 1
            q.put(("log", f"[{processed}] {meta.title}"))
            q.put(("progress", idx, total))

            _interruptible_sleep(sleep, idx, total, stopped, q)

        q.put(("done", f"Done \u2014 {processed} saved, {skipped} skipped, {failed} failed"))


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(levelname)s: %(message)s",
    )
    App().mainloop()


if __name__ == "__main__":
    main()
