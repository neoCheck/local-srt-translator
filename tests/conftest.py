"""Shared pytest configuration and fixtures."""

import os
from pathlib import Path

import pytest
from hypothesis import settings

# Deterministic property tests in CI (GitHub Actions sets CI=true); random exploration locally.
settings.register_profile("ci", derandomize=True, database=None)
if os.environ.get("CI"):
    settings.load_profile("ci")

FIXTURES_DIR = Path(__file__).parent / "fixtures"


@pytest.fixture
def fixtures_dir() -> Path:
    """Directory of the committed media fixtures (see ``tests/fixtures/README.md``)."""
    return FIXTURES_DIR
