"""Tests for model storage, the package index, downloads and installation."""

import gzip
import io
import json
import logging
import os
import sys
import textwrap
import zipfile
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import NoReturn

import httpx
import pytest

from local_srt_translator import models
from local_srt_translator.errors import ConfigError, ModelError, TranslationError
from local_srt_translator.models import (
    CHUNK_TYPE,
    LanguagePair,
    ModelRoute,
    PackageInfo,
    ensure_models,
    find_route,
    model_environment,
    parse_package_index,
    verify_package_archive,
)
from tests.unit.argos_fakes import (
    INDEX_URL,
    SBD_BASE_URL,
    FakeLibrary,
    index_entry,
    make_archive,
    package_url,
)

EN_FR = LanguagePair("en", "fr")
DE_EN = LanguagePair("de", "en")
DE_FR = LanguagePair("de", "fr")
EN_DE = LanguagePair("en", "de")
SBD_CONTENT = b"onnx model"

type Handler = Callable[[httpx.Request], httpx.Response]


@pytest.fixture(autouse=True)
def isolated_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Restore the variables that ``configure_environment`` sets after each test."""
    for name in model_environment(Path("unused")):
        monkeypatch.delenv(name, raising=False)


class FakeServer:
    """Serves the package index, packages and MiniSBD models, and records the requested URLs."""

    def __init__(self, index: list[object], files: dict[str, bytes] | None = None) -> None:
        """Serve ``index`` and ``files`` (by URL); anything else is a 404."""
        self.responses: dict[str, Callable[[], httpx.Response]] = {INDEX_URL: lambda: httpx.Response(200, json=index)}
        for url, content in (files or {}).items():
            self.serve(url, content)
        self.requests: list[str] = []

    def serve(self, url: str, content: bytes) -> None:
        """Serve ``content`` at ``url``."""
        self.responses[url] = lambda: httpx.Response(200, content=content)

    def handle(self, request: httpx.Request) -> httpx.Response:
        """Answer one request."""
        url = str(request.url)
        self.requests.append(url)
        respond = self.responses.get(url)
        return respond() if respond else httpx.Response(404, text="not found")

    def client(self) -> httpx.Client:
        """An HTTP client that talks to this server."""
        return httpx.Client(transport=httpx.MockTransport(self.handle))


def offline_client() -> httpx.Client:
    """An HTTP client whose every request fails, as without network access."""

    def handle(request: httpx.Request) -> httpx.Response:
        msg = "no network"
        raise httpx.ConnectError(msg, request=request)

    return httpx.Client(transport=httpx.MockTransport(handle))


def server_with(*pairs: LanguagePair) -> FakeServer:
    """A server that lists and serves packages for ``pairs`` and every MiniSBD model they need."""
    files = {package_url(pair): make_archive(pair) for pair in pairs}
    files.update({f"{SBD_BASE_URL}{pair.source}.onnx": SBD_CONTENT for pair in pairs})
    return FakeServer([index_entry(pair) for pair in pairs], files)


class RecordingProgress:
    """Records download progress events."""

    def __init__(self) -> None:
        """Start with no events."""
        self.events: list[tuple[str, object]] = []

    def start(self, description: str, total: int | None) -> None:
        """Record the start of a download."""
        self.events.append(("start", (description, total)))

    def advance(self, amount: int) -> None:
        """Record received bytes."""
        self.events.append(("advance", amount))

    def finish(self) -> None:
        """Record the end of a download."""
        self.events.append(("finish", None))


def ensure(
    pair: LanguagePair,
    library: FakeLibrary,
    client: httpx.Client,
    models_dir: Path,
    progress: RecordingProgress | None = None,
) -> ModelRoute:
    """Call ``ensure_models`` and close the client."""
    with client:
        return ensure_models(pair, library=library, client=client, models_dir=models_dir, progress=progress)


# Environment


def test_model_environment_keeps_everything_under_the_models_dir(tmp_path: Path) -> None:
    """Every path variable points inside the (absolute) models dir."""
    environment = model_environment(tmp_path / "models")

    paths = {name: Path(value) for name, value in environment.items() if name.endswith(("_HOME", "_DIR"))}
    assert set(paths) == {
        "XDG_DATA_HOME",
        "XDG_CONFIG_HOME",
        "XDG_CACHE_HOME",
        "ARGOS_PACKAGES_DIR",
        "STANZA_RESOURCES_DIR",
        "TORCH_HOME",
        "HF_HOME",
    }
    for path in paths.values():
        assert path.is_absolute()
        assert path.is_relative_to(tmp_path / "models")
    assert Path(environment["ARGOS_PACKAGES_DIR"]) == tmp_path / "models" / "data" / "argos-translate" / "packages"
    assert environment["ARGOS_DEVICE_TYPE"] == "cpu"


def test_sentence_splitter_is_always_minisbd(tmp_path: Path) -> None:
    """``ARGOS_CHUNK_TYPE=MINISBD`` is always set: stanza needs the network and spacy runs pip."""
    assert CHUNK_TYPE == "MINISBD"
    assert model_environment(tmp_path)["ARGOS_CHUNK_TYPE"] == "MINISBD"


def test_onnxruntime_telemetry_is_always_off(tmp_path: Path) -> None:
    """Telemetry is off: otherwise importing onnxruntime contacts Microsoft and writes files outside the models dir."""
    assert model_environment(tmp_path)["ORT_DISABLE_TELEMETRY"] == "1"


def test_model_environment_resolves_relative_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A relative models dir becomes absolute, so it keeps working whatever the working directory."""
    monkeypatch.chdir(tmp_path)

    assert Path(model_environment(Path("models"))["XDG_DATA_HOME"]) == tmp_path / "models" / "data"


