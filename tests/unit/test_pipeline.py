"""Tests for translating SRT and media files into SRT files."""

import sys
from collections.abc import Sequence
from datetime import timedelta
from pathlib import Path

import pytest

from local_srt_translator.errors import (
    ConfigError,
    InputError,
    NoSuitableStreamError,
    OutputClashError,
    OutputError,
    OutputLockedError,
    TranslationError,
)
from local_srt_translator.pipeline import (
    Job,
    check_clashes,
    check_overwrite,
    drop_empty,
    media_reader,
    output_name,
    plan_jobs,
    translate_file,
    translate_subtitles,
    write_srt,
)
from local_srt_translator.srt_io import Subtitle, make_subtitle, read_srt

ONE_SECOND = timedelta(seconds=1)


class UpperTranslator:
    """Translates by upper-casing, and records what it was asked."""

    def __init__(self) -> None:
        """Create the translator."""
        self.requests: list[list[str]] = []

    def translate_batch(self, texts: Sequence[str]) -> list[str]:
        """Upper-case each text."""
        self.requests.append(list(texts))
        return [text.upper() for text in texts]


class FixedTranslator:
    """Returns the same translations whatever it is asked."""

    def __init__(self, translations: list[str]) -> None:
        """Create the translator."""
        self.translations = translations

    def translate_batch(self, texts: Sequence[str]) -> list[str]:  # noqa: ARG002  # the result is fixed
        """Return the fixed translations."""
        return self.translations


class FailingTranslator:
    """Always fails."""

    def translate_batch(self, texts: Sequence[str]) -> list[str]:
        """Raise a translation error."""
        msg = f"cannot translate {len(texts)} texts"
        raise TranslationError(msg)


class RecordingProgress:
    """Records progress calls."""

    def __init__(self) -> None:
        """Start with no calls."""
        self.calls: list[tuple[str, object]] = []

    def start(self, description: str, total: int | None) -> None:
        """Record the start."""
        self.calls.append(("start", (description, total)))

    def advance(self, amount: int) -> None:
        """Record an advance."""
        self.calls.append(("advance", amount))

    def finish(self) -> None:
        """Record the end."""
        self.calls.append(("finish", None))


def cue(index: int, content: str) -> Subtitle:
    """A one-second cue starting at ``index`` seconds."""
    return make_subtitle(index, index * ONE_SECOND, (index + 1) * ONE_SECOND, content)


def contents(subtitles: Sequence[Subtitle]) -> list[str]:
    """The text of each cue."""
    return [subtitle.content for subtitle in subtitles]


# Output names and jobs


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("movie.mkv", "movie-fr.srt"),
        ("captions.srt", "captions-fr.srt"),
        ("my.show.s01e01.mp4", "my.show.s01e01-fr.srt"),
    ],
)
def test_output_name(name: str, expected: str) -> None:
    """Outputs are named ``<stem>-<language>.srt``."""
    assert output_name(Path(name), "fr") == expected


def test_plan_jobs_writes_next_to_each_input(tmp_path: Path) -> None:
    """By default each output goes next to its input."""
    inputs = [tmp_path / "a" / "one.mkv", tmp_path / "b" / "two.mkv"]

    assert plan_jobs(inputs, target_language="fr") == [
        Job(inputs[0], tmp_path / "a" / "one-fr.srt"),
        Job(inputs[1], tmp_path / "b" / "two-fr.srt"),
    ]


def test_plan_jobs_with_an_output_dir_and_source_copies(tmp_path: Path) -> None:
    """``output_dir`` collects every output; source copies go next to their translation."""
    out = tmp_path / "out"
    inputs = [tmp_path / "a" / "one.mkv", tmp_path / "b" / "two.mkv"]

    jobs = plan_jobs(inputs, target_language="fr", output_dir=out, source_language="en")

    assert jobs == [
        Job(inputs[0], out / "one-fr.srt", out / "one-en.srt"),
        Job(inputs[1], out / "two-fr.srt", out / "two-en.srt"),
    ]
    assert jobs[0].outputs == (out / "one-fr.srt", out / "one-en.srt")


def test_plan_jobs_with_an_output_file(tmp_path: Path) -> None:
    """``output`` names the translation of a single input; the source copy goes in the same directory."""
    output = tmp_path / "out" / "custom.srt"

    assert plan_jobs([tmp_path / "movie.mkv"], target_language="fr", output=output, source_language="en") == [
        Job(tmp_path / "movie.mkv", output, tmp_path / "out" / "movie-en.srt")
    ]


