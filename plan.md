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

These decisions were agreed with the maintainer and take precedence over anything else in this plan.

### Platform and dependencies

| Topic | Decision |
| --- | --- |
| Local translation engine | Call `argostranslate` directly in-process. Do **not** run a LibreTranslate server (no Uvicorn/waitress, no background thread, no port). |
| Remote translation | `--endpoint URL` switches to the LibreTranslate HTTP API (`POST /translate`) via `httpx`. The CLI never starts or stops that service. |
| Python version | `requires-python = ">=3.13,<3.15"`. Update `.python-version` to `3.13`. CI tests 3.13 and 3.14. The cap exists because `onnxruntime` (argostranslate → minisbd) ships no Python 3.15 wheels; with it, `uv tool install` and `uv run` pick a 3.13/3.14 interpreter automatically. Raise the cap once onnxruntime publishes 3.15 wheels. |
| Dependencies | The local translation stack (argostranslate and its transitive dependencies, including stanza → torch) is a **required** dependency, not an extra. |
| Dependency constraints | Lower bounds (and upper bounds on major versions where sensible, e.g. `argostranslate>=1.11,<2`) in `pyproject.toml`; exact versions live in the committed `uv.lock`. No `==` pins. Declare every directly imported package (`av`, `srt`, `httpx`, `typer`, `rich`, `platformdirs`, `argostranslate`) explicitly; do not rely on transitive dependencies. |
| PyTorch | Accept torch (pulled in by argostranslate → `stanza==1.10.1`); do not try to remove it. Declare `torch>=2.5` directly in `[project] dependencies` (it is not imported; a comment explains why), because `[tool.uv.sources]` only applies to direct dependencies (`docs/spike-notes.md` §2). Use the CPU-only PyTorch index via `[tool.uv.sources]` / `[[tool.uv.index]]` (explicit index, `torch` only) so development installs in the checkout do not pull CUDA libraries. These settings do **not** apply to `uv tool install` or to pip. |
| Supported install paths | Only two documented paths: `uv run srt-translator …` from a checkout, and a global install with `uv tool install` using CPU-only torch. The spike verifies the exact flags (e.g. `--torch-backend cpu` or an explicit `--index`); document the best working command even if verbose. pip and pipx are **unsupported**: the README says they work but pull the default PyPI torch (several GB on Linux, CUDA libraries). |
| Install size and speed | The spike measures the Linux virtual-environment size, the `en → fr` model size, and local translation throughput (cues/second on CPU). The README states approximate disk usage and expected speed (e.g. time for a typical film). Local one-cue-at-a-time translation is accepted. |
| Device | CPU only. No `--device` option. |
| Supported OSes | Linux (x86_64), macOS **14 (Sonoma) or later on Apple Silicon only** (torch has no Intel macOS wheels, and torch and onnxruntime publish only `macosx_14_0_arm64` wheels; `docs/spike-notes.md` §1), and Windows (x86_64). All tested in CI. Classifiers and README must reflect the Apple Silicon and macOS 14+ restriction; the README troubleshooting section quotes the uv error seen on macOS 13. |
| Platform guard | Declare supported platforms in `pyproject.toml` with uv `environments` and `required-environments` (Linux x86_64, macOS arm64, Windows x86_64), and matching classifiers, so uv reports unsupported platforms clearly. The README troubleshooting section maps the typical resolver error to "unsupported platform". |
| Intel macOS | Unsupported. The README says: "Intel macOS is not supported because PyTorch publishes no wheels for it. Alternatives: run the tool on another machine, or use LibreTranslate directly." No CLI support is promised. |
| Cross-OS verification | The spike runs on Linux. macOS/Windows compatibility is checked by inspecting wheel tags and running `uv pip compile --python-platform <triple>` for each target; runtime confirmation is deferred to the CI matrix and recorded as such in `docs/spike-notes.md`. |

### Behaviour

