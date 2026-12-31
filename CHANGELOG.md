# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [1.0.1] - 2026-12-31

Maintenance release: no code changes since 1.0.0.

### Changed

- Updated the locked dependencies: `av` 19.0.2 → 19.1.0, `platformdirs` 4.14.9 → 4.16.0, `torch` 2.15.0 → 2.16.0 and `typer` 0.29.3 → 0.29.5. The required ranges in `pyproject.toml` are unchanged.
- CI now re-runs when jobs never get a hosted runner.
- Updated the development dependencies: `hypothesis` 6.170.28 → 6.177.0, `mypy` 2.4.1 → 2.5.0 and `ruff` 0.17.6 → 0.17.8.

## [1.0.0] - 2026-12-10

The first public version: a rebuild of the original prototype script.

### Added

- `local-srt-translator srt FILE...` translates standalone SRT files, with `--encoding` for inputs that are not UTF-8.
- `local-srt-translator media FILE...` translates the embedded SubRip stream of media files, reading it in-process with PyAV. The stream is chosen by language, avoiding hearing-impaired and forced streams, or with `--subtitle-stream`. `--keep-source` also writes the extracted cues.
- `local-srt-translator streams FILE...` lists the subtitle streams of media files and whether they are supported.
- Local, in-process translation with Argos Translate on CPU. Models are downloaded on first use with a progress bar into one model directory (`--models-dir`), and later runs work offline. Pairs without a direct model are translated through English.
- Remote translation with a LibreTranslate-compatible service (`--endpoint`, `--api-key`), with batching (`--batch-size`, `--max-chars`), timeouts and retries that honour `Retry-After`.
- Subtitle-aware translation: music cues are copied unchanged, dialogue lines are translated one speaker at a time, upper-case speaker labels are kept, multiline cues are re-wrapped to the same number of lines, and whole-cue tags and leading ASS tags are kept. Each file reports how many cues lost inner formatting.
- Several inputs per run, `--output`, `--output-dir`, `--force`, detection of inputs that would write the same output, atomic UTF-8/LF output files, progress bars, `--quiet` and `--verbose`, and exit codes `0`, `1`, `2` and `130`.
- Configuration through `LOCAL_SRT_TRANSLATOR_*` environment variables.
- ONNX Runtime's telemetry, on by default since its version 1.29, is turned off: once a model is installed, translation contacts no server and writes nothing outside the model directory and the output files.
- Support for Linux x86_64, macOS 14 or later on Apple Silicon, and Windows x64 with Python 3.13 and 3.14, tested in CI.
- Documentation, contribution guide, security policy, code of conduct and an MIT license.

### Changed

- The project is named `local-srt-translator`, because the name without `local-` is taken on PyPI: the distribution, the command, the import package (`local_srt_translator`), the model directory, the `LOCAL_SRT_TRANSLATOR_*` environment variables and the base exception (`LocalSrtTranslatorError`) all use it.
- Requires Python 3.13 or 3.14.

### Removed

- Docker Compose and the LibreTranslate container: no server is needed for local translation.
- The FFmpeg and FFprobe executables: subtitles are read with PyAV.

### Fixed

- A failed translation no longer produces an empty cue.
- SRT files are parsed with a real parser instead of splitting on blank lines.

[Unreleased]: https://github.com/neoCheck/local-srt-translator/compare/v1.0.1...HEAD
[1.0.1]: https://github.com/neoCheck/local-srt-translator/releases/tag/v1.0.1
[1.0.0]: https://github.com/neoCheck/local-srt-translator/releases/tag/v1.0.0
