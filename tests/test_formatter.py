from datetime import date

from yt_transcript_dl.formatter import format_markdown
from yt_transcript_dl.metadata import VideoMetadata


def _make_meta(**overrides) -> VideoMetadata:
    defaults = dict(
        video_id="dQw4w9WgXcQ",
        title="Test Video",
        channel="Test Channel",
        upload_date=date(2025, 3, 15),
        duration_seconds=754,
        description="A test description.",
    )
    defaults.update(overrides)
    return VideoMetadata(**defaults)


class TestFormatMarkdown:
    def test_full_document(self):
        md = format_markdown(_make_meta(), "Hello world\nSecond line")
        assert md.startswith("# Test Video\n")
        assert "- **Channel**: Test Channel" in md
        assert "- **Published**: 2025-03-15" in md
        assert "- **Duration**: 12:34" in md
        assert "## Description\n\nA test description." in md
        assert "## Transcript\n\nHello world\nSecond line" in md

    def test_no_transcript(self):
        md = format_markdown(_make_meta(), None)
        assert "*No transcript available.*" in md

    def test_no_description(self):
        md = format_markdown(_make_meta(description=""), "Some transcript")
        assert "## Description" not in md

    def test_no_date(self):
        md = format_markdown(_make_meta(upload_date=None), "text")
        assert "Published" not in md

    def test_duration_with_hours(self):
        md = format_markdown(_make_meta(duration_seconds=3661), "text")
        assert "- **Duration**: 1:01:01" in md

    def test_zero_duration_omitted(self):
        md = format_markdown(_make_meta(duration_seconds=0), "text")
        assert "Duration" not in md