@pytest.mark.parametrize(
    ("inputs", "output_dir", "message"),
    [
        (["a.srt", "b.srt"], None, r"--output can only be used with a single input file, not 2\."),
        (["a.srt"], "out", r"--output and --output-dir cannot be used together\."),
    ],
)
def test_plan_jobs_rejects_invalid_output_options(
    inputs: list[str], output_dir: str | None, message: str, tmp_path: Path
) -> None:
    """``output`` needs exactly one input and excludes ``output_dir``."""
    with pytest.raises(ConfigError, match=message):
        plan_jobs(
            [tmp_path / name for name in inputs],
            target_language="fr",
            output=tmp_path / "x.srt",
            output_dir=tmp_path / output_dir if output_dir else None,
        )


def test_check_clashes_accepts_distinct_outputs(tmp_path: Path) -> None:
    """Different outputs that are not inputs are fine."""
    check_clashes(plan_jobs([tmp_path / "a.mkv", tmp_path / "b.mkv"], target_language="fr", source_language="en"))


def test_check_clashes_reports_shared_outputs(tmp_path: Path) -> None:
    """Inputs with the same stem would overwrite each other's output."""
    jobs = plan_jobs([tmp_path / "a.mkv", tmp_path / "a.mp4", tmp_path / "b.mkv"], target_language="fr")

    with pytest.raises(OutputClashError, match=r"nothing was translated") as excinfo:
        check_clashes(jobs)

    message = str(excinfo.value)
    assert f"{tmp_path / 'a.mkv'}, {tmp_path / 'a.mp4'} would all be written to {tmp_path / 'a-fr.srt'}" in message
    assert "b.mkv" not in message


def test_check_clashes_reports_outputs_that_are_inputs(tmp_path: Path) -> None:
    """An output may not replace one of the inputs, even through another path to the same file."""
    jobs = [
        Job(tmp_path / "movie.mkv", tmp_path / "sub" / ".." / "captions.srt"),
        Job(tmp_path / "captions.srt", tmp_path / "captions-fr.srt"),
    ]

    with pytest.raises(OutputClashError, match=r"captions\.srt would overwrite the input .*captions\.srt"):
        check_clashes(jobs)


def test_check_overwrite(tmp_path: Path) -> None:
    """Existing outputs are refused without ``force`` and accepted with it."""
    job = Job(tmp_path / "movie.mkv", tmp_path / "movie-fr.srt", tmp_path / "movie-en.srt")
    check_overwrite(job, force=False)
    job.output.write_text("old")
    assert job.source_copy is not None
    job.source_copy.write_text("old")

    with pytest.raises(OutputError, match=r"movie-fr\.srt and .*movie-en\.srt already exist; use --force to replace"):
        check_overwrite(job, force=False)
    check_overwrite(job, force=True)


# Translating cues


def test_drop_empty_renumbers_the_other_cues() -> None:
    """Cues with only whitespace are dropped and the rest numbered from 1."""
    kept = drop_empty([cue(3, "Hello"), cue(4, " \n "), cue(5, "Bye")])

    assert [(s.index, s.content) for s in kept] == [(1, "Hello"), (2, "Bye")]


def test_translate_subtitles_keeps_timing_and_applies_the_text_rules() -> None:
    """Cues keep their timing; music is not sent; dialogue lines are sent one by one; empty cues are dropped."""
    translator = UpperTranslator()
    subtitles = [cue(3, "Hello\nthere"), cue(4, " "), cue(5, "♪ La la ♪"), cue(6, "- Hi.\n- <i>Bye.</i>")]

    translated = translate_subtitles(subtitles, translator)

    assert translator.requests == [["Hello there", "Hi.", "Bye."]]
    assert [(s.index, s.start, s.end, s.content) for s in translated.subtitles] == [
        (1, 3 * ONE_SECOND, 4 * ONE_SECOND, "HELLO\nTHERE"),
        (2, 5 * ONE_SECOND, 6 * ONE_SECOND, "♪ La la ♪"),
        (3, 6 * ONE_SECOND, 7 * ONE_SECOND, "- HI.\n- <i>BYE.</i>"),
    ]
    assert translated.lost_formatting == 0


def test_translate_subtitles_counts_lost_formatting() -> None:
    """Cues whose inner formatting could not be put back are counted."""
    translated = translate_subtitles([cue(1, "<i>Some</i> words"), cue(2, "{\\an8}Up <b>here</b>")], UpperTranslator())

    assert contents(translated.subtitles) == ["SOME WORDS", "{\\an8}UP HERE"]
    assert translated.lost_formatting == len(translated.subtitles)


