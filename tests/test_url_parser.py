from yt_transcript_dl.url_parser import InputType, ParsedInput, parse_input

import pytest


class TestVideoURLs:
    def test_bare_video_id(self):
        result = parse_input("dQw4w9WgXcQ")
        assert result == ParsedInput(InputType.VIDEO, "dQw4w9WgXcQ")

    def test_standard_watch_url(self):
        result = parse_input("https://www.youtube.com/watch?v=dQw4w9WgXcQ")
        assert result == ParsedInput(InputType.VIDEO, "dQw4w9WgXcQ")

    def test_short_url(self):
        result = parse_input("https://youtu.be/dQw4w9WgXcQ")
        assert result == ParsedInput(InputType.VIDEO, "dQw4w9WgXcQ")

    def test_shorts_url(self):
        result = parse_input("https://www.youtube.com/shorts/dQw4w9WgXcQ")
        assert result == ParsedInput(InputType.VIDEO, "dQw4w9WgXcQ")

    def test_live_url(self):
        result = parse_input("https://www.youtube.com/live/dQw4w9WgXcQ")
        assert result == ParsedInput(InputType.VIDEO, "dQw4w9WgXcQ")

    def test_watch_url_with_extra_params(self):
        result = parse_input(
            "https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=120&list=PLfoo"
        )
        assert result == ParsedInput(InputType.VIDEO, "dQw4w9WgXcQ")


class TestPlaylistURLs:
    def test_bare_playlist_id(self):
        result = parse_input("PLrAXtmErZgOeiKm4sgNOknGvNjby9efdf")
        assert result == ParsedInput(InputType.PLAYLIST, "PLrAXtmErZgOeiKm4sgNOknGvNjby9efdf")

    def test_playlist_url(self):
        result = parse_input(
            "https://www.youtube.com/playlist?list=PLrAXtmErZgOeiKm4sgNOknGvNjby9efdf"
        )
        assert result == ParsedInput(InputType.PLAYLIST, "PLrAXtmErZgOeiKm4sgNOknGvNjby9efdf")


class TestChannelURLs:
    def test_handle_url(self):
        result = parse_input("https://www.youtube.com/@3blue1brown")
        assert result == ParsedInput(InputType.CHANNEL, "@3blue1brown")

    def test_channel_id_url(self):
        result = parse_input(
            "https://www.youtube.com/channel/UCYO_jab_esuFRV4b17AJtAw"
        )
        assert result == ParsedInput(InputType.CHANNEL, "channel/UCYO_jab_esuFRV4b17AJtAw")

    def test_c_url(self):
        result = parse_input("https://www.youtube.com/c/3blue1brown")
        assert result == ParsedInput(InputType.CHANNEL, "c/3blue1brown")

    def test_user_url(self):
        result = parse_input("https://www.youtube.com/user/numberphile")
        assert result == ParsedInput(InputType.CHANNEL, "user/numberphile")


class TestInvalidInput:
    def test_random_string(self):
        with pytest.raises(ValueError, match="Could not parse"):
            parse_input("not-a-youtube-url")

    def test_other_website(self):
        with pytest.raises(ValueError, match="Could not parse"):
            parse_input("https://vimeo.com/12345")
