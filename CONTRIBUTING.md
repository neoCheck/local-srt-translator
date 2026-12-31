# Contributing

Thank you for helping with local-srt-translator! Bug reports, documentation fixes and code are all welcome. For a larger change, please open an issue first so we can agree on the approach before you spend time on it.

By taking part you agree to follow the [Code of Conduct](CODE_OF_CONDUCT.md). Report security issues privately, as described in [`SECURITY.md`](SECURITY.md). Contributions are accepted under the project's [MIT License](LICENSE).

AI coding agents follow [`AGENTS.md`](AGENTS.md), which contains the same rules; keep the two files in agreement.

## Setup

You need [uv](https://docs.astral.sh/uv/) 0.9.19 or later and Git. uv installs a suitable Python (3.13 or 3.14) itself. The supported platforms are listed in the [README](README.md#platform-notes).

```bash
git clone https://github.com/neoCheck/local-srt-translator.git
cd local-srt-translator
uv sync                       # create .venv with the runtime and development dependencies from uv.lock
uv run pre-commit install     # install the pre-commit and commit-msg hooks
```

Use `uv` for everything. Do not call `pip` or `python -m venv` directly, and do not add black, isort, Pyright, or a task runner (Makefile, nox, poe).

## Checks

```bash
uv run pre-commit run --all-files         # ruff format, ruff check, mypy, hygiene hooks, uv lock --check
uv run ruff format                        # format (the only formatter)
uv run ruff check --fix                   # lint, including import sorting
uv run mypy                               # strict type checking of src, tests and scripts
uv run pytest --cov                       # unit tests with branch coverage (fails under 90 %)
uv run pytest -m integration              # real Argos en→fr translation (downloads a model once)
uv run local-srt-translator --help        # smoke test
uv build                                  # build the sdist and wheel
uv export --frozen --format requirements-txt --no-emit-project --quiet \
  | uv run pip-audit --disable-pip --require-hashes --ignore-vuln PYSEC-2026-3075 -r /dev/stdin
                                          # audit the locked dependencies (see "Security audit")
```

Before every commit, `uv run pre-commit run --all-files` and `uv run pytest --cov` must pass, with coverage at or above 90 %. pre-commit only checks files Git knows about, so `git add` new files first. Never commit with failing checks, and never use `--no-verify`.

The integration test is deselected by default. It stores the model in `LOCAL_SRT_TRANSLATOR_MODELS_DIR` if set, otherwise in the per-user model directory. GitHub Actions (`.github/workflows/ci.yml`) runs all of these checks on every pull request: a lint job, unit tests and a build on Linux, macOS and Windows with Python 3.13 and 3.14, and the integration test on each OS.

## Code rules

### Tooling

- **Formatting and imports:** Ruff only. Line length 120, target Python 3.13.
- **Linting:** Ruff with every rule enabled (`select = ["ALL"]`) and Google-style docstrings. Public modules, classes and functions in `src/`, `tests/` and `scripts/` have docstrings. The only per-file ignores are `S101` (assert) in `tests/`, `INP001` (standalone scripts) in `scripts/`, and `FBT001`/`FBT002` (Typer flags) in `src/local_srt_translator/cli.py`.
- **Types:** mypy in strict mode everywhere, plus `warn_unreachable` and the `ignore-without-code`, `redundant-expr`, `truthy-bool` and `possibly-undefined` error codes. Libraries without type information (`argostranslate`, `srt`) get a narrow `ignore_missing_imports` override and are used only behind small typed adapters, so `Any` does not spread.
- **Suppressions:** only `# noqa: CODE  # reason` and `# type: ignore[code]  # reason`, always with a reason. Blanket `# noqa` or `# type: ignore` are rejected, and so are unused suppressions.
- **Do not loosen the configuration to make a check pass.** Fix the code. If a configuration change is really needed, make it a separate commit whose message explains why.

### Code conventions

- Use modern Python: `X | None`, `list[str]`, `type` aliases, `pathlib`. Typer options use the `Annotated[...]` style.
- Library modules raise subclasses of `LocalSrtTranslatorError` from `errors.py`. They never print, call `sys.exit`, or raise `typer.Exit`, and they log with `logging.getLogger(__name__)`. Never log the API key.
- Only `cli.py` writes to the console (one `rich` `Console`, errors on stderr) and turns exceptions into exit codes: `0` success, `1` a file failed, `2` usage or configuration error, `130` Ctrl-C.
- Never replace a failed translation with an empty string, and never leave a partial output file: write to a temporary file, then `os.replace` it. Output files are UTF-8 without a byte order mark, with LF line endings on every OS.

### Architecture boundaries

`tests/unit/test_architecture.py` checks these rules by reading the source code. If a rule changes, update its rule tables in the same commit.

- No `subprocess`, `os.system`, `os.popen`, `os.exec*` or `os.spawn*` anywhere in `src/`: no FFmpeg or FFprobe executables, no Docker.
- `av` is imported only in `media.py`, and `srt` only in `srt_io.py`.
- `argostranslate` and `httpx` are imported only in `translation.py` and `models.py`. `argostranslate` is imported lazily, after the model and cache environment variables are set, including `ARGOS_CHUNK_TYPE=MINISBD` (never `SPACY`).
- `typer` and `rich` are imported only in `cli.py`. Only `cli.py` calls `print`, `sys.exit` or `typer.Exit`, or touches `sys.stdout` and `sys.stderr`.
- `text.py`, `srt_io.py` and `languages.py` are pure: no network access, and no file access beyond the streams and paths passed in.

### Tests

- Add or update tests with every change, before the code where practical.
- Unit tests never use the network or download models. Use the Argos fakes in `tests/unit/argos_fakes.py`, `httpx.MockTransport` for HTTP, and injected clocks and sleepers instead of real sleeps.
- Use Hypothesis for pure logic (SRT round-trips, tag handling, re-wrapping, batching bounds).
- pytest runs with `--strict-markers`, `--strict-config`, `xfail_strict`, and warnings as errors.
- Tests must pass on Linux, macOS and Windows: use `pathlib`, compare bytes when checking line endings, and do not assume a POSIX shell.

### Fixtures and example files

The media files in `tests/fixtures/` are generated by `scripts/make_fixtures.py` with PyAV and committed; [`tests/fixtures/README.md`](tests/fixtures/README.md) describes each one. Do not edit them by hand: change the script, then run `uv run python scripts/make_fixtures.py`.

**Never commit copyrighted subtitles**, not even a few lines from a film or series. Write your own synthetic cues for fixtures, examples and bug reports.

## Commits and pull requests

- Make small, coherent commits with [Conventional Commit](https://www.conventionalcommits.org/) messages: `feat:`, `fix:`, `refactor:`, `test:`, `docs:`, `chore:`, `ci:` or `build:`, with an optional scope, e.g. `feat(media): extract SubRip cues with PyAV`. The `commit-msg` hook checks this.
- Work on a branch named `<type>/<short-slug>`, e.g. `fix/windows-locked-output`, and open the pull request against `master`. Fill in the pull request template.
- Changes reach `master` only through a pull request that the code owner (`.github/CODEOWNERS`, @neoCheck) approves; only the maintainer merges. Pull requests are squash- or rebase-merged, so `master` has a linear history without merge commits.
- Add user-visible changes to the `Unreleased` section of [`CHANGELOG.md`](CHANGELOG.md).
- Keep documentation in step with the code: the README for users, this file and `AGENTS.md` for contributors.

## Dependencies

- Declare every package you import directly in `pyproject.toml`, with a lower bound (and an upper bound on the major version where sensible). Exact versions live in `uv.lock`. Do not pin with `==`.
- After changing dependencies, run `uv lock` and commit `uv.lock` with the change.
- Ruff and mypy versions come from `uv.lock`. Upgrading either is its own `build:` commit that also fixes any new findings; Dependabot opens a separate pull request for each.

### Security audit

The lint job runs `pip-audit` on the locked dependencies. Two results need explaining:

- `torch …+cpu` from the CPU-only PyTorch index is reported as "not found on PyPI" and skipped. The same torch version is still audited through the macOS line, which comes from PyPI.
- **PYSEC-2026-3075** (CVE-2026-54499, an unsafe `torch.load` fallback in stanza's model loader) is ignored. argostranslate 1.11 pins `stanza==1.10.1`, but with `ARGOS_CHUNK_TYPE=MINISBD` it never builds a stanza pipeline or loads a stanza model; a unit test checks that `MINISBD` is always set. Remove the ignore, here, in `AGENTS.md` and in `ci.yml`, once argostranslate allows `stanza>=1.12.2`.

## Design decisions

These decisions were agreed with the maintainer. Do not change one without discussing it in an issue first; once a change is agreed, update this section in the same pull request.

### Platform and packaging

| Topic | Decision and reason |
| --- | --- |
| Translation engine | Argos Translate is called in-process. There is no LibreTranslate server, background thread or port. `--endpoint` uses a separately managed LibreTranslate-compatible service, which the CLI never starts or stops. |
| Python | `>=3.13,<3.15`. The cap exists because onnxruntime (argostranslate → minisbd) ships no Python 3.15 wheels; raise it when it does. CI tests 3.13 and 3.14. |
| Required dependencies | The whole local translation stack (argostranslate, and through stanza, PyTorch) is a required dependency, not an extra. `torch>=2.5` is declared directly although it is never imported, because `[tool.uv.sources]` applies only to direct dependencies, and that is what points it at the CPU-only PyTorch index. |
| Install paths | Only `uv run` from a checkout and `uv tool install --torch-backend cpu` are supported; both give CPU-only torch. `--torch-backend` works with `uv tool` since uv 0.9.19. An install from a wheel without it pulls the CUDA build (about 5.7 GB instead of 1.4 GB on Linux). pip and pipx are unsupported for the same reason. |
| Platforms | Linux x86_64 (glibc 2.28+), macOS 14+ on Apple Silicon, Windows x64, declared in `[tool.uv] environments` and `required-environments`. torch and onnxruntime publish no Intel macOS wheels, and only `macosx_14_0_arm64` wheels for Apple Silicon. `environments` markers cannot express a macOS version, so macOS 13 is only documented. CPU only, no `--device` option. |
| Name | `local-srt-translator` everywhere: the distribution, the command, the model directory, the import package `local_srt_translator`, the `LOCAL_SRT_TRANSLATOR_*` environment variables, and the base exception `LocalSrtTranslatorError`. The name without `local-` is taken on PyPI. |
| Merging | `.github/CODEOWNERS` makes @neoCheck the owner of every file. A ruleset on `master` requires a pull request with code-owner approval; repository admins may merge their own pull requests without it, since GitHub does not let authors approve their own pull requests. Another ruleset blocks force-pushes and deletion and requires a linear history, with no exceptions. Merge commits are disabled. |
| CI runners | `macos-15` instead of `macos-latest`, because no `macos-latest` runner picked up a job in three runs (GitHub's macOS arm64 capacity). Return to `macos-latest` once it is reliable. Actions are pinned to commit SHAs, and uv to the `0.13.x` line that `uv_build` allows. |
| CI retries | `retry.yml` re-runs a finished CI run when a job was cancelled before any step ran ("The job was not acquired by Runner of type hosted", GitHub's macOS arm64 capacity shortage, actions/runner-images#15291), at most until attempt 5. Runs that a person or the concurrency group cancelled (run conclusion `cancelled`) are not retried; the no-runner failure is recorded as the run conclusion `failure`. `workflow_run` fires on the default branch only, so the retry is active from the merge commit on `master`. |

### Behaviour

| Topic | Decision and reason |
| --- | --- |
| Embedded subtitles | SubRip only; every other codec is rejected before any output is written. Packets are read raw with `container.demux(stream)` and never decoded, because FFmpeg's decoder turns SubRip text into ASS markup. Invalid UTF-8 fails the file. |
| Cues without a duration | A packet with duration `0` ends when the next cue with a later start begins, but lasts at most 5 s (5 s if no cue starts later). |
| Stream selection | Non-forced SubRip streams only; a single candidate is used. Otherwise prefer a language tag matching `--source-language` (ISO 639-1 and both 639-2 B/T codes), then non-SDH, then the lowest index; fail with a stream listing if none matches. Forced streams need `--subtitle-stream`. |
| Outputs | `<stem>-<target>.srt` next to the input, `--output` (single input) or `--output-dir` (must exist). Clashes between inputs, or with an input, are reported before any model loads, and `--force` does not override them. `--keep-source` writes next to the output. Output is UTF-8 without BOM, LF, written atomically. |
| Input encoding | UTF-8 (BOM-aware) by default, `--encoding` otherwise. No auto-detection. |
| Cue text rules | Music cues (`♪`, `♫`) and formatting-only cues are copied. Dialogue-dash lines are translated separately. Upper-case speaker labels (at most 30 characters, at least two letters, no lower case) are kept, because Argos drops them. Other lines are joined and re-wrapped to the same line count. Whole-cue or whole-line tags and leading ASS tags are restored; inner ones are dropped and counted in one warning per file. Empty cues are dropped and the rest renumbered, because `srt.compose()` cannot keep them. |
| Batching and retries | Remote: batches bounded by `--batch-size` (32) and `--max-chars` (2000); one longer cue goes alone. Read timeout 60 s, connect 10 s; retry 429, 5xx, timeouts and connection errors up to 3 times, backing off from 1 s (doubling, at most 30 s) or per `Retry-After` (at most 120 s). Local: one cue at a time, as argostranslate has no batch API. |
| Language pairs | Installed packages are used whenever they cover the pair, directly or through English, so no network access is needed. The package index is fetched only when something is missing, and a direct package is then preferred to a pivot. Same source and target, or an uncovered pair, is a configuration error (exit `2`). |
| Configuration | CLI options and `LOCAL_SRT_TRANSLATOR_*` environment variables only, CLI first. No `.env` file. |
| Exit codes | `0` success, `1` a file failed (the others continue), `2` usage or configuration error, `130` Ctrl-C. On Windows, a locked output fails that file with "close it and retry". |

### Models and storage

| Topic | Decision and reason |
| --- | --- |
| Model directory | Everything goes under one directory (`platformdirs` user data dir, or `--models-dir`). `models.model_environment()` sets `XDG_DATA_HOME`, `XDG_CONFIG_HOME`, `XDG_CACHE_HOME`, `ARGOS_PACKAGES_DIR`, `STANZA_RESOURCES_DIR`, `TORCH_HOME` and `HF_HOME` below it, so argostranslate, MiniSBD, onnxruntime, stanza, torch and Hugging Face write nothing elsewhere. The `platformdirs` default is computed before `XDG_*` change, as platformdirs reads them on Linux. The integration test `test_nothing_is_written_outside_the_models_dir` checks this on every OS by pointing the per-user and temporary directories at an empty sandbox. |
| Telemetry | `ORT_DISABLE_TELEMETRY=1` is always set. Since 1.29, onnxruntime sends telemetry by default on Linux and macOS: importing it contacts `mobile.events.data.microsoft.com` and writes a device ID and an event database (under `$XDG_CACHE_HOME`, or `~/Library/Application Support` on macOS, in `Microsoft/DeveloperTools/.onnxruntime`) and a `.ses` file in the temporary directory. This happens in native code, so the Python audit hook of the integration tests does not see it. On Windows it uses the system's event tracing instead. |
| Sentence splitter | `ARGOS_CHUNK_TYPE=MINISBD`, always. Argos's default stanza splitter downloads `resources.json` every time a pipeline loads, so it fails offline; the SpaCy splitter's model download runs pip in a subprocess. |
| Import order | argostranslate reads its settings, creates its directories and sets `KMP_DUPLICATE_LIB_OK` at import time, so it is imported lazily, after the environment is set. |
| Downloads | The index and packages are fetched with `httpx` (timeouts, progress bar), not with argostranslate: `update_package_index()` has no timeout and swallows errors, `get_available_packages()` recurses forever offline, and `Package.download()` has no progress callback. The index has no checksums, so a package is checked for its size, ZIP integrity, safe paths, a single top-level directory and the expected language pair, then installed with `install_from_path()`. |

### Library notes

- **PyAV 19:** use `stream.codec_context.codec.canonical_name` for the codec (`stream.codec.name` is the decoder name, e.g. `srt`). `time_base` is an `AVRational`, falsy `AVRational(0, 1)` when unset; build exact times with `Fraction(tb.numerator, tb.denominator)`. The last packet of a stream is a flush packet (`pts is None`). MP4 cannot carry SubRip.
- **srt:** `compose()` with its defaults sorts cues and silently drops empty cues and cues that do not end after they start, so `srt_io.compose_srt()` numbers the cues itself and passes `reindex=False`. `parse()` may fold malformed blocks into the previous cue.
- **stanza 1.10.1** emits a `SyntaxWarning` on its first, uncompiled import, which pytest's `filterwarnings = ["error"]` turns into a `SyntaxError`. The integration test runs the CLI in a separate Python process, so it is not affected; a test that imports argostranslate in the pytest process needs a targeted warning filter.

### Open items

- On Windows, the sandbox test only covers directories found through environment variables, not through the known-folder API or the registry.
- Hearing-impaired streams are recognised by the SDH disposition flag only, not by their title.

## Releases (maintainers)

The project follows [Semantic Versioning](https://semver.org/).

1. Move the `Unreleased` entries in `CHANGELOG.md` under a new version heading with the date.
2. Set the version with `uv version X.Y.Z` (it updates `pyproject.toml` and `uv.lock`), and merge both changes to `master`.
3. Tag the merge commit `vX.Y.Z` and push the tag. `.github/workflows/release.yml` checks that the tag matches the version, builds the sdist and wheel, and publishes them to PyPI with trusted publishing.

PyPI trusts `release.yml` with the `pypi` environment (trusted publishing), so no API token is stored. The publish job waits for the maintainer's approval of that environment.
