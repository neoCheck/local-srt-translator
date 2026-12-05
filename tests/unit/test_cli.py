"""Tests for the command-line interface."""

import io
import json
import logging
import re
import runpy
import sys
from collections.abc import Sequence
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
import typer
from rich.console import Console
from typer.testing import CliRunner

from srt_translator import cli
from srt_translator.errors import ConfigError, OutputError
from srt_translator.media import MediaStreams, SubtitleStreamInfo
from srt_translator.models import DownloadProgress, LanguagePair, ModelRoute, find_route
from srt_translator.translation import DEFAULT_READ_TIMEOUT, ArgosTranslator
from tests.conftest import FIXTURES_DIR
from tests.unit.argos_fakes import FakeLibrary

runner = CliRunner()

COMMANDS = ("srt", "media", "streams")


def test_help_lists_commands() -> None:
    """``--help`` succeeds and lists every subcommand."""
    result = runner.invoke(cli.app, ["--help"])

    assert result.exit_code == 0
    for command in COMMANDS:
        assert command in result.stdout


def test_no_arguments_shows_help() -> None:
    """Running without a command prints the usage instead of doing anything."""
    result = runner.invoke(cli.app, [])

    assert result.exit_code == cli.EXIT_USAGE
    assert "Usage" in result.output


@pytest.mark.parametrize("command", COMMANDS)
def test_command_requires_files(command: str) -> None:
    """Each command rejects a call without input files as a usage error."""
    result = runner.invoke(cli.app, [command])

    assert result.exit_code == cli.EXIT_USAGE


@pytest.mark.parametrize(
    ("error", "exit_code"),
    [
        (ConfigError("bad option"), cli.EXIT_USAGE),
        (OutputError("cannot write"), cli.EXIT_FAILURE),
        (KeyboardInterrupt(), cli.EXIT_INTERRUPTED),
    ],
)
def test_handle_errors_maps_exit_codes(error: BaseException, exit_code: int) -> None:
    """Handled exceptions become ``typer.Exit`` with the agreed exit code."""
    with pytest.raises(typer.Exit) as excinfo, cli.handle_errors():
        raise error

    assert excinfo.value.exit_code == exit_code


def test_handle_errors_does_not_interpret_markup(capsys: pytest.CaptureFixture[str]) -> None:
    """Error messages are printed literally, even if they look like Rich markup."""
    message = "[bold]x[/bold]"
    with pytest.raises(typer.Exit), cli.handle_errors():
        raise OutputError(message)

    assert message in capsys.readouterr().err


def test_handle_errors_lets_other_exceptions_through() -> None:
    """Unexpected exceptions are not swallowed."""
    message = "boom"
    with pytest.raises(ValueError, match=message), cli.handle_errors():
        raise ValueError(message)