| Topic | Decision |
| --- | --- |
| Embedded subtitle codecs | SubRip (`subrip`) only. Every other codec (ASS/SSA, mov_text, WebVTT, PGS, VobSub, DVB, …) is rejected with a clear error before any output is written. |
| Subtitle extraction | Read **raw packets** (`container.demux(stream)`); take `bytes(packet)` as UTF-8 cue text and compute start/end from `pts`/`duration` × `time_base`. Do **not** decode through FFmpeg (that converts text to ASS markup). Normalise CRLF/CR line breaks to LF and drop trailing line breaks. Invalid UTF-8 fails the file. |
| Cues without a duration | A packet with no duration (`0`, e.g. a Matroska block without `BlockDuration`) ends when the next cue with a later start time begins, but lasts at most 5 s; if no cue starts later, it lasts 5 s. (Cues sharing a start time therefore end together.) The number of such cues is logged at DEBUG level. |
| Stream selection | Auto-select only non-forced `subrip` streams. If exactly one candidate exists, use it. Otherwise prefer those whose language tag matches `--source-language` (ISO 639-1 and both 639-2 B/T codes, e.g. `en`/`eng`, `fr`/`fre`/`fra`); among matches prefer non-hearing-impaired (SDH), then lowest stream index. Log which stream was chosen. If several candidates exist and none matches, fail for that file listing the streams. Forced streams are selectable only via `--subtitle-stream`. |
| Streams command | `srt-translator streams FILE...` lists subtitle streams: index, codec, language, title, forced/SDH flags, and whether the stream is supported. |
| Multiple inputs | Keep support for multiple input files per invocation: `srt-translator media a.mkv b.mkv`. |
| Default output | `<stem>-<target-lang>.srt` next to each input (e.g. `movie-fr.srt`). `--output` is only allowed with a single input; `--output-dir DIR` writes `<stem>-<target-lang>.srt` into `DIR`. `--output` and `--output-dir` are mutually exclusive. |
| Output clashes | Before translating anything, detect inputs that map to the same output (e.g. `a.mkv` and `a.mp4`) or outputs equal to an input path. Exit non-zero listing the conflicts; `--force` does not override in-run clashes. |
| Extracted source | Media inputs are extracted in memory only (no intermediate file). `--keep-source` additionally writes `<stem>-<source-lang>.srt`. |
| Input encoding | `srt` inputs default to UTF-8 (BOM-aware). `--encoding NAME` overrides it. On a decode error, fail with a message suggesting `--encoding` (e.g. `cp1252`). No auto-detection. |
| Output format | UTF-8 without BOM, LF line endings on every OS. |
| Batching | Remote mode: send a list of `q` values per request, bounded by both `--batch-size` (default 32 cues) and `--max-chars` (default 2000 characters). A single cue exceeding `--max-chars` is sent alone; server rejections are reported clearly. Local mode: `ArgosTranslator.translate_batch` loops over argostranslate's single-string `translate()` (argostranslate has no public batch API). |
| Remote timeouts and retries | `--timeout` default 60 s read, 10 s connect. Retry HTTP 429, 5xx, timeouts, and connection errors up to `--retries` (default 3) with exponential backoff (1 s, doubling, at most 30 s), honouring `Retry-After` (seconds or HTTP date, at most 120 s). Other 4xx fail immediately. Requests go to `<endpoint>/translate`. |
| Language pairs | Allow Argos pivoting through English (e.g. `de → en → fr`): install both packages if needed and tell the user quality may be lower. Installed packages are used whenever they cover the pair, directly or through English, so no network access is needed; the package index is fetched only when something is missing, and then a direct package is preferred to a pivot. The same source and target language, or a pair no package covers even through English, is a configuration error (exit `2`) listing the available languages. |
| Multiline cues | Lines starting with a dialogue dash (`-`) are translated separately, one per speaker, keeping the dash. Other multiline cues are joined with a space, translated, then re-wrapped to the original line count at word boundaries. |
| Music / formatting cues | Cues containing `♪` or `♫` are copied unchanged. Inline HTML-style tags (`<i>`, `<b>`, `<u>`, `<font …>`) are stripped before translation; if the whole cue (or dialogue line) was wrapped in a single tag it is re-wrapped afterwards, otherwise inner formatting is lost (documented). ASS override tags (`{\…}`) are stripped; leading ones (e.g. `{\an8}`) are re-prepended to the translated text, inner ones are dropped (documented). Formatting-only cues are copied unchanged and not sent for translation. Truly empty cues (empty or whitespace-only content) are dropped, the remaining cues are reindexed, and the count is logged at DEBUG level, because `srt.compose()` cannot keep empty cues (`docs/spike-notes.md` §11). |
| Speaker labels | An upper-case speaker label at the start of a cue or dialogue line (e.g. `JOHN:`, `MAN 2:`, `DR. SMITH:`; at most 30 characters, at least two letters, no lower-case letters) is kept untranslated: it is set aside, the rest is translated, and the label is put back unchanged. Argos otherwise drops such labels. |
| Formatting-loss warning | Count cues whose inner formatting was dropped and print one per-file summary warning (e.g. "12 cues lost inner formatting"); no per-cue messages. Suppressed by `--quiet`. |
| Progress | Show a `rich.progress` bar only when stdout is a TTY; otherwise print plain summary lines. `--quiet` suppresses everything except errors. |
| Exit codes | `0` success, `1` one or more files failed, `2` usage/configuration error (Typer default), `130` on Ctrl-C. |
| Locked output (Windows) | If `os.replace` fails because the target is in use, fail that file with "output is in use, close it and retry", delete the temporary file, continue with other inputs, and exit `1`. |
| Configuration | CLI options and `SRT_TRANSLATOR_*` environment variables only (via Typer `envvar=`). **No `.env` file support** and no `.env.example`. Precedence: CLI option > environment variable > default. |

### Models and storage

| Topic | Decision |
| --- | --- |
| Model directory | All model data lives under one directory: default per-user data dir via `platformdirs`, overridden by `--models-dir` / `SRT_TRANSLATOR_MODELS_DIR`. |
| Other library caches | The spike identifies every cache/data directory and environment variable used by argostranslate, stanza, spacy, and minisbd (packages dir, package index cache, sentence-splitter models, …). All are redirected under the model directory so that, after the first download, translation works fully offline. |
| Sentence splitter | Set `ARGOS_CHUNK_TYPE=MINISBD`, because Argos's default stanza splitter downloads `resources.json` every time a pipeline loads and fails offline (`docs/spike-notes.md` §9). Download the MiniSBD model for the source language with `httpx` (with progress) together with the Argos package, into `<models>/data/argos-translate/minisbd/`. Never use `ARGOS_CHUNK_TYPE=SPACY`: its model download runs pip in a subprocess. |
| Import order | The environment variables above are set **before** `argostranslate` is first imported (lazy import inside `translation.py`), because argostranslate reads its settings at import time. |
| Model download | Fetch the package index, download the `.argosmodel` file with `httpx` and a `rich` progress bar, verify it, then install it with `argostranslate.package.install_from_path()`. Do not use `Package.download()` (it has no progress callback). |

