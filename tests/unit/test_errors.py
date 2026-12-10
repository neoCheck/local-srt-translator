"""Tests for the exception hierarchy."""

import pytest

from local_srt_translator import errors


@pytest.mark.parametrize(
    ("error", "parent"),
    [
        (errors.SrtTranslatorError, Exception),
        (errors.ConfigError, errors.SrtTranslatorError),
        (errors.InputError, errors.SrtTranslatorError),
        (errors.MediaError, errors.InputError),
        (errors.UnsupportedCodecError, errors.MediaError),
        (errors.NoSuitableStreamError, errors.MediaError),
        (errors.ModelError, errors.SrtTranslatorError),
        (errors.TranslationError, errors.SrtTranslatorError),
        (errors.OutputError, errors.SrtTranslatorError),
        (errors.OutputClashError, errors.OutputError),
        (errors.OutputLockedError, errors.OutputError),
    ],
)
def test_error_hierarchy(error: type[Exception], parent: type[Exception]) -> None:
    """Each error derives from its documented parent."""
    assert issubclass(error, parent)


def test_errors_keep_their_message() -> None:
    """The message passed to an error is its string form."""
    assert str(errors.OutputLockedError("output is in use")) == "output is in use"
