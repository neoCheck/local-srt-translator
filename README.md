# local-srt-translator

A command-line tool that translates SubRip (`.srt`) subtitles, either from standalone files or from the subtitle stream embedded in a media file such as an `.mkv`. It installs the `local-srt-translator` command.

- **Local by default.** Translation runs on your computer, in-process, with [Argos Translate](https://github.com/argosopentech/argos-translate). There is no server to start, no Docker, and no FFmpeg executable to install. After the first run downloads a language model, it works offline.
- **Remote if you want.** `--endpoint URL` sends the cues to a [LibreTranslate](https://libretranslate.com/)-compatible service that you run or use separately.
- **Careful with subtitles.** Timings are kept exactly. Dialogue lines, speaker labels, italics and music cues are handled cue by cue, and a failed translation never leaves an empty cue or a half-written file.

## Contents

- [Quick start](#quick-start)
- [Installation](#installation)
- [Usage](#usage)
- [Configuration reference](#configuration-reference)
- [How cues are translated](#how-cues-are-translated)
- [Models, storage and offline use](#models-storage-and-offline-use)
- [Platform notes](#platform-notes)
- [Troubleshooting](#troubleshooting)
- [Known limitations](#known-limitations)
- [Quality, privacy and copyright](#quality-privacy-and-copyright)
- [Development](#development)
- [License and third-party software](#license-and-third-party-software)

## Quick start

You need [uv](https://docs.astral.sh/uv/getting-started/installation/) 0.9.19 or later. It installs Python 3.13 or 3.14 for you if needed.

```bash
git clone https://github.com/neoCheck/local-srt-translator.git
cd local-srt-translator
uv run local-srt-translator srt examples/sample.srt
```

This writes `examples/sample-fr.srt`. The first run downloads the English → French model (about 65 MB); later runs work offline.

## Installation

There are two supported ways to run the tool. Both use a CPU-only build of PyTorch.

**From a checkout**, as in the quick start: `uv run local-srt-translator …` creates the environment from the committed `uv.lock` on first use.

**As a global command**, so `local-srt-translator` works from any directory:

```bash
uv tool install --torch-backend cpu local-srt-translator                                   # from PyPI
uv tool install --torch-backend cpu .                                                      # from a checkout
uv tool install --torch-backend cpu git+https://github.com/neoCheck/local-srt-translator   # from GitHub
```

Keep `--torch-backend cpu`: without it, an install from PyPI or from a built wheel pulls the default PyTorch, which on Linux adds about 4 GB of CUDA libraries. `uv tool install` does not read `uv.lock`, so it installs the newest compatible versions of the dependencies. Upgrade with `uv tool upgrade local-srt-translator` and remove with `uv tool uninstall local-srt-translator`.

**pip and pipx are not supported.** They work, but they install the default PyTorch from PyPI (several GB on Linux).

The environment takes about **1.4 GB** of disk space, mostly PyTorch, which Argos Translate needs. The platform requirements are in [Platform notes](#platform-notes).

## Usage

```text
local-srt-translator srt FILE...        translate standalone SRT files
local-srt-translator media FILE...      translate the embedded SubRip stream of media files
local-srt-translator streams FILE...    list the subtitle streams of media files
```

Run `local-srt-translator COMMAND --help` for every option.

### Translate SRT files

```bash
local-srt-translator srt captions.srt                      # English -> French: captions-fr.srt
local-srt-translator srt *.srt -s en -t de                 # English -> German: <name>-de.srt for each file
local-srt-translator srt old.srt --encoding cp1252         # input that is not UTF-8
local-srt-translator srt a.srt b.srt --output-dir out/     # write out/a-fr.srt and out/b-fr.srt
local-srt-translator srt captions.srt -o captions.fr.srt   # choose the output name (one input only)
```

### Translate the subtitles of a media file

```bash
local-srt-translator media movie.mkv                       # movie-fr.srt next to movie.mkv
local-srt-translator media movie.mkv --keep-source         # also write the extracted English cues to movie-en.srt
local-srt-translator media movie.mkv --subtitle-stream 3   # use container stream 3
```

The subtitles are read straight from the container; the video is never decoded. The stream is chosen like this:

1. Only SubRip streams that are not marked *forced* are candidates. If there is exactly one, it is used.
2. Otherwise, streams whose language tag matches `--source-language` are preferred (`en`, `eng` and so on), then streams not marked as hearing impaired (SDH), then the lowest stream index.
3. If several candidates remain and none has a matching language, the file fails with a list of its streams. Pick one with `--subtitle-stream`, which is also the only way to translate a forced stream.

### List subtitle streams

```console
$ local-srt-translator streams movie.mkv
movie.mkv
┏━━━━━━━┳━━━━━━━━┳━━━━━━━━━━┳━━━━━━━━━━━━━┳━━━━━━━━┳━━━━━━━━━━━┓
┃ Index ┃ Codec  ┃ Language ┃ Title       ┃ Flags  ┃ Supported ┃
┡━━━━━━━╇━━━━━━━━╇━━━━━━━━━━╇━━━━━━━━━━━━━╇━━━━━━━━╇━━━━━━━━━━━┩
│ 1     │ subrip │ eng      │ English     │ -      │ yes       │
│ 2     │ subrip │ eng      │ English SDH │ SDH    │ yes       │
│ 3     │ subrip │ fre      │ Français    │ -      │ yes       │
│ 4     │ subrip │ eng      │ Signs       │ forced │ yes       │
│ 5     │ subrip │ -        │ -           │ -      │ yes       │
└───────┴────────┴──────────┴─────────────┴────────┴───────────┘
```

Here `media movie.mkv` would pick stream 1: it is English, not SDH, and not forced.

### Input and output example

[`examples/sample.srt`](https://github.com/neoCheck/local-srt-translator/blob/master/examples/sample.srt) and its translation by `local-srt-translator srt examples/sample.srt` (English → French, Argos model `translate-en_fr` 1.9):

<table>
<tr><th>Input</th><th>Output</th></tr>
<tr><td>

```text
2
00:00:04,000 --> 00:00:07,000
I stayed up late reading
an old book about the sea.

3
00:00:07,500 --> 00:00:10,000
- Where are you going?
- To the harbour.

4
00:00:10,500 --> 00:00:13,000
<i>The boats leave at dawn.</i>

5
00:00:13,500 --> 00:00:16,000
♪ The wind is singing ♪

6
00:00:16,500 --> 00:00:19,000
CAPTAIN: Everyone on board, now!

7
00:00:19,500 --> 00:00:22,000
{\an8}The storm is coming.
```

</td><td>

```text
2
00:00:04,000 --> 00:00:07,000
Je suis resté debout tard en
lisant un vieux livre sur la mer.

3
00:00:07,500 --> 00:00:10,000
- Où vas-tu ?
- Au port.

4
00:00:10,500 --> 00:00:13,000
<i>Les bateaux partent à l'aube.</i>

5
00:00:13,500 --> 00:00:16,000
♪ The wind is singing ♪

6
00:00:16,500 --> 00:00:19,000
CAPTAIN: Tout le monde à bord !

7
00:00:19,500 --> 00:00:22,000
{\an8}La tempête arrive.
```

</td></tr>
</table>

### Several files, outputs and failures

- Each input is translated into `<stem>-<target-language>.srt` next to it, or into `--output-dir`, which must already exist. `--output` names the output of a single input.
- Existing files are kept: a file whose output exists fails unless you pass `--force`.
- Before anything is translated, the command checks that no two inputs write the same output (e.g. `a.mkv` and `a.mp4`) and that no output would overwrite an input. If one does, nothing is translated, even with `--force`.
- If a file fails, the others are still translated, and the exit code is `1`.
- Output files are UTF-8 without a byte order mark, with LF line endings on every system. They are written to a temporary file and then renamed, so a failure or Ctrl-C never leaves a partial file.
- On a terminal, a progress bar follows each file. Each file then gets a result line, and the run ends with a summary of files, cues and duration. `--quiet` prints only errors, and `--verbose` adds debug messages on stderr.

### Exit codes

| Code | Meaning |
| --- | --- |
| `0` | Every file was translated (or listed). |
| `1` | At least one file failed; the others were still processed. |
| `2` | Usage or configuration error, e.g. an unknown option, the same source and target language, a language pair with no model, or two inputs writing the same output. Nothing was translated. |
| `130` | Interrupted with Ctrl-C. |

## Configuration reference

Options can also be set with environment variables. A command-line option takes precedence over its environment variable, which takes precedence over the default. No `.env` file or configuration file is read.

| Option | Environment variable | Default |
| --- | --- | --- |
| `--source-language`, `-s`: ISO 639-1 code | `LOCAL_SRT_TRANSLATOR_SOURCE_LANGUAGE` | `en` |
| `--target-language`, `-t`: ISO 639-1 code | `LOCAL_SRT_TRANSLATOR_TARGET_LANGUAGE` | `fr` |
| `--output FILE`, `-o` (single input only) | | `<stem>-<target-language>.srt` next to the input |
| `--output-dir DIR` (must exist) | | next to each input |
| `--force`, `-f`: replace existing outputs | | off |
| `--encoding NAME`, `-e` (`srt` only), e.g. `cp1252` | `LOCAL_SRT_TRANSLATOR_ENCODING` | `utf-8` (a byte order mark is accepted) |
| `--subtitle-stream N` (`media` only) | | chosen automatically (see above) |
| `--keep-source` (`media` only): also write the extracted cues to `<stem>-<source-language>.srt` | | off |
| `--models-dir DIR` | `LOCAL_SRT_TRANSLATOR_MODELS_DIR` | the per-user data directory (see [Models](#models-storage-and-offline-use)) |
| `--endpoint URL`: LibreTranslate-compatible base URL | `LOCAL_SRT_TRANSLATOR_ENDPOINT` | none: translate locally |
| `--api-key KEY` | `LOCAL_SRT_TRANSLATOR_API_KEY` | none |
| `--timeout SECONDS` (`--endpoint` only; connecting: 10 s) | `LOCAL_SRT_TRANSLATOR_TIMEOUT` | `60` |
| `--retries N` (`--endpoint` only) | `LOCAL_SRT_TRANSLATOR_RETRIES` | `3` |
| `--batch-size N`: cues per batch | `LOCAL_SRT_TRANSLATOR_BATCH_SIZE` | `32` |
| `--max-chars N`: characters per request (`--endpoint` only) | `LOCAL_SRT_TRANSLATOR_MAX_CHARS` | `2000` |
| `--quiet`, `-q`: print only errors | | off |
| `--verbose`, `-v`: debug messages on stderr | | off |

### Remote translation with `--endpoint`

```bash
local-srt-translator srt captions.srt --endpoint http://localhost:5000
LOCAL_SRT_TRANSLATOR_API_KEY=… local-srt-translator media movie.mkv --endpoint https://translate.example.org
```

Cues are sent to `<endpoint>/translate` in batches of at most `--batch-size` cues and `--max-chars` characters; a single longer cue is sent on its own. Timeouts, connection errors, HTTP 429 and 5xx responses are retried up to `--retries` times, waiting 1 s, then 2 s, 4 s and so on (at most 30 s), or as long as the server's `Retry-After` header asks (at most 120 s). Other errors fail the file at once. local-srt-translator never starts or stops the service, and nothing is downloaded locally in this mode.

## How cues are translated

- **Music.** Cues containing `♪` or `♫` are copied unchanged.
- **Dialogue.** Lines starting with a dash (`-`) are translated one speaker at a time, keeping the dash.
- **Speaker labels.** An upper-case label at the start of a cue or dialogue line, such as `JOHN:`, `MAN 2:` or `DR. SMITH:`, is kept untranslated.
- **Line breaks.** The other lines of a cue are joined, translated as one sentence, and wrapped again to the same number of lines.
- **Tags.** `<i>`, `<b>`, `<u>` and `<font …>` are kept when one of them wraps a whole cue or a whole dialogue line. ASS override tags at the start of a cue, such as `{\an8}` (top of the screen), are kept too.
- **Formatting-only and empty cues.** Cues with nothing but tags are copied unchanged. Empty cues are dropped and the remaining cues renumbered.

**What can be lost:** tags around only part of a cue (e.g. `<i>one</i> word`), nested tags, and ASS tags after the start of a cue are removed from the translation, because the translated words no longer line up with the original ones. Each file reports how many cues lost formatting. Timings are never changed.

## Models, storage and offline use

The first time you translate a language pair, local-srt-translator downloads its Argos model and a small sentence-splitting model (about 190 KB) with a progress bar. For English → French that is a 65.5 MB download, about 81 MB on disk. Later runs, including runs without a network connection, use the installed models and open no connection at all. The telemetry that ONNX Runtime (used for sentence splitting) turns on by default is switched off.

Every model and cache file goes into one directory:

| System | Default model directory |
| --- | --- |
| Linux | `~/.local/share/local-srt-translator` (or `$XDG_DATA_HOME/local-srt-translator`) |
| macOS | `~/Library/Application Support/local-srt-translator` |
| Windows | `%LOCALAPPDATA%\local-srt-translator` |

Choose another one with `--models-dir` or `LOCAL_SRT_TRANSLATOR_MODELS_DIR`, e.g. to share models between users or to prepare an offline machine: run one translation online, then copy the directory. Delete it to remove every model.

If there is no direct model for a pair, translation goes through English (e.g. German → English → French), both models are installed, and a warning says that quality may be lower. A pair that no model covers, even through English, fails with exit code `2` and a list of the available languages.

## Platform notes

| Platform | What you need |
| --- | --- |
| Linux x86_64 | glibc 2.28 or later (Debian 10+, Ubuntu 20.04+, RHEL/Rocky/AlmaLinux 8+, Fedora 29+), plus the system C++ runtime and zlib, which every standard installation includes. |
| macOS 14 (Sonoma) or later, **Apple Silicon only** | Nothing else. The packages only use libraries that ship with macOS; no Homebrew packages are needed. |
| Windows 10/11 x64 | The [Microsoft Visual C++ Redistributable](https://learn.microsoft.com/cpp/windows/latest-supported-vc-redist) for x64 (2015–2022), which PyTorch, ONNX Runtime and CTranslate2 need. Many PCs already have it. |

All three are tested in CI with Python 3.13 and 3.14.

Intel macOS is not supported because PyTorch publishes no wheels for it. Alternatives: run the tool on another machine, or use LibreTranslate directly. musl-based distributions such as Alpine have no PyTorch wheels either, and Linux or Windows on ARM are not tested.

On a minimal Linux system or container image, install the C++ runtime and zlib if they are missing:

```bash
sudo apt-get install libstdc++6 zlib1g     # Debian, Ubuntu
sudo dnf install libstdc++ zlib            # Fedora, RHEL, Rocky, AlmaLinux
sudo pacman -S gcc-libs zlib               # Arch Linux
```

On Windows, install the Visual C++ Redistributable with `winget install Microsoft.VCRedist.2015+.x64`, or download [`vc_redist.x64.exe`](https://aka.ms/vs/17/release/vc_redist.x64.exe) from Microsoft.

**Speed.** Translation runs on the CPU only, one cue at a time: about 28 cues per second on a recent 4-core laptop CPU, so a typical film (1,000–1,800 cues) takes about a minute. Loading the libraries adds a few seconds per run.

## Troubleshooting

| Error | Meaning and fix |
| --- | --- |
| `The current Python platform is not compatible with the lockfile's supported environments` | Unsupported system or CPU (see [Platform notes](#platform-notes)). |
| `You're on macOS (macosx_13_0_arm64), but torch ... only has wheels for ... macosx_14_0_arm64` | macOS 13 or older: upgrade to macOS 14 or later. |
| `No solution found ... no wheels with a matching platform tag (e.g., macosx_13_0_x86_64)` (from `uv tool install`) | Intel macOS, which is not supported. |
| `You're on Linux (manylinux_2_17_x86_64), but torch ... only has wheels for ... manylinux_2_28_x86_64` | glibc older than 2.28 (e.g. Ubuntu 18.04, CentOS 7): use a newer distribution. |
| `You're on Linux (musllinux_1_2_x86_64), but torch ...` | musl-based distribution (e.g. Alpine): use a glibc-based one. |
| `Cannot load the local translation libraries (OSError: [WinError 126] ...)` | Windows without the Visual C++ Redistributable: install it (see above). |
| `not valid utf-8 (invalid byte at offset ...). Use --encoding to choose its encoding` | The SRT file is not UTF-8. Pass its encoding, e.g. `--encoding cp1252` (Western European) or `--encoding cp1251` (Cyrillic). |
| `only SubRip (subrip) subtitles are supported` | The file has no SubRip stream (see below). Check with `local-srt-translator streams FILE`. |
| `... already exists; use --force to replace` | Pass `--force` to replace it, or choose another output with `--output` / `--output-dir`. |
| `the output file is in use; close it and retry` | Windows: another program (often a video player) has the output file open. |

Add `--verbose` to see which stream was chosen, which models were downloaded, and why a remote request was retried.

## Known limitations

- **Only SubRip embedded streams.** ASS/SSA, WebVTT, `mov_text` (the subtitle format of MP4 files), and bitmap subtitles (PGS, VobSub, DVB) are rejected before anything is written. Convert them to SRT with another tool first, then use the `srt` command. Bitmap subtitles need OCR.
- **No encoding detection.** SRT inputs are read as UTF-8 unless you pass `--encoding`.
- **One cue at a time.** Each cue (or dialogue line) is translated on its own, so a sentence split across two cues is translated in two halves, and the model sees no context from earlier cues.
- **Hearing-impaired streams** are recognised by the container's SDH flag only, not by their title.
- **CPU only.** There is no GPU option.

## Quality, privacy and copyright

**Quality.** This is machine translation: expect mistakes, especially with idioms, names, short exclamations, and pairs translated through English. Review subtitles before you share them.

**Privacy.** In the default local mode, subtitle text never leaves your computer; the only network access is the one-time model download from the Argos Translate package index. With `--endpoint`, every cue (and the API key, if any) is sent to that server, so use a server you trust, over `https://` if it is not on your machine. The API key is never written to logs.

**Copyright.** Subtitles are usually protected by copyright, and a translation is a derived work. Only translate subtitles you have the right to use, and do not redistribute translations of subtitles you do not own. The example and test files in this repository were written for it.

## Development

```bash
uv sync                                   # install the runtime and development dependencies
uv run pre-commit install                 # enable the pre-commit and commit-message hooks
uv run pre-commit run --all-files         # format, lint, type-check, hygiene checks
uv run pytest --cov                       # unit tests with branch coverage (at least 90 %)
uv run pytest -m integration              # real English -> French translation (downloads the model once)
uv run python scripts/make_fixtures.py    # regenerate the media fixtures in tests/fixtures/
uv build                                  # build the sdist and wheel
```

The integration test stores the model in `LOCAL_SRT_TRANSLATOR_MODELS_DIR` if set, otherwise in the usual model directory. The media fixtures are tiny synthetic files built with PyAV; [`tests/fixtures/README.md`](https://github.com/neoCheck/local-srt-translator/blob/master/tests/fixtures/README.md) describes them. GitHub Actions runs every check on pull requests, on Linux, macOS and Windows with Python 3.13 and 3.14.

Read [`CONTRIBUTING.md`](https://github.com/neoCheck/local-srt-translator/blob/master/CONTRIBUTING.md) before opening a pull request, and [`AGENTS.md`](https://github.com/neoCheck/local-srt-translator/blob/master/AGENTS.md) if you work with an AI coding agent. Changes are listed in [`CHANGELOG.md`](https://github.com/neoCheck/local-srt-translator/blob/master/CHANGELOG.md). Please report security issues as described in [`SECURITY.md`](https://github.com/neoCheck/local-srt-translator/blob/master/SECURITY.md), and follow the [Code of Conduct](https://github.com/neoCheck/local-srt-translator/blob/master/CODE_OF_CONDUCT.md).

## License and third-party software

local-srt-translator is released under the [MIT License](https://github.com/neoCheck/local-srt-translator/blob/master/LICENSE).

It depends on third-party packages with their own licences, notably:

- [PyAV](https://github.com/PyAV-Org/PyAV) (BSD-3-Clause), whose wheels bundle the **FFmpeg** libraries under the **LGPL**;
- [Argos Translate](https://github.com/argosopentech/argos-translate) (MIT), [CTranslate2](https://github.com/OpenNMT/CTranslate2) (MIT), [PyTorch](https://github.com/pytorch/pytorch) (BSD-3-Clause) and [ONNX Runtime](https://github.com/microsoft/onnxruntime) (MIT).

**Argos language models have their own licences**, set by the models they are derived from; for example, the English → French model is derived from an OPUS-MT model licensed CC-BY 4.0. Each installed model has a `README.md` with its licence and attribution in the model directory, under `data/argos-translate/packages/`.
