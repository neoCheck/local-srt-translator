# srt-translator

A command-line tool that translates SubRip (`.srt`) subtitles, either from standalone files or from the subtitle stream embedded in a media file (e.g. `.mkv`).

> **Status: work in progress.** The project is being rebuilt according to [`plan.md`](plan.md). This README will be replaced by full documentation when the plan is complete.

## Usage

From a checkout, with [uv](https://docs.astral.sh/uv/):

```bash
uv run srt-translator media movie.mkv      # translate the SubRip stream of movie.mkv into movie-fr.srt
uv run srt-translator srt captions.srt     # translate captions.srt into captions-fr.srt
uv run srt-translator streams movie.mkv    # list the subtitle streams of movie.mkv
```

Both translating commands accept several files and translate each one into `<stem>-<target-language>.srt` next to it. Existing files are kept unless you pass `--force`, and if two inputs would write the same output (e.g. `a.mkv` and `a.mp4`), nothing is translated. If a file fails, the others are still translated and the exit code is 1. Output files are UTF-8 without a byte order mark, with LF line endings; they are written to a temporary file first, so a failure never leaves a partial file.

| Option | Environment variable | Default |
| --- | --- | --- |
| `--source-language`, `-s` | `SRT_TRANSLATOR_SOURCE_LANGUAGE` | `en` |
| `--target-language`, `-t` | `SRT_TRANSLATOR_TARGET_LANGUAGE` | `fr` |
| `--output FILE`, `-o` (single input only) | | `<stem>-<target-language>.srt` next to the input |
| `--output-dir DIR` (must exist) | | next to each input |
| `--force`, `-f`: replace existing outputs | | off |
| `--encoding NAME`, `-e` (`srt` only), e.g. `cp1252` | `SRT_TRANSLATOR_ENCODING` | `utf-8` (a byte order mark is accepted) |
| `--subtitle-stream N` (`media` only) | | chosen automatically (see `streams`) |
| `--keep-source` (`media` only): also write the extracted cues to `<stem>-<source-language>.srt` | | off |
| `--models-dir DIR` | `SRT_TRANSLATOR_MODELS_DIR` | the per-user data directory (see below) |
| `--endpoint URL` | `SRT_TRANSLATOR_ENDPOINT` | none: translate locally |
| `--api-key KEY` | `SRT_TRANSLATOR_API_KEY` | none |
| `--timeout SECONDS` (`--endpoint` only; connecting: 10 s) | `SRT_TRANSLATOR_TIMEOUT` | `60` |
| `--retries N` (`--endpoint` only) | `SRT_TRANSLATOR_RETRIES` | `3` |
| `--batch-size N`: cues per batch | `SRT_TRANSLATOR_BATCH_SIZE` | `32` |
| `--max-chars N`: characters per request (`--endpoint` only) | `SRT_TRANSLATOR_MAX_CHARS` | `2000` |
| `--quiet`, `-q`: print only errors | | off |
| `--verbose`, `-v`: debug messages on stderr | | off |

Command-line options take precedence over environment variables. No `.env` file is read.

On a terminal, a progress bar follows each file's translation. Each file then gets a result line, and the run ends with a summary of files, cues and duration.

### How cues are translated

- Cues containing `♪` or `♫` are copied unchanged, and so are cues with nothing but formatting. Empty cues are dropped and the others renumbered.
- Lines starting with a dialogue dash (`-`) are translated one speaker at a time, keeping the dash.
- An upper-case speaker label at the start of a cue or dialogue line (e.g. `JOHN:`, `DR. SMITH:`) is kept untranslated.
- The other lines of a cue are joined, translated as one sentence, and re-wrapped to the same number of lines.
- `<i>`, `<b>`, `<u>` and `<font …>` tags are kept when one of them wraps a whole cue or a whole dialogue line. ASS override tags at the start of a cue (e.g. `{\an8}`) are kept too.
- **Formatting that can be lost:** tags around only part of a cue (e.g. `<i>one</i> word`), nested tags, and ASS tags after the start of a cue are removed from the translation. Each file reports how many cues lost formatting.

Translation runs locally and in-process with [Argos Translate](https://github.com/argosopentech/argos-translate). The first run for a language pair downloads its model (about 65 MB for English → French) into the model directory: `~/.local/share/srt-translator` on Linux, `~/Library/Application Support/srt-translator` on macOS, `%LOCALAPPDATA%\srt-translator` on Windows. Later runs work offline. If no direct model exists, translation goes through English (e.g. German → English → French) and a warning says that quality may be lower.

With `--endpoint`, cues are sent to a [LibreTranslate](https://libretranslate.com/)-compatible service that you run or use separately; srt-translator never starts one.

## Requirements

A normal run needs **no** translation server, FFmpeg, or FFprobe executable. The only network access is the one-time model download (and the service itself if you use `--endpoint`).

### Python packages

uv installs everything at the Python level, including Python 3.13 or 3.14 if needed: PyAV (which bundles the FFmpeg libraries), Argos Translate, CTranslate2, ONNX Runtime, and a CPU-only PyTorch. The environment takes about 1.4 GB of disk space.

To install the `srt-translator` command globally instead of using `uv run` (uv 0.9.19 or later):

```bash
uv tool install --torch-backend cpu .
```

`--torch-backend cpu` keeps PyTorch CPU-only. pip and pipx are not supported: they install the default PyTorch from PyPI, which on Linux adds several GB of CUDA libraries.

### Operating system

| Platform | What you need |
| --- | --- |
| Linux x86_64 | glibc 2.28 or later (Debian 10+, Ubuntu 20.04+, RHEL/Rocky/AlmaLinux 8+, Fedora 29+), plus the system C++ runtime and zlib, which every standard installation includes. |
| macOS 14 (Sonoma) or later, Apple Silicon | Nothing else. The packages only use libraries and frameworks that ship with macOS; no Homebrew packages are needed. |
| Windows 10/11 x64 | The [Microsoft Visual C++ Redistributable](https://learn.microsoft.com/cpp/windows/latest-supported-vc-redist) for x64 (2015–2022), which PyTorch, ONNX Runtime and CTranslate2 need. Many PCs already have it. |

Other platforms are not supported. Intel macOS is not supported because PyTorch publishes no wheels for it; alternatives are to run the tool on another machine, or to use LibreTranslate directly. musl-based distributions such as Alpine have no PyTorch wheels either, and Linux or Windows on ARM are not tested.

On a minimal Linux system or container image, install the C++ runtime and zlib if they are missing:

```bash
sudo apt-get install libstdc++6 zlib1g     # Debian, Ubuntu
sudo dnf install libstdc++ zlib            # Fedora, RHEL, Rocky, AlmaLinux
sudo pacman -S gcc-libs zlib               # Arch Linux
```

On Windows, install the Visual C++ Redistributable with:

```powershell
winget install Microsoft.VCRedist.2015+.x64
```

or download [`vc_redist.x64.exe`](https://aka.ms/vs/17/release/vc_redist.x64.exe) from Microsoft. Without it, translation fails with `Cannot load the local translation libraries (OSError: [WinError 126] ...)`.

### Troubleshooting

| Error | Meaning |
| --- | --- |
| `The current Python platform is not compatible with the lockfile's supported environments` | Unsupported OS or CPU (see the table above). |
| `You're on macOS (macosx_13_0_arm64), but torch ... only has wheels for ... macosx_14_0_arm64` | macOS 13 or older: upgrade to macOS 14 or later. |
| `You're on Linux (manylinux_2_17_x86_64), but torch ... only has wheels for ... manylinux_2_28_x86_64` | glibc older than 2.28 (e.g. Ubuntu 18.04, CentOS 7): use a newer distribution. |
| `You're on Linux (musllinux_1_2_x86_64), but torch ...` | musl-based distribution (e.g. Alpine): use a glibc-based one. |

## Development

```bash
uv sync                              # install dependencies
uv run pre-commit install            # enable pre-commit and commit-message hooks
uv run pre-commit run --all-files    # format, lint, type-check
uv run pytest --cov                  # tests with coverage
uv run pytest -m integration         # real English -> French translation (downloads the model once)
```

The integration test stores the model in `SRT_TRANSLATOR_MODELS_DIR` if set, otherwise in the usual model directory. GitHub Actions runs every check on pull requests, on Linux, macOS and Windows with Python 3.13 and 3.14.

Tooling:

- [Ruff](https://docs.astral.sh/ruff/) for formatting, import sorting, and linting (all rules enabled, line length 120);
- [mypy](https://mypy.readthedocs.io/) in strict mode;
- pytest with Hypothesis and a 90 % branch-coverage threshold;
- pre-commit, with commit messages following [Conventional Commits](https://www.conventionalcommits.org/).

Contributors and AI agents should read [`AGENTS.md`](AGENTS.md) for the project rules.