def test_configure_environment_sets_the_variables(tmp_path: Path) -> None:
    """The variables are set in the process environment, overriding earlier values."""
    os.environ["ARGOS_CHUNK_TYPE"] = "SPACY"

    models.configure_environment(tmp_path)

    for name, value in model_environment(tmp_path).items():
        assert os.environ[name] == value


def test_configure_environment_accepts_argostranslate_loaded_with_the_same_settings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Configuring the same models dir again after the import is harmless."""
    packages_dir = model_environment(tmp_path)["ARGOS_PACKAGES_DIR"]
    settings = SimpleNamespace(package_data_dir=packages_dir, chunk_type=SimpleNamespace(name="MINISBD"))
    monkeypatch.setitem(sys.modules, "argostranslate.settings", settings)

    models.configure_environment(tmp_path)

    assert os.environ["ARGOS_PACKAGES_DIR"] == packages_dir


@pytest.mark.parametrize(
    ("packages_dir", "chunk_type"),
    [("elsewhere", "MINISBD"), (None, "DEFAULT")],
)
def test_configure_environment_rejects_argostranslate_loaded_too_early(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, packages_dir: str | None, chunk_type: str
) -> None:
    """If argostranslate already read other settings, configuring now would have no effect: fail loudly."""
    packages_dir = packages_dir or model_environment(tmp_path)["ARGOS_PACKAGES_DIR"]
    settings = SimpleNamespace(package_data_dir=packages_dir, chunk_type=SimpleNamespace(name=chunk_type))
    monkeypatch.setitem(sys.modules, "argostranslate.settings", settings)

    with pytest.raises(ModelError, match="imported before the model directory was configured"):
        models.configure_environment(tmp_path)


def test_default_models_dir_is_a_per_user_data_dir() -> None:
    """The default models dir is an absolute, application-specific directory."""
    path = models.default_models_dir()

    assert path.is_absolute()
    assert path.name == "local-srt-translator"


# Routes


def test_route_strings() -> None:
    """Routes and pairs read as arrows; only a two-hop route has a pivot."""
    direct = ModelRoute((EN_FR,))
    pivot = ModelRoute((DE_EN, EN_FR))

    assert (str(EN_FR), str(direct), direct.pivot) == ("en->fr", "en->fr", None)
    assert (str(pivot), pivot.pivot) == ("de->en->fr", "en")


@pytest.mark.parametrize(
    ("pair", "packages", "hops"),
    [
        (EN_FR, {EN_FR}, (EN_FR,)),
        (DE_FR, {DE_FR, DE_EN, EN_FR}, (DE_FR,)),
        (DE_FR, {DE_EN, EN_FR}, (DE_EN, EN_FR)),
        (DE_FR, {DE_EN}, None),
        (DE_FR, {EN_FR}, None),
        (EN_FR, {LanguagePair("en", "en"), EN_FR}, (EN_FR,)),
        (LanguagePair("en", "es"), {EN_FR}, None),
        (LanguagePair("es", "en"), {LanguagePair("es", "en")}, (LanguagePair("es", "en"),)),
    ],
)
def test_find_route(pair: LanguagePair, packages: set[LanguagePair], hops: tuple[LanguagePair, ...] | None) -> None:
    """A direct package wins; otherwise two packages through English."""
    route = find_route(pair, packages)

    assert (route.hops if route else None) == hops


# Package index


def test_parse_package_index_reads_translation_packages() -> None:
    """Each valid entry becomes a package with its HTTPS link."""
    entry = index_entry(EN_FR, "1.9") | {"links": ["ipfs://abc", package_url(EN_FR)]}

    assert parse_package_index([entry]) == {EN_FR: PackageInfo(EN_FR, "1.9", package_url(EN_FR))}


@pytest.mark.parametrize(
    "entry",
    [
        "not an object",
        index_entry(EN_FR) | {"type": "sbd"},
        index_entry(EN_FR) | {"from_code": None},
        index_entry(EN_FR) | {"package_version": 1.9},
        index_entry(EN_FR) | {"links": "https://packages.test/x.argosmodel"},
        index_entry(EN_FR) | {"links": ["http://packages.test/insecure.argosmodel", 42]},
    ],
)
def test_parse_package_index_skips_unusable_entries(entry: object, caplog: pytest.LogCaptureFixture) -> None:
    """Entries that are not translation packages or lack a field or an HTTPS link are skipped and logged."""
    caplog.set_level(logging.DEBUG, logger="local_srt_translator.models")

    assert parse_package_index([entry, index_entry(DE_EN)]) == {DE_EN: PackageInfo(DE_EN, "1.0", package_url(DE_EN))}
    assert "Skipping package index entry" in caplog.text


def test_parse_package_index_keeps_the_highest_version() -> None:
    """When a pair is listed several times, the highest version wins, compared numerically."""
    entries = [index_entry(EN_FR, version) for version in ("1.9", "1.10", "1.2", "1.x")]

    assert parse_package_index(entries)[EN_FR].version == "1.10"


def test_parse_package_index_rejects_other_json() -> None:
    """The index must be a JSON list."""
    with pytest.raises(ModelError, match="not a JSON list"):
        parse_package_index({"packages": []})


def test_fetch_package_index_reports_network_errors() -> None:
    """Without network access, the error says why the index is needed."""
    with offline_client() as client, pytest.raises(ModelError, match="internet connection is needed") as excinfo:
        models.fetch_package_index(client, INDEX_URL)

    assert INDEX_URL in str(excinfo.value)


def test_fetch_package_index_reports_http_errors() -> None:
    """An HTTP error status is reported with the URL."""
    server = FakeServer([])
    server.responses[INDEX_URL] = lambda: httpx.Response(503)

    with server.client() as client, pytest.raises(ModelError, match="503"):
        models.fetch_package_index(client, INDEX_URL)


def test_fetch_package_index_rejects_invalid_json() -> None:
    """A body that is not JSON is reported clearly."""
    server = FakeServer([])
    server.responses[INDEX_URL] = lambda: httpx.Response(200, text="<html>")

    with server.client() as client, pytest.raises(ModelError, match="not valid JSON"):
        models.fetch_package_index(client, INDEX_URL)


# Archive verification


def write_archive(tmp_path: Path, content: bytes) -> Path:
    """Write a downloaded archive to disk."""
    path = tmp_path / "package.argosmodel"
    path.write_bytes(content)
    return path


def zip_with(names: list[str]) -> bytes:
    """A zip archive with empty members named ``names``."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name in names:
            archive.writestr(name, b"{}")
    return buffer.getvalue()


