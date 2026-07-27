from datetime import datetime

import pytest

from yt_transcript_dl.config import (
    ChannelConfig,
    WatcherConfig,
    in_watch_window,
    load_config,
    merge_channel,
    next_window_start,
    save_config,
    summary_name_for,
)


def _config(**kwargs) -> WatcherConfig:
    return WatcherConfig(**kwargs)


# ── watch window ──────────────────────────────────────────────

@pytest.mark.parametrize(
    "now, expected",
    [
        ("02:30", True),   # inside
        ("01:00", True),   # inclusive start
        ("06:00", False),  # exclusive end
        ("00:59", False),
        ("13:00", False),
    ],
)
def test_window_boundaries(now, expected):
    config = _config(watch_window_start="01:00", watch_window_end="06:00")
    hour, minute = (int(part) for part in now.split(":"))
    moment = datetime(2026, 7, 25, hour, minute)
    assert in_watch_window(config, moment) is expected


def test_window_wrapping_midnight():
    config = _config(watch_window_start="22:00", watch_window_end="04:00")
    assert in_watch_window(config, datetime(2026, 7, 25, 23, 0)) is True
    assert in_watch_window(config, datetime(2026, 7, 25, 2, 0)) is True
    assert in_watch_window(config, datetime(2026, 7, 25, 12, 0)) is False


def test_window_disabled_is_always_open():
    config = _config(watch_window_enabled=False)
    assert in_watch_window(config, datetime(2026, 7, 25, 13, 0)) is True


def test_zero_width_window_is_always_open():
    config = _config(watch_window_start="03:00", watch_window_end="03:00")
    assert in_watch_window(config, datetime(2026, 7, 25, 13, 0)) is True


def test_invalid_time_falls_back_rather_than_raising():
    config = _config(watch_window_start="not-a-time", watch_window_end="06:00")
    assert in_watch_window(config, datetime(2026, 7, 25, 2, 0)) is True


def test_next_window_start_rolls_to_tomorrow():
    config = _config(watch_window_start="01:00", watch_window_end="06:00")
    following = next_window_start(config, datetime(2026, 7, 25, 13, 0))
    assert following == datetime(2026, 7, 26, 1, 0)


def test_next_window_start_same_day_when_still_ahead():
    config = _config(watch_window_start="22:00", watch_window_end="23:00")
    following = next_window_start(config, datetime(2026, 7, 25, 9, 0))
    assert following == datetime(2026, 7, 25, 22, 0)


# ── round-tripping channels.yaml ──────────────────────────────

def test_save_and_load_round_trip(tmp_path):
    path = tmp_path / "channels.yaml"
    original = _config(
        channels=[
            ChannelConfig("@one", "One", "One-Summary.md", True),
            ChannelConfig("@two", "Two", "Two-Summary.md", False),
        ],
        poll_interval_minutes=90,
        watch_window_start="23:30",
    )
    save_config(path, original)
    reloaded = load_config(path)

    assert [c.handle for c in reloaded.channels] == ["@one", "@two"]
    assert reloaded.channels[1].enabled is False
    assert reloaded.poll_interval_minutes == 90
    assert reloaded.watch_window_start == "23:30"


def test_save_preserves_non_ascii_folder(tmp_path):
    path = tmp_path / "channels.yaml"
    save_config(path, _config(channels=[ChannelConfig("@s", "Stjepan Mikulić")]))
    assert load_config(path).channels[0].folder == "Stjepan Mikulić"


def test_missing_config_yields_defaults(tmp_path):
    config = load_config(tmp_path / "absent.yaml")
    assert config.channels == []
    assert config.watcher_enabled is True


def test_entries_without_handle_or_folder_are_dropped(tmp_path):
    path = tmp_path / "channels.yaml"
    path.write_text(
        "channels:\n"
        "  - handle: '@ok'\n"
        "    folder: Ok\n"
        "  - handle: '@nofolder'\n"
        "  - folder: NoHandle\n",
        encoding="utf-8",
    )
    assert [c.handle for c in load_config(path).channels] == ["@ok"]


# ── helpers ───────────────────────────────────────────────────

def test_enabled_channels_filters():
    config = _config(channels=[
        ChannelConfig("@a", "A", enabled=True),
        ChannelConfig("@b", "B", enabled=False),
    ])
    assert [c.handle for c in config.enabled_channels()] == ["@a"]


def test_merge_channel_rejects_duplicate_handle_or_folder():
    config = _config(channels=[ChannelConfig("@a", "A")])
    assert merge_channel(config, ChannelConfig("@b", "B")) is True
    assert merge_channel(config, ChannelConfig("@A", "Other")) is False  # handle clash
    assert merge_channel(config, ChannelConfig("@c", "A")) is False      # folder clash
    assert len(config.channels) == 2


@pytest.mark.parametrize(
    "folder, expected",
    [
        ("Greg Isenberg", "Greg-Isenberg-Summary.md"),
        ("Dr Gabor Maté", "Dr-Gabor-Mate-Summary.md"),
        ("Stjepan Mikulić", "Stjepan-Mikulic-Summary.md"),
        ("Jay E _ RoboNuggets", "Jay-E-RoboNuggets-Summary.md"),
    ],
)
def test_summary_name_folds_accents(folder, expected):
    assert summary_name_for(folder) == expected
