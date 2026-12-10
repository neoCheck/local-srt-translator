"""Real English -> French translation with Argos Translate (``uv run pytest -m integration``).

The first run downloads the model into the model directory: ``LOCAL_SRT_TRANSLATOR_MODELS_DIR`` if set, otherwise the
per-user data directory. Each test runs the CLI in a fresh Python process, as a user would, with an audit hook that
reports every process started and every network connection opened.
"""

import os
import shutil
import subprocess
import sys
from datetime import timedelta
from pathlib import Path

import pytest

from local_srt_translator.srt_io import read_srt
from tests.audit import AUDITED_EVENTS
from tests.conftest import FIXTURES_DIR

pytestmark = pytest.mark.integration

AUDIT_PREFIX = "audit-event: "
# Runs the CLI like ``python -m local_srt_translator``, reporting the audited events on stderr.
CHILD = f"""
import runpy, sys
def audit(event, args):
    if event in {sorted(AUDITED_EVENTS)!r}:
        sys.stderr.write({AUDIT_PREFIX!r} + event + "\\n")
sys.addaudithook(audit)
runpy.run_module("local_srt_translator", run_name="__main__", alter_sys=True)
"""
# A first run may download the model (about 65 MB) and the sentence splitter.
TIMEOUT = 900
SOURCE_SRT = """\
1
00:00:01,000 --> 00:00:03,000
Good morning.

2
00:00:04,000 --> 00:00:06,000
Thank you very much.
"""


def run_cli(*args: str) -> tuple[subprocess.CompletedProcess[str], list[str]]:
    """Run ``local-srt-translator`` in a fresh Python process.

    Only ``LOCAL_SRT_TRANSLATOR_MODELS_DIR`` is passed on from the ``LOCAL_SRT_TRANSLATOR_*`` variables, so that,
    e.g., a ``LOCAL_SRT_TRANSLATOR_ENDPOINT`` of the developer does not switch to remote translation.

    Args:
        args: The command-line arguments.

    Returns:
        The finished process, and the audited events it raised.
    """
    env = {
        name: value
        for name, value in os.environ.items()
        if not name.startswith("LOCAL_SRT_TRANSLATOR_") or name == "LOCAL_SRT_TRANSLATOR_MODELS_DIR"
    }
    env["PYTHONIOENCODING"] = "utf-8"
    result = subprocess.run(  # noqa: S603  # runs this Python interpreter with fixed code and test arguments
        [sys.executable, "-c", CHILD, *args],
        capture_output=True,
        check=False,
        encoding="utf-8",
        env=env,
        timeout=TIMEOUT,
    )
    events = [line.removeprefix(AUDIT_PREFIX) for line in result.stderr.splitlines() if line.startswith(AUDIT_PREFIX)]
    return result, events


def test_media_is_translated_to_french(tmp_path: Path) -> None:
    """The SubRip stream of a media file is translated, keeping timings, dialogue dashes, tags, labels and music."""
    movie = tmp_path / "movie.mkv"
    shutil.copyfile(FIXTURES_DIR / "single_subrip.mkv", movie)

    result, _ = run_cli("media", "--keep-source", str(movie))

    assert result.returncode == 0, result.stdout + result.stderr
    source = read_srt(tmp_path / "movie-en.srt")
    french = read_srt(tmp_path / "movie-fr.srt")
    assert [(cue.start, cue.end) for cue in french] == [(cue.start, cue.end) for cue in source]
    texts = [cue.content for cue in french]
    assert len(texts) == len(source)
    assert "bonjour" in texts[0].lower()
    assert len(texts[1].splitlines()) == len(source[1].content.splitlines())
    assert [line[:2] for line in texts[2].splitlines()] == ["- ", "- "]
    assert texts[3].startswith("<i>")
    assert texts[3].endswith("</i>")
    assert texts[4] == source[4].content
    assert texts[5].startswith("JOHN: ")
    assert texts[6].startswith("{\\an8}")
    unchanged = [index for index, (cue, text) in enumerate(zip(source, texts, strict=True)) if cue.content == text]
    assert unchanged == [4]


def test_translation_needs_no_network_or_process_once_installed(tmp_path: Path) -> None:
    """With the model installed, translating an SRT file opens no connection and starts no process."""
    captions = tmp_path / "captions.srt"
    captions.write_text(SOURCE_SRT, encoding="utf-8")
    installing, _ = run_cli("srt", str(captions))
    assert installing.returncode == 0, installing.stdout + installing.stderr

    result, events = run_cli("srt", "--force", str(captions))

    assert result.returncode == 0, result.stdout + result.stderr
    assert events == []
    french = read_srt(tmp_path / "captions-fr.srt")
    assert [(cue.start, cue.end) for cue in french] == [
        (timedelta(seconds=1), timedelta(seconds=3)),
        (timedelta(seconds=4), timedelta(seconds=6)),
    ]
    assert "merci" in french[1].content.lower()