def test_translate_subtitles_batches_cues_and_reports_progress() -> None:
    """Cues are sent ``batch_size`` at a time and progress advances by cues, even when a batch has nothing to send."""
    translator = UpperTranslator()
    progress = RecordingProgress()
    subtitles = [cue(1, "a"), cue(2, "- b\n- c"), cue(3, "d"), cue(4, "♪"), cue(5, "♫")]

    translate_subtitles(subtitles, translator, batch_size=3, progress=progress, description="file.srt")

    assert translator.requests == [["a", "b", "c", "d"]]
    assert progress.calls == [("start", ("file.srt", 5)), ("advance", 3), ("advance", 2), ("finish", None)]


def test_translate_subtitles_finishes_progress_on_failure() -> None:
    """The progress display is stopped even when translation fails."""
    progress = RecordingProgress()

    with pytest.raises(TranslationError, match="cannot translate 1 texts"):
        translate_subtitles([cue(1, "a")], FailingTranslator(), progress=progress)

    assert progress.calls[-1] == ("finish", None)


@pytest.mark.parametrize(
    ("translations", "message"),
    [
        (["A"], r"Got 1 translations for 2 texts\."),
        (["A", " "], r"The translation of cue 2 \('Bye'\) is empty\."),
    ],
)
def test_translate_subtitles_rejects_bad_translations(translations: list[str], message: str) -> None:
    """A missing or empty translation fails instead of producing an empty cue."""
    with pytest.raises(TranslationError, match=message):
        translate_subtitles([cue(1, "Hello"), cue(2, "Bye")], FixedTranslator(translations))


def test_translate_subtitles_rejects_invalid_batch_sizes() -> None:
    """The batch size must be at least 1."""
    with pytest.raises(ConfigError, match="at least 1"):
        translate_subtitles([cue(1, "a")], UpperTranslator(), batch_size=0)


# Writing


def test_write_srt_writes_utf8_with_lf_and_replaces_the_target(tmp_path: Path) -> None:
    """The file is UTF-8 without BOM, with LF line breaks, and replaces an existing file; no temporary file remains."""
    target = tmp_path / "out.srt"
    target.write_text("old")

    write_srt(target, [cue(1, "Café\nau lait")])

    assert target.read_bytes() == "1\n00:00:01,000 --> 00:00:02,000\nCafé\nau lait\n\n".encode()
    assert [path.name for path in tmp_path.iterdir()] == ["out.srt"]


def test_write_srt_reports_unwritable_targets(tmp_path: Path) -> None:
    """A missing directory is an output error naming the file."""
    with pytest.raises(OutputError, match=r"out\.srt: cannot write file"):
        write_srt(tmp_path / "missing" / "out.srt", [cue(1, "Hi")])


def test_write_srt_removes_the_temporary_file_when_replacing_fails(tmp_path: Path) -> None:
    """If the target cannot be replaced (here, it is a directory), the error is reported and nothing is left behind."""
    target = tmp_path / "out.srt"
    target.mkdir()

    with pytest.raises(OutputError, match=r"out\.srt: cannot write file"):
        write_srt(target, [cue(1, "Hi")])

    assert [path.name for path in tmp_path.iterdir()] == ["out.srt"]
    assert target.is_dir()


