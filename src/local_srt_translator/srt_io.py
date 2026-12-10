"""Typed access to SubRip subtitles, built on the ``srt`` package.

``srt`` ships no type information, so it is only used through this module: the rest of the code sees the
:class:`Subtitle` protocol, never ``Any``. This module is pure: no network access, and no filesystem access beyond the
paths passed in.
"""

import codecs
from collections.abc import Iterable
from datetime import timedelta
from pathlib import Path
from typing import Protocol

import srt

from local_srt_translator.errors import ConfigError, InputError

DEFAULT_ENCODING = "utf-8"
_BOM = "\ufeff"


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


def check_encoding(encoding: str) -> str:
    """Check that Python knows a text encoding.

    Args:
        encoding: An encoding name, e.g. ``cp1252``.

    Returns:
        The encoding's canonical name, e.g. ``cp1252`` or ``utf-8``.

    Raises:
        ConfigError: If the encoding is unknown.
    """
    try:
        return codecs.lookup(encoding).name
    except LookupError as exc:
        msg = f"Unknown encoding {encoding!r}."
        raise ConfigError(msg) from exc


def read_srt(path: Path, encoding: str = DEFAULT_ENCODING) -> list[Subtitle]:
    """Read an SRT file.

    UTF-8 files may start with a byte order mark; it is ignored. CRLF line breaks become LF.

    Args:
        path: The SRT file.
        encoding: The file's text encoding.

    Returns:
        Its cues, in file order.

    Raises:
        InputError: If the file cannot be read, cannot be decoded with ``encoding``, or is not valid SubRip.
    """
    codec = check_encoding(encoding)
    try:
        data = path.read_bytes()
    except OSError as exc:
        msg = f"{path}: cannot read file ({exc.strerror or exc})"
        raise InputError(msg) from exc
    try:
        text = data.decode("utf-8-sig" if codec == DEFAULT_ENCODING else codec)
    except UnicodeDecodeError as exc:
        msg = (
            f"{path}: not valid {codec} (invalid byte at offset {exc.start}). "
            "Use --encoding to choose its encoding, e.g. --encoding cp1252."
        )
        raise InputError(msg) from exc
    try:
        subtitles: list[Subtitle] = list(srt.parse(text.removeprefix(_BOM)))
    except srt.SRTParseError as exc:
        msg = f"{path}: not a valid SRT file ({exc})"
        raise InputError(msg) from exc
    return subtitles


def compose_srt(subtitles: Iterable[Subtitle]) -> str:
    """Serialise cues as SubRip text, in the given order, numbered from 1, with LF line breaks.

    Unlike ``srt.compose()`` with its defaults, cues are neither sorted nor silently dropped when they end before
    they start.

    Args:
        subtitles: The cues, none of them empty (an empty cue would read back as part of the previous one).

    Returns:
        The SRT document.
    """
    numbered = [make_subtitle(number, s.start, s.end, s.content) for number, s in enumerate(subtitles, 1)]
    text: str = srt.compose(numbered, reindex=False)
    return text


def format_timestamp(value: timedelta) -> str:
    """Format a time as a SubRip timestamp, for messages.

    Args:
        value: A non-negative time.

    Returns:
        For example ``00:01:02,500``.
    """
    timestamp: str = srt.timedelta_to_srt_timestamp(value)
    return timestamp
