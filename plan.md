# SRT Translator Improvement and Open-Source Plan

## Goals

- Provide a reliable subtitle translation CLI.
- Make the project runnable with one Python command and no Docker installation.
- Eliminate application uses of `subprocess.run` by using Python code or Python library APIs.
- Start and stop a local LibreTranslate service from Python when the CLI owns that service.
- Package the application correctly for local development and distribution.
- Prepare the repository for public open-source collaboration.

## Current State

- The working Typer CLI is in `translate_en_to_fr.py`, but the installed `srt-translator` command points to the placeholder implementation in `src/srt_translator/__init__.py`.
- The current implementation extracts subtitles from media files, despite some documentation and docstrings describing SRT input.
- `extract_subtitle_index` invokes `ffprobe` with `subprocess.run` to inspect streams.
- `extract_english_srt` invokes `ffmpeg` with `subprocess.run` to extract subtitles.
- `docker-compose.yml` starts LibreTranslate; the CLI assumes that the Docker-managed service is already reachable at `http://localhost:5001`.
- LibreTranslate, language choices, and the HTTP timeout are hard-coded.
- SRT parsing is based on splitting text blocks, which is fragile and can corrupt or fail on valid subtitle files.
- There are no tests, CI workflows, public documentation, license, or contributor guidance.

## Product Scope

Support both workflows explicitly:

```text
srt-translator srt input.srt
srt-translator media input.mkv
```

- `srt`: translates a standalone SRT file.
- `media`: selects a text subtitle stream from media, extracts its cues in Python, then translates them.
- Provide a stream-selection override for media files.
- Make source and target languages configurable; English to French remains the default.
- Use a locally managed LibreTranslate service by default. Allow an explicit `--endpoint` for a separately managed compatible service.

## Phase 1: Remove Process and Docker Dependencies

This phase is the highest priority. Do not retain `subprocess.run`, shell-outs, `ffmpeg-python`, or other wrappers that execute FFmpeg/FFprobe as a child process.

1. Add a small compatibility spike before the main refactor:

   - Verify that PyAV can enumerate streams and demux/decode the project-supported text subtitle codecs on the supported operating systems.
   - Verify the supported, version-pinned Python API for constructing the LibreTranslate ASGI/WSGI application and loading `en` and `fr` models.
   - Record unsupported bitmap subtitle codecs (for example PGS/VobSub) and fail before writing output with a clear message; OCR is out of scope unless deliberately added later.

2. Replace FFprobe stream discovery with PyAV:

   - Open the media file with `av.open()` and inspect `container.streams.subtitles`.
   - Select a non-forced text subtitle stream by its language metadata, preferring English when no exact stream index is supplied.
   - Safely handle missing metadata, language tags, and disposition information.
   - Expose `--subtitle-stream` to select the original container stream index exactly.

3. Replace FFmpeg subtitle extraction with PyAV and a structured SRT library:

   - Demux and decode the selected text subtitle stream in-process.
   - Convert decoded cue timing and text into structured subtitle objects, then serialize them as SRT without an intermediate FFmpeg-generated file.
   - Preserve cue ordering, multiline text, inline formatting, speaker labels, and music markers.
   - Define an explicit error for codecs PyAV cannot decode or represent as SRT.

4. Remove the Docker runtime model:

   - Remove `docker-compose.yml` after its replacement is implemented and documented.
   - Do not publish or require a Docker image, Docker Compose, Docker Desktop, or a container registry.
   - Do not add Docker-specific tests or Docker references to user-facing documentation.

5. Manage LibreTranslate directly from Python:

   - Add LibreTranslate and its required server/runtime dependencies as pinned Python package dependencies.
   - Build the LibreTranslate application using its supported Python API, then serve it in a managed in-process background thread with an ASGI server such as Uvicorn; do not start it through a shell command or subprocess.
   - Give the managed service an explicit host, port, model-data directory, and enabled-language configuration. Bind to `127.0.0.1` by default.
   - Start the service before translation, poll its health/readiness endpoint with a bounded timeout, and report model-download or startup failures clearly.
   - Stop only the server instance created by this CLI in `finally`/context-manager cleanup, including on translation failure or Ctrl-C. Never stop an externally supplied endpoint.
   - Store models in an application data directory so they are reused across runs without Docker volumes.
   - Keep `--endpoint` as an opt-in bypass of local service startup for users who already operate a compatible service.

6. Define the end-user command and dependency model:

   ```bash
   uv run srt-translator media movie.mkv
   uv run srt-translator srt captions.srt
   ```

   - The package must install all Python-level requirements.
   - Document any OS-level shared-library requirements needed by PyAV, with platform-specific installation instructions where wheels are not available.
   - A normal run must not require an existing LibreTranslate server, Docker, FFmpeg, or FFprobe executable.

## Phase 2: Repair Packaging and CLI

1. Move the application code into `src/srt_translator/`, for example:

   ```text
   src/srt_translator/
     __init__.py
     cli.py
     translation.py
     libretranslate_service.py
     media.py
   ```

