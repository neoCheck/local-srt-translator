"""Fakes for the Argos Translate side of the translation tests: no real model is downloaded or loaded."""

import io
import json
import zipfile
from collections.abc import Callable
from pathlib import Path

from local_srt_translator.errors import ModelError
from local_srt_translator.models import LanguagePair, SbdModel

INDEX_URL = "https://index.test/index.json"
SBD_BASE_URL = "https://sbd.test/"


def package_url(pair: LanguagePair) -> str:
    """Download link of the fake package for ``pair``."""
    return f"https://packages.test/translate-{pair.source}_{pair.target}.argosmodel"


def make_archive(pair: LanguagePair, *, top: str | None = None, metadata: object = None) -> bytes:
    """Build a small ``.argosmodel`` archive for ``pair``.

    Args:
        pair: The pair written to ``metadata.json``.
        top: Name of the top-level directory.
        metadata: Replaces the default ``metadata.json`` content.

    Returns:
        The zip archive.
    """
    top = top or f"translate-{pair.source}_{pair.target}-1_0"
    content = metadata if metadata is not None else {"from_code": pair.source, "to_code": pair.target}
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(f"{top}/metadata.json", json.dumps(content))
        archive.writestr(f"{top}/model/model.bin", b"weights")
    return buffer.getvalue()


def index_entry(pair: LanguagePair, version: str = "1.0") -> dict[str, object]:
    """An entry of the package index, as published by Argos Translate."""
    return {
        "code": f"translate-{pair.source}_{pair.target}",
        "from_code": pair.source,
        "from_name": pair.source.upper(),
        "to_code": pair.target,
        "to_name": pair.target.upper(),
        "package_version": version,
        "argos_version": "1.9",
        "links": [package_url(pair)],
    }


class FakeLibrary:
    """In-memory :class:`~local_srt_translator.models.ArgosLibrary`.

    Each installed pair translates ``text`` to ``"<target>(text)"``. A pair needs the MiniSBD model of its source
    language, stored under ``sbd_dir``, unless it is listed in ``bundled_sbd``.
    """

    def __init__(
        self,
        installed: set[LanguagePair] | None = None,
        *,
        sbd_dir: Path,
        bundled_sbd: frozenset[LanguagePair] = frozenset(),
    ) -> None:
        """Create the fake with some installed pairs."""
        self.installed = set(installed or ())
        self.installed_archives: list[str] = []
        self.sbd_dir = sbd_dir
        self.bundled_sbd = bundled_sbd
        self.install_error: str | None = None

    @property
    def index_url(self) -> str:
        """URL of the fake package index."""
        return INDEX_URL

    def installed_pairs(self) -> frozenset[LanguagePair]:
        """Return the installed pairs."""
        return frozenset(self.installed)

    def install(self, archive: Path) -> None:
        """Record the archive and install the pair named in its metadata."""
        if self.install_error is not None:
            raise ModelError(self.install_error)
        with zipfile.ZipFile(archive) as package:
            name = next(name for name in package.namelist() if name.endswith("/metadata.json"))
            metadata = json.loads(package.read(name))
        self.installed_archives.append(archive.name)
        self.installed.add(LanguagePair(metadata["from_code"], metadata["to_code"]))

    def sbd_model(self, pair: LanguagePair) -> SbdModel | None:
        """Return the MiniSBD model of the pair's source language, unless bundled."""
        if pair in self.bundled_sbd:
            return None
        return SbdModel(url=f"{SBD_BASE_URL}{pair.source}.onnx", path=self.sbd_dir / f"{pair.source}.onnx")

    def load_translation(self, pair: LanguagePair) -> Callable[[str], str]:
        """Return a function that marks texts with the target language."""
        if pair not in self.installed:
            msg = f"{pair} is not installed"
            raise ModelError(msg)
        return lambda text: f"{pair.target}({text})"
