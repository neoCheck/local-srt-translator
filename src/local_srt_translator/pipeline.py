"""Translate the cues of SRT files and media files, and write the results as SRT files.

Nothing here prints: ``cli.py`` reports progress and errors. An output file is written to a temporary file in the
destination directory and moved into place only once complete, so a failure never leaves a partial file behind.
"""

import logging
import os
import secrets
import sys
from collections import defaultdict
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from local_srt_translator.errors import (
    ConfigError,
    InputError,
    OutputClashError,
    OutputError,
    OutputLockedError,
    TranslationError,
)
from local_srt_translator.media import extract_subtitles
from local_srt_translator.srt_io import Subtitle, compose_srt, make_subtitle
from local_srt_translator.text import PreparedCue, prepare_cue
from local_srt_translator.translation import DEFAULT_BATCH_SIZE, Translator

logger = logging.getLogger(__name__)

type CueReader = Callable[[Path], Sequence[Subtitle]]


class CueProgress(Protocol):
    """Receives the progress of translating one file, in cues."""

    def start(self, description: str, total: int | None) -> None:
        """Translation of ``total`` cues starts."""
        ...

    def advance(self, amount: int) -> None:
        """``amount`` more cues are translated."""
        ...

    def finish(self) -> None:
        """Translation of the file stopped, successfully or not."""
        ...


class _NoProgress:
    def start(self, description: str, total: int | None) -> None:
        pass

    def advance(self, amount: int) -> None:
        pass

    def finish(self) -> None:
        pass


@dataclass(frozen=True, slots=True)
class Job:
    """One input file and the files it is translated into.

    Attributes:
        source: The input file.
        output: The translated SRT file.
        source_copy: Where to also write the untranslated cues (``--keep-source``), if anywhere.
    """

    source: Path
    output: Path
    source_copy: Path | None = None

    @property
    def outputs(self) -> tuple[Path, ...]:
        """Every file this job writes."""
        return (self.output,) if self.source_copy is None else (self.output, self.source_copy)


@dataclass(frozen=True, slots=True)
class TranslatedCues:
    """The translation of a file's cues.

    Attributes:
        subtitles: The translated cues, numbered from 1.
        lost_formatting: How many cues lost formatting that could not be put back.
    """

    subtitles: list[Subtitle]
    lost_formatting: int


@dataclass(frozen=True, slots=True)
class FileResult:
    """What translating one file produced.

    Attributes:
        job: The files involved.
        cues: How many cues were written.
        lost_formatting: How many cues lost formatting that could not be put back.
    """

    job: Job
    cues: int
    lost_formatting: int


def output_name(path: Path, language: str) -> str:
    """Return the name of the SRT file for ``path`` in ``language``.

    Args:
        path: The input file.
        language: A language code.

    Returns:
        ``<stem>-<language>.srt``, for example ``movie-fr.srt`` for ``movie.mkv``.
    """
    return f"{path.stem}-{language}.srt"


def plan_jobs(
    inputs: Sequence[Path],
    *,
    target_language: str,
    output: Path | None = None,
    output_dir: Path | None = None,
    source_language: str | None = None,
) -> list[Job]:
    """Decide where each input is translated to.

    By default, ``<stem>-<target_language>.srt`` goes next to each input.

    Args:
        inputs: The input files.
        target_language: The target language code.
        output: The output file, for a single input.
        output_dir: The directory for every output, instead of each input's directory.
        source_language: If given, also write the untranslated cues to ``<stem>-<source_language>.srt``, in the same
            directory as the translation.

    Returns:
        One job per input, in order.

    Raises:
        ConfigError: If ``output`` is given with several inputs, or together with ``output_dir``.
    """
    if output is not None and output_dir is not None:
        msg = "--output and --output-dir cannot be used together."
        raise ConfigError(msg)
    if output is not None and len(inputs) != 1:
        msg = f"--output can only be used with a single input file, not {len(inputs)}."
        raise ConfigError(msg)
    jobs: list[Job] = []
    for path in inputs:
        directory = output_dir if output_dir is not None else path.parent
        translated = output if output is not None else directory / output_name(path, target_language)
        copy = None if source_language is None else translated.parent / output_name(path, source_language)
        jobs.append(Job(path, translated, copy))
    return jobs


