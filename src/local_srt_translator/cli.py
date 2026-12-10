"""Command-line interface: the only module that writes to the console or sets the exit code."""

import logging
import time
from abc import ABC, abstractmethod
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.logging import RichHandler
from rich.markup import escape
from rich.progress import (
    BarColumn,
    DownloadColumn,
    MofNCompleteColumn,
    Progress,
    ProgressColumn,
    TaskID,
    TextColumn,
    TimeRemainingColumn,
    TransferSpeedColumn,
)
from rich.table import Table
from rich.text import Text

from local_srt_translator.errors import ConfigError, LocalSrtTranslatorError
from local_srt_translator.media import MediaStreams, probe_media
from local_srt_translator.models import LanguagePair, ModelRoute, NullProgress, default_models_dir
from local_srt_translator.pipeline import (
    CueReader,
    FileResult,
    Job,
    check_clashes,
    check_overwrite,
    media_reader,
    plan_jobs,
    translate_file,
)
from local_srt_translator.srt_io import DEFAULT_ENCODING, check_encoding, read_srt
from local_srt_translator.translation import (
    DEFAULT_BATCH_SIZE,
    DEFAULT_MAX_CHARS,
    DEFAULT_READ_TIMEOUT,
    DEFAULT_RETRIES,
    LibreTranslateHttpTranslator,
    RemoteSettings,
    Translator,
    make_http_client,
    open_argos_translator,
)

EXIT_FAILURE = 1
EXIT_USAGE = 2
EXIT_INTERRUPTED = 130

app = typer.Typer(
    name="local-srt-translator",
    help="Translate SubRip subtitles from standalone files or media containers.",
    no_args_is_help=True,
    add_completion=False,
)
console = Console()
err_console = Console(stderr=True)


def _print_error(exc: LocalSrtTranslatorError) -> None:
    # Soft wrap: let the terminal wrap long messages so paths are never split by inserted newlines.
    err_console.print(f"[bold red]Error:[/] {escape(str(exc))}", soft_wrap=True)


