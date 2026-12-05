# SRT Translator Improvement and Open-Source Plan

## Goals

- Provide a reliable subtitle translation CLI.
- Make the project runnable with one Python command and no Docker installation.
- Eliminate application uses of `subprocess.run` by using Python code or Python library APIs.
- Translate locally and in-process with Argos Translate by default; no server, ports, or readiness polling.
- Allow an optional remote LibreTranslate-compatible HTTP endpoint via `--endpoint`.
- Package the application correctly for local development and distribution.
- Prepare the repository for public open-source collaboration.

## Decisions

These decisions were agreed with the maintainer and take precedence over anything else in this plan:

| Topic | Decision |
| --- | --- |
| Local translation engine | Call `argostranslate` directly in-process. Do **not** run a LibreTranslate server (no Uvicorn/waitress, no background thread, no port). |
| Remote translation | `--endpoint URL` switches to the LibreTranslate HTTP API (`POST /translate`) via `httpx`. The CLI never starts or stops that service. |
| Python version | `requires-python = ">=3.13"`. Update `.python-version` accordingly. The spike must confirm wheels exist for PyAV, argostranslate, ctranslate2, sentencepiece, and stanza on 3.13+ for all target OSes. |
| Dependencies | The local translation stack (argostranslate and its transitive dependencies) is a **required** dependency, not an extra. |
| Supported OSes | Linux, macOS, and Windows, all tested in CI. |
| Embedded subtitle codecs | SubRip (`subrip`) only. Every other codec (ASS/SSA, mov_text, WebVTT, PGS, VobSub, DVB, …) is rejected with a clear error before any output is written. |
| Multiple inputs | Keep support for multiple input files per invocation: `srt-translator media a.mkv b.mkv`. |
| Default output | `<stem>-<target-lang>.srt` next to each input (e.g. `movie-fr.srt`). `--output` is only allowed with a single input. |
| Batching | Translate cues in batches (a list of `q` values per HTTP request; batched calls for Argos) instead of one call per cue. |
| Progress | Show a progress bar (e.g. `rich.progress`, which Typer already depends on) instead of printing each cue index. |
| Music / formatting cues | Keep the current behaviour: cues containing `♪` are left untranslated; inline tags such as `<i>…</i>` are stripped before translation and restored afterwards where possible. |
| License | MIT. |
| Scope of this run | Phases 1–5. Do **not** tag, publish a GitHub release, or publish to PyPI; leave that to the maintainer. Workflow files for releases may be prepared but not triggered. |
| Metadata | Use clearly marked `TODO` placeholders for the repository URL, issue tracker, documentation URL, and maintainer name/email. |

## Commit Workflow (mandatory)

The implementing agent must make **many small, local commits** so the maintainer can follow progress and review or revert individual steps. Do not deliver all of the work as a single commit.

