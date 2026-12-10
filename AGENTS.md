# AGENTS.md

Instructions for AI coding agents working in this repository. The agreed design decisions are in the **Design decisions** section of `CONTRIBUTING.md`; they take precedence over anything here. Keep this file in sync with `CONTRIBUTING.md`.

## Project

`local-srt-translator` (import package `local_srt_translator`) is a Python CLI that translates SubRip (`.srt`) subtitles, either from standalone files or from the SubRip stream embedded in a media file. Translation runs locally and in-process with Argos Translate by default; `--endpoint` switches to a remote LibreTranslate-compatible HTTP API.

User documentation is in `README.md`, contributor rules and design decisions in `CONTRIBUTING.md`, and user-visible changes in `CHANGELOG.md` (add them under `Unreleased`).

## Layout

```text
src/local_srt_translator/   application package (cli, errors, srt_io, media, translation, models, pipeline, text, languages)
tests/unit/                 fast tests, no network
tests/integration/          real Argos translation, marked `integration`, deselected by default
tests/fixtures/             tiny synthetic media/SRT fixtures (byte-exact, binary in git)
scripts/                    dev scripts (e.g. make_fixtures.py), never imported by src/
examples/                   synthetic example files shown in the README (checked by tests/unit/test_examples.py)
.github/                    workflows/ci.yml (lint, test matrix, integration), workflows/release.yml (v* tags only),
                            dependabot.yml, CODEOWNERS, issue forms, PR template
```

## Commands

Use `uv` for everything. Do not call `pip`, `python -m venv`, black, isort, or Pyright.

```bash
uv sync                                   # install runtime + dev dependencies
uv run pre-commit install                 # installs pre-commit and commit-msg hooks
uv run pre-commit run --all-files         # ruff format, ruff check, mypy, hygiene hooks, uv lock --check
uv run ruff format                        # format (replaces black)
uv run ruff check --fix                   # lint, including import sorting (replaces isort)
uv run mypy                               # strict type checking (src, tests, scripts)
uv run pytest --cov                       # unit tests with branch coverage (fail under 90 %)
uv run pytest -m integration              # real Argos en→fr test (downloads a model once)
uv run local-srt-translator --help        # smoke test
uv export --frozen --format requirements-txt --no-emit-project --quiet \
  | uv run pip-audit --disable-pip --require-hashes --ignore-vuln PYSEC-2026-3075 -r /dev/stdin
                                          # audit locked deps (ignore justified in CONTRIBUTING.md)
uv build                                  # build sdist + wheel
```

`pytest -m integration` stores the model in `LOCAL_SRT_TRANSLATOR_MODELS_DIR` if set, otherwise in the per-user model directory. CI (`.github/workflows/ci.yml`) runs these same commands on every pull request.

## Before every commit

1. `uv run pre-commit run --all-files` passes.
2. `uv run pytest --cov` passes, with coverage at or above 90 %.
3. The commit is small, coherent, and uses a Conventional Commit message (`feat:`, `fix:`, `refactor:`, `test:`, `docs:`, `chore:`, `ci:`, `build:`), e.g. `feat(media): extract SubRip cues with PyAV`. The `commit-msg` hook enforces this.

Never commit with failing checks. Never use `--no-verify`. Commit at least once per coherent step, and more often for large changes.

## Pull requests

Every time you are asked to implement a feature or change, deliver it as a draft PR:

1. Start from an up-to-date `master` and create a branch named `<type>/<short-slug>`, e.g. `feat/media-extraction` or `chore/step-2-tooling`.
2. Do the work as small Conventional Commits on that branch (see above).
3. Push **only that branch**: `git push -u origin <branch>`. Never push to `master`, never force-push a branch you did not create, and never push tags.
4. Open a draft PR against `master` with `gh pr create --draft --base master --title "<conventional title>" --body-file <file>`.
5. Keep the PR description **under 1000 characters**; go longer only when the change truly needs it (e.g. a large phase or a breaking change). Use this shape:

   ```markdown
   ## Summary
   What this PR does and why (1–3 sentences; link the issue if there is one).

   ## Changes
   - Key change 1
   - Key change 2

   ## Checks
   - [x] `uv run pre-commit run --all-files`
   - [x] `uv run pytest --cov` (coverage ≥ 90 %)

   ## Notes
   Open questions, follow-ups, or TODOs (omit if none).
   ```

6. Do not mark the PR ready for review, merge it, or close it. That is for the maintainer.
7. Report the PR URL at the end of your reply.

## Tooling rules

- **Formatting and imports:** Ruff only (`ruff format`, Ruff `I` rules). Line length 120, target `py313`.
- **Linting:** Ruff `select = ["ALL"]`, Google docstring convention. Per-file ignores are limited to:
  - `tests/**`: `S101`;
  - `scripts/**`: `INP001`;
  - `src/local_srt_translator/cli.py`: `FBT001`, `FBT002`.
