"""Tests for the typed ``srt`` adapter."""

import tempfile
from datetime import timedelta
from pathlib import Path

import pytest
import srt
from hypothesis import given
from hypothesis import strategies as st

from local_srt_translator.errors import ConfigError, InputError
from local_srt_translator.srt_io import check_encoding, compose_srt, format_timestamp, make_subtitle, read_srt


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


SAMPLE = "1\n00:00:01,000 --> 00:00:02,000\nHello\nthere\n\n2\n00:00:03,000 --> 00:00:04,500\nBye\n\n"


@pytest.mark.parametrize(
    "data",
    [
        SAMPLE.encode(),
        b"\xef\xbb\xbf" + SAMPLE.encode(),
        SAMPLE.replace("\n", "\r\n").encode(),
    ],
    ids=["plain", "bom", "crlf"],
)
def test_read_srt_accepts_bom_and_crlf(data: bytes, tmp_path: Path) -> None:
    """A UTF-8 byte order mark is ignored and CRLF line breaks become LF."""
    path = tmp_path / "in.srt"
    path.write_bytes(data)

    subtitles = read_srt(path)

    assert [(s.index, s.start, s.end, s.content) for s in subtitles] == [
        (1, timedelta(seconds=1), timedelta(seconds=2), "Hello\nthere"),
        (2, timedelta(seconds=3), timedelta(seconds=4, milliseconds=500), "Bye"),
    ]


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (
            b"1\n00:00:01,000 --> 00:00:02,000\ncaf\xe9\n",
            r"in\.srt: not valid utf-8 \(invalid byte at offset 35\)\. Use --encoding .* --encoding cp1252\.",
        ),
        (b"not a subtitle file", r"in\.srt: not a valid SRT file"),
    ],
)
def test_read_srt_rejects_invalid_files(data: bytes, message: str, tmp_path: Path) -> None:
    """Files that are not UTF-8 or not SubRip are input errors naming the file."""
    path = tmp_path / "in.srt"
    path.write_bytes(data)

    with pytest.raises(InputError, match=message):
        read_srt(path)


def test_read_srt_reports_missing_files(tmp_path: Path) -> None:
    """A file that cannot be read is an input error naming the file."""
    with pytest.raises(InputError, match=r"missing\.srt: cannot read file"):
        read_srt(tmp_path / "missing.srt")


def test_compose_srt_renumbers_cues() -> None:
    """Cues are numbered from 1 and separated by blank lines, with LF line breaks."""
    subtitles = [
        make_subtitle(7, timedelta(seconds=1), timedelta(seconds=2), "Hello\nthere"),
        make_subtitle(9, timedelta(seconds=3), timedelta(seconds=4, milliseconds=500), "Bye"),
    ]

    assert compose_srt(subtitles) == SAMPLE


@given(
    st.lists(
        st.tuples(
            st.integers(min_value=0, max_value=10**10),
            st.integers(min_value=-(10**4), max_value=10**8),
            st.lists(
                st.text(st.characters(exclude_categories=("Cc", "Cs", "Zl", "Zp")), min_size=1).filter(str.strip),
                min_size=1,
                max_size=3,
            ),
        ),
        max_size=5,
    )
)
def test_compose_then_read_round_trips(cues: list[tuple[int, int, list[str]]]) -> None:
    """Composed cues read back with the same timing and text, in the same order, even if they overlap."""
    subtitles = [
        make_subtitle(
            number,
            timedelta(milliseconds=start),
            timedelta(milliseconds=max(start + length, 0)),
            "\n".join(line.strip() for line in lines),
        )
        for number, (start, length, lines) in enumerate(cues, 1)
    ]
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "out.srt"
        path.write_text(compose_srt(subtitles), encoding="utf-8", newline="")

        assert [(s.start, s.end, s.content) for s in read_srt(path)] == [(s.start, s.end, s.content) for s in subtitles]


def test_compose_srt_keeps_order_and_cues_without_duration() -> None:
    """Cues stay in the given order, and a cue ending before it starts is written instead of silently dropped."""
    subtitles = [
        make_subtitle(1, timedelta(seconds=5), timedelta(seconds=6), "Later"),
        make_subtitle(2, timedelta(seconds=2), timedelta(seconds=2), "Instant"),
    ]

    assert compose_srt(subtitles) == (
        "1\n00:00:05,000 --> 00:00:06,000\nLater\n\n2\n00:00:02,000 --> 00:00:02,000\nInstant\n\n"
    )


@pytest.mark.parametrize(
    ("data", "encoding"),
    [
        ("1\n00:00:01,000 --> 00:00:02,000\nCafé crème\n".encode("cp1252"), "cp1252"),
        ("1\n00:00:01,000 --> 00:00:02,000\nCafé crème\n".encode("latin-1"), "ISO-8859-1"),
        ("1\r\n00:00:01,000 --> 00:00:02,000\r\nCafé crème\r\n".encode("utf-16"), "utf-16"),
        (b"\xef\xbb\xbf" + "1\n00:00:01,000 --> 00:00:02,000\nCafé crème\n".encode(), "UTF8"),
    ],
)
def test_read_srt_with_an_encoding(data: bytes, encoding: str, tmp_path: Path) -> None:
    """``encoding`` decodes non-UTF-8 files; a byte order mark is dropped whatever the encoding."""
    path = tmp_path / "in.srt"
    path.write_bytes(data)

    [subtitle] = read_srt(path, encoding)

    assert subtitle.content == "Café crème"


def test_read_srt_rejects_unknown_encodings(tmp_path: Path) -> None:
    """An unknown encoding is a configuration error, raised before the file is read."""
    with pytest.raises(ConfigError, match=r"Unknown encoding 'klingon'\."):
        read_srt(tmp_path / "missing.srt", "klingon")


def test_check_encoding_returns_the_canonical_name() -> None:
    """Aliases are resolved to Python's canonical codec name."""
    assert (check_encoding("UTF8"), check_encoding("Windows-1252"), check_encoding("latin_1")) == (
        "utf-8",
        "cp1252",
        "iso8859-1",
    )
