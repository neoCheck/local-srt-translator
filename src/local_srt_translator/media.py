"""Discover, select and extract subtitle streams in media containers with PyAV.

This is the only module that imports ``av``. Files are read in-process; no FFmpeg or FFprobe executable is involved.
SubRip cues are read from the raw packets, never decoded, because FFmpeg's decoder turns SubRip text into ASS markup.
"""

import bisect
import logging
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import timedelta
from fractions import Fraction
from pathlib import Path
from typing import TYPE_CHECKING

import av
from av.container import InputContainer
from av.stream import Disposition, Stream

from local_srt_translator.errors import MediaError, NoSuitableStreamError, UnsupportedCodecError
from local_srt_translator.languages import languages_match, normalize_language
from local_srt_translator.srt_io import Subtitle, format_timestamp, make_subtitle

if TYPE_CHECKING:
    from av.codec.context import CodecContext

logger = logging.getLogger(__name__)

SUBRIP = "subrip"
UNKNOWN_CODEC = "unknown"
# Image-based subtitle codecs: their text can only be recovered with OCR, which is out of scope.
BITMAP_CODECS = frozenset({"dvb_subtitle", "dvd_subtitle", "hdmv_pgs_subtitle", "xsub"})

_READ_BUFFER_SIZE = 1024 * 1024
# How long a cue stored without a duration lasts at most, if no later cue ends it sooner.
_MAX_FALLBACK_DURATION = timedelta(seconds=5)
_MICROSECONDS_PER_SECOND = 1_000_000
_CHOOSE_HINT = "choose one with --subtitle-stream"
_BITMAP_HINT = (
    "Bitmap subtitles (PGS, VobSub, DVB) are images; reading them needs OCR, which local-srt-translator does not do."
)
_CONVERT_HINT = (
    "To translate another subtitle format (ASS, WebVTT, mov_text, ...), convert it to an .srt file with another tool, "
    "then run: local-srt-translator srt FILE.srt"
)


@dataclass(frozen=True, slots=True)
class SubtitleStreamInfo:
    """What the container says about one subtitle stream.

    Attributes:
        index: Container stream index, as accepted by ``--subtitle-stream``.
        codec: FFmpeg codec name, e.g. ``subrip``, ``ass`` or ``hdmv_pgs_subtitle``; ``unknown`` if FFmpeg has no
            decoder for it.
        language: Language tag as stored in the container, or ``None`` if missing or undetermined (``und``).
        title: Stream title, or ``None`` if missing or blank.
        forced: The stream has the forced disposition (e.g. signs and foreign-language parts only).
        hearing_impaired: The stream has the hearing-impaired (SDH) disposition.
    """

    index: int
    codec: str
    language: str | None = None
    title: str | None = None
    forced: bool = False
    hearing_impaired: bool = False

    @property
    def supported(self) -> bool:
        """Whether local-srt-translator can translate this stream: only SubRip is supported."""
        return self.codec == SUBRIP

    @property
    def flags(self) -> tuple[str, ...]:
        """The set disposition flags, as display labels (``forced``, ``SDH``)."""
        labels = (("forced", self.forced), ("SDH", self.hearing_impaired))
        return tuple(label for label, is_set in labels if is_set)

    def describe(self) -> str:
        """Summarise the stream on one line, for logs and error messages.

        Returns:
            For example ``stream 2: subrip, language eng, title "English SDH", SDH``.
        """
        parts = [self.codec, f"language {self.language}" if self.language else "no language tag"]
        if self.title:
            parts.append(f'title "{self.title}"')
        parts.extend(self.flags)
        if not self.supported:
            parts.append("not supported")
        return f"stream {self.index}: {', '.join(parts)}"


@dataclass(frozen=True, slots=True)
class MediaStreams:
    """The streams of one media file.

    Attributes:
        path: The media file.
        stream_types: The type of every container stream (``video``, ``audio``, ``subtitle``, ...), by stream index.
        subtitles: The subtitle streams, in container order.
    """

    path: Path
    stream_types: tuple[str, ...]
    subtitles: tuple[SubtitleStreamInfo, ...]


@dataclass(frozen=True, slots=True)
class ExtractedSubtitles:
    """The cues of the subtitle stream selected in a media file.

    Attributes:
        stream: The stream the cues were read from.
        subtitles: The cues, in container order and numbered from 1.
    """

    stream: SubtitleStreamInfo
    subtitles: tuple[Subtitle, ...]


@dataclass(frozen=True, slots=True)
class _RawCue:
    start: timedelta
    end: timedelta | None  # None when the packet has no duration
    text: str


def probe_media(path: Path) -> MediaStreams:
    """Read the stream list of a media file.

    The file is opened by Python and handed to PyAV as a file object, so FFmpeg never interprets the path as a protocol
    URL (``http:``, ``pipe:``, ...).

    Args:
        path: The media file.

    Returns:
        The file's streams, with the metadata of each subtitle stream.

    Raises:
        MediaError: If the file cannot be opened or is not a media container FFmpeg can read.
    """
    with _open_container(path) as container:
        return _media_streams(path, container)