def test_verify_accepts_a_valid_package(tmp_path: Path) -> None:
    """A complete archive for the expected pair passes."""
    verify_package_archive(write_archive(tmp_path, make_archive(EN_FR)), EN_FR)


@pytest.mark.parametrize(
    ("content", "message"),
    [
        (b"<html>not a zip</html>", "not a valid Argos Translate package"),
        (zip_with(["a/metadata.json", "b/model.bin"]), "one top-level directory"),
        (zip_with(["a/../../evil.txt"]), "unsafe path"),
        (zip_with(["/etc/evil"]), "unsafe path"),
        (zip_with(["a\\..\\evil"]), "unsafe path"),
        (zip_with(["C:/evil"]), "unsafe path"),
        (zip_with(["a/model.bin"]), "metadata.json"),
        (make_archive(EN_FR, metadata=["not", "an", "object"]), "another language pair"),
        (make_archive(DE_EN), r"another language pair: \('de', 'en'\)"),
    ],
)
def test_verify_rejects_bad_archives(tmp_path: Path, content: bytes, message: str) -> None:
    """Corrupt, unsafe or mismatched archives are rejected before installation."""
    with pytest.raises(ModelError, match=message):
        verify_package_archive(write_archive(tmp_path, content), EN_FR)


def test_verify_detects_corrupt_members(tmp_path: Path) -> None:
    """A member whose data does not match its checksum is reported."""
    content = make_archive(EN_FR)
    corrupted = content.replace(b"weights", b"WEIGHTS")

    with pytest.raises(ModelError, match=r"model\.bin is corrupt"):
        verify_package_archive(write_archive(tmp_path, corrupted), EN_FR)


