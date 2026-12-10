"""Tests that the example files shown in the README stay valid."""

from pathlib import Path

from local_srt_translator.srt_io import compose_srt, read_srt

EXAMPLES_DIR = Path(__file__).resolve().parents[2] / "examples"
SAMPLE_CUES = 7


def test_sample_srt_is_a_canonical_srt_file() -> None:
    """``examples/sample.srt`` parses, and writing it back gives the same text (but for the final blank line)."""
    path = EXAMPLES_DIR / "sample.srt"

    subtitles = read_srt(path)

    assert len(subtitles) == SAMPLE_CUES
    assert compose_srt(subtitles).encode() == path.read_bytes() + b"\n"
