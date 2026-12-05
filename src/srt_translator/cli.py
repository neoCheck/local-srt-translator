"""Command-line interface: the only module that writes to the console or sets the exit code."""

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.markup import escape
from rich.table import Table
from rich.text import Text

from srt_translator.errors import ConfigError, SrtTranslatorError
from srt_translator.media import MediaStreams, probe_media

EXIT_FAILURE = 1
EXIT_USAGE = 2
EXIT_INTERRUPTED = 130

app = typer.Typer(
    name="srt-translator",
    help="Translate SubRip subtitles from standalone files or media containers.",
    no_args_is_help=True,
    add_completion=False,
)
console = Console()
err_console = Console(stderr=True)


def _print_error(exc: SrtTranslatorError) -> None:
    # Soft wrap: let the terminal wrap long messages so paths are never split by inserted newlines.
    err_console.print(f"[bold red]Error:[/] {escape(str(exc))}", soft_wrap=True)


@contextmanager
def handle_errors() -> Iterator[None]:
    """Report srt-translator errors on stderr and exit with the matching code.

    Configuration errors exit with 2, other srt-translator errors with 1, and Ctrl-C with 130.

    Yields:
        Nothing; the body runs inside the error handler.

    Raises:
        typer.Exit: When the body raised an error handled here.
    """
    try:
        yield
    except ConfigError as exc:
        _print_error(exc)
        raise typer.Exit(EXIT_USAGE) from exc
    except SrtTranslatorError as exc:
        _print_error(exc)
        raise typer.Exit(EXIT_FAILURE) from exc
    except KeyboardInterrupt:
        err_console.print("Interrupted.")
        raise typer.Exit(EXIT_INTERRUPTED) from None


def _not_implemented(command: str, inputs: list[Path]) -> None:
    msg = f"'{command}' is not implemented yet; {len(inputs)} input(s) not processed."
    raise SrtTranslatorError(msg)


@app.command()
def srt(
    files: Annotated[list[Path], typer.Argument(help="SRT files to translate.", show_default=False)],
) -> None:
    """Translate standalone SRT files."""
    with handle_errors():
        _not_implemented("srt", files)


@app.command()
def media(
    files: Annotated[
        list[Path], typer.Argument(help="Media files whose SubRip stream to translate.", show_default=False)
    ],
) -> None:
    """Translate the embedded SubRip subtitle stream of media files."""
    with handle_errors():
        _not_implemented("media", files)


@app.command()
def streams(
    files: Annotated[list[Path], typer.Argument(help="Media files to inspect.", show_default=False)],
) -> None:
    """List the subtitle streams of media files and whether they are supported.

    Only SubRip streams can be translated. Forced streams are only used when chosen with --subtitle-stream.
    """
    with handle_errors():
        failed = False
        for path in files:
            try:
                probed = probe_media(path)
            except SrtTranslatorError as exc:
                _print_error(exc)
                failed = True
                continue
            _print_streams(probed)
        if failed:
            raise typer.Exit(EXIT_FAILURE)


def _print_streams(probed: MediaStreams) -> None:
    if not probed.subtitles:
        console.print(Text(f"{probed.path}: no subtitle streams"), soft_wrap=True)
        return
    # The path goes on its own line: a table title would be wrapped to the table's width.
    console.print(Text(str(probed.path), style="bold"), soft_wrap=True)
    table = Table()
    for column in ("Index", "Codec", "Language", "Title", "Flags", "Supported"):
        table.add_column(column)
    for stream in probed.subtitles:
        # Text cells: titles such as "[Forced]" must not be read as Rich markup.
        table.add_row(
            Text(str(stream.index)),
            Text(stream.codec),
            Text(stream.language or "-"),
            Text(stream.title or "-"),
            Text(", ".join(stream.flags) or "-"),
            Text("yes" if stream.supported else "no"),
        )
    console.print(table)
