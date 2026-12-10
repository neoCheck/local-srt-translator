"""Real English -> French translation with Argos Translate (``uv run pytest -m integration``).

The first run downloads the model into the model directory: ``LOCAL_SRT_TRANSLATOR_MODELS_DIR`` if set, otherwise the
per-user data directory. Each test runs the CLI in a fresh Python process, as a user would, with an audit hook that
reports every process started and every network connection opened.
"""

import os
import shutil
import subprocess
import sys
from collections.abc import Mapping
from datetime import timedelta
from pathlib import Path

import pytest

from local_srt_translator.models import default_models_dir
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


def run_cli(
    *args: str, extra_env: Mapping[str, str] | None = None
) -> tuple[subprocess.CompletedProcess[str], list[str]]:
    """Run ``local-srt-translator`` in a fresh Python process.

    Only ``LOCAL_SRT_TRANSLATOR_MODELS_DIR`` is passed on from the ``LOCAL_SRT_TRANSLATOR_*`` variables, so that,
    e.g., a ``LOCAL_SRT_TRANSLATOR_ENDPOINT`` of the developer does not switch to remote translation.

    Args:
        args: The command-line arguments.
        extra_env: Variables to add to, or replace in, the environment of the process.

    Returns:
        The finished process, and the audited events it raised.
    """
    env = {
        name: value
        for name, value in os.environ.items()
        if not name.startswith("LOCAL_SRT_TRANSLATOR_") or name == "LOCAL_SRT_TRANSLATOR_MODELS_DIR"
    }
    env["PYTHONIOENCODING"] = "utf-8"
    env.update(extra_env or {})
    result = subprocess.run(  # noqa: S603  # runs this Python interpreter with fixed code and test arguments
        [sys.executable, "-c", CHILD, *args],
        capture_output=True,
        check=False,
        encoding="utf-8",
        env=env,
        timeout=TIMEOUT,
    )
    # Native libraries (onnxruntime, CTranslate2) bypass the audit hook; only Python-level events are reported.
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


# Where the CLI and its native libraries could write per-user files or temporary files, on any OS.
USER_DIR_VARIABLES = (
    "HOME",
    "USERPROFILE",
    "APPDATA",
    "LOCALAPPDATA",
    "XDG_DATA_HOME",
    "XDG_CONFIG_HOME",
    "XDG_CACHE_HOME",
    "XDG_STATE_HOME",
    "TMPDIR",
    "TEMP",
    "TMP",
)


def test_nothing_is_written_outside_the_models_dir(tmp_path: Path) -> None:
    """Translating writes only the output file and the model directory: no per-user or temporary files elsewhere.

    The per-user and temporary directories point into an empty sandbox, which must still be empty afterwards. On
    Windows this covers what is found through these variables, not through the known-folder API or the registry.
    """
    models_dir = Path(os.environ.get("LOCAL_SRT_TRANSLATOR_MODELS_DIR") or default_models_dir())
    work = tmp_path / "work"
    work.mkdir()
    captions = work / "captions.srt"
    captions.write_text(SOURCE_SRT, encoding="utf-8")
    installing, _ = run_cli("srt", str(captions), extra_env={"LOCAL_SRT_TRANSLATOR_MODELS_DIR": str(models_dir)})
    assert installing.returncode == 0, installing.stdout + installing.stderr
    sandbox = tmp_path / "sandbox"
    sandbox_env = {name: str(sandbox / name.lower()) for name in USER_DIR_VARIABLES}
    for directory in sandbox_env.values():
        Path(directory).mkdir(parents=True)

    result, _ = run_cli(
        "srt",
        "--force",
        str(captions),
        extra_env={**sandbox_env, "LOCAL_SRT_TRANSLATOR_MODELS_DIR": str(models_dir)},
    )

    assert result.returncode == 0, result.stdout + result.stderr
    written = sorted(path.relative_to(sandbox).as_posix() for path in sandbox.rglob("*") if path.is_file())
    assert written == []
    assert sorted(path.name for path in work.iterdir()) == ["captions-fr.srt", "captions.srt"]
