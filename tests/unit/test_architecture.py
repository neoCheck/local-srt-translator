"""Tests that the code in ``src/`` keeps the architecture rules in ``CONTRIBUTING.md``.

The rules are checked on the syntax tree of each module, so a rule is broken as soon as the code is written, whether
or not a test runs it:

- no child processes: no ``subprocess``, ``os.system``, ``os.popen``, ``os.exec*``, ``os.spawn*``, …;
- each third-party library is imported only by the module that wraps it;
- ``argostranslate`` is imported only inside functions, once the model directories are configured;
- ``text``, ``srt_io`` and ``languages`` are pure: they import nothing that reaches the network or the filesystem;
- only ``cli`` prints, reads the console, or exits.
"""

import ast
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Self

import pytest

import local_srt_translator

PACKAGE_DIR = Path(local_srt_translator.__file__).parent
SOURCES = {
    path.relative_to(PACKAGE_DIR).with_suffix("").as_posix().replace("/", "."): path.read_text(encoding="utf-8")
    for path in sorted(PACKAGE_DIR.rglob("*.py"))
}

# Modules (or attributes) that start other processes, as regular expressions matched against dotted names.
PROCESS_APIS = (
    r"subprocess",
    r"pty",
    r"multiprocessing",
    r"concurrent\.futures\.ProcessPoolExecutor",
    r"os\.(system|popen|startfile|fork\w*|exec\w*|spawn\w*|posix_spawn\w*)",
    r"asyncio\.create_subprocess_\w+",
)
# Third-party library -> the only modules that may import it.
OWNERS = {
    "av": {"media"},
    "argostranslate": {"models", "translation"},
    "httpx": {"models", "translation"},
    "rich": {"cli"},
    "srt": {"srt_io"},
    "typer": {"cli"},
}
LAZY_IMPORTS = ("argostranslate",)
PURE_MODULES = ("languages", "srt_io", "text")
# Everything a pure module may import: no os, io, shutil, tempfile, socket, urllib, httpx, ...
PURE_IMPORTS = frozenset(
    {
        "codecs",
        "collections.abc",
        "dataclasses",
        "datetime",
        "enum",
        "functools",
        "itertools",
        "pathlib",
        "re",
        "srt",
        "local_srt_translator.errors",
        "typing",
        "unicodedata",
    }
)
# Names that open files or reach the network without an import; pathlib.Path itself is allowed for the paths passed in.
PURE_FORBIDDEN = (r"open", r"pathlib\.Path\.(cwd|home)")
CONSOLE_MODULE = "cli"
CONSOLE_APIS = (
    r"print",
    r"input",
    r"breakpoint",
    r"exit",
    r"quit",
    r"pprint",
    r"sys\.(exit|stdin|stdout|stderr|__stdin__|__stdout__|__stderr__)",
    r"os\._exit",
    r"typer\.(Exit|Abort|echo|secho|prompt|confirm)",
)


@dataclass(frozen=True, slots=True)
class Use:
    """A name the module imports or refers to.

    Attributes:
        name: The dotted name, with import aliases resolved, e.g. ``os.system`` for ``from os import system as run``.
        line: Where it appears.
        deferred: Whether it is only evaluated later: inside a function, or under ``if TYPE_CHECKING:``.
    """

    name: str
    line: int
    deferred: bool


