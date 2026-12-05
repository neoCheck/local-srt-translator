"""Typed access to SubRip subtitles, built on the ``srt`` package.

``srt`` ships no type information, so it is only used through this module: the rest of the code sees the
:class:`Subtitle` protocol, never ``Any``. This module is pure: no network or filesystem access.
"""

from datetime import timedelta
from typing import Protocol

import srt


class Subtitle(Protocol):
    """One SubRip cue: an ``srt.Subtitle`` instance.

    Attributes:
        index: Cue number, starting at 1 (``srt.compose`` renumbers cues by default).
        start: When the cue appears.
        end: When the cue disappears.
        content: Cue text, with LF line breaks, without the index and timing lines.
        proprietary: Anything after the timing on the timing line (normally empty).
    """

    index: int | None
    start: timedelta
    end: timedelta
    content: str
    proprietary: str


def make_subtitle(index: int, start: timedelta, end: timedelta, content: str) -> Subtitle:
    """Create a cue.

    Args:
        index: Cue number, starting at 1.
        start: When the cue appears.
        end: When the cue disappears.
        content: Cue text, with LF line breaks.

    Returns:
        A new ``srt.Subtitle``.
    """
    subtitle: Subtitle = srt.Subtitle(index=index, start=start, end=end, content=content)
    return subtitle


def format_timestamp(value: timedelta) -> str:
    """Format a time as a SubRip timestamp, for messages.

    Args:
        value: A non-negative time.

    Returns:
        For example ``00:01:02,500``.
    """
    timestamp: str = srt.timedelta_to_srt_timestamp(value)
    return timestamp