def test_python_dash_m_runs_cli(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """``python -m srt_translator --help`` runs the packaged CLI."""
    monkeypatch.setattr(sys, "argv", ["srt-translator", "--help"])

    with pytest.raises(SystemExit) as excinfo:
        runpy.run_module("srt_translator", run_name="__main__")

    assert excinfo.value.code == 0
    assert "srt-translator" in capsys.readouterr().out


@pytest.fixture
def wide_console(monkeypatch: pytest.MonkeyPatch) -> None:
    """Render stdout wide, with Unicode box characters on every OS, so rows can be parsed."""
    monkeypatch.setattr(cli, "console", Console(width=200, legacy_windows=False))


@pytest.mark.usefixtures("wide_console")
def test_streams_lists_subtitle_streams(fixtures_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """``streams`` prints one row per subtitle stream with its metadata, flags and support status."""
    monkeypatch.chdir(fixtures_dir)

    result = runner.invoke(cli.app, ["streams", "multi_subrip.mkv", "unsupported.mkv"])

    assert result.exit_code == 0, result.output
    rows = [[cell.strip() for cell in line.split("│")[1:-1]] for line in result.stdout.splitlines() if "│" in line]
    assert rows == [
        ["1", "subrip", "eng", "English", "-", "yes"],
        ["2", "subrip", "eng", "English SDH", "SDH", "yes"],
        ["3", "subrip", "fre", "Français", "-", "yes"],
        ["4", "subrip", "eng", "Signs", "forced", "yes"],
        ["5", "subrip", "-", "-", "-", "yes"],
        ["0", "ass", "eng", "Styled", "-", "no"],
        ["1", "dvd_subtitle", "eng", "Bitmap", "-", "no"],
        ["2", "webvtt", "fre", "-", "-", "no"],
        ["3", "unknown", "eng", "-", "-", "no"],
    ]
    assert result.stdout.index("multi_subrip.mkv") < result.stdout.index("unsupported.mkv")
    assert not result.stderr


@pytest.mark.usefixtures("wide_console")
def test_streams_reports_files_without_subtitles(fixtures_dir: Path) -> None:
    """A media file without subtitle streams is reported, and is not an error."""
    result = runner.invoke(cli.app, ["streams", str(fixtures_dir / "no_subtitles.mkv")])

    assert result.exit_code == 0
    assert "no_subtitles.mkv: no subtitle streams" in result.stdout


@pytest.mark.usefixtures("wide_console")
def test_streams_continues_after_a_failing_file(fixtures_dir: Path, tmp_path: Path) -> None:
    """Every file is listed even if an earlier one fails, and the exit code reports the failure."""
    missing = tmp_path / "missing.mkv"

    result = runner.invoke(cli.app, ["streams", str(missing), str(fixtures_dir / "single_subrip.mkv")])

    assert result.exit_code == cli.EXIT_FAILURE
    assert f"Error: {missing}: cannot open file" in result.stderr
    assert "single_subrip.mkv" in result.stdout
    assert "English" in result.stdout


@pytest.mark.usefixtures("wide_console")
def test_streams_prints_metadata_literally(monkeypatch: pytest.MonkeyPatch) -> None:
    """Paths and titles that look like Rich markup are printed as they are."""
    probed = MediaStreams(
        Path("[red]movie[/red].mkv"), ("subtitle",), (SubtitleStreamInfo(0, "subrip", title="[Forced]"),)
    )
    monkeypatch.setattr(cli, "probe_media", lambda _path: probed)

    result = runner.invoke(cli.app, ["streams", "movie.mkv"])

    assert "[red]movie[/red].mkv" in result.stdout
    assert "[Forced]" in result.stdout


def test_long_error_messages_are_not_wrapped(capsys: pytest.CaptureFixture[str]) -> None:
    """Errors are soft-wrapped, so long paths stay on one line for copy and paste."""
    message = "x" * 300
    with pytest.raises(typer.Exit), cli.handle_errors():
        raise OutputError(message)

    assert message in capsys.readouterr().err


def test_download_progress_prints_plain_lines_without_a_terminal() -> None:
    """When output is not a terminal, each download is announced on one line, without a progress bar."""
    output = io.StringIO()
    progress = cli.RichDownloadProgress(Console(file=output, force_terminal=False, width=200))

    progress.start("Downloading the [en->fr] translation model", 1000)
    progress.advance(1000)
    progress.finish()

    assert output.getvalue() == "Downloading the [en->fr] translation model...\n"


def test_download_progress_draws_a_bar_on_a_terminal() -> None:
    """On a terminal, the download is shown as a progress bar with its size, and stops when finished."""
    output = io.StringIO()
    progress = cli.RichDownloadProgress(Console(file=output, force_terminal=True, width=120, legacy_windows=False))

    progress.start("Downloading the [en->fr] translation model", 2_000_000)
    progress.advance(2_000_000)
    progress.finish()
    progress.advance(1)
    progress.finish()

    text = output.getvalue()
    assert "Downloading the [en->fr] translation model" in text
    assert "2.0/2.0 MB" in text


@pytest.mark.parametrize(
    ("route", "warning"),
    [
        (ModelRoute((LanguagePair("en", "fr"),)), ""),
        (
            ModelRoute((LanguagePair("de", "en"), LanguagePair("en", "fr"))),
            "Warning: no direct de->fr model exists; translating through en (de->en->fr). Quality may be lower.\n",
        ),
    ],
)
def test_report_route_warns_about_pivots(
    route: ModelRoute, warning: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Pivoting through English is reported on stderr; a direct route prints nothing."""
    monkeypatch.setattr(cli, "err_console", Console(stderr=True, width=80, legacy_windows=False))

    cli.report_route(route)

    captured = capsys.readouterr()
    assert (captured.out, captured.err) == ("", warning)


# srt and media commands

EN_FR = LanguagePair("en", "fr")
DE_EN = LanguagePair("de", "en")
FR_DE = LanguagePair("fr", "de")
SRT_DATA = b"1\n00:00:01,000 --> 00:00:02,000\nHello\n\n2\n00:00:03,000 --> 00:00:04,000\nBye\n"
ENDPOINT = "https://translate.test"
API_KEY = "s3cret-key"
# The texts sent for the English stream of multi_subrip.mkv (scripts/make_fixtures.py), after the text rules.
ENGLISH_TEXTS = [
    "Hello, world.",
    "This subtitle has two lines.",
    "Who's there?",
    "It's me.",
    "Somewhere far away.",
    "Over here!",
    "Upstairs, now.",
]


class FakeArgos:
    """Replaces ``open_argos_translator``: records its calls and translates with a :class:`FakeLibrary`."""

    def __init__(self, installed: set[LanguagePair], sbd_dir: Path) -> None:
        """Create the fake with the pairs it can translate."""
        self.library = FakeLibrary(installed, sbd_dir=sbd_dir)
        self.calls: list[tuple[LanguagePair, Path, DownloadProgress | None]] = []

    def __call__(
        self, pair: LanguagePair, *, models_dir: Path, client: httpx.Client, progress: DownloadProgress | None = None
    ) -> ArgosTranslator:
        """Return a translator for ``pair``, or fail like ``ensure_models`` for an unsupported pair."""
        assert isinstance(client, httpx.Client)
        self.calls.append((pair, models_dir, progress))
        route = find_route(pair, self.library.installed)
        if route is None:
            msg = f"No package translates {pair}."
            raise ConfigError(msg)
        return ArgosTranslator(route, self.library)


@pytest.fixture
def fake_argos(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> FakeArgos:
    """Local translation with fake packages for en->fr, de->en and fr->de, and a default models dir in tmp_path."""
    fake = FakeArgos({EN_FR, DE_EN, FR_DE}, tmp_path / "sbd")
    monkeypatch.setattr(cli, "open_argos_translator", fake)
    monkeypatch.setattr(cli, "default_models_dir", lambda: tmp_path / "default-models")
    return fake


@pytest.fixture
def inputs(tmp_path: Path) -> Path:
    """A directory with ``a.srt``, ``b.srt`` and ``movie.mkv`` (a copy of ``multi_subrip.mkv``)."""
    directory = tmp_path / "inputs"
    directory.mkdir()
    (directory / "a.srt").write_bytes(SRT_DATA)
    (directory / "b.srt").write_bytes(SRT_DATA.replace(b"Hello", b"Hi"))
    (directory / "movie.mkv").write_bytes((FIXTURES_DIR / "multi_subrip.mkv").read_bytes())
    return directory


def test_srt_translates_each_file_locally(fake_argos: FakeArgos, inputs: Path, tmp_path: Path) -> None:
    """Each SRT file is translated en->fr into ``<stem>-fr.srt`` next to it, with models in the default directory."""
    result = runner.invoke(cli.app, ["srt", str(inputs / "a.srt"), str(inputs / "b.srt")])

    assert result.exit_code == 0, result.output
    assert (inputs / "a-fr.srt").read_bytes() == (
        b"1\n00:00:01,000 --> 00:00:02,000\nfr(Hello)\n\n2\n00:00:03,000 --> 00:00:04,000\nfr(Bye)\n\n"
    )
    assert b"fr(Hi)" in (inputs / "b-fr.srt").read_bytes()
    assert f"{inputs / 'a.srt'} -> {inputs / 'a-fr.srt'}" in result.stdout
    assert f"{inputs / 'b.srt'} -> {inputs / 'b-fr.srt'}" in result.stdout
    [(pair, models_dir, progress)] = fake_argos.calls
    assert (pair, models_dir) == (EN_FR, tmp_path / "default-models")
    assert isinstance(progress, cli.RichDownloadProgress)


def test_srt_continues_after_a_failing_file(fake_argos: FakeArgos, inputs: Path) -> None:
    """A failing file is reported on stderr, the other files are still translated, and the exit code is 1."""
    result = runner.invoke(cli.app, ["srt", str(inputs / "missing.srt"), str(inputs / "a.srt")])

    assert result.exit_code == cli.EXIT_FAILURE
    assert "missing.srt: cannot read file" in result.stderr
    assert (inputs / "a-fr.srt").is_file()
    assert len(fake_argos.calls) == 1


def test_srt_options(fake_argos: FakeArgos, inputs: Path, tmp_path: Path) -> None:
    """Languages are case-insensitive, and ``--models-dir`` replaces the default directory."""
    models = tmp_path / "models"

    result = runner.invoke(
        cli.app, ["srt", "-s", "FR", "--target-language", " de ", "--models-dir", str(models), str(inputs / "a.srt")]
    )

    assert result.exit_code == 0, result.output
    assert b"de(Hello)" in (inputs / "a-de.srt").read_bytes()
    assert [call[:2] for call in fake_argos.calls] == [(FR_DE, models)]


def test_srt_reads_options_from_the_environment(fake_argos: FakeArgos, inputs: Path, tmp_path: Path) -> None:
    """``SRT_TRANSLATOR_*`` variables set the options, and command-line options take precedence."""
    models = tmp_path / "models"
    env = {
        "SRT_TRANSLATOR_SOURCE_LANGUAGE": "de",
        "SRT_TRANSLATOR_TARGET_LANGUAGE": "fr",
        "SRT_TRANSLATOR_MODELS_DIR": str(models),
    }

    result = runner.invoke(cli.app, ["srt", "-t", "en", str(inputs / "a.srt")], env=env)

    assert result.exit_code == 0, result.output
    assert [call[:2] for call in fake_argos.calls] == [(DE_EN, models)]
    assert (inputs / "a-en.srt").is_file()


@pytest.mark.usefixtures("fake_argos")
def test_srt_warns_about_pivots(inputs: Path) -> None:
    """Pivoting through English is announced on stderr before translating."""
    result = runner.invoke(cli.app, ["srt", "-s", "de", str(inputs / "a.srt")])

    assert result.exit_code == 0, result.output
    assert "translating through en (de->en->fr)" in result.stderr
    assert b"fr(en(Hello))" in (inputs / "a-fr.srt").read_bytes()


@pytest.mark.parametrize(
    ("options", "message"),
    [
        (["-t", " "], "The source and target languages cannot be empty."),
        (["-s", "ja"], "No package translates ja->fr."),
        (["-s", "fr", "-t", "fr", "--endpoint", ENDPOINT], "The source and target languages are the same (fr)."),
        (["--endpoint", "ftp://translate.test"], "must be an http:// or https:// URL"),
    ],
)
@pytest.mark.usefixtures("fake_argos")
def test_configuration_errors_exit_with_2_before_reading_files(options: list[str], message: str, inputs: Path) -> None:
    """Invalid languages or endpoints are usage errors, reported before any file is read or written."""
    result = runner.invoke(cli.app, ["srt", *options, str(inputs / "a.srt")])

    assert result.exit_code == cli.EXIT_USAGE
    assert message in result.stderr
    assert sorted(path.name for path in inputs.iterdir()) == ["a.srt", "b.srt", "movie.mkv"]


def test_media_translates_the_stream_in_the_source_language(fake_argos: FakeArgos, inputs: Path) -> None:
    """The subtitle stream matching the source language is extracted and translated next to the media file."""
    result = runner.invoke(cli.app, ["media", "-s", "fr", "-t", "de", str(inputs / "movie.mkv")])

    assert result.exit_code == 0, result.output
    assert (inputs / "movie-de.srt").read_bytes() == b"1\n00:00:01,000 --> 00:00:03,000\nde(Bonjour tout le monde.)\n\n"
    assert f"{inputs / 'movie.mkv'} -> {inputs / 'movie-de.srt'}" in result.stdout
    assert [call[0] for call in fake_argos.calls] == [FR_DE]


@pytest.mark.usefixtures("fake_argos")
def test_media_subtitle_stream_selects_a_forced_stream(inputs: Path) -> None:
    """``--subtitle-stream`` picks the stream by container index, including a forced one."""
    result = runner.invoke(cli.app, ["media", "--subtitle-stream", "4", str(inputs / "movie.mkv")])

    assert result.exit_code == 0, result.output
    assert (inputs / "movie-fr.srt").read_bytes() == b"1\n00:00:05,000 --> 00:00:07,000\nfr(Sign: EXIT)\n\n"


@pytest.mark.usefixtures("fake_argos")
def test_media_rejects_a_negative_subtitle_stream(inputs: Path) -> None:
    """Stream indexes start at 0."""
    result = runner.invoke(cli.app, ["media", "--subtitle-stream", "-1", str(inputs / "movie.mkv")])

    assert result.exit_code == cli.EXIT_USAGE


@pytest.mark.usefixtures("fake_argos")
def test_media_continues_after_a_file_without_a_suitable_stream(inputs: Path) -> None:
    """A file with no usable stream is reported, the other files are translated, and the exit code is 1."""
    unsupported = inputs / "styled.mkv"
    unsupported.write_bytes((FIXTURES_DIR / "unsupported.mkv").read_bytes())

    result = runner.invoke(cli.app, ["media", str(unsupported), str(inputs / "movie.mkv")])

    assert result.exit_code == cli.EXIT_FAILURE
    assert "styled.mkv" in result.stderr
    assert not (inputs / "styled-fr.srt").exists()
    assert (inputs / "movie-fr.srt").is_file()


class FakeService:
    """A LibreTranslate-compatible service that upper-cases texts and records the request bodies."""

    def __init__(self) -> None:
        """Create the service."""
        self.requests: list[tuple[str, dict[str, object]]] = []
        self.timeouts: list[float] = []

    def client(self, read_timeout: float) -> httpx.Client:
        """Replaces ``make_http_client``: a client talking to this service."""
        self.timeouts.append(read_timeout)
        return httpx.Client(transport=httpx.MockTransport(self.handle))

    def handle(self, request: httpx.Request) -> httpx.Response:
        """Answer ``POST /translate``."""
        body = json.loads(request.content)
        self.requests.append((str(request.url), body))
        return httpx.Response(200, json={"translatedText": [text.upper() for text in body["q"]]})


@pytest.fixture
def service(monkeypatch: pytest.MonkeyPatch) -> FakeService:
    """Route the CLI's HTTP client to a :class:`FakeService`."""
    fake = FakeService()
    monkeypatch.setattr(cli, "make_http_client", fake.client)
    return fake


@pytest.mark.parametrize("command", ["srt", "media"])
def test_endpoint_translates_remotely(
    command: str, service: FakeService, fake_argos: FakeArgos, inputs: Path, tmp_path: Path
) -> None:
    """With ``--endpoint``, cues go to ``<endpoint>/translate`` with the API key, and Argos is not used."""
    name = "a.srt" if command == "srt" else "movie.mkv"
    env = {"SRT_TRANSLATOR_API_KEY": API_KEY, "SRT_TRANSLATOR_MODELS_DIR": str(tmp_path / "unused")}

    result = runner.invoke(cli.app, [command, "--endpoint", ENDPOINT, str(inputs / name)], env=env)

    assert result.exit_code == 0, result.output
    [(url, body)] = service.requests
    assert url == f"{ENDPOINT}/translate"
    assert body["source"] == "en"
    assert body["target"] == "fr"
    assert body["api_key"] == API_KEY
    assert body["q"] == (["Hello", "Bye"] if command == "srt" else ENGLISH_TEXTS)
    assert service.timeouts == [DEFAULT_READ_TIMEOUT]
    assert API_KEY not in result.output
    assert fake_argos.calls == []
    assert not (tmp_path / "unused").exists()


AUDITED_EVENTS = frozenset(
    {
        "os.exec",
        "os.fork",
        "os.posix_spawn",
        "os.spawn",
        "os.startfile",
        "os.system",
        "socket.connect",
        "socket.getaddrinfo",
        "subprocess.Popen",
    }
)
_audit_log: list[str] | None = None


def _audit(event: str, _args: tuple[object, ...]) -> None:
    if _audit_log is not None and event in AUDITED_EVENTS:
        _audit_log.append(event)


sys.addaudithook(_audit)


@pytest.mark.usefixtures("fake_argos")
def test_commands_need_no_executables_processes_or_network(
    inputs: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With nothing on PATH, srt and media still work, and start no process and open no connection."""
    global _audit_log  # noqa: PLW0603  # the audit hook cannot be removed, so it reads a module-level switch
    empty = tmp_path / "empty"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))
    _audit_log = []
    try:
        srt_result = runner.invoke(cli.app, ["srt", str(inputs / "a.srt")])
        media_result = runner.invoke(cli.app, ["media", str(inputs / "movie.mkv")])
        events = _audit_log
    finally:
        _audit_log = None

    assert (srt_result.exit_code, media_result.exit_code) == (0, 0), srt_result.output + media_result.output
    assert events == []


# Encoding, outputs, overwriting and clashes


@pytest.mark.usefixtures("fake_argos")
def test_srt_encoding(inputs: Path) -> None:
    """``--encoding`` reads non-UTF-8 files; without it, the error suggests the option."""
    latin = inputs / "latin.srt"
    latin.write_bytes("1\n00:00:01,000 --> 00:00:02,000\nCafé\n".encode("cp1252"))

    failed = runner.invoke(cli.app, ["srt", str(latin)])
    result = runner.invoke(cli.app, ["srt", "--encoding", "cp1252", str(latin)])

    assert failed.exit_code == cli.EXIT_FAILURE
    assert "Use --encoding" in failed.stderr
    assert result.exit_code == 0, result.output
    assert "fr(Café)".encode() in (inputs / "latin-fr.srt").read_bytes()


@pytest.mark.usefixtures("fake_argos")
def test_srt_rejects_unknown_encodings(inputs: Path) -> None:
    """An unknown encoding is a usage error."""
    result = runner.invoke(cli.app, ["srt", "-e", "klingon", str(inputs / "a.srt")])

    assert result.exit_code == cli.EXIT_USAGE
    assert "Unknown encoding 'klingon'." in result.stderr


@pytest.mark.usefixtures("fake_argos")
def test_output_option_names_the_file(inputs: Path, tmp_path: Path) -> None:
    """``--output`` writes the translation of a single input to the given file."""
    output = tmp_path / "custom.srt"

    result = runner.invoke(cli.app, ["srt", "-o", str(output), str(inputs / "a.srt")])

    assert result.exit_code == 0, result.output
    assert b"fr(Hello)" in output.read_bytes()
    assert not (inputs / "a-fr.srt").exists()


@pytest.mark.usefixtures("fake_argos")
def test_output_dir_collects_outputs_and_source_copies(inputs: Path, tmp_path: Path) -> None:
    """``--output-dir`` writes every output, and ``--keep-source`` copies, into one directory."""
    out = tmp_path / "out"
    out.mkdir()

    result = runner.invoke(cli.app, ["media", "--keep-source", "--output-dir", str(out), str(inputs / "movie.mkv")])

    assert result.exit_code == 0, result.output
    assert sorted(path.name for path in out.iterdir()) == ["movie-en.srt", "movie-fr.srt"]
    assert (out / "movie-en.srt").read_bytes().startswith(b"1\n00:00:01,000 --> 00:00:03,000\nHello, world.\n")
    assert f"source cues in {out / 'movie-en.srt'}" in result.stdout


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        (["-o", "x.srt", "a.srt", "b.srt"], "--output can only be used with a single input file, not 2."),
        (["-o", "x.srt", "--output-dir", ".", "a.srt"], "--output and --output-dir cannot be used together."),
        (["-q", "-v", "a.srt"], "--quiet and --verbose cannot be used together."),
    ],
)
def test_invalid_option_combinations(
    arguments: list[str], message: str, fake_argos: FakeArgos, inputs: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Contradictory options are usage errors, reported before anything is translated."""
    monkeypatch.chdir(inputs)

    result = runner.invoke(cli.app, ["srt", *arguments])

    assert result.exit_code == cli.EXIT_USAGE
    assert message in result.stderr
    assert fake_argos.calls == []


@pytest.mark.usefixtures("fake_argos")
def test_output_dir_must_exist(inputs: Path, tmp_path: Path) -> None:
    """A missing ``--output-dir`` is a usage error."""
    result = runner.invoke(cli.app, ["srt", "--output-dir", str(tmp_path / "missing"), str(inputs / "a.srt")])

    assert result.exit_code == cli.EXIT_USAGE


def test_clashing_outputs_stop_the_run_before_translating(fake_argos: FakeArgos, inputs: Path, tmp_path: Path) -> None:
    """Inputs that map to the same output are listed, and nothing is translated, even with --force."""
    other = tmp_path / "other"
    other.mkdir()
    (other / "a.srt").write_bytes(SRT_DATA)
    out = tmp_path / "out"
    out.mkdir()

    result = runner.invoke(
        cli.app, ["srt", "--force", "--output-dir", str(out), str(inputs / "a.srt"), str(other / "a.srt")]
    )

    assert result.exit_code == cli.EXIT_FAILURE
    assert f"would all be written to {out / 'a-fr.srt'}" in result.stderr
    assert fake_argos.calls == []
    assert list(out.iterdir()) == []


def test_existing_outputs_need_force(fake_argos: FakeArgos, inputs: Path) -> None:
    """An existing output is kept and reported unless --force is given; the other files are translated."""
    existing = inputs / "a-fr.srt"
    existing.write_text("keep me")

    kept = runner.invoke(cli.app, ["srt", str(inputs / "a.srt"), str(inputs / "b.srt")])

    assert kept.exit_code == cli.EXIT_FAILURE
    assert "a-fr.srt already exists; use --force to replace" in kept.stderr
    assert existing.read_text() == "keep me"
    assert (inputs / "b-fr.srt").is_file()
    assert "Translated 1 of 2 files (2 cues)" in kept.stdout

    forced = runner.invoke(cli.app, ["srt", "--force", str(inputs / "a.srt")])

    assert forced.exit_code == 0, forced.output
    assert b"fr(Hello)" in existing.read_bytes()
    assert len(fake_argos.calls) == len(["kept", "forced"])


def test_no_model_is_loaded_when_every_output_exists(fake_argos: FakeArgos, inputs: Path) -> None:
    """If no file can be written, the translator is not even opened."""
    (inputs / "a-fr.srt").write_text("keep me")

    result = runner.invoke(cli.app, ["srt", str(inputs / "a.srt")])

    assert result.exit_code == cli.EXIT_FAILURE
    assert fake_argos.calls == []
    assert "Translated 0 of 1 file (0 cues)" in result.stdout


# Reporting: summary, warnings, --quiet and --verbose


@pytest.mark.usefixtures("fake_argos")
def test_summary_and_formatting_loss_warning(inputs: Path) -> None:
    """Each file gets a result line, cues that lost formatting a warning, and the run a summary."""
    styled = inputs / "styled.srt"
    styled.write_bytes(b"1\n00:00:01,000 --> 00:00:02,000\n<i>Some</i> words\n")

    result = runner.invoke(cli.app, ["srt", str(styled), str(inputs / "a.srt")])

    assert result.exit_code == 0, result.output
    assert f"{styled} -> {inputs / 'styled-fr.srt'} (1 cue)" in result.stdout
    assert f"Warning: {styled}: 1 cue lost inner formatting." in result.stderr
    assert re.search(r"^Translated 2 files \(3 cues\) in \d+\.\d s\.$", result.stdout, re.MULTILINE)


@pytest.mark.usefixtures("fake_argos")
def test_quiet_prints_only_errors(inputs: Path) -> None:
    """``--quiet`` hides results, warnings and the summary, but not errors."""
    styled = inputs / "styled.srt"
    styled.write_bytes(b"1\n00:00:01,000 --> 00:00:02,000\n<i>Some</i> words\n")

    result = runner.invoke(cli.app, ["srt", "-q", "-s", "de", str(styled), str(inputs / "missing.srt")])

    assert result.exit_code == cli.EXIT_FAILURE
    assert result.stdout == ""
    assert "missing.srt: cannot read file" in result.stderr
    assert "Warning" not in result.stderr
    assert (inputs / "styled-fr.srt").is_file()


class LoggingTranslator:
    """Logs like argostranslate does, then upper-cases."""

    def translate_batch(self, texts: Sequence[str]) -> list[str]:
        """Log at INFO and WARNING from an argostranslate logger, then translate."""
        logging.getLogger("argostranslate.utils").info("chatty paragraph")
        logging.getLogger("argostranslate.utils").warning("important library warning")
        return [text.upper() for text in texts]


@pytest.fixture
def logging_translator(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make local translation use a :class:`LoggingTranslator`."""
    route = ModelRoute((EN_FR,))
    translator = SimpleNamespace(route=route, translate_batch=LoggingTranslator().translate_batch)
    monkeypatch.setattr(cli, "open_argos_translator", lambda *_args, **_kwargs: translator)


@pytest.mark.usefixtures("logging_translator")
def test_verbose_shows_debug_messages_but_not_chatty_libraries(inputs: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """``--verbose`` logs our debug messages on stderr, and only warnings from chatty libraries."""
    monkeypatch.setattr(cli, "err_console", Console(stderr=True, width=500, legacy_windows=False))
    root = logging.getLogger()
    level, handlers = root.level, list(root.handlers)
    (inputs / "gaps.srt").write_bytes(SRT_DATA + b"\n3\n00:00:05,000 --> 00:00:06,000\n \n")

    result = runner.invoke(cli.app, ["media", "-v", str(inputs / "movie.mkv")])
    gaps = runner.invoke(cli.app, ["srt", "--verbose", str(inputs / "gaps.srt")])

    assert result.exit_code == 0, result.output
    assert "selected stream 1: subrip" in result.stderr
    assert "important library warning" in result.stderr
    assert "chatty paragraph" not in result.stderr
    assert "Dropped 1 empty cues" in gaps.stderr
    assert (root.level, root.handlers) == (level, handlers)


@pytest.mark.parametrize(("option", "shown"), [([], True), (["--quiet"], False)])
@pytest.mark.usefixtures("logging_translator")
def test_library_warnings_without_verbose(option: list[str], shown: bool, inputs: Path) -> None:  # noqa: FBT001  # parameter
    """Library warnings are shown normally, hidden with --quiet, and library info messages never."""
    result = runner.invoke(cli.app, ["srt", *option, str(inputs / "a.srt")])

    assert result.exit_code == 0, result.output
    assert ("important library warning" in result.stderr) is shown
    assert "chatty paragraph" not in result.stderr


def test_cue_progress_draws_a_transient_bar_on_a_terminal() -> None:
    """On a terminal, translation progress is a bar counting cues, removed when done."""
    output = io.StringIO()
    progress = cli.RichCueProgress(Console(file=output, force_terminal=True, width=120, legacy_windows=False))

    progress.start("movie.mkv", 10)
    progress.advance(10)
    progress.finish()

    assert "10/10" in output.getvalue()
    assert "cues" in output.getvalue()


def test_cue_progress_prints_nothing_without_a_terminal() -> None:
    """Without a terminal, only the per-file result line is printed (by the command)."""
    output = io.StringIO()
    progress = cli.RichCueProgress(Console(file=output, force_terminal=False))

    progress.start("movie.mkv", 10)
    progress.advance(10)
    progress.finish()

    assert output.getvalue() == ""


@pytest.mark.parametrize(
    ("seconds", "text"), [(0.04, "0.0 s"), (12.34, "12.3 s"), (59.96, "1 min 0 s"), (125, "2 min 5 s")]
)
def test_format_duration(seconds: float, text: str) -> None:
    """Durations are shown in seconds, or minutes and seconds from one minute."""
    assert cli._format_duration(seconds) == text  # noqa: SLF001  # small formatting helper


# Remote options


def test_remote_options(service: FakeService, inputs: Path) -> None:
    """``--batch-size``, ``--max-chars`` and ``--timeout`` shape the requests to the endpoint."""
    result = runner.invoke(
        cli.app,
        [
            "media",
            "--endpoint",
            ENDPOINT,
            "--batch-size",
            "3",
            "--max-chars",
            "30",
            "--timeout",
            "5",
            "--retries",
            "0",
            str(inputs / "movie.mkv"),
        ],
    )

    assert result.exit_code == 0, result.output
    batches: list[list[str]] = []
    for _url, body in service.requests:
        assert isinstance(body["q"], list)
        batches.append([str(text) for text in body["q"]])
    assert [text for batch in batches for text in batch] == ENGLISH_TEXTS
    assert [len(batch) for batch in batches] == [1, 1, 2, 2, 1]
    assert service.timeouts == [5.0]


@pytest.mark.parametrize("option", ["--batch-size", "--max-chars"])
@pytest.mark.usefixtures("fake_argos")
def test_remote_limits_must_be_positive(option: str, inputs: Path) -> None:
    """Batch limits below 1 are usage errors."""
    result = runner.invoke(cli.app, ["srt", option, "0", str(inputs / "a.srt")])

    assert result.exit_code == cli.EXIT_USAGE


def test_api_key_is_never_shown(service: FakeService, inputs: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Even with --verbose, the API key appears in no output or log line, though it is sent to the service."""
    monkeypatch.setattr(cli, "err_console", Console(stderr=True, width=500, legacy_windows=False))

    result = runner.invoke(cli.app, ["srt", "-v", "--endpoint", ENDPOINT, "--api-key", API_KEY, str(inputs / "a.srt")])

    assert result.exit_code == 0, result.output
    assert service.requests[0][1]["api_key"] == API_KEY
    assert "HTTP Request: POST https://translate.test/translate" in result.stderr
    assert API_KEY not in result.stdout
    assert API_KEY not in result.stderr