@dataclass(slots=True)
class Uses(ast.NodeVisitor):
    """Collects the imports of a module and the dotted names it refers to.

    Attributes:
        imports: Each imported module (for ``from a import b``: ``a``).
        names: Each name referred to or imported, resolved through the import aliases.
    """

    imports: list[Use] = field(default_factory=list)
    names: list[Use] = field(default_factory=list)
    _aliases: dict[str, str] = field(default_factory=dict)
    _depth: int = 0

    @classmethod
    def of(cls, source: str) -> Self:
        """Collect the uses in a module's source code.

        Args:
            source: Python source code.

        Returns:
            The collected uses.
        """
        uses = cls()
        uses.visit(ast.parse(source))
        return uses

    def _add(self, uses: list[Use], name: str, node: ast.stmt | ast.expr) -> None:
        uses.append(Use(name, node.lineno, deferred=self._depth > 0))

    def _visit_function(self, node: ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda) -> None:
        self._depth += 1
        self.generic_visit(node)
        self._depth -= 1

    visit_FunctionDef = visit_AsyncFunctionDef = visit_Lambda = _visit_function  # noqa: N815  # ast.NodeVisitor API

    def visit_If(self, node: ast.If) -> None:
        """Count the body of ``if TYPE_CHECKING:`` as deferred: it never runs."""
        checking = isinstance(node.test, ast.Name) and node.test.id == "TYPE_CHECKING"
        self._depth += checking
        for statement in node.body:
            self.visit(statement)
        self._depth -= checking
        self.visit(node.test)
        for statement in node.orelse:
            self.visit(statement)

    def visit_Import(self, node: ast.Import) -> None:
        """Record ``import a.b [as c]``."""
        for alias in node.names:
            self._add(self.imports, alias.name, node)
            self._add(self.names, alias.name, node)
            if alias.asname:
                self._aliases[alias.asname] = alias.name
            else:
                top = alias.name.partition(".")[0]
                self._aliases[top] = top

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        """Record ``from a import b [as c]``; relative imports are recorded with their leading dots."""
        module = "." * node.level + (node.module or "")
        self._add(self.imports, module, node)
        for alias in node.names:
            name = module + alias.name if module.endswith(".") else f"{module}.{alias.name}"
            self._add(self.names, name, node)
            self._aliases[alias.asname or alias.name] = name

    def visit_Name(self, node: ast.Name) -> None:
        """Record a name, e.g. ``print``."""
        self._add(self.names, self._aliases.get(node.id, node.id), node)

    def visit_Attribute(self, node: ast.Attribute) -> None:
        """Record a dotted name, e.g. ``os.system``, as a whole."""
        parts = [node.attr]
        value = node.value
        while isinstance(value, ast.Attribute):
            parts.append(value.attr)
            value = value.value
        if isinstance(value, ast.Name):
            base = self._aliases.get(value.id, value.id)
            self._add(self.names, ".".join([base, *reversed(parts)]), node)
        else:
            self.generic_visit(node)


def _matches(name: str, patterns: tuple[str, ...]) -> bool:
    """Whether ``name``, or a dotted prefix of it, fully matches one of ``patterns``."""
    parts = name.split(".")
    prefixes = (".".join(parts[:end]) for end in range(1, len(parts) + 1))
    return any(re.fullmatch(pattern, prefix) for prefix in prefixes for pattern in patterns)


def _top(module: str) -> str:
    return module.partition(".")[0]


def violations(module: str, source: str) -> list[str]:
    """Return every architecture rule a module breaks.

    Args:
        module: The module name inside the package, e.g. ``cli``.
        source: Its source code.

    Returns:
        One message per violation, e.g. ``pipeline:12: starts a process: os.system``.
    """
    uses = Uses.of(source)
    found = [
        f"{module}:{use.line}: starts a process: {use.name}" for use in uses.names if _matches(use.name, PROCESS_APIS)
    ]
    for use in uses.imports:
        owners = OWNERS.get(_top(use.name))
        if owners is not None and module not in owners:
            found.append(f"{module}:{use.line}: imports {use.name}, which only {', '.join(sorted(owners))} may import")
        if _top(use.name) in LAZY_IMPORTS and not use.deferred:
            found.append(f"{module}:{use.line}: imports {use.name} at module level instead of inside a function")
    if module in PURE_MODULES:
        found += [
            f"{module}:{use.line}: pure module imports {use.name}"
            for use in uses.imports
            if use.name not in PURE_IMPORTS
        ]
        found += [
            f"{module}:{use.line}: pure module uses {use.name}"
            for use in uses.names
            if _matches(use.name, PURE_FORBIDDEN)
        ]
    if module != CONSOLE_MODULE:
        found += [
            f"{module}:{use.line}: only {CONSOLE_MODULE} may use {use.name}"
            for use in uses.names
            if _matches(use.name, CONSOLE_APIS)
        ]
    return found