### Testing, CI, and release

| Topic | Decision |
| --- | --- |
| Media fixtures | Commit tiny synthetic media fixtures (a few KB each) under `tests/fixtures/`. They are generated once by a committed dev script (`scripts/make_fixtures.py`) that may call `ffmpeg`/`mkvmerge`; this script is outside `src/` and excluded from the no-subprocess rule. Document the fixtures and their provenance in `tests/fixtures/README.md`. |
| Integration test | The real Argos `en → fr` test runs in CI on one job per OS (latest supported Python), with the model directory cached. Skipped by default locally. |
| CI matrix | `ubuntu-latest`, `macos-15` (arm64), `windows-latest` × Python 3.13 and 3.14. `macos-15` is pinned instead of `macos-latest` because no `macos-latest` runner picked up a job in three CI runs on PR #10 (GitHub's macOS arm64 capacity limits); return to `macos-latest` once it is reliable. |
| Release workflow | Prepare `.github/workflows/release.yml` triggered only by `v*` tags, using PyPI trusted publishing, with a `TODO` to configure the trusted publisher. Do not create tags or releases. |
| License | MIT. |
| Scope of this run | Phases 1–5. Do **not** tag, publish a GitHub release, or publish to PyPI; leave that to the maintainer. |
| Metadata | Use clearly marked `TODO` placeholders for the repository URL, issue tracker, documentation URL, and maintainer name/email. |

### Development tooling and code quality

The agent-facing summary of these rules lives in `AGENTS.md`; keep both in sync.

