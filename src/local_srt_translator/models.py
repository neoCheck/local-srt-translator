"""Argos Translate models: where they are stored, and how they are downloaded and installed.

argostranslate reads its settings when it is first imported, so :func:`configure_environment` must run before that
import; :func:`load_argos` does both in that order. argostranslate ships no type information, so the rest of the code
only uses it through the :class:`ArgosLibrary` protocol.

Packages and sentence-splitting models are downloaded with ``httpx``, never with argostranslate's own downloader (it
has no progress callback), and only when missing: once installed, translation works offline.
"""

import json
import logging
import os
import sys
import tempfile
import zipfile
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from types import ModuleType
from typing import NamedTuple, Protocol

import httpx
import platformdirs

from local_srt_translator.errors import ConfigError, ModelError, TranslationError

logger = logging.getLogger(__name__)

APP_NAME = "local-srt-translator"
# Argos pivots through English when no direct package exists.
PIVOT_LANGUAGE = "en"
# MiniSBD splits sentences offline; Argos's default stanza splitter downloads resources.json on every pipeline load
# and fails offline. Never SPACY: its model download runs pip in a subprocess.
CHUNK_TYPE = "MINISBD"
# onnxruntime (used by MiniSBD) has sent telemetry by default since 1.29 on Linux and macOS: on import it contacts
# Microsoft and writes a device ID, an event database and a ``.ses`` file in the temporary directory.
TELEMETRY_OFF = {"ORT_DISABLE_TELEMETRY": "1"}

_DOWNLOAD_CHUNK_SIZE = 64 * 1024
_PACKAGE_TYPE = "translate"


class LanguagePair(NamedTuple):
    """A translation direction, as Argos Translate language codes.

    Attributes:
        source: Code of the language to translate from, e.g. ``en``.
        target: Code of the language to translate to, e.g. ``fr``.
    """

    source: str
    target: str

    def __str__(self) -> str:
        """Return the pair as ``source->target``."""
        return f"{self.source}->{self.target}"


@dataclass(frozen=True, slots=True)
class ModelRoute:
    """The installed packages that translate a language pair, in order.

    Attributes:
        hops: One pair for a direct translation, or two when pivoting through English (``de->en``, ``en->fr``).
    """

    hops: tuple[LanguagePair, ...]

    @property
    def pivot(self) -> str | None:
        """The intermediate language, or ``None`` for a direct translation."""
        return self.hops[0].target if len(self.hops) > 1 else None

    def __str__(self) -> str:
        """Return the route as ``de->en->fr``."""
        return "->".join([self.hops[0].source, *(hop.target for hop in self.hops)])


@dataclass(frozen=True, slots=True)
class PackageInfo:
    """One translation package listed in the Argos Translate package index.

    Attributes:
        pair: The direction the package translates.
        version: Package version, e.g. ``1.9``.
        url: HTTPS download link of the ``.argosmodel`` archive.
    """

    pair: LanguagePair
    version: str
    url: str


@dataclass(frozen=True, slots=True)
class SbdModel:
    """A MiniSBD sentence-splitting model that a package needs.

    Attributes:
        url: Where to download it.
        path: Where argostranslate looks for it.
    """

    url: str
    path: Path


class DownloadProgress(Protocol):
    """Receives download progress, e.g. to draw a progress bar."""

    def start(self, description: str, total: int | None) -> None:
        """A download starts.

        Args:
            description: What is downloaded, e.g. ``Downloading the en->fr translation model``.
            total: Expected size in bytes, or ``None`` if unknown.
        """

    def advance(self, amount: int) -> None:
        """More bytes arrived.

        Args:
            amount: Number of bytes received since the last call.
        """

    def finish(self) -> None:
        """The download ended, successfully or not."""


class NullProgress:
    """Ignores download progress."""

    def start(self, description: str, total: int | None) -> None:
        """Ignore the start of a download."""

    def advance(self, amount: int) -> None:
        """Ignore received bytes."""

    def finish(self) -> None:
        """Ignore the end of a download."""


class ArgosLibrary(Protocol):
    """Typed access to the installed argostranslate library."""

    @property
    def index_url(self) -> str:
        """URL of the remote package index."""
        ...

    def installed_pairs(self) -> frozenset[LanguagePair]:
        """Return the pairs of the installed translation packages."""
        ...

    def install(self, archive: Path) -> None:
        """Install a verified ``.argosmodel`` archive."""
        ...

    def sbd_model(self, pair: LanguagePair) -> SbdModel | None:
        """Return the MiniSBD model the installed package for ``pair`` needs, or ``None`` if it bundles one."""
        ...

    def load_translation(self, pair: LanguagePair) -> Callable[[str], str]:
        """Return a function that translates one text with the installed package for ``pair``."""
        ...


