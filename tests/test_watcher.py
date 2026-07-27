import pytest

from yt_transcript_dl.config import ChannelConfig, WatcherConfig
from yt_transcript_dl.watcher import existing_video_ids, rotate_channels, summarise_results


def _channels(count: int) -> list[ChannelConfig]:
    return [ChannelConfig(handle=f"@c{i}", folder=f"F{i}") for i in range(count)]


def _handles(channels) -> list[str]:
    return [c.handle for c in channels]


# ── rotation ──────────────────────────────────────────────────
#
# A full sweep takes longer than one watch window, so cycles resume after the
# last channel checked. Rotation must never drop or duplicate a channel.

def test_no_cursor_starts_at_the_top():
    assert _handles(rotate_channels(_channels(3), None)) == ["@c0", "@c1", "@c2"]


def test_resumes_after_the_cursor():
    assert _handles(rotate_channels(_channels(5), "@c2")) == [
        "@c3", "@c4", "@c0", "@c1", "@c2",
    ]


def test_cursor_on_last_channel_wraps_to_the_start():
    assert _handles(rotate_channels(_channels(3), "@c2")) == ["@c0", "@c1", "@c2"]


def test_unknown_cursor_falls_back_to_the_top():
    assert _handles(rotate_channels(_channels(3), "@removed")) == ["@c0", "@c1", "@c2"]


def test_cursor_match_is_case_insensitive():
    assert _handles(rotate_channels(_channels(3), "@C0"))[0] == "@c1"


def test_rotation_preserves_every_channel():
    channels = _channels(48)
    for cursor in (None, "@c0", "@c17", "@c47", "@missing"):
        rotated = rotate_channels(channels, cursor)
        assert len(rotated) == 48
        assert set(_handles(rotated)) == set(_handles(channels))


def test_empty_channel_list_is_safe():
    assert rotate_channels([], "@c1") == []


# ── existing transcript detection ─────────────────────────────

def test_existing_video_ids_read_from_filenames(tmp_path):
    (tmp_path / "A Video [dQw4w9WgXcQ].md").write_text("x", encoding="utf-8")
    (tmp_path / "Another [abc_123-XYZ].md").write_text("x", encoding="utf-8")
    (tmp_path / "No id here.md").write_text("x", encoding="utf-8")
    (tmp_path / "notes.txt").write_text("x", encoding="utf-8")

    assert existing_video_ids(tmp_path) == {"dQw4w9WgXcQ", "abc_123-XYZ"}


def test_existing_video_ids_handles_brackets_in_title(tmp_path):
    (tmp_path / "Title [Part 2] [dQw4w9WgXcQ].md").write_text("x", encoding="utf-8")
    assert existing_video_ids(tmp_path) == {"dQw4w9WgXcQ"}


def test_existing_video_ids_on_missing_folder(tmp_path):
    assert existing_video_ids(tmp_path / "nope") == set()


# ── result summaries ──────────────────────────────────────────

def test_summarise_empty_results():
    config = WatcherConfig(channels=_channels(2))
    assert summarise_results(config, {}) == "No new videos found."


def test_summarise_names_affected_summaries():
    config = WatcherConfig(channels=[
        ChannelConfig("@a", "A", "A-Summary.md"),
        ChannelConfig("@b", "B", "B-Summary.md"),
    ])
    message = summarise_results(config, {"@a": ["v1", "v2"], "@b": ["v3"]})
    assert "3 new transcript(s) across 2 channel(s)" in message
    assert "A-Summary.md" in message and "B-Summary.md" in message


def test_summarise_omits_blank_summary_names():
    config = WatcherConfig(channels=[ChannelConfig("@a", "A", "")])
    message = summarise_results(config, {"@a": ["v1"]})
    assert "Summaries needing update" not in message
