"""Generate the synthetic media fixtures in ``tests/fixtures/``.

Run with ``uv run python scripts/make_fixtures.py``. Every file is built in pure Python with PyAV (no FFmpeg
executable) and written with the ``bitexact`` flag, so rerunning the script reproduces the committed bytes as long as
the bundled FFmpeg version is unchanged. See ``tests/fixtures/README.md`` for what each file contains.
"""

from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path

import av
from av.container import OutputContainer
from av.stream import Disposition, Stream

FIXTURES_DIR = Path(__file__).resolve().parent.parent / "tests" / "fixtures"
TIME_BASE = Fraction(1, 1000)
AUDIO_RATE = 8000
SILENCE = bytes(AUDIO_RATE // 10 * 2)  # 100 ms of 16-bit mono silence
NO_DISPOSITION = Disposition(0)

# Raw SubRip cue as stored in the container: (start ms, end ms or None for no duration, text without index or timing
# lines). Text is written as UTF-8; bytes are written as they are.
type Cue = tuple[int, int | None, str | bytes]
# A lazy alias: av.Packet is generic in the stubs but not subscriptable at runtime.
type StreamPacket = av.Packet[Stream]

ENGLISH_CUES: list[Cue] = [
    (1000, 3000, "Hello, world."),
    (3500, 6000, "This subtitle has\ntwo lines."),
    (6500, 9000, "- Who's there?\n- It's me."),
    (9500, 12000, "<i>Somewhere far away.</i>"),
    (12500, 15000, "♪ La la la ♪"),
    (15500, 18000, "JOHN: Over here!"),
    (18500, 21000, '{\\an8}<b>Upstairs,</b> <font color="#ffff00">now</font>.'),
]
SDH_CUES: list[Cue] = [(1000, 3000, "[DOOR CREAKS]\nHello, world.")]
FRENCH_CUES: list[Cue] = [(1000, 3000, "Bonjour tout le monde.")]
FORCED_CUES: list[Cue] = [(5000, 7000, "Sign: EXIT")]
UNTAGGED_CUES: list[Cue] = [(1000, 3000, "No language tag.")]
NO_DURATION_CUES: list[Cue] = [
    (1000, None, "Ends when the next cue starts."),
    (2500, None, "Capped at five seconds."),
    (20000, None, "Same start as the next cue."),
    (20000, 22000, "Windows line breaks\r\nand a trailing one.\r\n"),
    (30000, None, "Last cue."),
]
INVALID_UTF8_CUES: list[Cue] = [(1000, 3000, "Fine."), (4000, 6000, b"Caf\xe9 latin-1")]
# Placeholder payloads for codecs that are only listed and rejected, never decoded.
DUMMY_CUES: list[Cue] = [(1000, 3000, "dummy payload")]


@dataclass(frozen=True)
class StreamSpec:
    """One stream of a fixture file."""

    codec: str
    cues: list[Cue] = field(default_factory=list)
    language: str | None = None
    title: str | None = None
    disposition: Disposition = NO_DISPOSITION


@dataclass(frozen=True)
class FixtureSpec:
    """One fixture file."""

    name: str
    streams: list[StreamSpec]
    container_format: str = "matroska"


AUDIO = StreamSpec("pcm_s16le")

FIXTURES = [
    FixtureSpec(
        "single_subrip.mkv",
        [StreamSpec("subrip", ENGLISH_CUES, language="eng", title="English")],
    ),
    FixtureSpec(
        "multi_subrip.mkv",
        [
            AUDIO,
            StreamSpec("subrip", ENGLISH_CUES, language="eng", title="English", disposition=Disposition.default),
            StreamSpec(
                "subrip", SDH_CUES, language="eng", title="English SDH", disposition=Disposition.hearing_impaired
            ),
            StreamSpec("subrip", FRENCH_CUES, language="fre", title="Français"),
            StreamSpec("subrip", FORCED_CUES, language="eng", title="Signs", disposition=Disposition.forced),
            StreamSpec("subrip", UNTAGGED_CUES),
        ],
    ),
    FixtureSpec(
        "no_language.mkv",
        [
            StreamSpec("subrip", UNTAGGED_CUES),
            StreamSpec("subrip", UNTAGGED_CUES, language="und", title="   "),
        ],
    ),
    FixtureSpec(
        "unsupported.mkv",
        [
            StreamSpec("ass", DUMMY_CUES, language="eng", title="Styled"),
            StreamSpec("dvd_subtitle", DUMMY_CUES, language="eng", title="Bitmap"),
            StreamSpec("webvtt", DUMMY_CUES, language="fre"),
            # FFmpeg has no decoder for this codec, so PyAV exposes no codec context for it.
            StreamSpec("hdmv_text_subtitle", DUMMY_CUES, language="eng"),
        ],
    ),
    FixtureSpec(
        "mov_text.mp4",
        [StreamSpec("mov_text", DUMMY_CUES, language="eng")],
        container_format="mp4",
    ),
    FixtureSpec("no_subtitles.mkv", [AUDIO]),
    FixtureSpec(
        "edge_cases.mkv",
        [
            StreamSpec("subrip", NO_DURATION_CUES, language="eng", title="No durations"),
            StreamSpec("subrip", INVALID_UTF8_CUES, language="eng", title="Invalid UTF-8"),
        ],
    ),
]


def _add_stream(container: OutputContainer, spec: StreamSpec) -> Stream:
    if spec.codec == AUDIO.codec:
        stream = container.add_mux_stream(spec.codec, rate=AUDIO_RATE)
    else:
        stream = container.add_mux_stream(spec.codec)
        stream.time_base = TIME_BASE
    # Assign keys one by one: replacing the whole metadata dict does not reach the muxer.
    if spec.language is not None:
        stream.metadata["language"] = spec.language
    if spec.title is not None:
        stream.metadata["title"] = spec.title
    stream.disposition = spec.disposition
    return stream


def _packet(stream: Stream, payload: bytes, pts: int, duration: int | None, time_base: Fraction) -> StreamPacket:
    packet = av.Packet(payload)
    packet.stream = stream
    packet.pts = pts
    packet.dts = pts
    if duration is not None:
        packet.duration = duration
    packet.time_base = time_base
    return packet


def write_fixture(spec: FixtureSpec, directory: Path) -> Path:
    """Write one fixture file.

    Args:
        spec: The streams and packets to write.
        directory: Destination directory.

    Returns:
        The path of the written file.
    """
    path = directory / spec.name
    with av.open(path, "w", format=spec.container_format, container_options={"fflags": "+bitexact"}) as container:
        streams = [(_add_stream(container, stream_spec), stream_spec) for stream_spec in spec.streams]
        container.start_encoding()
        packets: list[tuple[int, int, StreamPacket]] = []
        for position, (stream, stream_spec) in enumerate(streams):
            if stream_spec.codec == AUDIO.codec:
                audio_time_base = Fraction(1, AUDIO_RATE)
                packets.append((0, position, _packet(stream, SILENCE, 0, len(SILENCE) // 2, audio_time_base)))
            for start, end, text in stream_spec.cues:
                payload = text.encode() if isinstance(text, str) else text
                duration = None if end is None else end - start
                packets.append((start, position, _packet(stream, payload, start, duration, TIME_BASE)))
        # Interleave by start time, as a real muxer input would be.
        for _, _, packet in sorted(packets, key=lambda item: item[:2]):
            container.mux(packet)
    return path


def main() -> None:
    """Regenerate every fixture file."""
    FIXTURES_DIR.mkdir(parents=True, exist_ok=True)
    for spec in FIXTURES:
        write_fixture(spec, FIXTURES_DIR)


if __name__ == "__main__":
    main()