def default_models_dir() -> Path:
    """Return the default model directory: the per-user data directory.

    Call it before :func:`configure_environment`, which changes the ``XDG_*`` variables that platformdirs reads on
    Linux.

    Returns:
        For example ``~/.local/share/local-srt-translator`` on Linux.
    """
    return platformdirs.user_data_path(APP_NAME, appauthor=False)


def model_environment(models_dir: Path) -> dict[str, str]:
    """Return the environment variables that keep every model and cache under ``models_dir``.

    They cover argostranslate, MiniSBD, onnxruntime, stanza, torch and Hugging Face, and turn off onnxruntime's
    telemetry.

    Args:
        models_dir: The model directory.

    Returns:
        Variable names and values, with absolute paths.
    """
    root = models_dir.expanduser().absolute()
    data = root / "data"
    return {
        "XDG_DATA_HOME": str(data),
        "XDG_CONFIG_HOME": str(root / "config"),
        "XDG_CACHE_HOME": str(root / "cache"),
        "ARGOS_PACKAGES_DIR": str(data / "argos-translate" / "packages"),
        "ARGOS_DEVICE_TYPE": "cpu",
        "ARGOS_CHUNK_TYPE": CHUNK_TYPE,
        "STANZA_RESOURCES_DIR": str(root / "stanza"),
        "TORCH_HOME": str(root / "torch"),
        "HF_HOME": str(root / "huggingface"),
        **TELEMETRY_OFF,
    }


def configure_environment(models_dir: Path) -> None:
    """Point argostranslate and its dependencies at ``models_dir``.

    Must run before argostranslate is first imported, because it reads its settings at import time. The variables
    apply to the whole process, which is fine because local-srt-translator starts no child processes.

    Args:
        models_dir: The model directory.

    Raises:
        ModelError: If argostranslate was already imported with other settings.
    """
    environment = model_environment(models_dir)
    settings = sys.modules.get("argostranslate.settings")
    if settings is not None:
        packages_dir = Path(str(settings.package_data_dir))
        chunk_type = getattr(settings.chunk_type, "name", None)
        if packages_dir != Path(environment["ARGOS_PACKAGES_DIR"]) or chunk_type != CHUNK_TYPE:
            msg = (
                f"argostranslate was imported before the model directory was configured "
                f"(packages in {packages_dir}, sentence splitter {chunk_type})."
            )
            raise ModelError(msg)
    os.environ.update(environment)


def load_argos(models_dir: Path) -> ArgosLibrary:
    """Configure the environment for ``models_dir``, then import argostranslate.

    Args:
        models_dir: The model directory.

    Returns:
        The installed argostranslate library.

    Raises:
        ModelError: If argostranslate or a native library it loads (PyTorch, CTranslate2, ...) cannot be imported.
    """
    configure_environment(models_dir)
    try:
        modules = _import_argostranslate()
    except (ImportError, OSError) as exc:
        msg = f"Cannot load the local translation libraries ({type(exc).__name__}: {exc}). {_native_library_hint()}"
        raise ModelError(msg) from exc
    return _InstalledArgos(modules)


def _native_library_hint() -> str:
    if sys.platform == "win32":
        return (
            "Install the Microsoft Visual C++ Redistributable for x64 (winget install Microsoft.VCRedist.2015+.x64), "
            "then retry."
        )
    return "Check the system requirements in the README, or reinstall local-srt-translator."


def find_route(pair: LanguagePair, packages: Collection[LanguagePair]) -> ModelRoute | None:
    """Find the packages that translate ``pair``: a direct one, else two through English.

    Args:
        pair: The requested direction.
        packages: The pairs of the available packages.

    Returns:
        The route, or ``None`` if ``packages`` cannot translate ``pair``.
    """
    if pair in packages:
        return ModelRoute((pair,))
    first = LanguagePair(pair.source, PIVOT_LANGUAGE)
    second = LanguagePair(PIVOT_LANGUAGE, pair.target)
    if PIVOT_LANGUAGE not in pair and first in packages and second in packages:
        return ModelRoute((first, second))
    return None


