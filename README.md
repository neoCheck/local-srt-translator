# srt-translator

A command-line tool that translates SubRip (`.srt`) subtitles, either from standalone files or from the subtitle stream embedded in a media file (e.g. `.mkv`).

> **Status: work in progress.** The project is being rebuilt according to [`plan.md`](plan.md). The goal is local, in-process translation with Argos Translate, with no Docker, FFmpeg executable, or translation server required. This README will be replaced by full documentation when the plan is complete.

## Current (legacy) usage

Until the rebuild is finished, the working tool is the legacy script `translate_en_to_fr.py`. It translates the English subtitle stream of each media file into French. It needs:

- `ffmpeg` and `ffprobe` on `PATH`;
- a LibreTranslate server at `http://localhost:5001` (`docker compose up -d` starts one).

```bash
uv run python translate_en_to_fr.py movie.mkv
```

It writes `movie-fr.srt` next to the input.

## Development

Requirements: [uv](https://docs.astral.sh/uv/). uv installs the right Python version automatically.

```bash
uv sync                              # install dependencies
uv run pre-commit install            # enable pre-commit and commit-message hooks
uv run pre-commit run --all-files    # format, lint, type-check
uv run pytest --cov                  # tests with coverage
```

Tooling:

- [Ruff](https://docs.astral.sh/ruff/) for formatting, import sorting, and linting (all rules enabled, line length 120);
- [mypy](https://mypy.readthedocs.io/) in strict mode;
- pytest with Hypothesis and a 90 % branch-coverage threshold;
- pre-commit, with commit messages following [Conventional Commits](https://www.conventionalcommits.org/).

`srt-translator streams FILE...` lists the subtitle streams of media files. The `srt` and `media` commands are stubs until later steps of the plan implement them.

Contributors and AI agents should read [`AGENTS.md`](AGENTS.md) for the project rules.
