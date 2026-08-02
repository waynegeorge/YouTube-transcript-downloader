import pytest

from yt_transcript_dl.config import (
    ChannelConfig,
    WatcherConfig,
    load_config,
    merge_channel,
    save_config,
    summary_name_for,
)


def _config(**kwargs) -> WatcherConfig:
    return WatcherConfig(**kwargs)


# ── round-tripping channels.yaml ──────────────────────────────

def test_save_and_load_round_trip(tmp_path):
    path = tmp_path / "channels.yaml"
    original = _config(
        channels=[
            ChannelConfig("@one", "One", "One-Summary.md", True),
            ChannelConfig("@two", "Two", "Two-Summary.md", False),
        ],
        check_limit=25,
        language="de",
    )
    save_config(path, original)
    reloaded = load_config(path)

    assert [c.handle for c in reloaded.channels] == ["@one", "@two"]
    assert reloaded.channels[1].enabled is False
    assert reloaded.check_limit == 25
    assert reloaded.language == "de"


def test_load_ignores_retired_scheduling_keys(tmp_path):
    path = tmp_path / "channels.yaml"
    path.write_text(
        "channels:\n"
        "  - handle: '@ok'\n"
        "    folder: Ok\n"
        "poll_interval_minutes: 90\n"
        "watcher_enabled: false\n"
        "watch_window_start: '23:30'\n",
        encoding="utf-8",
    )
    config = load_config(path)
    assert [c.handle for c in config.channels] == ["@ok"]


def test_save_preserves_non_ascii_folder(tmp_path):
    path = tmp_path / "channels.yaml"
    save_config(path, _config(channels=[ChannelConfig("@s", "Stjepan Mikulić")]))
    assert load_config(path).channels[0].folder == "Stjepan Mikulić"


def test_missing_config_yields_defaults(tmp_path):
    config = load_config(tmp_path / "absent.yaml")
    assert config.channels == []
    assert config.check_limit == 15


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