- Commit after each completed, coherent step, at minimum once per numbered item in [Implementation Order](#implementation-order), and more often when a step is large.
- Use Conventional Commits: `feat:`, `fix:`, `refactor:`, `test:`, `docs:`, `chore:`, `ci:`, `build:`. Example: `feat(media): extract SubRip cues with PyAV`.
- Each commit must leave the repository working: run the available checks (`uv run ruff check`, `uv run ruff format --check`, `uv run pyright`, `uv run pytest`) before committing, once those tools exist.
- Do not mix unrelated changes in one commit (e.g. a refactor plus a new feature, or code plus unrelated docs).
- Record spike findings (supported wheels, codec behaviour, API notes) in a committed file such as `docs/spike-notes.md`.
- Commit locally only. **Do not push**, tag, or publish.
- Do not commit generated artefacts, downloaded translation models, `.venv`, `.idea`, or caches.

## Current State

- The working Typer CLI is in `translate_en_to_fr.py`, but the installed `srt-translator` command points to the placeholder implementation in `src/srt_translator/__init__.py`.
- The current implementation extracts subtitles from media files, although some documentation and docstrings describe SRT input.
- `extract_subtitle_index` uses `subprocess.run` to call `ffprobe` and inspect streams.
- `extract_english_srt` uses `subprocess.run` to call `ffmpeg` and extract subtitles.
- `docker-compose.yml` starts LibreTranslate; the CLI assumes that the Docker-managed service is already reachable at `http://localhost:5001`.
- The LibreTranslate URL, language choices, and HTTP timeout (`timeout=None`) are hard-coded.
- Failed translations silently return `""`, which produces empty cues.
- SRT parsing splits text blocks on `"\n\n"`, which is fragile and can corrupt valid subtitle files or fail on them.
- `pyproject.toml` requires Python `>=3.14` and has placeholder metadata.
- There are no tests, CI workflows, public documentation, license, or contributor guidance.

## Product Scope

Support both workflows explicitly:

```text
srt-translator srt input.srt [more.srt ...]
srt-translator media input.mkv [more.mkv ...]
```

- `srt`: translates one or more standalone SRT files.
- `media`: selects a SubRip subtitle stream from each media file, extracts its cues in Python, then translates them.
- `--subtitle-stream` overrides stream selection for media files.
- Source and target languages are configurable; English to French remains the default.
- Translate locally with Argos Translate by default. `--endpoint` selects a separately managed LibreTranslate-compatible service instead.

## Phase 1: Remove Process and Docker Dependencies

This phase has the highest priority. Do not keep `subprocess.run`, shell-outs, `ffmpeg-python`, or any other wrapper that runs FFmpeg/FFprobe as a child process.

1. Run a small compatibility spike before the main refactor, and record the results in `docs/spike-notes.md`:

   - Confirm PyAV, argostranslate, and their native dependencies install from wheels on Python 3.13+ for Linux, macOS, and Windows.
   - Verify that PyAV can enumerate streams and demux/decode `subrip` subtitle streams, and identify how cue start/end times and text are exposed (packet/subtitle PTS, duration, time base, ASS-formatted text vs raw text).
   - Verify the argostranslate Python API for installing language packages into a custom directory, loading `en → fr`, and translating batches of strings.
   - Confirm that argostranslate (and stanza, if used for sentence splitting) do not spawn subprocesses or require network access after models are installed.

2. Replace FFprobe stream discovery with PyAV (`media.py`):

   - Open the media file with `av.open()` and inspect `container.streams.subtitles`.
   - Consider only non-forced `subrip` streams. Prefer the stream whose language tag matches `--source-language` (accept both ISO 639-1 and 639-2 codes, e.g. `en`/`eng`). If there is a single candidate, use it.
   - Safely handle missing metadata, language tags, and disposition information.
   - `--subtitle-stream N` selects the container stream index exactly. Reject it if that stream is not a subtitle stream, or not `subrip`.
   - If no suitable stream exists, list the available subtitle streams (index, codec, language, forced flag) in the error message.

3. Replace FFmpeg subtitle extraction with PyAV and a structured SRT library:

   - Demux and decode the selected stream in-process.
   - Convert decoded cue timing and text into structured subtitle objects (e.g. the `srt` package's `Subtitle`), then serialise them as SRT without an intermediate FFmpeg-generated file.
   - Preserve cue ordering, multiline text, inline formatting, speaker labels, and music markers.
   - Reject non-SubRip codecs (bitmap codecs such as PGS/VobSub, and text codecs such as ASS, mov_text, and WebVTT) with an explicit, actionable error before any output is written. OCR and other codecs are out of scope.

4. Remove the Docker runtime model:

   - Remove `docker-compose.yml` once its replacement is implemented and documented.
   - Do not publish or require a Docker image, Docker Compose, Docker Desktop, or a container registry.
   - Do not add Docker-specific tests, and remove Docker references from user-facing documentation.

5. Translate locally in-process with Argos Translate (`translation.py`):

   - Add `argostranslate` as a pinned, required dependency. Do **not** depend on the `libretranslate` package, and do not start any HTTP server.
   - Define a small `Translator` protocol (e.g. `translate_batch(texts: list[str]) -> list[str]`) with two implementations: `ArgosTranslator` (the default) and `LibreTranslateHttpTranslator` (used when `--endpoint` is given).
   - Store models in a per-user application data directory (e.g. via `platformdirs`), so they are reused across runs. Allow an override with `--models-dir` / an environment variable. Make sure argostranslate's own package directory settings point there before argostranslate is imported or used.
   - On first use, download and install the required language package only if it is missing. Report download progress and failures clearly, and exit non-zero on failure.
   - Fail fast with a clear message if the requested language pair is not available.

6. Define the end-user command and dependency model:

   ```bash
   uv run srt-translator media movie.mkv
   uv run srt-translator srt captions.srt
   ```

   - The package must install all Python-level requirements.
   - Document any OS-level shared-library requirements for PyAV/ctranslate2 where wheels are not available, with platform-specific instructions.
   - A normal run must not require a LibreTranslate server, Docker, FFmpeg, or an FFprobe executable. The only network access needed is the one-time model download.

## Phase 2: Repair Packaging and CLI

1. Move the application code into `src/srt_translator/`, for example:

   ```text
   src/srt_translator/
     __init__.py
     __main__.py
     cli.py
     config.py
     srt_io.py
     media.py
     translation.py
   ```

2. Point `[project.scripts]` in `pyproject.toml` to the real Typer application (e.g. `srt_translator.cli:app`).
3. Delete `translate_en_to_fr.py` once its behaviour has been ported.
4. Verify that `uv run srt-translator --help` and `uv run python -m srt_translator --help` run the real CLI.
5. Keep top-level repository files limited to configuration, documentation, and project tooling.
6. Set `requires-python = ">=3.13"`, update `.python-version`, and regenerate `uv.lock`.

## Phase 3: Make Translation Reliable

1. Replace the manual `"\n\n"` subtitle splitting with a robust SRT parser and serialiser (e.g. the `srt` package). Handle a UTF-8 BOM, CRLF line endings, and blank or malformed cues gracefully.
2. Preserve timings, multiline cues, inline formatting, speaker labels, and music markers.
3. Configure translation behaviour through CLI options and environment variables (prefix `SRT_TRANSLATOR_`):

   ```text
   --endpoint             Remote LibreTranslate-compatible URL (disables local Argos)
   --api-key              Optional API key for --endpoint
   --source-language      Default: en
   --target-language      Default: fr
   --timeout              HTTP timeout in seconds (remote mode)
   --batch-size           Cues per translation batch
   --output               Only valid with a single input
   --force                Overwrite existing output
   --subtitle-stream      Media only: exact container stream index
   --models-dir           Argos model storage directory
   ```

   Precedence: CLI option > environment variable > default.

4. Use bounded HTTP connect/read timeouts in remote mode, never `timeout=None`.
5. Treat non-success HTTP responses, invalid response payloads, mismatched batch result counts, connection failures, and Argos errors as actionable errors with non-zero exits. Never silently substitute `""`.
6. Translate cues in batches of `--batch-size`. Show a progress bar per input file, with an overall summary (files, cues, duration).
7. Do not write incomplete output files if translation fails. Write to a temporary file in the destination directory, then atomically replace the target (`os.replace`) only after all cues succeed. Clean up temporary files on failure and on Ctrl-C.
8. Music and formatting behaviour (keep the current semantics, and document them in the README):
   - Cues containing `♪` are copied unchanged.
   - Inline tags (`<i>`, `<b>`, `<u>`, `<font …>`) are stripped before translation. If the whole cue was wrapped in a single tag, it is re-wrapped after translation; otherwise the translated plain text is used and the loss of inner formatting is documented.
   - Formatting-only or empty cues are copied unchanged and are not sent for translation.
9. Refuse to overwrite existing output by default; require `--force` to replace it.
10. With multiple inputs, process each file independently. Report every failure, continue with the remaining files, and exit non-zero if any file failed.

## Phase 4: Tests and Quality Controls

1. Add `pytest` and test fixtures as development dependencies (`[dependency-groups] dev`).
2. Cover:

   - SRT parsing and serialisation, including BOM and CRLF files.
   - Multiline cues.
   - Formatting, music, and empty-cue preservation.
   - Batching, including partial final batches and mismatched result counts.
   - Remote HTTP translation: success, HTTP error, timeout, connection error, and malformed payloads (use `httpx.MockTransport` or `respx`).
   - Argos translator: model-missing, install failure, and unsupported-language paths (use fakes, with no real downloads in unit tests).
   - PyAV stream discovery with missing metadata, multiple language streams, forced streams, and `--subtitle-stream` overrides.
   - SubRip extraction, and clear rejection of non-SubRip and bitmap streams.
   - Temporary-file cleanup, output-file conflicts, and `--force`.
   - Multiple inputs with one failing file.
   - CLI help and core command behaviour (use `typer.testing.CliRunner`).

3. Generate media fixtures in Python at test time (e.g. use PyAV to mux a tiny MKV with SubRip and non-SubRip subtitle streams) rather than committing binary media files, unless a tiny, synthetic, licence-clean fixture is simpler.
4. Add a regression test that asserts application code never imports `subprocess` or calls `os.system`/`os.popen` (e.g. by scanning `src/` with AST).
5. Add an integration test, marked e.g. `@pytest.mark.integration`, that runs a real Argos `en → fr` translation on a small SRT. Skip it by default locally; run it in CI with the model directory cached.
6. Add Ruff for formatting and linting.
7. Add Pyright for type checking.
8. Add GitHub Actions for pull requests and pushes. Run lint, type checks, unit tests, the package build (`uv build`), and a CLI smoke test on a matrix of `ubuntu-latest`, `macos-latest`, and `windows-latest` × Python 3.13 (and 3.14 if supported). Cache uv and Argos model artefacts. Do not use Docker services.

## Phase 5: Open-Source Readiness

1. Write `README.md` with:

   - Purpose and supported workflows.
   - A one-command Python quick start.
   - Local development setup.
   - Input/output examples.
   - CLI configuration reference and environment-variable precedence.
   - Platform notes for PyAV/ctranslate2, and Argos model-storage behaviour (location, size, first-run download).
   - Troubleshooting and known limitations, including that only SubRip embedded streams are supported.
   - Guidance on translation quality, privacy (local mode keeps text on the machine; `--endpoint` sends it to a remote server), and copyright.

2. Add an MIT `LICENSE` (copyright holder placeholder: `TODO: maintainer name`).

3. Complete the `pyproject.toml` metadata:

   - A meaningful description.
   - `TODO` placeholder URLs for the repository, issue tracker, and documentation.
   - SPDX license metadata (`license = "MIT"`).
   - Keywords and classifiers (including the supported OSes and Python 3.13+).
   - A `TODO` placeholder maintainer name/email, replacing `14214370+neoCheck@users.noreply.github.com`.

4. Add community files:

   ```text
   CONTRIBUTING.md
   SECURITY.md
   CODE_OF_CONDUCT.md
   .github/ISSUE_TEMPLATE/
   .github/PULL_REQUEST_TEMPLATE.md
   ```

5. Add small, synthetic, copyright-safe example files and test fixtures. Do not include copyrighted film or television subtitles without clear redistribution rights.
6. Add `.env.example` with non-sensitive defaults and document configuration precedence.
7. Adopt semantic versioning and add `CHANGELOG.md` (Keep a Changelog format) with an `Unreleased` section.
8. Optionally prepare a release workflow that uses PyPI trusted publishing, triggered only by tags. **Do not** create tags, releases, or publish anything.

## Implementation Order

Make at least one commit at the end of each step (see [Commit Workflow](#commit-workflow-mandatory)).

1. Run the PyAV and argostranslate compatibility spike for Python 3.13+ on Linux, macOS, and Windows; commit `docs/spike-notes.md`.
2. Move the real CLI into the installable package, fix the console entry point, bump `requires-python`, and add Ruff/Pyright/pytest dev tooling.
3. Introduce the structured SRT parser/serialiser and its tests.
4. Replace the `subprocess.run` media discovery and extraction with PyAV and structured subtitle objects, with tests.
5. Implement the `Translator` protocol, local Argos translation with model management, and the `--endpoint` HTTP translator with batching, with tests.
6. Implement the explicit `srt` and `media` subcommands, multiple inputs, output naming, `--force`, atomic writes, and the progress bar.
7. Delete `translate_en_to_fr.py`, `docker-compose.yml`, and all Docker-first instructions.
8. Add the no-subprocess regression test, the integration test, and the GitHub Actions CI matrix.
9. Add the README, license, project metadata, changelog, `.env.example`, and community documentation.
10. Final pass: run all checks, verify the Definition of Done, and summarise remaining TODO placeholders for the maintainer. Do not tag or publish.

## Definition of Done

- `srt-translator --help` runs the real packaged CLI.
- Users can translate one or more standalone SRT files, or the embedded SubRip stream of one or more media files.
- Application code does not use `subprocess`, FFmpeg/FFprobe shell-outs, Docker, or Docker Compose.
- A standard invocation translates locally in-process with Argos Translate, downloads models only on first use, and reuses them afterwards.
- Users can instead provide `--endpoint` to use a remote LibreTranslate-compatible service, which the CLI never tries to manage.
- Translation is batched and shows a progress bar.
- Errors are actionable. The tool never silently produces empty subtitle content or incomplete output files.
- Automated checks run on every pull request on Linux, macOS, and Windows without Docker.
- A new user can run the documented Python command without Docker, FFmpeg, FFprobe, or a separately started translation server.
- Repository documentation, MIT licensing, security reporting, and contribution guidance are ready for a public release, with TODO placeholders clearly listed for the maintainer.
- The work is recorded as a series of small Conventional Commits, not a single commit, and nothing has been pushed, tagged, or published.
