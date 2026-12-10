"""Tests for subtitle stream discovery and selection."""

import logging
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path
from typing import BinaryIO, Literal, Self

import av
import pytest
import srt
from av.container import InputContainer
from av.container.streams import StreamContainer
from hypothesis import given
from hypothesis import strategies as st

from local_srt_translator.errors import MediaError, NoSuitableStreamError, UnsupportedCodecError
from local_srt_translator.languages import languages_match
from local_srt_translator.media import (
    MediaStreams,
    SubtitleStreamInfo,
    extract_subtitles,
    probe_media,
    select_subtitle_stream,
)
from local_srt_translator.srt_io import Subtitle, make_subtitle

ENGLISH = SubtitleStreamInfo(1, "subrip", language="eng", title="English")
ENGLISH_SDH = SubtitleStreamInfo(2, "subrip", language="eng", title="English SDH", hearing_impaired=True)
FRENCH = SubtitleStreamInfo(3, "subrip", language="fre", title="Français")
SIGNS = SubtitleStreamInfo(4, "subrip", language="eng", title="Signs", forced=True)
UNTAGGED = SubtitleStreamInfo(5, "subrip")
MULTI_SUBRIP = (ENGLISH, ENGLISH_SDH, FRENCH, SIGNS, UNTAGGED)


def media_with(*subtitles: SubtitleStreamInfo, extra_streams: int = 0) -> MediaStreams:
    """Build probed streams with the given subtitle streams, numbering every other stream as video."""
    count = max((stream.index + 1 for stream in subtitles), default=0) + extra_streams
    subtitle_indexes = {stream.index for stream in subtitles}
    types = tuple("subtitle" if index in subtitle_indexes else "video" for index in range(count))
    return MediaStreams(Path("movie.mkv"), types, subtitles)


# --- probe_media ---------------------------------------------------------------------------------------------------


def test_probe_lists_subrip_streams_with_metadata(fixtures_dir: Path) -> None:
    """Codec, language, title and the forced/SDH dispositions are read for each subtitle stream."""
    media = probe_media(fixtures_dir / "multi_subrip.mkv")

    assert media.path == fixtures_dir / "multi_subrip.mkv"
    assert media.stream_types == ("audio", "subtitle", "subtitle", "subtitle", "subtitle", "subtitle")
    assert media.subtitles == MULTI_SUBRIP


def test_probe_treats_missing_and_undetermined_metadata_as_none(fixtures_dir: Path) -> None:
    """A missing or ``und`` language and a blank title are reported as ``None``."""
    media = probe_media(fixtures_dir / "no_language.mkv")

    assert media.subtitles == (SubtitleStreamInfo(0, "subrip"), SubtitleStreamInfo(1, "subrip"))


def test_probe_names_unsupported_codecs(fixtures_dir: Path) -> None:
    """Text and bitmap codecs keep their FFmpeg names; a codec without decoder is ``unknown``."""
    media = probe_media(fixtures_dir / "unsupported.mkv")

    assert [stream.codec for stream in media.subtitles] == ["ass", "dvd_subtitle", "webvtt", "unknown"]
    assert not any(stream.supported for stream in media.subtitles)
    assert media.subtitles[0] == SubtitleStreamInfo(0, "ass", language="eng", title="Styled")


@pytest.mark.parametrize(
    ("name", "stream_types", "subtitles"),
    [
        ("single_subrip.mkv", ("subtitle",), (SubtitleStreamInfo(0, "subrip", language="eng", title="English"),)),
        ("mov_text.mp4", ("subtitle",), (SubtitleStreamInfo(0, "mov_text", language="eng"),)),
        ("no_subtitles.mkv", ("audio",), ()),
    ],
)
def test_probe_other_fixtures(
    fixtures_dir: Path, name: str, stream_types: tuple[str, ...], subtitles: tuple[SubtitleStreamInfo, ...]
) -> None:
    """Single-stream MKV, MP4, and files without subtitles are probed."""
    media = probe_media(fixtures_dir / name)

    assert media.stream_types == stream_types
    assert media.subtitles == subtitles


def test_probe_rejects_missing_file(tmp_path: Path) -> None:
    """A missing file is a media error naming the path."""
    path = tmp_path / "missing.mkv"

    with pytest.raises(MediaError, match=r"missing\.mkv: cannot open file") as excinfo:
        probe_media(path)

    assert isinstance(excinfo.value.__cause__, FileNotFoundError)