def parse_package_index(data: object) -> dict[LanguagePair, PackageInfo]:
    """Read the translation packages listed in the Argos Translate package index.

    Entries that are not translation packages, or that lack a field or an HTTPS link, are skipped. When a pair is
    listed several times, the highest version wins.

    Args:
        data: The decoded ``index.json``.

    Returns:
        The packages by pair.

    Raises:
        ModelError: If the index is not a JSON list.
    """
    if not isinstance(data, list):
        msg = "The Argos Translate package index is not a JSON list."
        raise ModelError(msg)
    packages: dict[LanguagePair, PackageInfo] = {}
    for entry in data:
        package = _parse_index_entry(entry)
        if package is None:
            logger.debug("Skipping package index entry: %r", entry)
            continue
        current = packages.get(package.pair)
        if current is None or _version_key(package.version) > _version_key(current.version):
            packages[package.pair] = package
    return packages


def fetch_package_index(client: httpx.Client, url: str) -> dict[LanguagePair, PackageInfo]:
    """Download and read the Argos Translate package index.

    Args:
        client: HTTP client.
        url: URL of ``index.json``.

    Returns:
        The packages by pair.

    Raises:
        ModelError: If the index cannot be downloaded or is invalid.
    """
    logger.debug("Fetching the Argos Translate package index from %s", url)
    try:
        response = client.get(url, follow_redirects=True)
        response.raise_for_status()
        data = response.json()
    except httpx.HTTPError as exc:
        msg = (
            f"Could not download the Argos Translate package index from {url}: {exc}. "
            "An internet connection is needed the first time a language pair is used."
        )
        raise ModelError(msg) from exc
    except ValueError as exc:
        msg = f"The Argos Translate package index at {url} is not valid JSON."
        raise ModelError(msg) from exc
    return parse_package_index(data)


def verify_package_archive(archive: Path, pair: LanguagePair) -> None:
    """Check that a downloaded file is an intact Argos Translate package for ``pair``.

    Args:
        archive: The downloaded ``.argosmodel`` file.
        pair: The pair the package must translate.

    Raises:
        ModelError: If the archive is corrupt, unsafe to extract, or for another pair.
    """
    try:
        metadata = _read_package_metadata(archive)
    except (zipfile.BadZipFile, KeyError, ValueError, OSError, ModelError) as exc:
        msg = f"The downloaded {pair} model is not a valid Argos Translate package: {exc}"
        raise ModelError(msg) from exc
    codes = (metadata.get("from_code"), metadata.get("to_code")) if isinstance(metadata, dict) else None
    if codes != pair:
        msg = f"The downloaded {pair} model is a package for another language pair: {codes}."
        raise ModelError(msg)


def ensure_models(
    pair: LanguagePair,
    *,
    library: ArgosLibrary,
    client: httpx.Client,
    models_dir: Path,
    progress: DownloadProgress | None = None,
) -> ModelRoute:
    """Make sure the packages and sentence-splitting models that translate ``pair`` are installed.

    Installed packages are used when they can translate ``pair``, directly or through English, so that no network
    access is needed. Otherwise the package index is fetched and the missing packages are downloaded, preferring a
    direct package over pivoting through English.

    Args:
        pair: The requested direction.
        library: The installed argostranslate library.
        client: HTTP client for downloads.
        models_dir: The model directory; partial downloads go to its ``downloads`` subdirectory.
        progress: Receives download progress.

    Returns:
        The route of installed packages to translate with.

    Raises:
        ConfigError: If both languages are the same, or no package can translate ``pair``, even through English.
    """
    if pair.source == pair.target:
        msg = f"The source and target languages are the same ({pair.source})."
        raise ConfigError(msg)
    progress = progress or NullProgress()
    installed = library.installed_pairs()
    route = find_route(pair, installed)
    if route is None:
        available = fetch_package_index(client, library.index_url)
        route = find_route(pair, installed.union(available))
        if route is None:
            raise ConfigError(_unsupported_pair_message(pair, installed.union(available)))
        for hop in route.hops:
            if hop not in installed:
                _install_package(available[hop], library, client, models_dir / "downloads", progress)
    for hop in route.hops:
        sbd = library.sbd_model(hop)
        if sbd is not None and not sbd.path.is_file():
            label = f"the sentence-splitting model for '{hop.source}'"
            _download(client, sbd.url, sbd.path, label, progress)
    if route.pivot is not None:
        logger.info("No direct %s model: translating through %s (%s)", pair, route.pivot, route)
    return route


