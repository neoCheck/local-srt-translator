"""Tests for the command-line interface."""

import io
import runpy
import sys
from pathlib import Path

import pytest
import typer
from rich.console import Console
from typer.testing import CliRunner

from srt_translator import cli
from srt_translator.errors import ConfigError, OutputError
from srt_translator.media import MediaStreams, SubtitleStreamInfo
from srt_translator.models import LanguagePair, ModelRoute

runner = CliRunner()

COMMANDS = ("srt", "media", "streams")
STUB_COMMANDS = ("srt", "media")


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


@pytest.mark.parametrize("command", STUB_COMMANDS)
def test_command_stub_reports_not_implemented(command: str, tmp_path: Path) -> None:
    """Until implemented, each command fails with a message on stderr and exit code 1."""
    result = runner.invoke(cli.app, [command, str(tmp_path / "a"), str(tmp_path / "b")])

    assert result.exit_code == cli.EXIT_FAILURE
    assert "not implemented yet" in result.stderr
    assert "2 input(s)" in result.stderr
    assert not result.stdout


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
