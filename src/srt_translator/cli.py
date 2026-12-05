"""Command-line interface: the only module that writes to the console or sets the exit code."""

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.markup import escape

from srt_translator.errors import ConfigError, SrtTranslatorError

EXIT_FAILURE = 1
EXIT_USAGE = 2
EXIT_INTERRUPTED = 130

app = typer.Typer(
    name="srt-translator",
    help="Translate SubRip subtitles from standalone files or media containers.",
    no_args_is_help=True,
    add_completion=False,
)
err_console = Console(stderr=True)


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
        err_console.print(f"[bold red]Error:[/] {escape(str(exc))}")
        raise typer.Exit(EXIT_USAGE) from exc
    except SrtTranslatorError as exc:
        err_console.print(f"[bold red]Error:[/] {escape(str(exc))}")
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
    """List the subtitle streams of media files and whether they are supported."""
    with handle_errors():
        _not_implemented("streams", files)