# ensure_models


def test_same_languages_are_rejected(tmp_path: Path) -> None:
    """Translating a language into itself is a configuration error."""
    with pytest.raises(ConfigError, match="are the same"):
        ensure(LanguagePair("fr", "fr"), FakeLibrary(sbd_dir=tmp_path), offline_client(), tmp_path)


def test_installed_direct_model_needs_no_network(tmp_path: Path) -> None:
    """Once the package and its MiniSBD model are installed, nothing is downloaded."""
    library = FakeLibrary({EN_FR}, sbd_dir=tmp_path)
    (tmp_path / "en.onnx").write_bytes(SBD_CONTENT)

    route = ensure(EN_FR, library, offline_client(), tmp_path)

    assert route.hops == (EN_FR,)


def test_installed_pivot_needs_no_network(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """Installed packages that pivot through English are used offline, and the pivot is logged."""
    caplog.set_level(logging.INFO, logger="local_srt_translator.models")
    library = FakeLibrary({DE_EN, EN_FR}, sbd_dir=tmp_path, bundled_sbd=frozenset({DE_EN, EN_FR}))

    route = ensure(DE_FR, library, offline_client(), tmp_path)

    assert route.hops == (DE_EN, EN_FR)
    assert "translating through en (de->en->fr)" in caplog.text


def test_missing_model_is_downloaded_and_installed(tmp_path: Path) -> None:
    """The index, the package and its MiniSBD model are downloaded, with progress, and installed."""
    library = FakeLibrary(sbd_dir=tmp_path / "minisbd")
    server = server_with(EN_FR, DE_EN)
    progress = RecordingProgress()

    route = ensure(EN_FR, library, server.client(), tmp_path, progress)

    assert route.hops == (EN_FR,)
    assert library.installed == {EN_FR}
    assert library.installed_archives == ["translate-en_fr.argosmodel"]
    assert server.requests == [INDEX_URL, package_url(EN_FR), f"{SBD_BASE_URL}en.onnx"]
    assert (tmp_path / "minisbd" / "en.onnx").read_bytes() == SBD_CONTENT
    archive_size = len(make_archive(EN_FR))
    assert progress.events == [
        ("start", ("Downloading the en->fr translation model", archive_size)),
        ("advance", archive_size),
        ("finish", None),
        ("start", ("Downloading the sentence-splitting model for 'en'", len(SBD_CONTENT))),
        ("advance", len(SBD_CONTENT)),
        ("finish", None),
    ]
    assert list((tmp_path / "downloads").iterdir()) == []
    assert sorted(path.name for path in (tmp_path / "minisbd").iterdir()) == ["en.onnx"]


def test_pivot_downloads_only_missing_packages(tmp_path: Path) -> None:
    """When pivoting, already installed packages are not downloaded again."""
    library = FakeLibrary({EN_FR}, sbd_dir=tmp_path, bundled_sbd=frozenset({DE_EN, EN_FR}))
    server = server_with(DE_EN, EN_FR)

    route = ensure(DE_FR, library, server.client(), tmp_path)

    assert route.hops == (DE_EN, EN_FR)
    assert server.requests == [INDEX_URL, package_url(DE_EN)]
    assert library.installed == {DE_EN, EN_FR}


def test_direct_package_is_preferred_to_a_pivot_when_downloading(tmp_path: Path) -> None:
    """If a download is needed anyway, a direct package beats pivoting through English."""
    library = FakeLibrary({DE_EN}, sbd_dir=tmp_path, bundled_sbd=frozenset({DE_FR}))
    server = server_with(DE_FR, DE_EN, EN_FR)

    route = ensure(DE_FR, library, server.client(), tmp_path)

    assert route.hops == (DE_FR,)
    assert server.requests == [INDEX_URL, package_url(DE_FR)]


def test_missing_sbd_model_is_downloaded_for_installed_packages(tmp_path: Path) -> None:
    """A MiniSBD model missing after an interrupted run is fetched without the package index."""
    library = FakeLibrary({DE_EN, EN_FR}, sbd_dir=tmp_path)
    (tmp_path / "en.onnx").write_bytes(SBD_CONTENT)
    server = server_with(DE_EN)

    ensure(DE_FR, library, server.client(), tmp_path)

    assert server.requests == [f"{SBD_BASE_URL}de.onnx"]


@pytest.mark.parametrize(
    ("pair", "message"),
    [
        (LanguagePair("xx", "fr"), r"cannot translate from 'xx'\. Source languages: de, en, fr\.$"),
        (LanguagePair("en", "xx"), r"cannot translate to 'xx'\. Target languages: de, en, es, fr\.$"),
        (LanguagePair("fr", "de"), "no model for fr->de, neither direct nor through English"),
    ],
)
def test_unavailable_pair_fails_fast(tmp_path: Path, pair: LanguagePair, message: str) -> None:
    """A pair that no package translates, even through English, is a configuration error listing languages."""
    library = FakeLibrary({LanguagePair("en", "de")}, sbd_dir=tmp_path)
    server = server_with(DE_EN, EN_FR, LanguagePair("fr", "es"))

    with pytest.raises(ConfigError, match=message):
        ensure(pair, library, server.client(), tmp_path)

    assert server.requests == [INDEX_URL]


def test_missing_model_offline_fails_clearly(tmp_path: Path) -> None:
    """Without network access and without the package, the error explains that a download is needed."""
    with pytest.raises(ModelError, match="internet connection is needed"):
        ensure(EN_FR, FakeLibrary(sbd_dir=tmp_path), offline_client(), tmp_path)


def test_failed_package_download_leaves_no_file(tmp_path: Path) -> None:
    """An HTTP error during the package download is reported, and nothing is installed or left behind."""
    library = FakeLibrary(sbd_dir=tmp_path)
    server = FakeServer([index_entry(EN_FR)])
    progress = RecordingProgress()

    with pytest.raises(ModelError, match=r"Could not download the en->fr translation model from .*404"):
        ensure(EN_FR, library, server.client(), tmp_path, progress)

    assert library.installed == set()
    assert list((tmp_path / "downloads").iterdir()) == []
    assert progress.events == []


def test_interrupted_download_is_cleaned_up(tmp_path: Path) -> None:
    """A connection lost mid-download ends the progress display and removes the partial file."""
    library = FakeLibrary(sbd_dir=tmp_path)
    server = FakeServer([index_entry(EN_FR)])

    def failing_stream() -> Iterator[bytes]:
        yield b"partial"
        msg = "connection lost"
        raise httpx.ReadError(msg)

    server.responses[package_url(EN_FR)] = lambda: httpx.Response(200, content=failing_stream())
    progress = RecordingProgress()

    with pytest.raises(ModelError, match="connection lost"):
        ensure(EN_FR, library, server.client(), tmp_path, progress)

    assert progress.events[-1] == ("finish", None)
    assert list((tmp_path / "downloads").iterdir()) == []


def test_incomplete_download_is_rejected(tmp_path: Path) -> None:
    """Fewer bytes than announced by Content-Length means the download is incomplete."""
    library = FakeLibrary({EN_FR}, sbd_dir=tmp_path / "minisbd")
    server = server_with(EN_FR)
    server.responses[f"{SBD_BASE_URL}en.onnx"] = lambda: httpx.Response(
        200, headers={"Content-Length": "1000"}, content=iter([SBD_CONTENT])
    )

    with pytest.raises(ModelError, match=f"incomplete: received {len(SBD_CONTENT)} of 1000 bytes"):
        ensure(EN_FR, library, server.client(), tmp_path)

    assert list((tmp_path / "minisbd").iterdir()) == []


def test_invalid_package_is_not_installed(tmp_path: Path) -> None:
    """A download that fails verification is deleted and not installed."""
    library = FakeLibrary(sbd_dir=tmp_path)
    server = server_with(EN_FR)
    server.serve(package_url(EN_FR), b"<html>login page</html>")

    with pytest.raises(ModelError, match="not a valid Argos Translate package"):
        ensure(EN_FR, library, server.client(), tmp_path)

    assert library.installed == set()
    assert list((tmp_path / "downloads").iterdir()) == []


def test_install_failure_is_reported_and_cleaned_up(tmp_path: Path) -> None:
    """An installation error propagates, and the downloaded archive is deleted."""
    library = FakeLibrary(sbd_dir=tmp_path)
    library.install_error = "disk full"

    with pytest.raises(ModelError, match="disk full"):
        ensure(EN_FR, library, server_with(EN_FR).client(), tmp_path)

    assert list((tmp_path / "downloads").iterdir()) == []


def test_unwritable_download_directory_is_reported(tmp_path: Path) -> None:
    """If the download directory cannot be created, the error says what could not be downloaded."""
    (tmp_path / "downloads").write_text("a file, not a directory")

    with pytest.raises(ModelError, match="Could not download the en->fr translation model"):
        ensure(EN_FR, FakeLibrary(sbd_dir=tmp_path), server_with(EN_FR).client(), tmp_path)


def test_unwritable_destination_is_reported(tmp_path: Path) -> None:
    """If the downloaded file cannot be moved into place, the error names the destination."""
    library = FakeLibrary({EN_FR}, sbd_dir=tmp_path / "minisbd")
    (tmp_path / "minisbd" / "en.onnx").mkdir(parents=True)

    with pytest.raises(ModelError, match="Could not save the sentence-splitting model for 'en' to"):
        ensure(EN_FR, library, server_with(EN_FR).client(), tmp_path)

    assert [path.name for path in (tmp_path / "minisbd").iterdir()] == ["en.onnx"]


def test_download_without_content_length_is_accepted(tmp_path: Path) -> None:
    """A streamed response without Content-Length has an unknown total and is not checked for length."""
    library = FakeLibrary({EN_FR}, sbd_dir=tmp_path)
    server = server_with(EN_FR)
    server.responses[f"{SBD_BASE_URL}en.onnx"] = lambda: httpx.Response(200, content=iter([b"onnx ", b"model"]))
    progress = RecordingProgress()

    ensure(EN_FR, library, server.client(), tmp_path, progress)

    assert progress.events[0] == ("start", ("Downloading the sentence-splitting model for 'en'", None))
    assert (tmp_path / "en.onnx").read_bytes() == SBD_CONTENT


def test_compressed_download_is_decoded(tmp_path: Path) -> None:
    """With Content-Encoding, Content-Length counts compressed bytes, so the total is unknown and not checked."""
    library = FakeLibrary({EN_FR}, sbd_dir=tmp_path)
    server = server_with(EN_FR)
    compressed = gzip.compress(SBD_CONTENT)
    server.responses[f"{SBD_BASE_URL}en.onnx"] = lambda: httpx.Response(
        200, headers={"Content-Encoding": "gzip", "Content-Length": str(len(compressed))}, content=compressed
    )
    progress = RecordingProgress()

    ensure(EN_FR, library, server.client(), tmp_path, progress)

    assert progress.events[0] == ("start", ("Downloading the sentence-splitting model for 'en'", None))
    assert (tmp_path / "en.onnx").read_bytes() == SBD_CONTENT


# The real adapter, against a fake argostranslate package

FAKE_ARGOSTRANSLATE = {
    "__init__.py": "",
    "settings.py": """
        import os
        from enum import Enum
        from pathlib import Path

        class ChunkType(Enum):
            DEFAULT = 0
            MINISBD = 5

        ENVIRONMENT_AT_IMPORT = dict(os.environ)
        data_dir = Path(os.environ["XDG_DATA_HOME"]) / "argos-translate"
        package_data_dir = Path(os.environ["ARGOS_PACKAGES_DIR"])
        package_data_dir.mkdir(parents=True, exist_ok=True)
        chunk_type = ChunkType[os.environ.get("ARGOS_CHUNK_TYPE", "DEFAULT")]
        remote_package_index = "https://index.test/index.json"
    """,
    "package.py": """
        import json
        import zipfile

        from argostranslate import settings

        class Package:
            def __init__(self, path):
                metadata = json.loads((path / "metadata.json").read_text())
                self.package_path = path
                self.from_code = metadata["from_code"]
                self.to_code = metadata["to_code"]
                self.type = metadata.get("type", "translate")

        def get_installed_packages():
            return [Package(path) for path in sorted(settings.package_data_dir.iterdir()) if path.is_dir()]

        def install_from_path(path):
            if not zipfile.is_zipfile(path):
                raise Exception("Not a valid Argos Model (must be a zip archive)")
            with zipfile.ZipFile(path) as archive:
                archive.extractall(settings.package_data_dir)
    """,
    "translate.py": """
        from argostranslate import package

        class Translation:
            def __init__(self, target):
                self.target = target

            def translate(self, text):
                if text == "boom":
                    raise RuntimeError("model crashed")
                if text == "none":
                    return None
                return f"{self.target}({text})"

        class Language:
            def __init__(self, code):
                self.code = code

            def get_translation(self, to):
                for pkg in package.get_installed_packages():
                    if (pkg.from_code, pkg.to_code) == (self.code, to.code):
                        return Translation(to.code)
                return None

        def get_language_from_code(code):
            codes = {c for pkg in package.get_installed_packages() for c in (pkg.from_code, pkg.to_code)}
            return Language(code) if code in codes else None
    """,
    "sbd.py": """
        from types import SimpleNamespace

        from argostranslate import settings

        class MiniSBDSentencizer:
            LANGUAGE_CODE_MAPPING = {"pb": "pt"}

        minisbd_models = SimpleNamespace(
            REPO_URL="https://sbd.test/",
            MODELS={"en": "en.onnx", "pt": "pt.onnx"},
            cache_dir=str(settings.data_dir / "minisbd"),
        )
    """,
}


def _argostranslate_modules() -> list[str]:
    return [name for name in sys.modules if name == "argostranslate" or name.startswith("argostranslate.")]


@pytest.fixture
def fake_argos(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """Make ``import argostranslate`` load a small fake package; yield a models dir."""
    root = tmp_path / "site-packages"
    package = root / "argostranslate"
    package.mkdir(parents=True)
    for name, source in FAKE_ARGOSTRANSLATE.items():
        (package / name).write_text(textwrap.dedent(source), encoding="utf-8")
    monkeypatch.syspath_prepend(str(root))
    for name in _argostranslate_modules():
        monkeypatch.delitem(sys.modules, name)
    yield tmp_path / "models"
    for name in _argostranslate_modules():
        del sys.modules[name]


def install_directory(
    models_dir: Path, pair: LanguagePair, *, bundled_sbd: bool = False, kind: str = "translate"
) -> Path:
    """Create an installed package directory, as ``install_from_path`` would."""
    path = Path(model_environment(models_dir)["ARGOS_PACKAGES_DIR"]) / f"translate-{pair.source}_{pair.target}"
    path.mkdir(parents=True)
    (path / "metadata.json").write_text(json.dumps({"from_code": pair.source, "to_code": pair.target, "type": kind}))
    if bundled_sbd:
        (path / "minisbd").mkdir()
        (path / "minisbd" / "model.onnx").write_bytes(SBD_CONTENT)
    return path


def test_load_argos_configures_the_environment_before_importing(fake_argos: Path) -> None:
    """When argostranslate is imported, it already sees the model directory and MiniSBD."""
    library = models.load_argos(fake_argos)

    settings = sys.modules["argostranslate.settings"]
    environment = model_environment(fake_argos)
    for name, value in environment.items():
        assert settings.ENVIRONMENT_AT_IMPORT[name] == value
    assert settings.chunk_type.name == "MINISBD"
    assert library.index_url == "https://index.test/index.json"


def test_adapter_lists_installed_translation_packages(fake_argos: Path) -> None:
    """Only translation packages count as installed pairs."""
    install_directory(fake_argos, EN_FR)
    install_directory(fake_argos, DE_EN, kind="sbd")

    assert models.load_argos(fake_argos).installed_pairs() == {EN_FR}


def test_adapter_reports_unreadable_packages(fake_argos: Path) -> None:
    """A broken package directory is reported as a model error naming the packages dir."""
    library = models.load_argos(fake_argos)
    (Path(model_environment(fake_argos)["ARGOS_PACKAGES_DIR"]) / "broken").mkdir()

    with pytest.raises(ModelError, match="Could not read the installed Argos Translate packages"):
        library.installed_pairs()


def test_adapter_installs_archives(fake_argos: Path, tmp_path: Path) -> None:
    """``install`` extracts the archive into the packages dir."""
    library = models.load_argos(fake_argos)

    library.install(write_archive(tmp_path, make_archive(EN_FR)))

    assert library.installed_pairs() == {EN_FR}


def test_adapter_reports_install_errors(fake_argos: Path, tmp_path: Path) -> None:
    """Generic exceptions from argostranslate become model errors."""
    library = models.load_argos(fake_argos)

    with pytest.raises(ModelError, match=r"Could not install package\.argosmodel into .*Not a valid Argos Model"):
        library.install(write_archive(tmp_path, b"not a zip"))


@pytest.mark.parametrize(
    ("pair", "filename"),
    [(EN_FR, "en.onnx"), (LanguagePair("pb", "en"), "pt.onnx"), (LanguagePair("eo", "en"), "en.onnx")],
)
def test_adapter_names_the_minisbd_model(fake_argos: Path, pair: LanguagePair, filename: str) -> None:
    """The MiniSBD model follows argostranslate's language mapping, falling back to English."""
    install_directory(fake_argos, pair)
    library = models.load_argos(fake_argos)

    sbd = library.sbd_model(pair)

    minisbd_dir = Path(model_environment(fake_argos)["XDG_DATA_HOME"]) / "argos-translate" / "minisbd"
    assert sbd == models.SbdModel(url=f"https://sbd.test/{filename}", path=minisbd_dir / filename)


def test_adapter_uses_a_bundled_minisbd_model(fake_argos: Path) -> None:
    """A package that bundles its MiniSBD model needs no download."""
    install_directory(fake_argos, DE_EN)
    install_directory(fake_argos, EN_FR, bundled_sbd=True)

    assert models.load_argos(fake_argos).sbd_model(EN_FR) is None


def test_adapter_minisbd_model_needs_an_installed_package(fake_argos: Path) -> None:
    """Asking for the MiniSBD model of a pair that is not installed is a model error."""
    with pytest.raises(ModelError, match="en->fr translation model is not installed"):
        models.load_argos(fake_argos).sbd_model(EN_FR)


def test_adapter_translates(fake_argos: Path) -> None:
    """The loaded translation calls argostranslate's ``translate``."""
    install_directory(fake_argos, EN_FR)

    translate = models.load_argos(fake_argos).load_translation(EN_FR)

    assert translate("Hello") == "fr(Hello)"


@pytest.mark.parametrize("pair", [EN_FR, LanguagePair("en", "xx"), LanguagePair("xx", "fr")])
def test_adapter_rejects_pairs_that_are_not_installed(fake_argos: Path, pair: LanguagePair) -> None:
    """Loading a pair without an installed package is a model error."""
    install_directory(fake_argos, LanguagePair("fr", "en"))

    with pytest.raises(ModelError, match="is not installed"):
        models.load_argos(fake_argos).load_translation(pair)


@pytest.mark.parametrize(
    ("text", "message"),
    [("boom", "failed to translate en->fr: model crashed"), ("none", "returned NoneType instead of text")],
)
def test_adapter_reports_translation_failures(fake_argos: Path, text: str, message: str) -> None:
    """Exceptions and non-text results from argostranslate become translation errors, never empty text."""
    install_directory(fake_argos, EN_FR)
    translate = models.load_argos(fake_argos).load_translation(EN_FR)

    with pytest.raises(TranslationError, match=message):
        translate(text)


@pytest.mark.parametrize(
    ("platform", "hint"),
    [
        ("win32", "Install the Microsoft Visual C++ Redistributable for x64"),
        ("linux", "Check the system requirements in the README"),
    ],
)
def test_load_argos_reports_missing_native_libraries(
    platform: str, hint: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A native library that fails to load (e.g. no Visual C++ runtime on Windows) is a model error with a hint."""

    def fail() -> NoReturn:
        msg = '[WinError 126] The specified module could not be found. Error loading "c10.dll"'
        raise OSError(msg)

    monkeypatch.setattr(models, "_import_argostranslate", fail)
    monkeypatch.setattr(sys, "platform", platform)

    with pytest.raises(ModelError, match="Cannot load the local translation libraries") as excinfo:
        models.load_argos(tmp_path / "models")

    assert "OSError: [WinError 126]" in str(excinfo.value)
    assert hint in str(excinfo.value)