def extract_subtitles(path: Path, *, source_language: str, stream_index: int | None = None) -> ExtractedSubtitles:
    """Select a SubRip stream in a media file and read its cues, in memory.

    The stream is chosen as in :func:`select_subtitle_stream`, so unsupported codecs are rejected before any packet is
    read. Each packet's raw bytes are the cue text (UTF-8); its timestamp and duration give the timing. Line breaks
    are normalised to LF and trailing ones dropped. A cue stored without a duration ends when a later cue starts, but
    lasts at most 5 seconds.

    Args:
        path: The media file.
        source_language: The language to translate from, used to choose among several streams.
        stream_index: Container stream index requested with ``--subtitle-stream``, if any.

    Returns:
        The selected stream and its cues.

    Raises:
        MediaError: If the file cannot be read, or a cue is not valid UTF-8 or has no timestamp.
        NoSuitableStreamError: If no stream can be selected (see :func:`select_subtitle_stream`).
        UnsupportedCodecError: If the requested stream, or every subtitle stream, is not SubRip.
    """
    with _open_container(path) as container:
        stream = select_subtitle_stream(
            _media_streams(path, container), source_language=source_language, stream_index=stream_index
        )
        cues = _demux_cues(path, container, container.streams[stream.index])
    ends = _cue_ends(cues)
    subtitles = tuple(
        make_subtitle(number, cue.start, end, cue.text)
        for number, (cue, end) in enumerate(zip(cues, ends, strict=True), 1)
    )
    missing = sum(cue.end is None for cue in cues)
    logger.debug("%s: read %d cues from stream %d (%d without a duration)", path, len(cues), stream.index, missing)
    return ExtractedSubtitles(stream, subtitles)


@contextmanager
def _open_container(path: Path) -> Iterator[InputContainer]:
    """Open a media file for reading, turning I/O and FFmpeg errors into :class:`MediaError`.

    Raises:
        MediaError: If the file cannot be opened or is not a media container FFmpeg can read.
    """
    try:
        with path.open("rb") as file, av.open(file, "r", buffer_size=_READ_BUFFER_SIZE) as container:
            yield container
    except av.FFmpegError as exc:
        msg = f"{path}: cannot read media file ({exc.strerror or exc})"
        raise MediaError(msg) from exc
    except OSError as exc:
        msg = f"{path}: cannot open file ({exc.strerror or exc})"
        raise MediaError(msg) from exc


def _media_streams(path: Path, container: InputContainer) -> MediaStreams:
    streams = container.streams
    return MediaStreams(
        path=path,
        stream_types=tuple(stream.type for stream in streams),
        subtitles=tuple(_subtitle_info(stream) for stream in streams.subtitles),
    )


def _demux_cues(path: Path, container: InputContainer, stream: Stream) -> list[_RawCue]:
    time_base = Fraction(stream.time_base.numerator, stream.time_base.denominator)
    cues: list[_RawCue] = []
    for packet in container.demux(stream):
        if packet.size == 0:  # the flush packet that ends the stream
            continue
        where = f"{path}: stream {stream.index}, cue {len(cues) + 1}"
        if packet.pts is None:
            msg = f"{where} has no timestamp"
            raise MediaError(msg)
        start = _to_timedelta(packet.pts, time_base)
        try:
            text = bytes(packet).decode("utf-8")
        except UnicodeDecodeError as exc:
            msg = f"{where} (at {format_timestamp(start)}) is not valid UTF-8 text"
            raise MediaError(msg) from exc
        # A duration of 0 means none was stored (e.g. a Matroska block without BlockDuration).
        end = _to_timedelta(packet.pts + packet.duration, time_base) if packet.duration else None
        cues.append(_RawCue(start, end, text.replace("\r\n", "\n").replace("\r", "\n").rstrip("\n")))
    return cues


def _to_timedelta(ticks: int, time_base: Fraction) -> timedelta:
    # Exact rational arithmetic, rounded once to timedelta's resolution. SubRip cannot express negative times.
    return timedelta(microseconds=max(0, round(ticks * time_base * _MICROSECONDS_PER_SECOND)))


def _cue_ends(cues: Sequence[_RawCue]) -> list[timedelta]:
    """End time of each cue; one without a duration ends when a later cue starts, after at most 5 seconds."""
    starts = sorted({cue.start for cue in cues})
    ends: list[timedelta] = []
    for cue in cues:
        if cue.end is not None:
            ends.append(cue.end)
            continue
        end = cue.start + _MAX_FALLBACK_DURATION
        later = bisect.bisect_right(starts, cue.start)
        if later < len(starts):
            end = min(end, starts[later])
        ends.append(end)
    return ends