def _parse_index_entry(entry: object) -> PackageInfo | None:
    if not isinstance(entry, dict) or entry.get("type", _PACKAGE_TYPE) != _PACKAGE_TYPE:
        return None
    from_code, to_code = entry.get("from_code"), entry.get("to_code")
    version, links = entry.get("package_version"), entry.get("links")
    if not (isinstance(from_code, str) and isinstance(to_code, str) and isinstance(version, str)):
        return None
    if not isinstance(links, list):
        return None
    url = next((link for link in links if isinstance(link, str) and link.startswith("https://")), None)
    if url is None:
        return None
    return PackageInfo(LanguagePair(from_code, to_code), version, url)


def _version_key(version: str) -> tuple[int, ...]:
    return tuple(int(part) if part.isdigit() else -1 for part in version.split("."))


def _read_package_metadata(archive: Path) -> object:
    with zipfile.ZipFile(archive) as package:
        top = _single_top_level_directory(package.namelist())
        corrupt = package.testzip()
        if corrupt is not None:
            msg = f"{corrupt} is corrupt"
            raise ModelError(msg)
        metadata: object = json.loads(package.read(f"{top}/metadata.json"))
    return metadata


def _single_top_level_directory(names: list[str]) -> str:
    tops: set[str] = set()
    for name in names:
        path = PurePosixPath(name)
        if path.is_absolute() or ".." in path.parts or "\\" in name or ":" in name:
            msg = f"unsafe path {name!r}"
            raise ModelError(msg)
        tops.add(path.parts[0])
    if len(tops) != 1:
        msg = f"expected one top-level directory, found {sorted(tops)}"
        raise ModelError(msg)
    return tops.pop()


def _unsupported_pair_message(pair: LanguagePair, packages: Collection[LanguagePair]) -> str:
    sources = sorted({package.source for package in packages})
    targets = sorted({package.target for package in packages})
    if pair.source not in sources:
        return f"Argos Translate cannot translate from '{pair.source}'. Source languages: {', '.join(sources)}."
    if pair.target not in targets:
        return f"Argos Translate cannot translate to '{pair.target}'. Target languages: {', '.join(targets)}."
    return f"Argos Translate has no model for {pair}, neither direct nor through English."


def _install_package(
    package: PackageInfo, library: ArgosLibrary, client: httpx.Client, downloads_dir: Path, progress: DownloadProgress
) -> None:
    archive = downloads_dir / f"translate-{package.pair.source}_{package.pair.target}.argosmodel"
    _download(client, package.url, archive, f"the {package.pair} translation model", progress)
    try:
        verify_package_archive(archive, package.pair)
        library.install(archive)
    finally:
        archive.unlink(missing_ok=True)
    logger.info("Installed the %s translation model %s", package.pair, package.version)


def _download(client: httpx.Client, url: str, destination: Path, label: str, progress: DownloadProgress) -> None:
    """Download ``url`` to ``destination`` through a temporary file, so that no partial file is left behind."""
    try:
        destination.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temp_name = tempfile.mkstemp(dir=destination.parent, prefix=f".{destination.name}.", suffix=".part")
    except OSError as exc:
        msg = f"Could not download {label}: {exc}"
        raise ModelError(msg) from exc
    temp = Path(temp_name)
    try:
        with os.fdopen(descriptor, "wb") as file:
            _stream(client, url, file.write, label, progress)
        temp.replace(destination)
    except OSError as exc:
        msg = f"Could not save {label} to {destination}: {exc}"
        raise ModelError(msg) from exc
    finally:
        temp.unlink(missing_ok=True)


def _stream(
    client: httpx.Client, url: str, write: Callable[[bytes], object], label: str, progress: DownloadProgress
) -> None:
    logger.debug("Downloading %s from %s", label, url)
    try:
        with client.stream("GET", url, follow_redirects=True) as response:
            response.raise_for_status()
            total = _content_length(response.headers)
            progress.start(f"Downloading {label}", total)
            received = 0
            try:
                for chunk in response.iter_bytes(_DOWNLOAD_CHUNK_SIZE):
                    write(chunk)
                    received += len(chunk)
                    progress.advance(len(chunk))
            finally:
                progress.finish()
    except httpx.HTTPError as exc:
        msg = f"Could not download {label} from {url}: {exc}"
        raise ModelError(msg) from exc
    if total is not None and received != total:
        msg = f"The download of {label} from {url} is incomplete: received {received} of {total} bytes."
        raise ModelError(msg)


