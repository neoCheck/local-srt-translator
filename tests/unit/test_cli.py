"""Tests for the command-line interface."""

import runpy
import sys
from pathlib import Path

import pytest
import typer
from typer.testing import CliRunner

from srt_translator import cli
from srt_translator.errors import ConfigError, OutputError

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


@pytest.mark.parametrize("command", COMMANDS)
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