| Topic | Decision |
| --- | --- |
| Formatter and import sorting | **Ruff only.** `ruff format` replaces black (black-compatible output) and Ruff's `I` rules replace isort. Do not add black or isort. |
| Linter | Ruff with `select = ["ALL"]`. The initial ignore list is limited to rules that conflict with `ruff format` (per Ruff's docs, e.g. `COM812`); `D203`/`D213` are resolved by the docstring convention. Every further global ignore needs a comment explaining why. |
| Line length | 120 for `ruff format` and `ruff check` (`line-length = 120`). `target-version = "py313"`. |
| Docstrings | Google style (`[tool.ruff.lint.pydocstyle] convention = "google"`). Public modules, classes, and functions in `src/`, `tests/`, and `scripts/` have docstrings. |
| Per-file ignores | `tests/**`: `S101` (assert) only, so tests otherwise meet the same bar (docstrings, no magic numbers, `__init__.py` in test packages). `scripts/**`: `S603`, `S607` (the fixture script calls ffmpeg/mkvmerge) and `INP001` (standalone scripts). `src/srt_translator/cli.py`: `FBT001`, `FBT002` (Typer builds flags from boolean parameters). Nothing else without a justified, separate commit. |
| Type checker | **mypy only** (replaces Pyright). `strict = true` for `src/`, `tests/`, and `scripts/`, plus `warn_unreachable` and `enable_error_code = ["ignore-without-code", "redundant-expr", "truthy-bool", "possibly-undefined"]`. `python_version = "3.13"`. |
| Untyped libraries | The spike records which dependencies ship `py.typed`. Libraries without types (expected: `argostranslate`, `srt`) get narrow `[[tool.mypy.overrides]]` with `ignore_missing_imports = true` and are used only behind small typed adapter functions/classes, so `Any` does not leak into the rest of the code. |
| Suppressions | Only `# noqa: CODE  # reason` and `# type: ignore[code]  # reason`; blanket forms are forbidden (Ruff `PGH`). Unused suppressions fail (`RUF100`, mypy `warn_unused_ignores`). The agent must not loosen tool configuration to make checks pass; any config change is its own commit with a justification in the message. |
| Tool versions | Dev tools are declared with lower bounds in `[dependency-groups] dev`; exact versions come from `uv.lock`. Upgrading Ruff or mypy is a separate `build:` commit that also fixes any new findings. |
| Dev dependencies | `ruff`, `mypy`, `pytest`, `pytest-cov`, `hypothesis`, `pre-commit`, `pip-audit`, and `respx` (if chosen over `httpx.MockTransport`). |
| Pre-commit | `.pre-commit-config.yaml` with `repo: local` hooks that call `uv run --frozen ruff format`, `uv run --frozen ruff check --fix`, `uv run --frozen mypy` (`pass_filenames: false`), and `uv lock --check`, so hook versions match `uv.lock`. Hygiene hooks from `pre-commit/pre-commit-hooks`: trailing whitespace, end-of-file, mixed line endings, YAML/TOML checks, merge conflicts, large files (all excluding `tests/fixtures/`). `default_install_hook_types = [pre-commit, commit-msg]`. |
| Commit messages | A `commit-msg` hook (e.g. `conventional-pre-commit`) enforces Conventional Commits. |
| Task runner | None. The exact `uv run …` commands are documented in `AGENTS.md`, `README.md`, and `CONTRIBUTING.md`; `uv run pre-commit run --all-files` runs every static check. |
| pytest | `--strict-markers`, `--strict-config`, `xfail_strict = true`, `filterwarnings = ["error"]` (with targeted, commented ignores for third-party warnings). Tests are split into `tests/unit/` and `tests/integration/`; the `integration` marker is deselected by default. |
| Coverage | `pytest-cov` with branch coverage on `src/srt_translator`, `fail_under = 90`, enforced in CI (`uv run pytest --cov`). Integration tests do not count towards the threshold. |
| Property-based tests | Hypothesis for pure logic: SRT parse → serialise round-trip, tag strip/restore, re-wrap (keeps line count and all words), and batching bounds. A deterministic CI profile (`derandomize = true`) is registered in `tests/conftest.py`. |
| Line endings and editor settings | `.gitattributes`: `* text=auto eol=lf`, and `tests/fixtures/** binary` so CRLF/BOM/non-UTF-8 test inputs stay byte-exact. `.editorconfig`: UTF-8, LF, final newline, trimmed trailing whitespace, 4-space indentation for Python, 2-space for YAML/TOML/Markdown lists. |
| Errors | `src/srt_translator/errors.py` defines `SrtTranslatorError` and subclasses (e.g. `InputError`, `MediaError`, `UnsupportedCodecError`, `NoSuitableStreamError`, `ModelError`, `TranslationError`, `OutputError`, `OutputClashError`, `OutputLockedError`). Library modules raise these and never print, call `sys.exit`, or raise `typer.Exit`. |
| Output and logging | Only `cli.py` writes to the console (one `rich` `Console`; errors on stderr) and maps exceptions to messages and exit codes. Other modules use `logging.getLogger(__name__)` for debug detail. `--verbose` enables DEBUG logging via `RichHandler` on stderr; it is mutually exclusive with `--quiet`. The API key is never logged. |
| Module boundaries | `av` is imported only in `media.py`; `srt` only in `srt_io.py`; `argostranslate` and `httpx` only in `translation.py` / `models.py`; `typer` and `rich` only in `cli.py` (and a progress helper it owns); `text.py`, `srt_io.py` and `languages.py` are pure (no network, no filesystem access beyond streams/paths passed in). Enforced by an AST test alongside the no-subprocess test (`tests/unit/test_architecture.py`). |
| Security and dependency updates | Dependabot (weekly, grouped, 7-day cooldown) for `github-actions` and `uv`; Ruff and mypy are left out of the groups, so each upgrade is its own PR. `pip-audit` runs against the locked dependencies in the CI lint job: `uv export --frozen --format requirements-txt --no-emit-project --quiet \| uv run pip-audit --disable-pip --require-hashes --ignore-vuln PYSEC-2026-3075 -r /dev/stdin`. `torch …+cpu` (CPU index) is reported as "not found on PyPI" and skipped; the same torch version is still audited through the macOS arm64 line, which comes from PyPI. **PYSEC-2026-3075** (CVE-2026-54499, unsafe `torch.load` fallback in stanza's model loader) is ignored because argostranslate 1.11 pins `stanza==1.10.1` and, with `ARGOS_CHUNK_TYPE=MINISBD`, never builds a stanza pipeline or loads a stanza model. Step 5 tests that `MINISBD` is always set. Remove the ignore when argostranslate allows `stanza>=1.12.2`. Ruff's `S` rules cover bandit checks. |
| CI layout | One `lint` job (ubuntu, Python 3.13): `uv lock --check`, `uv run pre-commit run --all-files`, `pip-audit`. The OS × Python matrix runs `uv run pytest --cov`, `uv build`, and the CLI smoke test. The integration test runs on one job per OS (Python 3.14), running the CLI in a fresh Python process with an audit hook, so the second, offline run proves that no connection is opened and no process is started. Actions are pinned to commit SHAs, and uv to the release line allowed by `uv_build` (`0.13.x`). |
| Agent workflow | Write or update tests together with each change (tests first where practical). Before every commit run `uv run pre-commit run --all-files` and `uv run pytest --cov`; never commit with failing checks and never use `--no-verify`. When the plan is ambiguous or contradicts reality, do not guess: record the question in `docs/open-questions.md`, commit it, and stop to ask the maintainer. Once answered, record the decision in this plan and remove the entry (delete the file when it is empty). |

## Commit Workflow (mandatory)

The implementing agent must make **many small, local commits** so the maintainer can follow progress and review or revert individual steps. Do not deliver all of the work as a single commit.

- Commit after each completed, coherent step, at minimum once per numbered item in [Implementation Order](#implementation-order), and more often when a step is large.
- Use Conventional Commits: `feat:`, `fix:`, `refactor:`, `test:`, `docs:`, `chore:`, `ci:`, `build:`. Example: `feat(media): extract SubRip cues with PyAV`.
- Each commit must leave the repository working: once the tooling exists (step 2), run `uv run pre-commit run --all-files` and `uv run pytest --cov` before committing. The `commit-msg` hook must pass; never use `--no-verify`.
- Do not mix unrelated changes in one commit (e.g. a refactor plus a new feature, or code plus unrelated docs).
- Record spike findings (supported wheels, codec behaviour, API notes) in a committed file such as `docs/spike-notes.md`.
- Work on a feature branch per feature/phase/step. Push **only that branch** and open a draft PR against `master` (`gh pr create --draft`) with a description under 1000 characters unless more is truly needed (see `AGENTS.md` → Pull requests). **Do not push to `master`**, tag, publish, or merge PRs.
- Do not commit generated artefacts, downloaded translation models, `.venv`, `.idea`, or caches. The small synthetic media fixtures in `tests/fixtures/` are the only exception.

## Starting State

The repository before the rebuild, kept for context. `translate_en_to_fr.py` and `docker-compose.yml` were deleted in Implementation Order step 7.

- The working Typer CLI is in `translate_en_to_fr.py`, but the installed `srt-translator` command points to the placeholder implementation in `src/srt_translator/__init__.py`.
- The current implementation extracts subtitles from media files, although some documentation and docstrings describe SRT input.
- `extract_subtitle_index` uses `subprocess.run` to call `ffprobe` and inspect streams.
- `extract_english_srt` uses `subprocess.run` to call `ffmpeg` and extract subtitles.
- `docker-compose.yml` starts LibreTranslate; the CLI assumes that the Docker-managed service is already reachable at `http://localhost:5001`.
- The LibreTranslate URL, language choices, and HTTP timeout (`timeout=None`) are hard-coded.
- Failed translations silently return `""`, which produces empty cues.
- SRT parsing splits text blocks on `"\n\n"`, which is fragile and can corrupt valid subtitle files or fail on them.
- `pyproject.toml` requires Python `>=3.14` and has placeholder metadata.
- There are no tests, CI workflows, linters, type checking, license, or contributor guidance. `README.md` has a short status and development section; `AGENTS.md` holds the rules for AI agents.

## Product Scope

Support these commands explicitly:

```text
srt-translator srt input.srt [more.srt ...]
srt-translator media input.mkv [more.mkv ...]
srt-translator streams input.mkv [more.mkv ...]
```

- `srt`: translates one or more standalone SRT files.
- `media`: selects a SubRip subtitle stream from each media file, extracts its cues in Python, then translates them.
- `streams`: lists the subtitle streams of each media file and whether they are supported.
- `--subtitle-stream` overrides stream selection for media files.
- Source and target languages are configurable; English to French remains the default.
- Translate locally with Argos Translate by default. `--endpoint` selects a separately managed LibreTranslate-compatible service instead.

## Phase 1: Remove Process and Docker Dependencies

This phase has the highest priority. Do not keep `subprocess.run`, shell-outs, `ffmpeg-python`, or any other wrapper that runs FFmpeg/FFprobe as a child process in application code.

1. Run a small compatibility spike before the main refactor, and record the results in `docs/spike-notes.md`:

   - Check wheel availability on Python 3.13 and 3.14 for PyAV, argostranslate, ctranslate2, sentencepiece, stanza, torch, spacy, and minisbd/onnxruntime, and run `uv pip compile --python-platform` for `x86_64-unknown-linux-gnu`, `aarch64-apple-darwin`, and `x86_64-pc-windows-msvc`. Note that runtime confirmation on macOS/Windows comes from CI.
   - Confirm the CPU-only torch index works with `uv` in the checkout on all three targets.
   - Find and verify the exact `uv tool install` command that installs the CLI globally with CPU-only torch (e.g. `--torch-backend cpu` or an explicit `--index`), from a local path and from a git URL.
   - Verify that uv `environments`/`required-environments` resolve for the three supported targets, and record the error shown on an unsupported one (e.g. `x86_64-apple-darwin`).
   - Measure on Linux: virtual-environment size with CPU-only torch, size with default PyPI torch (for the README warning), the `en → fr` model size, and local translation throughput in cues/second.
   - Verify that PyAV can enumerate streams and expose codec name, language tag, title, and forced/hearing-impaired disposition, and that demuxed `subrip` packets give the raw SRT text and correct timing (`pts`, `duration`, `time_base`).
   - Verify the argostranslate Python API for: reading the package index, installing a downloaded `.argosmodel` with `install_from_path`, loading `en → fr`, pivoting (e.g. `de → en → fr`), and translating strings.
   - List every directory and environment variable used by argostranslate, stanza, spacy, and minisbd for models and caches, and how to redirect each under the model directory.
   - Confirm that, once models are installed, translation needs no network access and spawns no subprocesses.
   - Record which runtime dependencies ship type information (`py.typed` or stubs) for the mypy configuration.

2. Replace FFprobe stream discovery with PyAV (`media.py`):

   - Open the media file with `av.open()` and inspect `container.streams.subtitles`.
   - Apply the stream selection rules from [Decisions](#behaviour).
   - Safely handle missing metadata, language tags, and disposition information.
   - `--subtitle-stream N` selects the container stream index exactly (including forced streams). Reject it if that stream is not a subtitle stream, or not `subrip`.
   - If no suitable stream exists, list the available subtitle streams (index, codec, language, title, forced/SDH flags) in the error message.
   - Implement the `streams` command on top of the same discovery code.

3. Replace FFmpeg subtitle extraction with PyAV packet demuxing and a structured SRT library:

   - Demux the selected stream's packets in-process; do not decode them.
   - Convert each packet's text and timing into structured subtitle objects (the `srt` package's `Subtitle`), without an intermediate file.
   - Preserve cue ordering, multiline text, inline formatting, speaker labels, and music markers.
   - Reject non-SubRip codecs (bitmap codecs such as PGS/VobSub, and text codecs such as ASS, mov_text, and WebVTT) with an explicit, actionable error before any output is written. OCR and other codecs are out of scope.

4. Translate locally in-process with Argos Translate (`translation.py`):

   - Add `argostranslate` as a required dependency (lower-bounded, see [Decisions](#platform-and-dependencies)). Do **not** depend on the `libretranslate` package, and do not start any HTTP server.
   - Configure the CPU-only torch index for `uv`.
   - Define a small `Translator` protocol (e.g. `translate_batch(texts: list[str]) -> list[str]`) with two implementations: `ArgosTranslator` (the default, looping over `translate()`) and `LibreTranslateHttpTranslator` (used when `--endpoint` is given).
   - Store all models and library caches under the model directory (see [Models and storage](#models-and-storage)), set the relevant environment variables before argostranslate is imported, and reuse them across runs.
   - On first use, download the required language package(s) only if missing, with `httpx` and a progress bar, then install with `install_from_path`. Report failures clearly and exit non-zero.
   - Support pivoting through English when no direct package exists, and tell the user.
   - Fail fast with a clear message if the requested language pair is not available, even via pivot.

5. Define the end-user command and dependency model:

   ```bash
   uv run srt-translator media movie.mkv
   uv run srt-translator srt captions.srt
   ```

   - The package must install all Python-level requirements.
   - Document any OS-level shared-library requirements for PyAV/ctranslate2/torch, with platform-specific instructions.
   - A normal run must not require a LibreTranslate server, Docker, FFmpeg, or an FFprobe executable. The only network access needed is the one-time model download.

6. Remove the Docker runtime model:

   - Remove `docker-compose.yml` once its replacement is implemented and documented.
   - Do not publish or require a Docker image, Docker Compose, Docker Desktop, or a container registry.
   - Do not add Docker-specific tests, and remove Docker references from user-facing documentation.

## Phase 2: Repair Packaging and CLI

1. Move the application code into `src/srt_translator/`, for example:

   ```text
   src/srt_translator/
     __init__.py
     __main__.py
     cli.py         # the only module that prints, exits, or imports typer/rich
     config.py
     errors.py      # SrtTranslatorError hierarchy
     srt_io.py
     media.py
     translation.py
     models.py
     pipeline.py    # one file: read or extract cues, translate them, write the output atomically
     text.py        # tag stripping/restoring, music detection, multiline handling
     languages.py   # ISO 639 language-tag matching for stream selection
   ```

2. Point `[project.scripts]` in `pyproject.toml` to the real Typer application (e.g. `srt_translator.cli:app`).
3. Do not copy the legacy `subprocess` code into `src/`. Keep `translate_en_to_fr.py` only as a reference, excluded from Ruff and mypy (`extend-exclude` / `exclude`, with a comment saying it is removed in step 7), and delete it once its behaviour has been reimplemented.
4. Verify that `uv run srt-translator --help` and `uv run python -m srt_translator --help` run the packaged CLI.
5. Keep top-level repository files limited to configuration, documentation, and project tooling.
6. Set `requires-python = ">=3.13,<3.15"`, update `.python-version` to `3.13`, and regenerate `uv.lock`.
7. Set up the development tooling from [Development tooling and code quality](#development-tooling-and-code-quality): the dev dependency group, Ruff, mypy, pytest and coverage configuration in `pyproject.toml`, `.pre-commit-config.yaml` (including the `commit-msg` hook), `.gitattributes`, and `.editorconfig`. Install the hooks with `uv run pre-commit install`. Each of these is its own small commit, and the repository passes every check after each one.
8. Add `errors.py` with the exception hierarchy and wire `cli.py` to map exceptions to exit codes and messages.

## Phase 3: Make Translation Reliable

1. Replace the manual `"\n\n"` subtitle splitting with a robust SRT parser and serialiser (the `srt` package). Handle a UTF-8 BOM, CRLF line endings, `--encoding`, and blank or malformed cues gracefully. Always write UTF-8 without BOM, with LF line endings.
2. Preserve timings, multiline cues, inline formatting, speaker labels, and music markers.
3. Configure translation behaviour through CLI options and environment variables (prefix `SRT_TRANSLATOR_`, e.g. `SRT_TRANSLATOR_ENDPOINT`):

   ```text
   --endpoint             Remote LibreTranslate-compatible URL (disables local Argos)
   --api-key              Optional API key for --endpoint (sent in the JSON body; never logged)
   --source-language      Default: en
   --target-language      Default: fr
   --timeout              HTTP read timeout in seconds, remote mode (default: 60; connect: 10)
   --retries              Remote retry attempts for transient errors (default: 3)
   --batch-size           Cues per translation batch (default: 32)
   --max-chars            Max characters per remote request (default: 2000)
   --output               Only valid with a single input
   --output-dir           Directory for outputs (exclusive with --output)
   --force                Overwrite existing output
   --encoding             Input SRT encoding (default: utf-8)
   --keep-source          Media only: also write the extracted source SRT
   --subtitle-stream      Media only: exact container stream index
   --models-dir           Model and cache storage directory
   --quiet                Only print errors
   --verbose              Debug logging to stderr (exclusive with --quiet)
   ```

   Precedence: CLI option > environment variable > default. No `.env` file is read.

4. Use bounded HTTP connect/read timeouts in remote mode, never `timeout=None`. Retry transient failures as described in [Decisions](#behaviour).
5. Treat non-success HTTP responses, invalid response payloads, mismatched batch result counts, connection failures, and Argos errors as actionable errors with non-zero exits. Never silently substitute `""`.
6. Translate cues in batches bounded by `--batch-size` and, in remote mode, `--max-chars`. Show a progress bar per input file on a TTY, with an overall summary (files, cues, duration).
7. Do not write incomplete output files if translation fails. Write to a temporary file in the destination directory, then atomically replace the target (`os.replace`) only after all cues succeed. Clean up temporary files on failure and on Ctrl-C. Handle a locked target on Windows as described in [Decisions](#behaviour).
8. Music, formatting, and multiline behaviour follow [Decisions](#behaviour). Document it in the README, including what formatting can be lost. Print the per-file formatting-loss summary warning.
9. Refuse to overwrite existing output by default; require `--force` to replace it.
10. Detect output clashes across all inputs before any translation starts.
11. With multiple inputs, process each file independently. Report every failure, continue with the remaining files, and exit `1` if any file failed.

## Phase 4: Tests and Quality Controls

1. Use the dev tooling set up in Phase 2 (pytest, pytest-cov, Hypothesis, Ruff, mypy, pre-commit). Keep branch coverage of `src/srt_translator` at 90 % or more.
2. Cover:

   - SRT parsing and serialisation, including BOM, CRLF, and non-UTF-8 input with and without `--encoding`.
   - LF/UTF-8 output on every OS.
   - Multiline cues: dialogue-dash lines, joined-and-rewrapped lines.
   - Formatting (HTML-style and ASS override tags), music (`♪`, `♫`), and dropping of truly empty cues.
   - The formatting-loss count and summary warning (and its suppression with `--quiet`).
   - Batching, including partial final batches, the `--max-chars` cap, oversized single cues, and mismatched result counts.
   - Remote HTTP translation: success, HTTP error, timeout, connection error, malformed payloads, retries with backoff and `Retry-After` (use `httpx.MockTransport` or `respx`; no real sleeps).
   - Argos translator: model-missing, download/install failure, pivoting, and unsupported-language paths (use fakes, with no real downloads in unit tests).
   - Environment setup for model/cache directories happens before argostranslate is imported.
   - PyAV stream discovery with missing metadata, multiple language streams, SDH and forced streams, no language match, and `--subtitle-stream` overrides.
   - The `streams` command output.
   - SubRip packet extraction (timing and raw text), and clear rejection of non-SubRip and bitmap streams.
   - Temporary-file cleanup, output-file conflicts, in-run output clashes, `--output`/`--output-dir`, `--keep-source`, and `--force`.
   - Multiple inputs with one failing file, and exit codes.
   - CLI help and core command behaviour (use `typer.testing.CliRunner`), including `--verbose`/`--quiet` exclusivity and that the API key never appears in output or logs.
   - Exception-to-exit-code mapping in `cli.py`.
   - Hypothesis properties for the pure logic listed in [Development tooling and code quality](#development-tooling-and-code-quality).

3. Use small committed synthetic media fixtures in `tests/fixtures/`, generated by `scripts/make_fixtures.py` (see [Decisions](#testing-ci-and-release)), covering at least: one SubRip stream; multiple SubRip streams with different languages, SDH and forced flags; missing language tags; an ASS stream; a bitmap stream (PGS or VobSub). Use fake PyAV objects where a fixture is impractical.
4. Add AST-based regression tests that assert application code in `src/`:
   - never imports `subprocess` or calls `os.system`/`os.popen`/`os.exec*`/`os.spawn*`;
   - respects the module boundaries (which modules may import `av`, `argostranslate`, `httpx`, `typer`, `rich`);
   - does not call `print`, `sys.exit`, or `typer.Exit` outside `cli.py`.
5. Add an integration test in `tests/integration/`, marked `@pytest.mark.integration`, that runs a real Argos `en → fr` translation on a small SRT. Deselected by default locally; run it in CI on one job per OS with the model directory cached.
6. Add `.github/workflows/ci.yml` for pull requests and pushes, without Docker services:
   - `lint` job (ubuntu, Python 3.13): `uv lock --check`, `uv run pre-commit run --all-files` (Ruff format check, Ruff lint, mypy, hygiene hooks), and `pip-audit`.
   - `test` matrix (`ubuntu-latest`, `macos-15`, `windows-latest` × Python 3.13 and 3.14): `uv run pytest --cov`, `uv build`, and a CLI smoke test (`uv run srt-translator --help`).
   - `integration` job per OS (Python 3.14) with the model directory cached.
   - Cache uv artefacts.
7. Add `.github/dependabot.yml` (weekly, grouped) for `github-actions` and `uv`.

## Phase 5: Open-Source Readiness

1. Write `README.md` with:

   - Purpose and supported workflows (`srt`, `media`, `streams`).
   - A one-command Python quick start (`uv run` from a checkout) and the verified `uv tool install` command with CPU-only torch.
   - A note that pip and pipx are unsupported: they work but pull the default PyPI torch (several GB on Linux).
   - Local development setup, including regenerating media fixtures.
   - Input/output examples.
   - CLI configuration reference, environment variables, and precedence.
   - Platform notes: supported OSes (macOS: Apple Silicon with macOS 14 or later only), the agreed Intel macOS wording, measured install and model sizes, expected local translation speed, and model storage (location, first-run download, offline use afterwards).
   - Subtitle handling: music cues, formatting and ASS tags, multiline/dialogue handling, and what can be lost.
   - Troubleshooting and known limitations, including the unsupported-platform resolver error, that only SubRip embedded streams are supported, and exit codes.
   - Guidance on translation quality (including pivoted pairs), privacy (local mode keeps text on the machine; `--endpoint` sends it to a remote server), and copyright.
   - Third-party licences: PyAV wheels bundle FFmpeg (LGPL); Argos language models have their own licences.

2. Add an MIT `LICENSE` (copyright holder placeholder: `TODO: maintainer name`).

3. Complete the `pyproject.toml` metadata:

   - A meaningful description.
   - `TODO` placeholder URLs for the repository, issue tracker, and documentation.
   - SPDX license metadata (`license = "MIT"`).
   - Keywords and classifiers (Linux, macOS, Windows, Python 3.13 and 3.14).
   - A `TODO` placeholder maintainer name/email, replacing `14214370+neoCheck@users.noreply.github.com`.

4. Add community files:

   ```text
   CONTRIBUTING.md
   SECURITY.md
   CODE_OF_CONDUCT.md
   .github/ISSUE_TEMPLATE/
   .github/PULL_REQUEST_TEMPLATE.md
   ```

   `CONTRIBUTING.md` repeats the development commands and rules from `AGENTS.md` for humans (setup, `pre-commit install`, checks, Conventional Commits, suppression policy, coverage threshold). The PR template has a checklist for them.

5. Add small, synthetic, copyright-safe example files and test fixtures. Do not include copyrighted film or television subtitles without clear redistribution rights.
6. Adopt semantic versioning and add `CHANGELOG.md` (Keep a Changelog format) with an `Unreleased` section.
7. Prepare `.github/workflows/release.yml` (PyPI trusted publishing, triggered only by `v*` tags) with a `TODO` to configure the trusted publisher. **Do not** create tags, releases, or publish anything.

## Implementation Order

Make at least one commit at the end of each step (see [Commit Workflow](#commit-workflow-mandatory)).

1. Run the PyAV and argostranslate compatibility spike for Python 3.13+ (Linux runtime; macOS/Windows via resolution); commit `docs/spike-notes.md`.
2. Set up the package skeleton and tooling, in several small commits: bump `requires-python`, configure the CPU-only torch index and uv platform `environments`, add the dev dependency group and the Ruff/mypy/pytest/coverage configuration (excluding the legacy script), pre-commit with the `commit-msg` hook, `.gitattributes`, and `.editorconfig`; then add `cli.py` (Typer app with `srt`, `media`, `streams` stubs), `__main__.py`, `errors.py`, and point the console entry point at `srt_translator.cli:app`. Every check passes at the end of each commit.
3. Introduce the structured SRT parser/serialiser, encoding handling, and the text-processing rules (tags, music, multiline), with tests.
4. Add the media fixtures and their generator script; reimplement the legacy media discovery and extraction with PyAV packet demuxing and structured subtitle objects; add the `streams` command, with tests.
5. Implement the `Translator` protocol, local Argos translation with model/cache management, download progress and pivoting, and the `--endpoint` HTTP translator with batching and retries, with tests.
6. Implement the `srt` and `media` subcommands, multiple inputs, output naming, `--output-dir`, clash detection, `--force`, `--keep-source`, atomic writes, progress/`--quiet`/`--verbose`, and exit codes.
7. Delete `translate_en_to_fr.py` (and its Ruff/mypy exclusions), `docker-compose.yml`, and all Docker-first instructions.
8. Add the AST regression tests (no subprocess, module boundaries, no printing outside `cli.py`), the integration test, the GitHub Actions CI workflow (lint job + test matrix), and Dependabot.
9. Add the README, license, project metadata, changelog, community documentation, and the (untriggered) release workflow.
10. Final pass: run all checks, verify the Definition of Done, and summarise remaining TODO placeholders for the maintainer. Do not tag or publish.

## Definition of Done

- `srt-translator --help` runs the real packaged CLI.
- Users can translate one or more standalone SRT files, or the embedded SubRip stream of one or more media files, and can list a media file's subtitle streams.
- Application code does not use `subprocess`, FFmpeg/FFprobe shell-outs, Docker, or Docker Compose.
- A standard invocation translates locally in-process with Argos Translate on CPU, downloads models only on first use (with progress), and afterwards works offline.
- Checkout (`uv run`) and `uv tool install` installs use CPU-only torch. The README documents both, marks pip/pipx as unsupported, states measured install size and speed, and explains that macOS support is limited to Apple Silicon with macOS 14 or later.
- Unsupported platforms fail at resolution with a clear uv message, covered in troubleshooting.
- Users can instead provide `--endpoint` to use a remote LibreTranslate-compatible service, which the CLI never tries to manage.
- Translation is batched (remote) and shows a progress bar on a TTY.
- Errors are actionable and exit codes follow the agreed convention. The tool never silently produces empty subtitle content or incomplete output files.
- Automated checks run on every pull request on Linux, macOS, and Windows × Python 3.13 and 3.14, without Docker.
- `uv run pre-commit run --all-files` (Ruff format, Ruff lint with `ALL`, mypy strict, hygiene hooks) and `uv run pytest --cov` (branch coverage ≥ 90 %) pass, with no blanket or unexplained suppressions.
- `AGENTS.md`, `CONTRIBUTING.md`, and the plan agree on commands and rules.
- A new user can run the documented Python command without Docker, FFmpeg, FFprobe, or a separately started translation server.
- Repository documentation, MIT licensing, security reporting, and contribution guidance are ready for a public release, with TODO placeholders clearly listed for the maintainer.
- The work is recorded as a series of small Conventional Commits, not a single commit, delivered through draft PRs from feature branches. Nothing has been pushed to `master`, tagged, or published.