def _content_length(headers: Mapping[str, str]) -> int | None:
    """Return the size of the decoded body, if known: Content-Length counts compressed bytes when encoded."""
    if headers.get("Content-Encoding", "identity").lower() != "identity":
        return None
    value = headers.get("Content-Length", "")
    return int(value) if value.isdigit() else None


class _InstalledPackage(NamedTuple):
    pair: LanguagePair
    path: Path


class _ArgosModules(NamedTuple):
    settings: ModuleType
    package: ModuleType
    translate: ModuleType
    sbd: ModuleType


def _import_argostranslate() -> _ArgosModules:
    import argostranslate.package  # noqa: PLC0415  # deferred until configure_environment() has run
    import argostranslate.sbd  # noqa: PLC0415  # deferred until configure_environment() has run
    import argostranslate.settings  # noqa: PLC0415  # deferred until configure_environment() has run
    import argostranslate.translate  # noqa: PLC0415  # deferred until configure_environment() has run

    return _ArgosModules(
        settings=argostranslate.settings,
        package=argostranslate.package,
        translate=argostranslate.translate,
        sbd=argostranslate.sbd,
    )


class _InstalledArgos:
    """:class:`ArgosLibrary` backed by the imported argostranslate modules."""

    def __init__(self, modules: _ArgosModules) -> None:
        self._modules = modules

    @property
    def index_url(self) -> str:
        return str(self._modules.settings.remote_package_index)

    @property
    def _packages_dir(self) -> Path:
        return Path(str(self._modules.settings.package_data_dir))

    def installed_pairs(self) -> frozenset[LanguagePair]:
        return frozenset(package.pair for package in self._packages())

    def install(self, archive: Path) -> None:
        try:
            self._modules.package.install_from_path(archive)
        except Exception as exc:
            msg = f"Could not install {archive.name} into {self._packages_dir}: {exc}"
            raise ModelError(msg) from exc

    def sbd_model(self, pair: LanguagePair) -> SbdModel | None:
        # Mirrors argostranslate.sbd.MiniSBDSentencizer: a model bundled in the package wins; otherwise MiniSBD's
        # model for the (mapped) source language, falling back to English.
        package = self._package(pair)
        if any((package.path / "minisbd").glob("*.onnx")):
            return None
        sbd = self._modules.sbd
        minisbd = sbd.minisbd_models
        language = str(sbd.MiniSBDSentencizer.LANGUAGE_CODE_MAPPING.get(pair.source, pair.source))
        if language not in minisbd.MODELS:
            language = PIVOT_LANGUAGE
        filename = str(minisbd.MODELS[language])
        return SbdModel(url=f"{minisbd.REPO_URL}{filename}", path=Path(str(minisbd.cache_dir)) / filename)

    def load_translation(self, pair: LanguagePair) -> Callable[[str], str]:
        translate = self._modules.translate
        source = translate.get_language_from_code(pair.source)
        target = translate.get_language_from_code(pair.target)
        translation = None if source is None or target is None else source.get_translation(target)
        if translation is None:
            msg = f"The {pair} translation model is not installed in {self._packages_dir}."
            raise ModelError(msg)

        def translate_text(text: str) -> str:
            try:
                result = translation.translate(text)
            except Exception as exc:
                msg = f"Argos Translate failed to translate {pair}: {exc}"
                raise TranslationError(msg) from exc
            if not isinstance(result, str):
                msg = f"Argos Translate returned {type(result).__name__} instead of text for {pair}."
                raise TranslationError(msg)
            return result

        return translate_text

    def _packages(self) -> list[_InstalledPackage]:
        try:
            return [
                _InstalledPackage(
                    LanguagePair(str(package.from_code), str(package.to_code)), Path(str(package.package_path))
                )
                for package in self._modules.package.get_installed_packages()
                if getattr(package, "type", _PACKAGE_TYPE) == _PACKAGE_TYPE
            ]
        except Exception as exc:
            msg = f"Could not read the installed Argos Translate packages in {self._packages_dir}: {exc}"
            raise ModelError(msg) from exc

    def _package(self, pair: LanguagePair) -> _InstalledPackage:
        for package in self._packages():
            if package.pair == pair:
                return package
        msg = f"The {pair} translation model is not installed in {self._packages_dir}."
        raise ModelError(msg)