def select_subtitle_stream(
    media: MediaStreams, *, source_language: str, stream_index: int | None = None
) -> SubtitleStreamInfo:
    """Choose the subtitle stream to translate.

    With ``stream_index``, that exact container stream is used, including forced streams. Otherwise only non-forced
    SubRip streams are candidates: a single candidate is used as is; among several, those tagged with
    ``source_language`` win, non-SDH before SDH, then the lowest index.

    Args:
        media: The probed streams of the file.
        source_language: The language to translate from, e.g. ``en``; ISO 639-1 and 639-2 codes are equivalent.
        stream_index: Container stream index requested with ``--subtitle-stream``, if any.

    Returns:
        The selected SubRip stream.

    Raises:
        NoSuitableStreamError: If no stream can be selected, or ``stream_index`` is not a subtitle stream. The message
            lists the file's subtitle streams.
        UnsupportedCodecError: If the requested stream, or every subtitle stream, uses a codec other than SubRip.
    """
    if stream_index is None:
        stream = _select_automatically(media, source_language)
        logger.info("%s: selected %s", media.path, stream.describe())
    else:
        stream = _select_by_index(media, stream_index)
        logger.info("%s: using requested %s", media.path, stream.describe())
    return stream


def _select_by_index(media: MediaStreams, index: int) -> SubtitleStreamInfo:
    count = len(media.stream_types)
    if not 0 <= index < count:
        msg = f"{media.path}: there is no stream {index}; the file has {count} stream(s)"
        raise NoSuitableStreamError(_with_listing(media, msg))
    stream = next((subtitle for subtitle in media.subtitles if subtitle.index == index), None)
    if stream is None:
        msg = f"{media.path}: stream {index} is not a subtitle stream (type: {media.stream_types[index]})"
        raise NoSuitableStreamError(_with_listing(media, msg))
    if not stream.supported:
        msg = (
            f"{media.path}: stream {index} uses the {stream.codec} codec; only SubRip (subrip) subtitles are supported"
        )
        raise UnsupportedCodecError(_with_listing(media, msg, _unsupported_hints([stream.codec])))
    return stream


def _select_automatically(media: MediaStreams, source_language: str) -> SubtitleStreamInfo:
    if not media.subtitles:
        msg = f"{media.path}: the file has no subtitle streams"
        raise NoSuitableStreamError(msg)
    supported = [stream for stream in media.subtitles if stream.supported]
    if not supported:
        msg = f"{media.path}: no SubRip subtitle stream; only SubRip (subrip) subtitles are supported"
        hints = _unsupported_hints([stream.codec for stream in media.subtitles])
        raise UnsupportedCodecError(_with_listing(media, msg, hints))
    candidates = [stream for stream in supported if not stream.forced]
    if not candidates:
        msg = f"{media.path}: only forced SubRip streams, which are never selected automatically; {_CHOOSE_HINT}"
        raise NoSuitableStreamError(_with_listing(media, msg))
    if len(candidates) == 1:
        return candidates[0]
    matches = [stream for stream in candidates if languages_match(stream.language, source_language)]
    if not matches:
        msg = (
            f"{media.path}: {len(candidates)} SubRip streams, none tagged with the source language "
            f"'{source_language}'; {_CHOOSE_HINT}"
        )
        raise NoSuitableStreamError(_with_listing(media, msg))
    return min(matches, key=lambda stream: (stream.hearing_impaired, stream.index))


def _with_listing(media: MediaStreams, message: str, hints: Sequence[str] = ()) -> str:
    if not media.subtitles:
        return f"{message}\nThe file has no subtitle streams."
    lines = [message, "Subtitle streams:", *(f"  {stream.describe()}" for stream in media.subtitles), *hints]
    return "\n".join(lines)


def _unsupported_hints(codecs: Sequence[str]) -> list[str]:
    hints = []
    if any(codec in BITMAP_CODECS for codec in codecs):
        hints.append(_BITMAP_HINT)
    if any(codec not in BITMAP_CODECS for codec in codecs):
        hints.append(_CONVERT_HINT)
    return hints


def _subtitle_info(stream: Stream) -> SubtitleStreamInfo:
    title = (stream.metadata.get("title") or "").strip()
    language = (stream.language or "").strip()
    disposition = stream.disposition
    return SubtitleStreamInfo(
        index=stream.index,
        codec=_codec_name(stream),
        language=language if normalize_language(language) else None,
        title=title or None,
        forced=Disposition.forced in disposition,
        hearing_impaired=Disposition.hearing_impaired in disposition,
    )


def _codec_name(stream: Stream) -> str:
    # The stubs declare CodecContext, but PyAV returns None when FFmpeg has no decoder for the codec.
    context: CodecContext | None = stream.codec_context
    if context is None:
        return UNKNOWN_CODEC
    # The canonical name is the codec's (``subrip``); ``stream.codec.name`` is the decoder's (``srt``).
    return context.codec.canonical_name