def test_every_module_is_checked() -> None:
    """The rules below see the whole package."""
    assert {"cli", "media", "models", "pipeline", "srt_io", "text", "languages", "translation"} <= set(SOURCES)


@pytest.mark.parametrize("module", SOURCES)
def test_module_keeps_the_architecture_rules(module: str) -> None:
    """No module starts processes, crosses a module boundary, breaks purity, or prints outside ``cli``."""
    assert violations(module, SOURCES[module]) == []


@pytest.mark.parametrize(
    ("module", "source", "expected"),
    [
        ("pipeline", "import subprocess", "starts a process: subprocess"),
        ("pipeline", "from subprocess import run", "starts a process: subprocess.run"),
        ("pipeline", "import os\nos.system('ls')", "starts a process: os.system"),
        ("pipeline", "import os as o\no.execvp('ls', [])", "starts a process: os.execvp"),
        ("pipeline", "from os import posix_spawn as spawn", "starts a process: os.posix_spawn"),
        ("pipeline", "import os\nos.popen('ls')", "starts a process: os.popen"),
        ("pipeline", "import os\nos.spawnl(0, 'ls')", "starts a process: os.spawnl"),
        ("pipeline", "import asyncio\nasyncio.create_subprocess_exec('ls')", "asyncio.create_subprocess_exec"),
        ("pipeline", "from multiprocessing import Pool", "starts a process: multiprocessing.Pool"),
        ("pipeline", "import av", "imports av, which only media may import"),
        ("cli", "import httpx", "imports httpx, which only models, translation may import"),
        ("media", "from rich.console import Console", "imports rich.console, which only cli may import"),
        ("pipeline", "import typer", "imports typer, which only cli may import"),
        ("text", "import srt", "imports srt, which only srt_io may import"),
        ("models", "import argostranslate.package", "imports argostranslate.package at module level"),
        ("srt_io", "import os", "pure module imports os"),
        ("languages", "from urllib.request import urlopen", "pure module imports urllib.request"),
        ("text", "with open('x') as f: pass", "pure module uses open"),
        ("srt_io", "from pathlib import Path\nPath.home()", "pure module uses pathlib.Path.home"),
        ("pipeline", "print('done')", "only cli may use print"),
        ("media", "import sys\nsys.exit(1)", "only cli may use sys.exit"),
        ("models", "import sys\nsys.stderr.write('x')", "only cli may use sys.stderr.write"),
        ("translation", "from sys import exit as stop\nstop()", "only cli may use sys.exit"),
        ("pipeline", "import os\nos._exit(1)", "only cli may use os._exit"),
        ("pipeline", "import typer\nraise typer.Exit(1)", "only cli may use typer.Exit"),
    ],
)
def test_violations_are_found(module: str, source: str, expected: str) -> None:
    """Each rule catches the code it forbids, however the name is imported."""
    found = violations(module, source)

    assert any(expected in message for message in found), found


@pytest.mark.parametrize(
    ("module", "source"),
    [
        ("models", "def load():\n    import argostranslate.package"),
        ("media", "from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    from av.codec.context import CodecContext"),
        ("cli", "import typer\nprint('x')\nraise typer.Exit(1)"),
        ("pipeline", "import os, sys\nos.replace('a', 'b')\nsys.platform"),
        ("srt_io", "from pathlib import Path\ndef read(path: Path) -> bytes:\n    return path.read_bytes()"),
        ("pipeline", "def f(system):\n    return system()"),
    ],
)
def test_allowed_code_passes(module: str, source: str) -> None:
    """Lazy imports, type-checking imports, the console in ``cli``, and look-alike names are allowed."""
    assert violations(module, source) == []
