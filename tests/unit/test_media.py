"""Tests for subtitle stream discovery and selection."""

import logging
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from srt_translator.errors import MediaError, NoSuitableStreamError, UnsupportedCodecError
from srt_translator.languages import languages_match
from srt_translator.media import MediaStreams, SubtitleStreamInfo, probe_media, select_subtitle_stream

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
    with caplog.at_level(logging.INFO, logger="srt_translator.media"):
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
    with caplog.at_level(logging.INFO, logger="srt_translator.media"):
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