def check_clashes(jobs: Sequence[Job]) -> None:
    """Make sure no two outputs are the same file, and no output is an input.

    Args:
        jobs: Every job of the run.

    Raises:
        OutputClashError: Listing every conflict.
    """
    writers: defaultdict[str, list[Job]] = defaultdict(list)
    for job in jobs:
        for path in job.outputs:
            writers[_same_file_key(path)].append(job)
    inputs = {_same_file_key(job.source): job.source for job in jobs}
    conflicts: list[str] = []
    for key, writing in writers.items():
        path = next(path for path in writing[0].outputs if _same_file_key(path) == key)
        if key in inputs:
            conflicts.append(f"{path} would overwrite the input {inputs[key]}")
        if len(writing) > 1:
            sources = ", ".join(str(job.source) for job in writing)
            conflicts.append(f"{sources} would all be written to {path}")
    if conflicts:
        msg = "Output conflicts, nothing was translated:\n  " + "\n  ".join(conflicts)
        raise OutputClashError(msg)


def check_overwrite(job: Job, *, force: bool) -> None:
    """Refuse to replace existing files unless ``force`` is set.

    Args:
        job: The job about to run.
        force: Whether existing outputs may be replaced.

    Raises:
        OutputError: If an output already exists and ``force`` is not set.
    """
    if force:
        return
    existing = [path for path in job.outputs if path.exists()]
    if existing:
        names = " and ".join(str(path) for path in existing)
        verb = "exists" if len(existing) == 1 else "exist"
        msg = f"{job.source}: {names} already {verb}; use --force to replace"
        raise OutputError(msg)


def drop_empty(subtitles: Sequence[Subtitle]) -> list[Subtitle]:
    """Drop cues with no text (they cannot be written to an SRT file) and renumber the others from 1.

    Args:
        subtitles: The cues.

    Returns:
        The non-empty cues.
    """
    kept = [
        make_subtitle(number, subtitle.start, subtitle.end, subtitle.content)
        for number, subtitle in enumerate((s for s in subtitles if s.content.strip()), 1)
    ]
    if len(kept) < len(subtitles):
        logger.debug("Dropped %d empty cues", len(subtitles) - len(kept))
    return kept


def translate_subtitles(
    subtitles: Sequence[Subtitle],
    translator: Translator,
    *,
    batch_size: int = DEFAULT_BATCH_SIZE,
    progress: CueProgress | None = None,
    description: str = "Translating",
) -> TranslatedCues:
    """Translate the text of each cue, keeping its timing.

    The cue text rules of :mod:`local_srt_translator.text` apply. Empty cues are dropped and the others renumbered from
    1. Cues are sent to the translator ``batch_size`` at a time.

    Args:
        subtitles: The cues to translate.
        translator: Translates the cue texts.
        batch_size: How many cues to translate per call to the translator.
        progress: Receives the progress, in cues.
        description: Shown with the progress.

    Returns:
        The translated cues, and how many lost formatting.

    Raises:
        ConfigError: If ``batch_size`` is smaller than 1.
        TranslationError: If the translator fails, or returns a wrong number of translations or an empty one.
    """
    if batch_size < 1:
        msg = f"The batch size must be at least 1, not {batch_size}."
        raise ConfigError(msg)
    progress = progress or _NoProgress()
    kept = drop_empty(subtitles)
    prepared = [prepare_cue(subtitle.content) for subtitle in kept]
    contents: list[str] = []
    progress.start(description, len(kept))
    try:
        for start in range(0, len(prepared), batch_size):
            batch = prepared[start : start + batch_size]
            contents.extend(_translate_batch(batch, translator, first_number=start + 1))
            progress.advance(len(batch))
    finally:
        progress.finish()
    translated = [
        make_subtitle(number, subtitle.start, subtitle.end, content)
        for number, (subtitle, content) in enumerate(zip(kept, contents, strict=True), 1)
    ]
    return TranslatedCues(translated, sum(cue.lost_formatting for cue in prepared))


