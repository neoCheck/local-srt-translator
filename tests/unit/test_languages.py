"""Tests for ISO 639 language tag matching."""

import pytest

from local_srt_translator.languages import languages_match, normalize_language

# Every language whose ISO 639-2 bibliographic and terminology codes differ: (639-1, B, T).
BIBLIOGRAPHIC_AND_TERMINOLOGY = [
    ("sq", "alb", "sqi"),
    ("hy", "arm", "hye"),
    ("eu", "baq", "eus"),
    ("my", "bur", "mya"),
    ("zh", "chi", "zho"),
    ("cs", "cze", "ces"),
    ("nl", "dut", "nld"),
    ("fr", "fre", "fra"),
    ("ka", "geo", "kat"),
    ("de", "ger", "deu"),
    ("el", "gre", "ell"),
    ("is", "ice", "isl"),
    ("mk", "mac", "mkd"),
    ("mi", "mao", "mri"),
    ("ms", "may", "msa"),
    ("fa", "per", "fas"),
    ("ro", "rum", "ron"),
    ("sk", "slo", "slk"),
    ("bo", "tib", "bod"),
    ("cy", "wel", "cym"),
]


@pytest.mark.parametrize(
    ("tag", "expected"),
    [
        ("eng", "eng"),
        ("FR", "fr"),
        (" fre ", "fre"),
        ("en-US", "en"),
        ("pt_BR", "pt"),
        (None, None),
        ("", None),
        ("   ", None),
        ("und", None),
        ("UND", None),
        ("mul", None),
        ("mis", None),
        ("zxx", None),
    ],
)
def test_normalize_language(tag: str | None, expected: str | None) -> None:
    """Tags are reduced to their lowercase primary subtag; unspecified tags become ``None``."""
    assert normalize_language(tag) == expected


@pytest.mark.parametrize(("two", "bibliographic", "terminology"), BIBLIOGRAPHIC_AND_TERMINOLOGY)
def test_iso_639_codes_are_equivalent(two: str, bibliographic: str, terminology: str) -> None:
    """The ISO 639-1 code and both ISO 639-2 codes of a language all match each other."""
    codes = (two, bibliographic, terminology)
    for tag in codes:
        for language in codes:
            assert languages_match(tag, language)


@pytest.mark.parametrize(
    ("tag", "language"),
    [
        ("eng", "en"),
        ("en", "eng"),
        ("ENG", "en"),
        ("en-GB", "en"),
        ("jpn", "ja"),
        ("fil", "fil"),
    ],
)
def test_languages_match(tag: str, language: str) -> None:
    """Tags match across code forms, case, and region subtags."""
    assert languages_match(tag, language)


@pytest.mark.parametrize(
    ("tag", "language"),
    [
        ("fre", "en"),
        ("eng", "fr"),
        (None, "en"),
        ("und", "en"),
        ("", "en"),
        ("eng", ""),
        ("fil", "tl"),
    ],
)
def test_languages_do_not_match(tag: str | None, language: str) -> None:
    """Different, missing, or unspecified languages never match."""
    assert not languages_match(tag, language)
