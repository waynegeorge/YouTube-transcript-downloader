"""Build Markdown documents from metadata and transcript text."""

from __future__ import annotations

from .metadata import VideoMetadata, _format_duration


def format_markdown(meta: VideoMetadata, transcript_text: str | None) -> str:
    """Return a complete Markdown document for a single video."""
    lines: list[str] = []

    lines.append(f"# {meta.title}")
    lines.append("")

    lines.append(f"- **Channel**: {meta.channel}")
    lines.append(
        f"- **URL**: <https://www.youtube.com/watch?v={meta.video_id}>"
    )
    if meta.upload_date:
        lines.append(f"- **Published**: {meta.upload_date.isoformat()}")
    if meta.duration_seconds:
        lines.append(f"- **Duration**: {_format_duration(meta.duration_seconds)}")
    lines.append("")

    if meta.description:
        lines.append("## Description")
        lines.append("")
        lines.append(meta.description)
        lines.append("")

    lines.append("## Transcript")
    lines.append("")
    if transcript_text:
        lines.append(transcript_text)
    else:
        lines.append("*No transcript available.*")
    lines.append("")

    return "\n".join(lines)
