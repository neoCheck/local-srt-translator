"""Tests for the typed ``srt`` adapter."""

from datetime import timedelta

import srt

from srt_translator.srt_io import format_timestamp, make_subtitle


def test_make_subtitle_builds_an_srt_subtitle() -> None:
    """Cues are real ``srt.Subtitle`` objects, so the ``srt`` package can serialise them."""
    subtitle = make_subtitle(1, timedelta(seconds=1), timedelta(seconds=2, milliseconds=500), "Two\nlines")

    assert isinstance(subtitle, srt.Subtitle)
    assert (subtitle.index, subtitle.content, subtitle.proprietary) == (1, "Two\nlines", "")
    assert srt.compose([subtitle]) == "1\n00:00:01,000 --> 00:00:02,500\nTwo\nlines\n\n"


def test_subtitles_compare_by_value() -> None:
    """Two cues with the same fields are equal."""
    start, end = timedelta(seconds=1), timedelta(seconds=2)

    assert make_subtitle(1, start, end, "Hi") == make_subtitle(1, start, end, "Hi")
    assert make_subtitle(1, start, end, "Hi") != make_subtitle(2, start, end, "Hi")


def test_format_timestamp() -> None:
    """Times are shown as SubRip timestamps."""
    assert format_timestamp(timedelta(hours=1, minutes=2, seconds=3, milliseconds=45)) == "01:02:03,045"