2. Point `[project.scripts]` in `pyproject.toml` to the real Typer application.
3. Verify that `uv run srt-translator --help` invokes the real CLI.
4. Keep top-level repository files limited to configuration, documentation, and project tooling.
5. Set a broadly supported Python version floor that is compatible with PyAV and LibreTranslate, such as Python 3.11 or 3.12, after verifying dependency support.

## Phase 3: Make Translation Reliable

1. Replace manual `"\n\n"` subtitle splitting with a robust SRT parser and serializer.
2. Preserve timings, multiline cues, inline formatting, speaker labels, and music markers.
3. Configure translation behavior through CLI options and environment variables:

   ```text
   --endpoint
   --source-language
   --target-language
   --timeout
   --output
   --force
   --subtitle-stream
   --libretranslate-data-dir
   ```

4. Use reasonable HTTP connection, read, and local-service-readiness timeouts.
5. Treat non-success HTTP responses, invalid response payloads, and connection failures as actionable errors with non-zero exits.
6. Do not write incomplete output files if translation fails. Write to a temporary path and atomically replace the target only after all cues succeed.
7. Decide and document the intended behavior for music-only cues and formatting-only cues.
8. Refuse to overwrite existing output by default; require `--force` to replace it.

## Phase 4: Tests and Quality Controls

1. Add `pytest` and test fixtures.
2. Cover:

   - SRT parsing and serialization.
   - Multiline cues and CRLF files.
   - Formatting and music cue preservation.
   - Successful, failed, timed-out, and malformed translation API responses.
   - LibreTranslate startup, readiness timeout, cleanup, and external-endpoint bypass behavior.
   - PyAV stream discovery with missing and multiple language metadata entries.
   - Text subtitle extraction and clear rejection of unsupported bitmap subtitle streams.
   - Temporary-file cleanup and output-file conflict behavior.
   - CLI help and core command behavior.

3. Unit-test library boundaries with fakes or mocks; assert application code never imports or calls `subprocess.run`.
4. Add a non-Docker integration test that starts the managed LibreTranslate service with a small, pre-provisioned test model configuration.
5. Add Ruff for formatting and linting.
6. Add a type checker such as Pyright.
7. Add GitHub Actions to run linting, type checks, tests, package builds, and CLI smoke tests for pull requests. Cache Python and language-model artifacts where appropriate; do not use Docker services.

## Phase 5: Open-Source Readiness

1. Write `README.md` with:

   - Purpose and supported workflows.
   - One-command Python quick start.
   - Local development setup.
   - Input/output examples.
   - CLI configuration reference.
   - PyAV platform requirements and local LibreTranslate model-storage behavior.
   - Troubleshooting and known limitations, including unsupported image-based subtitle streams.
   - Translation quality, privacy, and copyright guidance.

2. Add an OSI-approved `LICENSE`.
   - MIT for a minimal permissive license.
   - Apache-2.0 for a permissive license with an explicit patent grant.
   - GPL-3.0-only if derivatives must remain open source.

3. Complete `pyproject.toml` metadata:

   - Meaningful description.
   - Public repository, issue tracker, and documentation URLs.
   - SPDX license metadata.
   - Keywords and classifiers.
   - A deliberate public maintainer contact address.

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
7. Adopt semantic versioning, maintain `CHANGELOG.md`, tag releases, and publish release notes.
8. Use trusted publishing for PyPI rather than long-lived publishing tokens.

## Implementation Order

1. Complete the PyAV and LibreTranslate Python-API compatibility spike, including supported codec and platform decisions.
2. Move the real CLI into the installable package and fix the console entry point.
3. Replace `subprocess.run` media discovery and extraction with PyAV and structured subtitle objects.
4. Implement Python-managed LibreTranslate startup, readiness checks, service ownership cleanup, and `--endpoint` bypass.
5. Delete the Compose configuration and all Docker-first instructions.
6. Implement explicit SRT and media subcommands.
7. Harden subtitle parsing, translation failures, output handling, and cleanup.
8. Add unit, integration, and regression tests that enforce the no-subprocess/no-Docker runtime model.
9. Add README, license, project metadata, and community documentation.
10. Publish a tagged GitHub release and PyPI package.

## Definition of Done

- `srt-translator --help` runs the real packaged CLI.
- Users can translate a standalone SRT or a supported embedded text subtitle stream.
- Application code does not use `subprocess.run`, FFmpeg/FFprobe shell-outs, Docker, or Docker Compose.
- A standard CLI invocation starts a local LibreTranslate service from Python, waits for readiness, reuses its model data, and cleans up its own service on exit.
- Users can instead provide `--endpoint` without the CLI attempting to manage that external service.
- Errors are actionable and do not silently produce empty subtitle content or incomplete output files.
- Automated checks run on every pull request without Docker.
- A new user can run the documented Python command without Docker, FFmpeg, FFprobe, or a separately started LibreTranslate server.
- Repository documentation, licensing, security reporting, and contribution guidance are ready for a public release.
