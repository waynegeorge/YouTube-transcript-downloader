"""Write Markdown files with sanitised, Windows-safe filenames."""

from __future__ import annotations

import logging
import re
from pathlib import Path

logger = logging.getLogger(__name__)

# Characters forbidden in Windows filenames
_UNSAFE_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def sanitise_filename(name: str, max_length: int = 100) -> str:
    """Return a filesystem-safe version of *name*."""
    safe = _UNSAFE_RE.sub("_", name).strip(". ")
    if len(safe) > max_length:
        safe = safe[:max_length].rstrip(". ")
    return safe or "untitled"


def write_transcript(
    output_dir: Path,
    channel_name: str,
    video_title: str,
    video_id: str,
    content: str,
) -> Path:
    """Write *content* to ``output_dir/<channel>/<title> [video_id].md``.

    Returns the path of the written file.
    """
    channel_dir = output_dir / sanitise_filename(channel_name)
    channel_dir.mkdir(parents=True, exist_ok=True)

    safe_title = sanitise_filename(video_title)
    filename = f"{safe_title} [{video_id}].md"
    filepath = channel_dir / filename
    filepath.write_text(content, encoding="utf-8")
    logger.info("Saved %s", filepath)
    return filepath


def transcript_exists(
    output_dir: Path,
    channel_name: str,
    video_title: str,
    video_id: str,
) -> bool:
    """Check whether a transcript file already exists for this video."""
    channel_dir = output_dir / sanitise_filename(channel_name)
    safe_title = sanitise_filename(video_title)
    filepath = channel_dir / f"{safe_title} [{video_id}].md"
    return filepath.exists()


def video_id_exists(output_dir: Path, video_id: str) -> bool:
    """Check whether any transcript file exists for *video_id*.

    Scans all subdirectories for ``*[video_id].md`` without needing
    metadata, so no YouTube request is required.
    """
    pattern = f"*[[]{video_id}].md"
    return any(output_dir.rglob(pattern))
