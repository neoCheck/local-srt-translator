# Spike notes (Implementation Order step 1)

Compatibility spike for PyAV and argostranslate on Python 3.13+, run on 2026-12-05.
The decisions that came out of it are recorded in the **Decisions** tables of [`plan.md`](../plan.md).

## Environment

| Item | Value |
| --- | --- |
| Host | Linux x86_64, Intel Core i7-1068NG7 (4 cores / 8 threads, 2.3 GHz), 32 GB RAM |
| uv | 0.13.11 |
| Python | CPython 3.13.18 (uv-managed) and 3.14.4 |
| Scratch project | Throw-away project in `/tmp` with the dependencies and `[tool.uv]` settings shown in [Recommended configuration](#recommended-configuration-for-step-2) |

Runtime checks ran on Linux only. For macOS and Windows I checked the published wheel tags and ran `uv pip compile` / `uv sync --dry-run` with `--python-platform`. **Runtime confirmation on macOS and Windows is left to the CI matrix (step 8)**; see §13 for the results.

## 1. Wheel availability

Latest versions on PyPI at the time of the spike:

| Package | Version | Linux x86_64 | macOS arm64 | Windows x86_64 | Notes |
| --- | --- | --- | --- | --- | --- |
| av (PyAV) | 19.0.2 | `cp312-abi3` manylinux_2_28 | `cp312-abi3` macosx_14_0 | `cp312-abi3` win_amd64 | abi3 wheels cover 3.13 and 3.14; FFmpeg is bundled |
| argostranslate | 1.11.0 | `py3-none-any` | same | same | Pins `stanza==1.10.1` |
| ctranslate2 | 4.9.2 | cp313, cp314 | cp313, cp314 (macosx_11_0) | cp313, cp314 | |
| sentencepiece | 0.2.3 | cp313, cp314 | cp313, cp314 (macosx_11_0) | cp313, cp314 | |
| stanza | 1.10.1 (pinned) | `py3-none-any` | same | same | Needs `torch>=1.3.0` |
| torch | 2.15.0 | cp313, cp314 | cp313, cp314 (**macosx_14_0 only**) | cp313, cp314 | No Intel macOS wheels since 2.3 |
| spacy | 3.8.18 | cp313, cp314 | cp313, cp314 (macosx_11_0) | cp313, cp314 | `<3.16` |
| minisbd | 0.9.5 | `py3-none-any` | same | same | Needs `onnxruntime>=1.10` |
| onnxruntime | 1.32.0 | cp313, cp314 | cp313, cp314 (**macosx_14_0 only**) | cp313, cp314 | 1.23.2 is the last release with macOS 13 wheels, and it has no cp314 |
| srt | 3.5.3 | sdist only | sdist only | sdist only | A single pure-Python module; uv builds it with setuptools |
| httpx / typer / rich / platformdirs | 0.29.0 / 0.29.3 / 15.0.0 / 4.14.9 | `py3-none-any` | same | same | |

`uv pip compile` without the CPU index (default PyPI torch), on Python 3.13 and 3.14:

| Target | 3.13 | 3.14 |
| --- | --- | --- |
| `x86_64-unknown-linux-gnu` | resolves; torch 2.15.0 **plus 17 `nvidia-*` CUDA packages** | same |
| `x86_64-pc-windows-msvc` | resolves; torch 2.15.0 | resolves; torch 2.15.0 |
| `aarch64-apple-darwin` (uv default target macOS 13.0) | resolves, but falls back to torch 2.11.0 and onnxruntime 1.23.2 | **fails**: no onnxruntime cp314 wheel for macOS 13 |
| `aarch64-apple-darwin` with `MACOSX_DEPLOYMENT_TARGET=14.0` | resolves; torch 2.15.0, onnxruntime 1.32.0 | resolves; same |
| `x86_64-apple-darwin` (unsupported) | **fails**: no torch wheels | **fails** |

**Finding:** on Apple Silicon the current stack needs **macOS 14 (Sonoma) or later**. Decided: Apple Silicon with macOS 14+ only (`plan.md` → Supported OSes).

## 2. CPU-only torch index with uv (checkout)

- `[tool.uv.sources]` is applied **only to direct dependencies**. With torch left as a transitive dependency of stanza, `uv lock` ignored the CPU index and locked the PyPI torch with 58 `nvidia` entries. Declaring `torch>=2.5` in `[project] dependencies` made the source apply. Decided: declare `torch>=2.5` directly (`plan.md` → PyTorch).
- `[tool.uv] torch-backend = "cpu"` is **ignored** by `uv lock` (it still locked PyPI torch), so it does not replace the explicit index.
- With torch declared directly and the explicit `pytorch-cpu` index, `uv lock` resolved 70 packages with **no `nvidia` packages**. The lock contains `torch==2.15.0+cpu` for Linux x86_64 and Windows, and `torch==2.15.0` macOS arm64 wheels, which the CPU index also hosts.
- `uv sync` on Linux (3.13 and 3.14) installed `torch 2.15.0+cpu`. A dry-run `uv sync --python-platform x86_64-pc-windows-msvc` (3.13 and 3.14) selects `torch==2.15.0+cpu`. A dry-run with `aarch64-apple-darwin` and `MACOSX_DEPLOYMENT_TARGET=14.0` selects `torch==2.15.0` and onnxruntime 1.32.0.

## 3. Global install with `uv tool install`

Tested with an isolated `UV_TOOL_DIR`, on a local path, a git URL (`git+file://` of a committed copy of the scratch project), and a built wheel:

| Command | torch installed |
| --- | --- |
| `uv tool install ./project` | `2.15.0+cpu` (uv applies the project's `tool.uv.sources` when it builds from a directory) |
| `uv tool install --torch-backend cpu ./project` | `2.15.0+cpu` |
| `uv tool install --index https://download.pytorch.org/whl/cpu ./project` | `2.15.0+cpu` |
| `uv tool install git+file:///…/project` | `2.15.0+cpu` |
| `uv tool install --torch-backend cpu git+file:///…/project` | `2.15.0+cpu` |
| `uv tool install ./dist/project-0.0.0-py3-none-any.whl` | **`2.15.0+cu132`, 16 `nvidia` packages** (a wheel has no `tool.uv` settings) |
| `uv tool install --torch-backend cpu ./dist/project-0.0.0-py3-none-any.whl` | `2.15.0+cpu` |

**Recommended documented commands.** These always give CPU torch, including a future PyPI install:

```bash
uv tool install --torch-backend cpu .                                    # from a checkout
uv tool install --torch-backend cpu git+https://github.com/TODO/srt-translator   # from git (URL is a TODO placeholder)
```

- `--torch-backend` is honoured by `uv tool` since **uv 0.9.19** (uv changelog). The uv PyTorch guide still says it is limited to `uv pip`, but uv 0.13.11 accepts it and it works (see the wheel rows above). Document "uv 0.9.19 or later".
- An `--index` with a URL also works, but it is not `explicit`, so uv may resolve other packages from the PyTorch index too. Prefer `--torch-backend cpu`.
- `uv tool install` does not use `uv.lock`, so it resolves the latest compatible versions.
- The installed tool environment is about 1.4 GB, the same size as the checkout venv.

## 4. Platform guard (`environments` / `required-environments`)

With the three supported markers in both `environments` and `required-environments`, `uv lock` succeeds. uv checks that each required environment has compatible wheels.

Errors on unsupported platforms, for the README troubleshooting section:

- **Checkout on an unsupported platform** (`uv sync --python-platform x86_64-apple-darwin`):

  ```text
  error: The current Python platform is not compatible with the lockfile's supported environments: `platform_machine == 'x86_64' and sys_platform == 'linux'`, `platform_machine == 'arm64' and sys_platform == 'darwin'`, `platform_machine == 'AMD64' and sys_platform == 'win32'`
  ```

- **`uv tool install` on Intel macOS** (no lockfile, so `environments` does not apply):

  ```text
  error: No solution found when resolving dependencies:
  … have no wheels with a matching platform tag (e.g., `macosx_13_0_x86_64`) and … depends on torch>=2.5 …
  hint: Wheels are available for `torch` (v2.15.0+cpu) on the following platforms: `manylinux_2_28_aarch64`, `manylinux_2_28_x86_64`, `linux_s390x`, `win_amd64`, `win_arm64`
  ```

- **Apple Silicon on macOS 13 or older** (simulated with `uv sync --python-platform aarch64-apple-darwin`, default target 13.0):

  ```text
  error: Distribution `torch==2.15.0 @ registry+https://download.pytorch.org/whl/cpu` can't be installed because it doesn't have a source distribution or wheel for the current platform
  hint: You're on macOS (`macosx_13_0_arm64`), but `torch` (v2.15.0) only has wheels for the following platform: `macosx_14_0_arm64` …
  ```

`environments` markers cannot express a minimum macOS version, so the macOS 13 case can only be documented.

## 5. Sizes and speed (Linux x86_64)

| Item | Size |
| --- | --- |
| venv with CPU-only torch (3.13 or 3.14) | **1.4 GB**: torch 760 MB, spacy 119 MB, `av.libs` 101 MB, `ctranslate2.libs` 83 MB, onnxruntime 73 MB |
| venv with default PyPI torch (3.13) | **5.7 GB**: `nvidia/` 3.0 GB, torch 1.1 GB |
| `en → fr` model (`translate-en_fr` 1.9) | 65.5 MB download, about 81 MB installed (78 MB CTranslate2 model) |
| `de → en` model (`translate-de_en` 1.3), used for the pivot test | 150.5 MB download, about 159 MB installed |
| MiniSBD sentence-boundary model | about 190 KB per source language (ONNX) |

Throughput for local `en → fr` on CPU (default Argos settings, 200 distinct short subtitle-like cues, translated one at a time):

| Python | Sentence splitter | Cues/s |
| --- | --- | --- |
| 3.13 | stanza (Argos default) | 26.3 |
| 3.13 | MiniSBD (`ARGOS_CHUNK_TYPE=MINISBD`) | 28.3–28.4 |
| 3.14 | MiniSBD | 29.1 |

Model loading takes about 0.1–0.6 s with MiniSBD, and about 4 s for the first stanza pipeline. Importing `argostranslate` takes 1.3–4.3 s because it pulls in torch, spacy and stanza.
**README estimate:** a typical film (1,000–1,800 cues) takes about **1 minute** on a recent 4-core laptop CPU. The first run also downloads about 65 MB for `en → fr`.

## 6. PyAV: stream discovery and SubRip packets

I built a test MKV entirely in Python with `OutputContainer.add_mux_stream(codec)`: four `subrip` streams (eng, fre with SDH, eng forced, no language tag), plus `ass`, `hdmv_pgs_subtitle` and `dvd_subtitle`. I then read it back.

- **Codec name:** use `stream.codec_context.codec.canonical_name`. It returns `subrip`, `ass`, `hdmv_pgs_subtitle`, `dvd_subtitle`, `webvtt`, `mov_text` and `dvb_subtitle`. `stream.codec.name` returns the *decoder* name (`srt`, `ssa`, `pgssub`, `dvdsub`), so it must not be used. `codec.text_sub` and `codec.bitmap_sub` tell text and bitmap codecs apart.
- **Language:** `stream.language` returns `'eng'`, `'fre'` or `None` when the tag is missing. It mirrors `stream.metadata['language']`. The tags are ISO 639-2, including B codes (`fre`).
- **Title:** `stream.metadata.get('title')`. MKV also exposes a `DURATION` tag.
- **Disposition:** `stream.disposition` is an `av.stream.Disposition` flag. Test with `Disposition.forced`, `Disposition.hearing_impaired` and `Disposition.default`. All of them read back correctly.
- **Packets:** `container.demux(stream)` returns only that stream's packets. `bytes(packet)` is the raw cue text, UTF-8 with `\n` line breaks, without the index or timing lines. Multiline text, `<i>` tags, dialogue dashes and `♪` came back byte-for-byte. The last packet is a flush packet (`pts is None`, `size == 0`) and must be skipped.
- **Timing:** `packet.pts`, `packet.duration` and `packet.time_base` give exact values. In MKV, `time_base` is `1/1000` and `pts=3000, duration=2000` maps to 00:00:03,000 → 00:00:05,000.
  - **PyAV 19 change:** `time_base` is an `av.AVRational`, not a `fractions.Fraction`. When it is unset it is the falsy `AVRational(0, 1)`, never `None`. `int * AVRational` returns a `Fraction`. Build exact times with `Fraction(tb.numerator, tb.denominator)`, and do not go through `float`.
  - FFmpeg's Matroska muxer stores a block duration for SubRip when the packet has one. Blocks without a duration (and other containers) report a duration of `0`, which needs a fallback (decided in `plan.md` → Cues without a duration).
- **Decoding** a SubRip packet (`packet.decode()`) returns an `AssSubtitle` with ASS dialogue markup (`0,0,Default,,0,0,0,,Hello, world.`). This confirms the decision to demux without decoding.
- **Containers:** the MP4 muxer rejects `subrip` (`'mp4' format does not support 'subrip' codec`), so MP4 files can only carry `mov_text`. MKV and WebM accept `webvtt`, and MKV accepts `dvb_subtitle` and `dvd_subtitle`.
- **Fixtures without FFmpeg:** `add_mux_stream` with `metadata` and `disposition` set is enough to generate the SubRip, ASS, WebVTT, mov_text (MP4) and DVD/DVB bitmap fixtures in pure Python. One case failed: muxing *dummy* bytes as `hdmv_pgs_subtitle` produced misplaced packets, because the Matroska muxer applies a PGS bitstream filter. Use `dvd_subtitle` for the bitmap fixture, or use real PGS segments. `scripts/make_fixtures.py` may therefore not need `ffmpeg` or `mkvmerge` at all.
- **No processes or network:** an audit hook (`sys.addaudithook`) saw no `subprocess`, `os.exec*`, `os.posix_spawn` or `socket` events while opening, enumerating and demuxing.

## 7. argostranslate Python API (1.11.0)

Verified on 3.13 and 3.14:

| Need | API | Notes |
| --- | --- | --- |
| Package index | `argostranslate.settings.remote_package_index` (URL) and `settings.local_package_index` (`<data_dir>/index.json`) | The index is a JSON list with the keys `code`, `from_code`, `from_name`, `to_code`, `to_name`, `package_version`, `argos_version` and `links`. It has **no checksum and no size**. `links` contains `https://argos-net.com/v1/<code>-<ver>.argosmodel` and sometimes an `ipfs://` link. |
| Refresh the index | `package.update_package_index()` | Uses `urllib` with no timeout and **swallows errors**: it logs and returns. Better to fetch the index URL ourselves with `httpx` and write `local_package_index`. |
| Available packages | `package.get_available_packages()` → `AvailablePackage` list | Reads the local index. If the file is missing it calls `update_package_index()` and then calls itself again. By code inspection, this loops until `RecursionError` when offline. Only call it after a successful index fetch. |
| Install | `package.install_from_path(path)` | Checks `zipfile.is_zipfile`, extracts into `settings.package_data_dir`, and clears the `get_installed_languages` cache. Each archive has one top-level directory (`translate-en_fr-1_9/`) with `metadata.json`, `model/`, `sentencepiece.model` and `stanza/`. |
| Verify a download | (our code) | Compare against `Content-Length`, run `zipfile.ZipFile.testzip()`, check for a single top-level directory, and check that `metadata.json` has the expected `from_code`/`to_code`. |
| Installed packages | `package.get_installed_packages()` | `Package` has `from_code`, `to_code`, `package_version`, `package_path` and `packaged_sbd_path`. |
| Load a pair | `translate.get_installed_languages()` → `Language`; `lang.get_translation(other)` → `ITranslation \| None` | Direct pairs return `CachedTranslation`. Missing pairs return `None` (e.g. `fr → de`). |
| Pivot | the same call | With `de→en` and `en→fr` installed, `de.get_translation(fr)` returns a `CompositeTranslation`. Pivoting is generic (any intermediate language), not limited to English. The index has **no direct `de → fr`**. |
| Translate | `translation.translate(text) -> str`, or `translate.translate(q, from_code, to_code)` | Single string only, no batch API. `""` returns `""`. Leading dialogue dashes are kept (`"- Who's there?"` → `"- Qui est là ?"`). |
| Download | `AvailablePackage.download()` | Has no progress callback, so do not use it (as planned). |

Other side effects of `import argostranslate.*`:

- It creates its data, config, cache and downloads directories at import time.
- It sets `os.environ["KMP_DUPLICATE_LIB_OK"] = "True"`.
- It reads `<config_dir>/settings.json`. Environment variables override that file.
- On a first, uncompiled import, stanza 1.10.1 emits `SyntaxWarning: invalid escape sequence '\T'` (`stanza/models/constituency/parse_transitions.py`). With `-W error` the import then **fails with `SyntaxError`**, so pytest's `filterwarnings = ["error"]` needs a targeted ignore for any test that imports argostranslate (step 2 or 8). Once the bytecode is cached, the import is clean under `-W error`.

## 8. Model and cache directories

Observed with `HOME` pointing at an empty directory and the variables below set. Afterwards **nothing at all was written under `HOME`**.

| Library | What it stores | Default | Controlled by |
| --- | --- | --- | --- |
| argostranslate | data dir: `index.json`, `packages/`, `minisbd/` | `$XDG_DATA_HOME/argos-translate`, else `~/.local/share/argos-translate`, **on every OS** | `XDG_DATA_HOME` |
| argostranslate | installed packages | `<data dir>/packages` | `ARGOS_PACKAGES_DIR` |
| argostranslate | config dir (`settings.json`) | `$XDG_CONFIG_HOME/argos-translate`, else `~/.config/argos-translate` | `XDG_CONFIG_HOME` |
| argostranslate | cache dir and `downloads/` (only used by `Package.download()`) | `$XDG_CACHE_HOME/argos-translate`, else `~/.local/cache/argos-translate` | `XDG_CACHE_HOME` |
| argostranslate | settings (chunking, device, threads) | env var, else `settings.json` | `ARGOS_CHUNK_TYPE`, `ARGOS_DEVICE_TYPE`, `ARGOS_INTER_THREADS`, `ARGOS_INTRA_THREADS`, `ARGOS_BEAM_SIZE`, … |
| stanza | `resources.json` and tokenize/mwt models | Argos passes `dir=<package>/stanza`, so files go **inside the Argos package**. `STANZA_RESOURCES_DIR` (default `~/stanza_resources`) is not used on this path. | the Argos package dir |
| minisbd | ONNX sentence models (`en.onnx`, …) | `~/.cache/minisbd` (`%LOCALAPPDATA%\Cache\minisbd` on Windows), but **argostranslate overrides it** to `<data dir>/minisbd` when `argostranslate.sbd` is imported | `XDG_DATA_HOME` (through Argos) |
| spacy | `xx_sent_ud_sm` | `<cache dir>/spacy`, only with `ARGOS_CHUNK_TYPE=SPACY` | **Never enable it.** `spacy.cli.download` runs `pip` in a subprocess. |
| onnxruntime | `Microsoft/DeveloperTools/.onnxruntime/{deviceid,onnxruntime.db}` | `$XDG_CACHE_HOME`, else `~/.cache` (observed on Linux; check macOS and Windows in CI) | `XDG_CACHE_HOME` |
| torch / Hugging Face | nothing observed (stanza downloads with `requests`, not `huggingface_hub`) | `~/.cache/torch`, `~/.cache/huggingface` | `TORCH_HOME`, `HF_HOME` (set them anyway as a precaution) |

Recommended setup, done **before** the first `import argostranslate` (`M` = models dir):

```text
XDG_DATA_HOME=M/data          XDG_CONFIG_HOME=M/config     XDG_CACHE_HOME=M/cache
ARGOS_PACKAGES_DIR=M/data/argos-translate/packages
ARGOS_DEVICE_TYPE=cpu         ARGOS_CHUNK_TYPE=MINISBD     (see §9)
STANZA_RESOURCES_DIR=M/stanza TORCH_HOME=M/torch           HF_HOME=M/huggingface
```

Compute the `platformdirs` default models dir **before** changing `XDG_*`, because on Linux platformdirs reads those variables too. The variables affect the whole process. That is acceptable because the CLI spawns no children.

## 9. Offline use and no subprocesses

I used `unshare -rn`, which gives the process no network at all, together with an audit hook that records `subprocess.Popen`, `os.system`, `os.exec`, `os.posix_spawn`, `os.spawn`, `os.fork`, `socket.connect` and `socket.getaddrinfo`.

- **Default Argos settings (stanza splitter): offline translation fails.** On every new pipeline, argostranslate's `StanzaSentencizer` builds `stanza.Pipeline(...)` without `download_method`, and stanza then downloads `resources_1.10.0.json` from `raw.githubusercontent.com`. Offline this raises `requests.exceptions.ConnectionError`. On the first online run, stanza also downloaded `mwt` models from `huggingface.co` into the package directory. The plan's "fully offline after the first download" does **not** hold with the defaults. Decided: use `ARGOS_CHUNK_TYPE=MINISBD` (`plan.md` → Sentence splitter).
- **`ARGOS_CHUNK_TYPE=MINISBD`:** the first online run downloaded `en.onnx` and `de.onnx` (about 190 KB each, from GitHub releases) into `<data dir>/minisbd`. After that, `en → fr` and the `de → en → fr` pivot both ran **offline with 0 network events**, on Python 3.13 and 3.14, with the same output as stanza for the sample cues.
- **Subprocesses:** 0 subprocess, exec or spawn events in every run, online and offline. The only code path that would spawn one is spacy's model download (`ARGOS_CHUNK_TYPE=SPACY`), which we will not use.

## 10. Type information (for mypy)

| Package | Typed? | mypy plan |
| --- | --- | --- |
| av | yes (`py.typed`, 51 `.pyi`) | Strict. Note that `AVRational` arithmetic is typed as `AVRational \| Fraction \| float`. |
| httpx, typer, rich, platformdirs | yes (`py.typed`) | Strict |
| argostranslate | **no** | `ignore_missing_imports` override, used only behind a typed adapter in `translation.py` / `models.py` |
| srt | **no** (single module; no `types-srt` on PyPI) | `ignore_missing_imports` override, used only behind a typed adapter in `srt_io.py` |
| minisbd, stanza, ctranslate2 | no | Not imported directly |
| spacy, sentencepiece, torch | yes | Not imported directly |

## 11. `srt` library notes (for step 3)

- `srt.parse()` handles CRLF. The BOM must be removed before parsing (decoding with `utf-8-sig` does that).
- `srt.Subtitle(index, start, end, content, proprietary="")` uses `timedelta` for times.
- **`srt.compose()` drops cues with empty content** (with the default `reindex=True`), and `strict=True` (the default) collapses blank lines inside a cue. A cue that is empty in the output also disappears when the file is parsed again. Decided: drop truly empty cues and reindex (`plan.md` → Music / formatting cues).
- Malformed blocks are not always rejected. `parse()` on `"…Hi\n\ngarbage here\n\n2…"` folded the garbage into the previous cue (`"Hi\n\ngarbage here"`). Tests in step 3 should cover this case.
- `compose()` with `reindex=True` (the default) also **sorts** cues by time and **silently drops** cues whose start is not before their end. `compose_srt()` in `srt_io.py` therefore numbers the cues itself and calls `compose(..., reindex=False)`.

## 12. OS-level shared libraries (Phase 1 step 5)

Checked on 2026-12-05 against the wheels in `uv.lock` (torch 2.15.0, onnxruntime 1.32.0, ctranslate2 4.9.2, av 19.0.2, spacy 3.8.18, numpy 2.5.5). On Linux I read `/proc/self/maps` after a real `srt-translator media` run (`en → fr`). For Windows and macOS I listed the DLL imports (`pefile`) and Mach-O load commands (`macholib`) of every binary in the wheels, leaving out libraries the wheels bundle.

| Platform | Libraries loaded from the system | Notes |
| --- | --- | --- |
| Linux x86_64 | glibc (`libc`, `libm`, `libmvec`, `libpthread`, `libdl`, `librt`, `libutil`), `libstdc++.so.6`, `libgcc_s.so.1`, `libz.so.1` | 171 other shared libraries come from the wheels (FFmpeg in `av.libs`, OpenMP in `torch/lib` and `ctranslate2.libs`, ...). av, torch and onnxruntime wheels are `manylinux_2_28`, so **glibc 2.28** is the minimum. torch's bundled `libgfortran` links the system `libquadmath`, but it was not loaded during translation. |
| macOS 14+ arm64 | `/usr/lib` (`libSystem`, `libc++`, `libz`, `libbz2`, `libiconv`, `libobjc`, `libsqlite3`) and `/System/Library/Frameworks` (Accelerate, Metal, CoreML, AVFoundation, ...) | All part of macOS: nothing to install. |
| Windows x64 | `msvcp140.dll`, `msvcp140_1.dll`, `vcruntime140.dll`, `vcruntime140_1.dll`, `vcruntime140_threads.dll`, plus Windows system DLLs | Not bundled by torch, onnxruntime, ctranslate2, spacy or thinc (numpy and sentencepiece bundle their own `msvcp140`). Python ships only `vcruntime140*.dll`, so the **Visual C++ Redistributable 2015–2022 (x64)** is required. `vcruntime140_threads.dll` (torch) needs a 2022 version of it. |

uv's errors on Linux systems that are too old or use musl (`uv sync --frozen --dry-run --python-platform …`):

```text
# x86_64-manylinux_2_17 (glibc 2.17, e.g. CentOS 7)
hint: You're on Linux (`manylinux_2_17_x86_64`), but `torch` (v2.15.0+cpu) only has wheels for the following platforms: `manylinux_2_28_x86_64`, `win_amd64` …
# x86_64-unknown-linux-musl (e.g. Alpine)
hint: You're on Linux (`musllinux_1_2_x86_64`), but `torch` (v2.15.0+cpu) only has wheels for the following platforms: `manylinux_2_28_x86_64`, `win_amd64` …
```

The longest path in these Windows wheels is 130 characters (a torch licence file), well within the 260-character limit for a normal install location.

## 13. Runtime confirmation in CI (step 8)

CI run [48626007432](https://github.com/neoCheck/srt_translator/actions/runs/48626007432) on PR #10 (2026-12-10), with `uv sync --locked` from `uv.lock`:

| Runner | Python | Unit tests (`pytest --cov`) | `uv build`, `--help` | Integration (real Argos `en → fr`) |
| --- | --- | --- | --- | --- |
| `ubuntu-latest` (x86_64) | 3.13, 3.14 | 476 passed | ok | 2 passed (Python 3.14) |
| `macos-15` (arm64) | 3.13, 3.14 | 476 passed | ok | 2 passed (Python 3.14) |
| `windows-latest` (x86_64) | 3.13, 3.14 | 476 passed | ok | 2 passed (Python 3.14) |

- The lock installs and runs on all three supported targets, including CPU-only torch from the PyTorch index on Linux and Windows.
- The integration test downloads the models, translates a media file through the CLI in a fresh Python process, then translates again with an audit hook: the second run opens **no network connection and starts no process** on every OS, confirming §9 beyond Linux.
- Windows runners have the Visual C++ Redistributable installed, so they do not reproduce the missing-DLL error from §12.
- The first CI runs found two Windows-only issues, both fixed on PR #10: replacing a *directory* with `os.replace` also raises `PermissionError` on Windows, which was reported as an output file "in use"; and a test used a file name containing `/`, which Windows paths turn into `\`.
- `macos-latest` jobs were never picked up by a runner (three runs, GitHub's macOS arm64 capacity limits), so CI pins `macos-15` (`plan.md` → CI matrix).
- Still open: where onnxruntime writes its `Microsoft/DeveloperTools/.onnxruntime` files on macOS and Windows (§8). The tests do not check that nothing is written outside the model directory.

## Recommended configuration for step 2

```toml
[project]
requires-python = ">=3.13"
dependencies = [
    "argostranslate>=1.11,<2",
    "av>=19,<20",          # PyAV 19: AVRational time_base, add_mux_stream
    "httpx>=0.28,<1",
    "platformdirs>=4",
    "rich>=13",
    "srt>=3.5,<4",
    "torch>=2.5",          # not imported; declared so [tool.uv.sources] can pin the CPU index
    "typer>=0.15",
]

[tool.uv]
environments = [
    "sys_platform == 'linux' and platform_machine == 'x86_64'",
    "sys_platform == 'darwin' and platform_machine == 'arm64'",
    "sys_platform == 'win32' and platform_machine == 'AMD64'",
]
required-environments = [
    "sys_platform == 'linux' and platform_machine == 'x86_64'",
    "sys_platform == 'darwin' and platform_machine == 'arm64'",
    "sys_platform == 'win32' and platform_machine == 'AMD64'",
]

[tool.uv.sources]
torch = [{ index = "pytorch-cpu" }]

[[tool.uv.index]]
name = "pytorch-cpu"
url = "https://download.pytorch.org/whl/cpu"
explicit = true
```

Classifiers: `Operating System :: POSIX :: Linux`, `Operating System :: MacOS` (README: Apple Silicon, macOS 14+), `Operating System :: Microsoft :: Windows`, `Programming Language :: Python :: 3.13` and `:: 3.14`.
