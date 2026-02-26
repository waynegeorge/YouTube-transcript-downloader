"""List video IDs from a YouTube channel or playlist using scrapetube."""

from __future__ import annotations

import logging
from typing import Iterator

import scrapetube

from .url_parser import InputType, ParsedInput

logger = logging.getLogger(__name__)


def iter_video_ids(parsed: ParsedInput, limit: int | None = None) -> Iterator[str]:
    """Yield video IDs for the given parsed input.

    For a single video, yields just that ID.
    For channels/playlists, delegates to scrapetube.
    """
    if parsed.input_type == InputType.VIDEO:
        yield parsed.value
        return

    if parsed.input_type == InputType.PLAYLIST:
        logger.info("Listing videos from playlist %s", parsed.value)
        videos = scrapetube.get_playlist(parsed.value, limit=limit)
    elif parsed.input_type == InputType.CHANNEL:
        identifier = parsed.value
        # Determine which scrapetube parameter to use
        if identifier.startswith("channel/"):
            channel_id = identifier.split("/", 1)[1]
            logger.info("Listing videos from channel ID %s", channel_id)
            videos = scrapetube.get_channel(channel_id=channel_id, limit=limit)
        else:
            # @handle, c/name, user/name — use channel_url
            channel_url = f"https://www.youtube.com/{identifier}"
            logger.info("Listing videos from %s", channel_url)
            videos = scrapetube.get_channel(channel_url=channel_url, limit=limit)
    else:
        raise ValueError(f"Unexpected input type: {parsed.input_type}")

    for video in videos:
        yield video["videoId"]