@contextmanager
def handle_errors() -> Iterator[None]:
    """Report local-srt-translator errors on stderr and exit with the matching code.

    Configuration errors exit with 2, other local-srt-translator errors with 1, and Ctrl-C with 130.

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
    except LocalSrtTranslatorError as exc:
        _print_error(exc)
        raise typer.Exit(EXIT_FAILURE) from exc
    except KeyboardInterrupt:
        err_console.print("Interrupted.")
        raise typer.Exit(EXIT_INTERRUPTED) from None


class _BarProgress(ABC):
    """A rich progress bar on a terminal; subclasses choose the columns and what to print otherwise."""

    transient = False

    def __init__(self, output: Console) -> None:
        """Create the progress display.

        Args:
            output: Where to draw the progress.
        """
        self._console = output
        self._progress: Progress | None = None
        self._task: TaskID | None = None

    @abstractmethod
    def _columns(self) -> tuple[ProgressColumn, ...]:
        """The columns of the progress bar."""

    @abstractmethod
    def _announce(self, description: str) -> None:
        """Called instead of drawing a bar when the output is not a terminal."""

    def start(self, description: str, total: int | None) -> None:
        """Show that a task starts.

        Args:
            description: What is done.
            total: How much there is to do, or ``None`` if unknown.
        """
        if not self._console.is_terminal:
            self._announce(description)
            return
        self._progress = Progress(*self._columns(), console=self._console, transient=self.transient)
        self._task = self._progress.add_task(escape(description), total=total)
        self._progress.start()

    def advance(self, amount: int) -> None:
        """Show that more is done.

        Args:
            amount: How much more is done since the last call.
        """
        if self._progress is not None and self._task is not None:
            self._progress.advance(self._task, amount)

    def finish(self) -> None:
        """Stop showing the current task."""
        if self._progress is not None:
            self._progress.stop()
        self._progress = None
        self._task = None


class RichDownloadProgress(_BarProgress):
    """Shows model downloads as a progress bar on a terminal, or as one plain line per download otherwise."""

    def _columns(self) -> tuple[ProgressColumn, ...]:
        return (
            TextColumn("{task.description}"),
            BarColumn(),
            DownloadColumn(),
            TransferSpeedColumn(),
            TimeRemainingColumn(),
        )

    def _announce(self, description: str) -> None:
        self._console.print(Text(f"{description}..."), soft_wrap=True)


class RichCueProgress(_BarProgress):
    """Shows the translation of a file as a progress bar on a terminal, removed when done; nothing otherwise."""

    transient = True

    def _columns(self) -> tuple[ProgressColumn, ...]:
        return (
            TextColumn("{task.description}"),
            BarColumn(),
            MofNCompleteColumn(),
            TextColumn("cues"),
            TimeRemainingColumn(),
        )

    def _announce(self, description: str) -> None:
        """Print nothing: the command prints a line per file once it is translated."""


def report_route(route: ModelRoute) -> None:
    """Warn on stderr when translation pivots through another language.

    Args:
        route: The packages used to translate.
    """
    if route.pivot is not None:
        source, target = route.hops[0].source, route.hops[-1].target
        err_console.print(
            Text(
                f"Warning: no direct {source}->{target} model exists; translating through {route.pivot} ({route}). "
                "Quality may be lower."
            ),
            soft_wrap=True,
        )


DEFAULT_SOURCE_LANGUAGE = "en"
DEFAULT_TARGET_LANGUAGE = "fr"
# Loggers that are too chatty for --verbose below WARNING (argostranslate logs every text it translates).
_NOISY_LOGGERS = ("argostranslate", "httpcore", "urllib3", "filelock", "stanza")

SourceLanguageOption = Annotated[
    str,
    typer.Option(
        "--source-language",
        "-s",
        envvar="LOCAL_SRT_TRANSLATOR_SOURCE_LANGUAGE",
        help="Language of the subtitles, as an ISO 639-1 code.",
    ),
]
TargetLanguageOption = Annotated[
    str,
    typer.Option(
        "--target-language",
        "-t",
        envvar="LOCAL_SRT_TRANSLATOR_TARGET_LANGUAGE",
        help="Language to translate into, as an ISO 639-1 code.",
    ),
]
OutputOption = Annotated[
    Path | None,
    typer.Option(
        "--output",
        "-o",
        help="Output file, for a single input. Default: <stem>-<target-language>.srt next to the input.",
        dir_okay=False,
        show_default=False,
    ),
]
OutputDirOption = Annotated[
    Path | None,
    typer.Option(
        help="Existing directory to write every output to, instead of next to each input.",
        exists=True,
        file_okay=False,
        show_default=False,
    ),
]
ForceOption = Annotated[bool, typer.Option("--force", "-f", help="Replace output files that already exist.")]
EndpointOption = Annotated[
    str | None,
    typer.Option(
        envvar="LOCAL_SRT_TRANSLATOR_ENDPOINT",
        help="Base URL of a LibreTranslate-compatible service (e.g. http://localhost:5000) to translate with, "
        "instead of translating locally with Argos Translate.",
        show_default=False,
    ),
]
ApiKeyOption = Annotated[
    str | None,
    typer.Option(envvar="LOCAL_SRT_TRANSLATOR_API_KEY", help="API key for the --endpoint service.", show_default=False),
]
TimeoutOption = Annotated[
    float,
    typer.Option(
        envvar="LOCAL_SRT_TRANSLATOR_TIMEOUT",
        help="Seconds to wait for each --endpoint response (connecting times out after 10 s).",
        min=0.1,
    ),
]
RetriesOption = Annotated[
    int,
    typer.Option(
        envvar="LOCAL_SRT_TRANSLATOR_RETRIES",
        help="How many times to retry an --endpoint request after a timeout, connection error, HTTP 429 or 5xx.",
        min=0,
    ),
]
BatchSizeOption = Annotated[
    int, typer.Option(envvar="LOCAL_SRT_TRANSLATOR_BATCH_SIZE", help="Cues per translation batch.", min=1)
]
MaxCharsOption = Annotated[
    int,
    typer.Option(envvar="LOCAL_SRT_TRANSLATOR_MAX_CHARS", help="Maximum characters per --endpoint request.", min=1),
]
ModelsDirOption = Annotated[
    Path | None,
    typer.Option(
        envvar="LOCAL_SRT_TRANSLATOR_MODELS_DIR",
        help="Directory for the translation models downloaded on first use. Defaults to the per-user data directory.",
        file_okay=False,
        show_default=False,
    ),
]
QuietOption = Annotated[bool, typer.Option("--quiet", "-q", help="Print nothing but errors.")]
VerboseOption = Annotated[bool, typer.Option("--verbose", "-v", help="Print debug messages on stderr.")]


@dataclass(frozen=True, slots=True)
class _RunOptions:
    """The options shared by the srt and media commands."""

    source_language: str
    target_language: str
    output: Path | None
    output_dir: Path | None
    force: bool
    endpoint: str | None
    api_key: str | None = field(repr=False)
    timeout: float
    retries: int
    batch_size: int
    max_chars: int
    models_dir: Path | None
    quiet: bool
    verbose: bool


def _language_pair(source: str, target: str) -> LanguagePair:
    pair = LanguagePair(source.strip().lower(), target.strip().lower())
    if not pair.source or not pair.target:
        msg = "The source and target languages cannot be empty."
        raise ConfigError(msg)
    return pair


class _DropChattyRecords(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        chatty = any(record.name == name or record.name.startswith(f"{name}.") for name in _NOISY_LOGGERS)
        return record.levelno >= logging.WARNING or not chatty


@contextmanager
def _logging(*, verbose: bool, quiet: bool) -> Iterator[None]:
    """Show debug messages on stderr with --verbose, and hide library warnings with --quiet, for the duration."""
    root = logging.getLogger()
    saved_level = root.level
    handler = RichHandler(console=err_console, show_path=False)
    if verbose:
        handler.addFilter(_DropChattyRecords())
        root.setLevel(logging.DEBUG)
    else:
        # Replaces logging's last-resort handler, which would print library warnings.
        handler.setLevel(logging.ERROR if quiet else logging.WARNING)
    root.addHandler(handler)
    try:
        yield
    finally:
        root.removeHandler(handler)
        root.setLevel(saved_level)


def _run(
    files: list[Path], options: _RunOptions, reader: Callable[[LanguagePair], CueReader], *, keep_source: bool = False
) -> None:
    """Translate each file independently, report each result, and exit with 1 if any file failed.

    Options are checked, and output conflicts detected, before any model is loaded or file translated.
    """
    if options.quiet and options.verbose:
        msg = "--quiet and --verbose cannot be used together."
        raise ConfigError(msg)
    with _logging(verbose=options.verbose, quiet=options.quiet):
        pair = _language_pair(options.source_language, options.target_language)
        remote = None
        if options.endpoint:
            remote = RemoteSettings(
                options.endpoint,
                pair,
                api_key=options.api_key,
                batch_size=options.batch_size,
                max_chars=options.max_chars,
                retries=options.retries,
            )
        jobs = plan_jobs(
            files,
            target_language=pair.target,
            output=options.output,
            output_dir=options.output_dir,
            source_language=pair.source if keep_source else None,
        )
        check_clashes(jobs)
        pending = _writable_jobs(jobs, force=options.force)
        started = time.monotonic()
        results: list[FileResult] = []
        failures = len(jobs) - len(pending)
        if pending:
            results = _translate_jobs(pending, pair, remote, reader(pair), options)
            failures += len(pending) - len(results)
        if not options.quiet:
            _print_summary(results, failures, time.monotonic() - started)
    if failures:
        raise typer.Exit(EXIT_FAILURE)


def _writable_jobs(jobs: list[Job], *, force: bool) -> list[Job]:
    """Return the jobs whose outputs may be written, reporting the others."""
    writable: list[Job] = []
    for job in jobs:
        try:
            check_overwrite(job, force=force)
        except LocalSrtTranslatorError as exc:
            _print_error(exc)
        else:
            writable.append(job)
    return writable


def _translate_jobs(
    jobs: list[Job], pair: LanguagePair, remote: RemoteSettings | None, read: CueReader, options: _RunOptions
) -> list[FileResult]:
    """Translate each job, reporting each result or failure; return the results of the jobs that succeeded."""
    results: list[FileResult] = []
    with make_http_client(options.timeout) as client:
        translator: Translator
        if remote is not None:
            translator = LibreTranslateHttpTranslator(remote, client=client)
        else:
            argos = open_argos_translator(
                pair,
                models_dir=options.models_dir or default_models_dir(),
                client=client,
                progress=NullProgress() if options.quiet else RichDownloadProgress(console),
            )
            if not options.quiet:
                report_route(argos.route)
            translator = argos
        progress = NullProgress() if options.quiet else RichCueProgress(console)
        for job in jobs:
            try:
                result = translate_file(job, translator, read=read, batch_size=options.batch_size, progress=progress)
            except LocalSrtTranslatorError as exc:
                _print_error(exc)
                continue
            results.append(result)
            if not options.quiet:
                _report_file(result)
    return results


def _plural(count: int, word: str) -> str:
    return f"{count} {word}{'' if count == 1 else 's'}"


def _report_file(result: FileResult) -> None:
    job = result.job
    line = f"{job.source} -> {job.output} ({_plural(result.cues, 'cue')})"
    if job.source_copy is not None:
        line += f"; source cues in {job.source_copy}"
    console.print(Text(line), soft_wrap=True)
    if result.lost_formatting:
        lost = _plural(result.lost_formatting, "cue")
        err_console.print(Text(f"Warning: {job.source}: {lost} lost inner formatting."), soft_wrap=True)


def _format_duration(seconds: float) -> str:
    minutes, rest = divmod(round(seconds, 1), 60)
    return f"{int(minutes)} min {rest:.0f} s" if minutes else f"{rest:.1f} s"


def _print_summary(results: list[FileResult], failures: int, seconds: float) -> None:
    total = len(results) + failures
    files = _plural(total, "file") if not failures else f"{len(results)} of {_plural(total, 'file')}"
    cues = _plural(sum(result.cues for result in results), "cue")
    line = f"Translated {files} ({cues}) in {_format_duration(seconds)}"
    console.print(Text(line + (f"; {failures} failed." if failures else ".")), soft_wrap=True)


@app.command()
def srt(  # noqa: PLR0913, PLR0917  # Typer maps each command-line option to a parameter
    files: Annotated[list[Path], typer.Argument(help="SRT files to translate.", show_default=False)],
    source_language: SourceLanguageOption = DEFAULT_SOURCE_LANGUAGE,
    target_language: TargetLanguageOption = DEFAULT_TARGET_LANGUAGE,
    encoding: Annotated[
        str,
        typer.Option(
            "--encoding",
            "-e",
            envvar="LOCAL_SRT_TRANSLATOR_ENCODING",
            help="Text encoding of the input files, e.g. cp1252. A UTF-8 byte order mark is always accepted.",
        ),
    ] = DEFAULT_ENCODING,
    output: OutputOption = None,
    output_dir: OutputDirOption = None,
    force: ForceOption = False,
    endpoint: EndpointOption = None,
    api_key: ApiKeyOption = None,
    timeout: TimeoutOption = DEFAULT_READ_TIMEOUT,
    retries: RetriesOption = DEFAULT_RETRIES,
    batch_size: BatchSizeOption = DEFAULT_BATCH_SIZE,
    max_chars: MaxCharsOption = DEFAULT_MAX_CHARS,
    models_dir: ModelsDirOption = None,
    quiet: QuietOption = False,
    verbose: VerboseOption = False,
) -> None:
    """Translate standalone SRT files.

    Each file is translated into <stem>-<target-language>.srt next to it. Existing files are only replaced with --force.

    Translation runs locally with Argos Translate; the models are downloaded once, on first use.
    """
    with handle_errors():
        codec = check_encoding(encoding)
        options = _RunOptions(
            source_language,
            target_language,
            output,
            output_dir,
            force,
            endpoint,
            api_key,
            timeout,
            retries,
            batch_size,
            max_chars,
            models_dir,
            quiet,
            verbose,
        )
        _run(files, options, lambda _pair: lambda path: read_srt(path, codec))


@app.command()
def media(  # noqa: PLR0913, PLR0917  # Typer maps each command-line option to a parameter
    files: Annotated[
        list[Path], typer.Argument(help="Media files whose SubRip stream to translate.", show_default=False)
    ],
    source_language: SourceLanguageOption = DEFAULT_SOURCE_LANGUAGE,
    target_language: TargetLanguageOption = DEFAULT_TARGET_LANGUAGE,
    subtitle_stream: Annotated[
        int | None,
        typer.Option(
            help="Container stream index of the subtitle stream to translate, as listed by the streams command "
            "(the only way to choose a forced stream).",
            min=0,
            show_default=False,
        ),
    ] = None,
    keep_source: Annotated[
        bool,
        typer.Option(
            "--keep-source", help="Also write the extracted cues, untranslated, to <stem>-<source-language>.srt."
        ),
    ] = False,
    output: OutputOption = None,
    output_dir: OutputDirOption = None,
    force: ForceOption = False,
    endpoint: EndpointOption = None,
    api_key: ApiKeyOption = None,
    timeout: TimeoutOption = DEFAULT_READ_TIMEOUT,
    retries: RetriesOption = DEFAULT_RETRIES,
    batch_size: BatchSizeOption = DEFAULT_BATCH_SIZE,
    max_chars: MaxCharsOption = DEFAULT_MAX_CHARS,
    models_dir: ModelsDirOption = None,
    quiet: QuietOption = False,
    verbose: VerboseOption = False,
) -> None:
    """Translate the embedded SubRip subtitle stream of media files.

    Each file is translated into <stem>-<target-language>.srt next to it. Existing files are only replaced with --force.

    Subtitles are read in-process, without FFmpeg. Translation runs locally with Argos Translate; the models are
    downloaded once, on first use.
    """
    with handle_errors():
        options = _RunOptions(
            source_language,
            target_language,
            output,
            output_dir,
            force,
            endpoint,
            api_key,
            timeout,
            retries,
            batch_size,
            max_chars,
            models_dir,
            quiet,
            verbose,
        )
        _run(
            files,
            options,
            lambda pair: media_reader(source_language=pair.source, stream_index=subtitle_stream),
            keep_source=keep_source,
        )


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
            except LocalSrtTranslatorError as exc:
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