def _translate_batch(batch: Sequence[PreparedCue], translator: Translator, *, first_number: int) -> list[str]:
    texts = [text for cue in batch for text in cue.texts]
    translations = translator.translate_batch(texts) if texts else []
    if len(translations) != len(texts):
        msg = f"Got {len(translations)} translations for {len(texts)} texts."
        raise TranslationError(msg)
    remaining = iter(translations)
    contents: list[str] = []
    for number, cue in enumerate(batch, first_number):
        results = [next(remaining) for _ in cue.texts]
        for text, result in zip(cue.texts, results, strict=True):
            if not result.strip():
                msg = f"The translation of cue {number} ({text!r}) is empty."
                raise TranslationError(msg)
        contents.append(cue.finish(results))
    return contents


def write_srt(path: Path, subtitles: Sequence[Subtitle]) -> None:
    """Write cues as a UTF-8 SRT file without byte order mark, with LF line breaks, replacing ``path`` atomically.

    Args:
        path: The output file.
        subtitles: The cues, none of them empty.

    Raises:
        OutputLockedError: If ``path`` is open in another program (Windows).
        OutputError: If the file cannot be written.
    """
    data = compose_srt(subtitles).encode()
    # Created with open("xb") rather than tempfile, so that the file gets the usual permissions (umask), not 0600.
    temporary = path.with_name(f".{path.name}.{secrets.token_hex(4)}.tmp")
    created = False
    try:
        with temporary.open("xb") as file:
            created = True
            file.write(data)
        try:
            temporary.replace(path)
        except PermissionError as exc:
            # Windows also refuses to replace a directory with PermissionError; that is not a file in use.
            if sys.platform == "win32" and not path.is_dir():
                msg = f"{path}: the output file is in use; close it and retry"
                raise OutputLockedError(msg) from exc
            raise
        created = False
    except OSError as exc:
        msg = f"{path}: cannot write file ({exc.strerror or exc})"
        raise OutputError(msg) from exc
    finally:
        if created:
            temporary.unlink(missing_ok=True)


def translate_file(
    job: Job,
    translator: Translator,
    *,
    read: CueReader,
    batch_size: int = DEFAULT_BATCH_SIZE,
    progress: CueProgress | None = None,
) -> FileResult:
    """Read, translate and write one file.

    Nothing is written unless every cue is translated.

    Args:
        job: The input and output files.
        translator: Translates the cue texts.
        read: Reads the cues of the input file.
        batch_size: How many cues to translate per call to the translator.
        progress: Receives the progress, in cues.

    Returns:
        What was written.

    Raises:
        InputError: If the input has no cue with text.
    """
    subtitles = drop_empty(read(job.source))
    if not subtitles:
        msg = f"{job.source}: no subtitles to translate"
        raise InputError(msg)
    translated = translate_subtitles(
        subtitles, translator, batch_size=batch_size, progress=progress, description=job.source.name
    )
    if job.source_copy is not None:
        write_srt(job.source_copy, subtitles)
    write_srt(job.output, translated.subtitles)
    return FileResult(job, len(translated.subtitles), translated.lost_formatting)


def media_reader(*, source_language: str, stream_index: int | None = None) -> CueReader:
    """Return a reader for the SubRip stream of media files, extracted in memory with PyAV.

    Args:
        source_language: The source language code, used to choose among several subtitle streams.
        stream_index: Container stream index to read instead of choosing one automatically.

    Returns:
        A function that reads the cues of a media file.
    """

    def read(path: Path) -> Sequence[Subtitle]:
        return extract_subtitles(path, source_language=source_language, stream_index=stream_index).subtitles

    return read


def _same_file_key(path: Path) -> str:
    return os.path.normcase(path.resolve())