@pytest.mark.parametrize(
    ("platform", "error", "message"),
    [
        ("win32", OutputLockedError, r"out\.srt: the output file is in use; close it and retry"),
        ("linux", OutputError, r"out\.srt: cannot write file \(denied\)"),
    ],
)
def test_write_srt_reports_locked_targets_on_windows(
    platform: str, error: type[OutputError], message: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """On Windows, a target opened by another program cannot be replaced: that is reported as such."""

    def deny(_self: Path, _target: Path) -> Path:
        raise PermissionError(13, "denied")

    monkeypatch.setattr(Path, "replace", deny)
    monkeypatch.setattr(sys, "platform", platform)

    with pytest.raises(error, match=message):
        write_srt(tmp_path / "out.srt", [cue(1, "Hi")])

    assert list(tmp_path.iterdir()) == []


def test_write_srt_does_not_call_a_directory_in_use_on_windows(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Windows refuses to replace a directory with a permission error too; that is a plain write error."""

    def deny(_self: Path, _target: Path) -> Path:
        raise PermissionError(13, "denied")

    target = tmp_path / "out.srt"
    target.mkdir()
    monkeypatch.setattr(Path, "replace", deny)
    monkeypatch.setattr(sys, "platform", "win32")

    with pytest.raises(OutputError, match=r"out\.srt: cannot write file \(denied\)") as excinfo:
        write_srt(target, [cue(1, "Hi")])

    assert not isinstance(excinfo.value, OutputLockedError)
    assert [path.name for path in tmp_path.iterdir()] == ["out.srt"]


def test_write_srt_removes_the_temporary_file_when_interrupted(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Ctrl-C while writing leaves neither the output nor the temporary file."""

    def interrupt(_self: Path, _target: Path) -> Path:
        raise KeyboardInterrupt

    monkeypatch.setattr(Path, "replace", interrupt)

    with pytest.raises(KeyboardInterrupt):
        write_srt(tmp_path / "out.srt", [cue(1, "Hi")])

    assert list(tmp_path.iterdir()) == []


# Whole files


def test_translate_file(tmp_path: Path) -> None:
    """A file is read, translated and written; the result counts the cues and formatting losses."""
    source = tmp_path / "captions.srt"
    source.write_bytes(
        b"1\r\n00:00:01,000 --> 00:00:02,000\r\n<i>Hi</i> there\r\n\r\n2\n00:00:03,000 --> 00:00:04,000\n \n"
    )
    job = Job(source, tmp_path / "captions-fr.srt")

    result = translate_file(job, UpperTranslator(), read=read_srt)

    assert (result.job, result.cues, result.lost_formatting) == (job, 1, 1)
    assert job.output.read_bytes() == b"1\n00:00:01,000 --> 00:00:02,000\nHI THERE\n\n"


def test_translate_file_writes_the_source_copy(tmp_path: Path) -> None:
    """With a source copy, the non-empty untranslated cues are written too."""
    source = tmp_path / "captions.srt"
    source.write_bytes(b"1\n00:00:01,000 --> 00:00:02,000\n \n\n2\n00:00:03,000 --> 00:00:04,000\nHello\n")
    job = Job(source, tmp_path / "captions-fr.srt", tmp_path / "captions-en.srt")

    translate_file(job, UpperTranslator(), read=read_srt)

    assert job.output.read_bytes() == b"1\n00:00:03,000 --> 00:00:04,000\nHELLO\n\n"
    assert job.source_copy is not None
    assert job.source_copy.read_bytes() == b"1\n00:00:03,000 --> 00:00:04,000\nHello\n\n"


@pytest.mark.parametrize(
    ("data", "translator", "error"),
    [
        (b"not subtitles", UpperTranslator(), InputError),
        (b"1\n00:00:01,000 --> 00:00:02,000\n \n", UpperTranslator(), InputError),
        (b"1\n00:00:01,000 --> 00:00:02,000\nHello\n", FailingTranslator(), TranslationError),
    ],
    ids=["unreadable", "no-cues", "translation-fails"],
)
def test_translate_file_writes_nothing_on_failure(
    data: bytes, translator: UpperTranslator | FailingTranslator, error: type[Exception], tmp_path: Path
) -> None:
    """A file that cannot be read, has no cues, or cannot be translated produces no output, not even the source copy."""
    source = tmp_path / "captions.srt"
    source.write_bytes(data)
    job = Job(source, tmp_path / "captions-fr.srt", tmp_path / "captions-en.srt")

    with pytest.raises(error):
        translate_file(job, translator, read=read_srt)

    assert [path.name for path in tmp_path.iterdir()] == ["captions.srt"]


def test_media_reader_reads_the_stream_in_the_source_language(fixtures_dir: Path) -> None:
    """The stream matching the source language is extracted in memory."""
    read = media_reader(source_language="fr")

    assert contents(read(fixtures_dir / "multi_subrip.mkv")) == ["Bonjour tout le monde."]


def test_media_reader_uses_the_requested_stream(fixtures_dir: Path) -> None:
    """``stream_index`` selects the stream, including a forced one."""
    read = media_reader(source_language="en", stream_index=4)

    assert contents(read(fixtures_dir / "multi_subrip.mkv")) == ["Sign: EXIT"]


def test_translate_media_file_writes_nothing_without_a_suitable_stream(fixtures_dir: Path, tmp_path: Path) -> None:
    """Stream selection errors are raised before any output is written."""
    media = tmp_path / "movie.mkv"
    media.write_bytes((fixtures_dir / "no_language.mkv").read_bytes())
    job = Job(media, tmp_path / "movie-fr.srt")

    with pytest.raises(NoSuitableStreamError):
        translate_file(job, UpperTranslator(), read=media_reader(source_language="en"))

    assert [path.name for path in tmp_path.iterdir()] == ["movie.mkv"]