- **Types:** mypy `strict = true` everywhere, plus `warn_unreachable` and extra error codes (see `CONTRIBUTING.md`). Untyped libraries (e.g. `argostranslate`, `srt`) get narrow `ignore_missing_imports` overrides and are used only behind small typed adapters, so `Any` does not leak.
- **Suppressions:** only `# noqa: CODE  # reason` and `# type: ignore[code]  # reason`. No blanket `# noqa` or `# type: ignore`. Unused suppressions fail the checks.
- **Do not loosen configuration to make checks pass.** Fix the code instead. If a config change is truly needed, make it a separate commit explaining why.
- **Tool upgrades:** Ruff/mypy versions come from `uv.lock`. Upgrading one is its own `build:` commit that fixes any new findings.
- **Dependencies:** lower bounds in `pyproject.toml` (upper bounds on majors where sensible), exact versions in `uv.lock`. No `==` pins. Declare every package you import directly.

## Code conventions

- Python `>=3.13,<3.15` (capped until onnxruntime ships 3.15 wheels; see `CONTRIBUTING.md`). Use modern syntax (`X | None`, `list[str]`, `type` aliases, `pathlib`).
- Typer options use the `Annotated[...]` style.
- Errors: raise subclasses of `LocalSrtTranslatorError` from `errors.py`. Library modules never print, call `sys.exit`, or raise `typer.Exit`.
- Output: only `cli.py` writes to the console (one `rich` `Console`, errors on stderr) and maps exceptions to exit codes (`0` success, `1` a file failed, `2` usage/config error, `130` Ctrl-C).
- Logging: other modules use `logging.getLogger(__name__)`. `--verbose` enables DEBUG. Never log the API key.
- Never silently replace a failed translation with `""`. Never leave partial output files (write to a temp file, then `os.replace`).
- Output files are UTF-8 without BOM and use LF line endings on every OS.

## Architecture boundaries

These are enforced by the AST tests in `tests/unit/test_architecture.py` (update its rule tables if a rule changes):

- No `subprocess`, `os.system`, `os.popen`, `os.exec*`, or `os.spawn*` anywhere in `src/`. No FFmpeg/FFprobe executables, no Docker.
- `av` is imported only in `media.py`, and `srt` only in `srt_io.py`.
- `argostranslate` and `httpx` are imported only in `translation.py` / `models.py`. `argostranslate` is imported lazily, **after** the model/cache environment variables are set, including `ARGOS_CHUNK_TYPE=MINISBD` (never `SPACY`) and `ORT_DISABLE_TELEMETRY=1`.
- `typer` and `rich` are imported only in `cli.py` (and a progress helper owned by it). Only `cli.py` calls `print`, `sys.exit` or `typer.Exit`, or touches `sys.stdout`/`sys.stderr`.
- `text.py`, `srt_io.py` and `languages.py` are pure: no network access, and no filesystem access beyond the streams/paths passed in.
- Only SubRip embedded streams are supported. Other codecs are rejected with a clear error before any output is written.

## Testing rules

- Write or update tests together with every change (tests first where practical).
- Unit tests never touch the network or download models. Use fakes for Argos and `httpx.MockTransport`/`respx` for HTTP. Never use real sleeps (inject the clock/sleeper).
- Use Hypothesis for pure logic (SRT round-trip, tag strip/restore, re-wrap, batching bounds).
- pytest runs with `--strict-markers`, `--strict-config`, `xfail_strict`, and warnings as errors.
- Tests must pass on Linux, macOS, and Windows. Use `pathlib`, compare bytes for line-ending checks, and do not assume a POSIX shell.
- Media fixtures are generated by `scripts/make_fixtures.py` and committed. Do not edit them by hand. Never commit copyrighted subtitles.

## Forbidden actions

- Do not push to `master`, tag, create releases, or publish to PyPI. Pushing your own feature branch to open a draft PR is the only allowed push (see **Pull requests**).
- Do not merge, close, or mark PRs ready for review.
- Do not add Docker, Docker Compose, or a LibreTranslate server to the runtime.
- Do not commit `.venv`, `.idea`, caches, downloaded models, or build artefacts.
- Do not add `.env` support.
- Do not add black, isort, Pyright, or a task runner (Makefile, nox, poe).

## When in doubt

If the design decisions in `CONTRIBUTING.md` are ambiguous or contradict what you find (e.g. a library API differs), do not guess. Stop and ask the maintainer, with the context and the options you see. Once answered, record the decision in `CONTRIBUTING.md` → Design decisions in the same PR.
