"""Tests that the package declares every Python package it needs, so installing it is enough to run it."""

import ast
import re
import sys
from importlib import metadata
from pathlib import Path

import local_srt_translator

PACKAGE_DIR = Path(local_srt_translator.__file__).parent
DISTRIBUTION = "local-srt-translator"


def _normalize(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _imported_modules() -> set[str]:
    """Top-level names of the third-party modules imported anywhere in the package, including lazy imports."""
    modules: set[str] = set()
    for path in PACKAGE_DIR.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                modules.update(alias.name.partition(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                modules.add(node.module.partition(".")[0])
    return {module for module in modules if module not in sys.stdlib_module_names and module != "local_srt_translator"}


def _declared_dependencies() -> set[str]:
    requirements = metadata.requires(DISTRIBUTION) or []
    names = (re.match(r"[A-Za-z0-9._-]+", requirement) for requirement in requirements if "extra ==" not in requirement)
    return {_normalize(name.group()) for name in names if name}


def test_every_imported_package_is_a_declared_dependency() -> None:
    """Each third-party module imported by ``src/`` comes from a dependency declared in ``pyproject.toml``."""
    distributions = metadata.packages_distributions()
    declared = _declared_dependencies()
    imported = _imported_modules()

    undeclared = {
        module
        for module in imported
        if not any(_normalize(name) in declared for name in distributions.get(module, [module]))
    }

    assert {"argostranslate", "av", "httpx", "platformdirs", "rich", "srt", "typer"} <= imported
    assert undeclared == set()


def test_the_translation_stack_is_a_required_dependency() -> None:
    """Local translation needs no extra: argostranslate and torch are installed with the package."""
    assert {"argostranslate", "torch"} <= _declared_dependencies()