def test_probe_rejects_directory(tmp_path: Path) -> None:
    """A directory is a media error, not a crash."""
    with pytest.raises(MediaError, match="cannot open file"):
        probe_media(tmp_path)


@pytest.mark.parametrize("content", [b"", b"\x00not a media file\xff" * 10])
def test_probe_rejects_unreadable_media(tmp_path: Path, content: bytes) -> None:
    """Files FFmpeg cannot demux are reported with FFmpeg's reason."""
    path = tmp_path / "broken.mkv"
    path.write_bytes(content)

    with pytest.raises(MediaError, match=r"broken\.mkv: cannot read media file \(.+\)"):
        probe_media(path)


def test_probe_does_not_interpret_paths_as_ffmpeg_protocols(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A path that looks like an FFmpeg protocol URL is read as a local file."""
    monkeypatch.chdir(tmp_path)

    with pytest.raises(MediaError, match="cannot open file"):
        probe_media(Path("pipe:0"))


# --- SubtitleStreamInfo --------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("stream", "description"),
    [
        (ENGLISH, 'stream 1: subrip, language eng, title "English"'),
        (ENGLISH_SDH, 'stream 2: subrip, language eng, title "English SDH", SDH'),
        (
            SubtitleStreamInfo(7, "subrip", forced=True, hearing_impaired=True),
            "stream 7: subrip, no language tag, forced, SDH",
        ),
        (SubtitleStreamInfo(0, "unknown"), "stream 0: unknown, no language tag, not supported"),
    ],
)
def test_describe(stream: SubtitleStreamInfo, description: str) -> None:
    """Streams are summarised on one line with their flags and support status."""
    assert stream.describe() == description


def test_flags() -> None:
    """Flags list the set dispositions in a fixed order."""
    assert SubtitleStreamInfo(0, "subrip").flags == ()
    assert SIGNS.flags == ("forced",)
    assert SubtitleStreamInfo(0, "subrip", forced=True, hearing_impaired=True).flags == ("forced", "SDH")


# --- automatic selection -------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("source_language", "expected"),
    [("en", ENGLISH), ("eng", ENGLISH), ("fr", FRENCH), ("fra", FRENCH), ("fre", FRENCH)],
)
def test_selects_stream_matching_source_language(source_language: str, expected: SubtitleStreamInfo) -> None:
    """Among several candidates, the stream tagged with the source language wins, whatever the code form."""
    assert select_subtitle_stream(media_with(*MULTI_SUBRIP), source_language=source_language) == expected


def test_prefers_non_sdh_stream_over_lower_index() -> None:
    """A non-SDH match beats an SDH match, even when the SDH stream comes first."""
    sdh = SubtitleStreamInfo(0, "subrip", language="eng", hearing_impaired=True)
    plain = SubtitleStreamInfo(1, "subrip", language="eng")

    assert select_subtitle_stream(media_with(sdh, plain), source_language="en") == plain


def test_prefers_lowest_index_among_equal_matches() -> None:
    """Between equally good matches, the lowest stream index wins."""
    first = SubtitleStreamInfo(2, "subrip", language="eng", hearing_impaired=True)
    second = SubtitleStreamInfo(5, "subrip", language="en", hearing_impaired=True)

    assert select_subtitle_stream(media_with(first, second), source_language="en") == first


def test_single_candidate_is_used_whatever_its_language() -> None:
    """With exactly one non-forced SubRip stream, it is used even if its language does not match."""
    media = media_with(SubtitleStreamInfo(0, "ass", language="eng"), SIGNS, FRENCH)

    assert select_subtitle_stream(media, source_language="en") == FRENCH


def test_selection_is_logged(caplog: pytest.LogCaptureFixture) -> None:
    """The chosen stream is logged."""
    with caplog.at_level(logging.INFO, logger="local_srt_translator.media"):
        select_subtitle_stream(media_with(*MULTI_SUBRIP), source_language="en")

    assert 'movie.mkv: selected stream 1: subrip, language eng, title "English"' in caplog.messages


def test_fails_when_no_candidate_matches_the_language() -> None:
    """Several candidates and no language match is an error listing every subtitle stream."""
    with pytest.raises(NoSuitableStreamError) as excinfo:
        select_subtitle_stream(media_with(*MULTI_SUBRIP), source_language="de")

    message = str(excinfo.value)
    assert "4 SubRip streams, none tagged with the source language 'de'" in message
    assert "--subtitle-stream" in message
    for stream in MULTI_SUBRIP:
        assert f"  {stream.describe()}" in message


def test_untagged_streams_never_match(fixtures_dir: Path) -> None:
    """Streams without a language tag cannot be told apart, so selection fails."""
    with pytest.raises(NoSuitableStreamError, match="2 SubRip streams, none tagged"):
        select_subtitle_stream(probe_media(fixtures_dir / "no_language.mkv"), source_language="en")


def test_forced_streams_are_never_selected_automatically() -> None:
    """Forced streams are ignored, even when they are the only SubRip streams."""
    forced_french = SubtitleStreamInfo(6, "subrip", language="fre", forced=True)

    with pytest.raises(NoSuitableStreamError, match="only forced SubRip streams") as excinfo:
        select_subtitle_stream(media_with(SIGNS, forced_french), source_language="en")

    assert SIGNS.describe() in str(excinfo.value)


def test_fails_without_subtitle_streams() -> None:
    """A file without subtitle streams cannot be translated."""
    with pytest.raises(NoSuitableStreamError, match=r"movie\.mkv: the file has no subtitle streams"):
        select_subtitle_stream(media_with(extra_streams=2), source_language="en")


def test_rejects_files_without_subrip(fixtures_dir: Path) -> None:
    """Only non-SubRip subtitles is an unsupported-codec error listing the streams."""
    with pytest.raises(UnsupportedCodecError, match="no SubRip subtitle stream") as excinfo:
        select_subtitle_stream(probe_media(fixtures_dir / "unsupported.mkv"), source_language="en")

    message = str(excinfo.value)
    assert 'stream 1: dvd_subtitle, language eng, title "Bitmap", not supported' in message
    assert "stream 3: unknown, language eng, not supported" in message


# --- explicit selection --------------------------------------------------------------------------------------------


@pytest.mark.parametrize("stream", MULTI_SUBRIP)
def test_stream_index_selects_that_stream(stream: SubtitleStreamInfo) -> None:
    """``--subtitle-stream`` picks the exact stream, including forced and untagged ones, ignoring the language."""
    media = media_with(*MULTI_SUBRIP)

    assert select_subtitle_stream(media, source_language="de", stream_index=stream.index) == stream


def test_stream_index_selection_is_logged(caplog: pytest.LogCaptureFixture) -> None:
    """The requested stream is logged."""
    with caplog.at_level(logging.INFO, logger="local_srt_translator.media"):
        select_subtitle_stream(media_with(*MULTI_SUBRIP), source_language="en", stream_index=4)

    assert 'movie.mkv: using requested stream 4: subrip, language eng, title "Signs", forced' in caplog.messages


def test_stream_index_rejects_non_subtitle_stream(fixtures_dir: Path) -> None:
    """A stream index that is not a subtitle stream is rejected, listing the subtitle streams."""
    media = probe_media(fixtures_dir / "multi_subrip.mkv")

    with pytest.raises(NoSuitableStreamError, match=r"stream 0 is not a subtitle stream \(type: audio\)") as excinfo:
        select_subtitle_stream(media, source_language="en", stream_index=0)

    assert "Subtitle streams:\n  stream 1: subrip" in str(excinfo.value)


@pytest.mark.parametrize("index", [6, 99, -1])
def test_stream_index_rejects_missing_stream(fixtures_dir: Path, index: int) -> None:
    """A stream index outside the file is rejected."""
    media = probe_media(fixtures_dir / "multi_subrip.mkv")

    with pytest.raises(NoSuitableStreamError, match=f"there is no stream {index}; the file has 6 stream"):
        select_subtitle_stream(media, source_language="en", stream_index=index)


def test_stream_index_error_says_when_there_are_no_subtitles(fixtures_dir: Path) -> None:
    """The listing says so when the file has no subtitle streams at all."""
    media = probe_media(fixtures_dir / "no_subtitles.mkv")

    with pytest.raises(NoSuitableStreamError, match=r"The file has no subtitle streams\."):
        select_subtitle_stream(media, source_language="en", stream_index=0)


@pytest.mark.parametrize(("index", "codec"), [(0, "ass"), (1, "dvd_subtitle"), (2, "webvtt"), (3, "unknown")])
def test_stream_index_rejects_unsupported_codec(fixtures_dir: Path, index: int, codec: str) -> None:
    """A requested subtitle stream that is not SubRip is rejected with its codec name."""
    media = probe_media(fixtures_dir / "unsupported.mkv")

    with pytest.raises(UnsupportedCodecError, match=f"stream {index} uses the {codec} codec; only SubRip"):
        select_subtitle_stream(media, source_language="en", stream_index=index)


OCR_HINT = "needs OCR"
CONVERT_HINT = "then run: local-srt-translator srt FILE.srt"


@pytest.mark.parametrize(
    ("index", "hint", "other_hint"),
    [
        (0, CONVERT_HINT, OCR_HINT),
        (1, OCR_HINT, CONVERT_HINT),
        (2, CONVERT_HINT, OCR_HINT),
        (3, CONVERT_HINT, OCR_HINT),
    ],
)
def test_unsupported_codec_error_suggests_what_to_do(
    fixtures_dir: Path, index: int, hint: str, other_hint: str
) -> None:
    """Bitmap streams are explained as needing OCR; other formats get a conversion hint."""
    media = probe_media(fixtures_dir / "unsupported.mkv")

    with pytest.raises(UnsupportedCodecError) as excinfo:
        select_subtitle_stream(media, source_language="en", stream_index=index)

    message = str(excinfo.value)
    assert hint in message.splitlines()[-1]
    assert other_hint not in message


@pytest.mark.parametrize(
    ("subtitles", "hints"),
    [
        ((SubtitleStreamInfo(0, "hdmv_pgs_subtitle"), SubtitleStreamInfo(1, "dvd_subtitle")), ["OCR"]),
        ((SubtitleStreamInfo(0, "ass"), SubtitleStreamInfo(1, "mov_text")), ["convert"]),
        ((SubtitleStreamInfo(0, "hdmv_pgs_subtitle"), SubtitleStreamInfo(1, "webvtt")), ["OCR", "convert"]),
    ],
)
def test_no_subrip_error_gives_hints_for_the_codecs_present(
    subtitles: tuple[SubtitleStreamInfo, ...], hints: list[str]
) -> None:
    """Without any SubRip stream, the hints match the kinds of codec in the file, after the stream listing."""
    with pytest.raises(UnsupportedCodecError) as excinfo:
        select_subtitle_stream(media_with(*subtitles), source_language="en")

    last_lines = str(excinfo.value).splitlines()[-len(hints) :]
    assert [next(word for word in ("OCR", "convert") if word in line) for line in last_lines] == hints


# --- properties ----------------------------------------------------------------------------------------------------

stream_lists = st.lists(
    st.tuples(
        st.sampled_from(["subrip", "ass", "hdmv_pgs_subtitle"]),
        st.sampled_from([None, "eng", "en", "fre", "ger"]),
        st.booleans(),
        st.booleans(),
    ),
    max_size=6,
).map(
    lambda items: tuple(
        SubtitleStreamInfo(index, codec, language=language, forced=forced, hearing_impaired=sdh)
        for index, (codec, language, forced, sdh) in enumerate(items)
    )
)


@given(subtitles=stream_lists, source_language=st.sampled_from(["en", "fr", "de"]))
def test_automatic_selection_properties(subtitles: tuple[SubtitleStreamInfo, ...], source_language: str) -> None:
    """Automatic selection picks a non-forced SubRip stream; given a choice, the best language match."""
    candidates = [stream for stream in subtitles if stream.supported and not stream.forced]
    try:
        chosen = select_subtitle_stream(media_with(*subtitles), source_language=source_language)
    except (NoSuitableStreamError, UnsupportedCodecError):
        assert len(candidates) != 1
        return

    assert chosen in candidates
    if len(candidates) > 1:
        matches = [stream for stream in candidates if languages_match(stream.language, source_language)]
        assert chosen in matches
        assert not (chosen.hearing_impaired and any(not stream.hearing_impaired for stream in matches))
        assert all(
            stream.index >= chosen.index for stream in matches if stream.hearing_impaired == chosen.hearing_impaired
        )


# --- extract_subtitles ---------------------------------------------------------------------------------------------


def cue(index: int, start_ms: int, end_ms: int, content: str) -> Subtitle:
    """Build an expected cue from millisecond times."""
    return make_subtitle(index, timedelta(milliseconds=start_ms), timedelta(milliseconds=end_ms), content)


ENGLISH_CUES = (
    cue(1, 1000, 3000, "Hello, world."),
    cue(2, 3500, 6000, "This subtitle has\ntwo lines."),
    cue(3, 6500, 9000, "- Who's there?\n- It's me."),
    cue(4, 9500, 12000, "<i>Somewhere far away.</i>"),
    cue(5, 12500, 15000, "♪ La la la ♪"),
    cue(6, 15500, 18000, "JOHN: Over here!"),
    cue(7, 18500, 21000, '{\\an8}<b>Upstairs,</b> <font color="#ffff00">now</font>.'),
)


def test_extracts_cue_text_and_timing_unchanged(fixtures_dir: Path) -> None:
    """Order, timing, line breaks, tags, speaker labels and music markers are kept exactly."""
    extracted = extract_subtitles(fixtures_dir / "single_subrip.mkv", source_language="en")

    assert extracted.stream == SubtitleStreamInfo(0, "subrip", language="eng", title="English")
    assert extracted.subtitles == ENGLISH_CUES


def test_extracted_cues_survive_an_srt_round_trip(fixtures_dir: Path) -> None:
    """The cues are ``srt.Subtitle`` objects that compose to SubRip text and parse back unchanged."""
    extracted = extract_subtitles(fixtures_dir / "single_subrip.mkv", source_language="en")

    composed = srt.compose(extracted.subtitles)

    assert composed.startswith("1\n00:00:01,000 --> 00:00:03,000\nHello, world.\n\n2\n")
    assert tuple(srt.parse(composed)) == ENGLISH_CUES


def test_extracts_the_automatically_selected_stream(fixtures_dir: Path) -> None:
    """Without an index, the stream chosen by the selection rules is read."""
    extracted = extract_subtitles(fixtures_dir / "multi_subrip.mkv", source_language="fr")

    assert extracted.stream == FRENCH
    assert extracted.subtitles == (cue(1, 1000, 3000, "Bonjour tout le monde."),)


def test_extracts_the_requested_stream(fixtures_dir: Path) -> None:
    """``--subtitle-stream`` reads that stream, forced ones included, among interleaved streams."""
    extracted = extract_subtitles(fixtures_dir / "multi_subrip.mkv", source_language="en", stream_index=SIGNS.index)

    assert extracted.stream == SIGNS
    assert extracted.subtitles == (cue(1, 5000, 7000, "Sign: EXIT"),)


def test_cues_without_duration_end_at_the_next_cue_within_five_seconds(fixtures_dir: Path) -> None:
    """Missing durations fall back to the next start, capped at 5 s; CRLF and trailing line breaks are normalised."""
    extracted = extract_subtitles(fixtures_dir / "edge_cases.mkv", source_language="en", stream_index=0)

    assert extracted.subtitles == (
        cue(1, 1000, 2500, "Ends when the next cue starts."),
        cue(2, 2500, 7500, "Capped at five seconds."),
        cue(3, 20000, 25000, "Same start as the next cue."),
        cue(4, 20000, 22000, "Windows line breaks\nand a trailing one."),
        cue(5, 30000, 35000, "Last cue."),
    )


def test_extraction_is_logged(fixtures_dir: Path, caplog: pytest.LogCaptureFixture) -> None:
    """The number of cues, and of cues without a duration, is logged at DEBUG level."""
    path = fixtures_dir / "edge_cases.mkv"
    with caplog.at_level(logging.DEBUG, logger="local_srt_translator.media"):
        extract_subtitles(path, source_language="en", stream_index=0)

    assert f"{path}: read 5 cues from stream 0 (4 without a duration)" in caplog.messages


def test_rejects_cues_that_are_not_utf8(fixtures_dir: Path) -> None:
    """Invalid UTF-8 fails the file, naming the cue, instead of replacing characters."""
    path = fixtures_dir / "edge_cases.mkv"

    with pytest.raises(MediaError, match=r"stream 1, cue 2 \(at 00:00:04,000\) is not valid UTF-8 text") as excinfo:
        extract_subtitles(path, source_language="en", stream_index=1)

    assert isinstance(excinfo.value.__cause__, UnicodeDecodeError)


@pytest.mark.parametrize(
    ("name", "stream_index", "message"),
    [
        ("unsupported.mkv", None, "no SubRip subtitle stream"),
        ("unsupported.mkv", 0, "stream 0 uses the ass codec"),
        ("unsupported.mkv", 1, "stream 1 uses the dvd_subtitle codec"),
        ("unsupported.mkv", 2, "stream 2 uses the webvtt codec"),
        ("mov_text.mp4", None, "no SubRip subtitle stream"),
        ("mov_text.mp4", 0, "stream 0 uses the mov_text codec"),
    ],
)
def test_extraction_rejects_unsupported_codecs(
    fixtures_dir: Path, monkeypatch: pytest.MonkeyPatch, name: str, stream_index: int | None, message: str
) -> None:
    """Non-SubRip streams are rejected before any packet is read."""
    monkeypatch.setattr(av, "open", _open_with_packets([]))

    with pytest.raises(UnsupportedCodecError, match=message):
        extract_subtitles(fixtures_dir / name, source_language="en", stream_index=stream_index)


@pytest.mark.parametrize(("name", "stream_index"), [("no_subtitles.mkv", None), ("multi_subrip.mkv", 0)])
def test_extraction_rejects_missing_subtitle_streams(fixtures_dir: Path, name: str, stream_index: int | None) -> None:
    """Files without a usable subtitle stream are rejected as in stream selection."""
    with pytest.raises(NoSuitableStreamError):
        extract_subtitles(fixtures_dir / name, source_language="en", stream_index=stream_index)


def test_extraction_rejects_unreadable_files(tmp_path: Path) -> None:
    """A missing file is a media error, as when probing."""
    with pytest.raises(MediaError, match="cannot open file"):
        extract_subtitles(tmp_path / "missing.mkv", source_language="en")


def test_rejects_cues_without_timestamp(fixtures_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A packet without a presentation timestamp cannot be placed, so the file fails."""
    monkeypatch.setattr(av, "open", _open_with_packets([_FakePacket(b"Lost in time.", pts=None)]))

    with pytest.raises(MediaError, match=r"single_subrip\.mkv: stream 0, cue 1 has no timestamp"):
        extract_subtitles(fixtures_dir / "single_subrip.mkv", source_language="en")


def test_negative_timestamps_are_clamped_to_zero(fixtures_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """SubRip has no negative times, so a cue starting before zero starts at zero."""
    monkeypatch.setattr(av, "open", _open_with_packets([_FakePacket(b"Early.", pts=-500, duration=1000)]))

    extracted = extract_subtitles(fixtures_dir / "single_subrip.mkv", source_language="en")

    assert extracted.subtitles == (cue(1, 0, 500, "Early."),)


FIXTURES_DIR = Path(__file__).parent.parent / "fixtures"
FALLBACK_MS = 5000

# (pts, duration) in milliseconds, in demux order; a duration of 0 means none was stored.
cue_timings = st.lists(
    st.tuples(st.integers(0, 60_000), st.one_of(st.just(0), st.integers(1, 10_000))), max_size=8
).map(sorted)


@given(timings=cue_timings)
def test_cue_timing_properties(timings: list[tuple[int, int]]) -> None:
    """Cues keep their order and start; a missing duration ends at the next later start, after at most 5 s."""
    packets = [_FakePacket(f"Cue {n}".encode(), pts=pts, duration=dur) for n, (pts, dur) in enumerate(timings, 1)]
    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setattr(av, "open", _open_with_packets(packets))
        subtitles = extract_subtitles(FIXTURES_DIR / "single_subrip.mkv", source_language="en").subtitles

    assert [(subtitle.index, subtitle.content) for subtitle in subtitles] == [
        (n, f"Cue {n}") for n in range(1, len(timings) + 1)
    ]
    starts = [pts for pts, _ in timings]
    for subtitle, (pts, duration) in zip(subtitles, timings, strict=True):
        assert subtitle.start == timedelta(milliseconds=pts)
        expected_end = pts + duration if duration else min([pts + FALLBACK_MS, *(s for s in starts if s > pts)])
        assert subtitle.end == timedelta(milliseconds=expected_end)


class _FakePacket:
    """Stands in for a demuxed ``av.Packet`` with values a fixture cannot hold."""

    def __init__(self, payload: bytes, *, pts: int | None, duration: int = 0) -> None:
        self.payload = payload
        self.size = len(payload)
        self.pts = pts
        self.duration = duration

    def __bytes__(self) -> bytes:
        return self.payload


class _ContainerWithPackets:
    """A real input container whose ``demux()`` yields the given packets instead of the file's."""

    def __init__(self, container: InputContainer, packets: list[_FakePacket]) -> None:
        self._container = container
        self._packets = packets

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_exc_info: object) -> None:
        self._container.close()

    @property
    def streams(self) -> StreamContainer:
        return self._container.streams

    def demux(self, _stream: object) -> Iterator[_FakePacket]:
        yield from self._packets


def _open_with_packets(packets: list[_FakePacket]) -> object:
    real_open = av.open

    def fake_open(file: BinaryIO, mode: Literal["r"], *, buffer_size: int) -> _ContainerWithPackets:
        return _ContainerWithPackets(real_open(file, mode, buffer_size=buffer_size), packets)

    return fake_open
