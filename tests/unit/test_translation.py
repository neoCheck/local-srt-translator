"""Tests for the translators and batching."""

import json
import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from pathlib import Path

import httpx
import pytest
from hypothesis import given
from hypothesis import strategies as st

from local_srt_translator.errors import ConfigError, TranslationError
from local_srt_translator.models import LanguagePair, ModelRoute
from local_srt_translator.translation import (
    CONNECT_TIMEOUT,
    DEFAULT_BATCH_SIZE,
    DEFAULT_MAX_CHARS,
    DEFAULT_READ_TIMEOUT,
    DEFAULT_RETRIES,
    ArgosTranslator,
    LibreTranslateHttpTranslator,
    RemoteSettings,
    Translator,
    make_batches,
    make_http_client,
    open_argos_translator,
    parse_retry_after,
)
from tests.unit.argos_fakes import FakeLibrary

EN_FR = LanguagePair("en", "fr")
DE_EN = LanguagePair("de", "en")
DE_FR = LanguagePair("de", "fr")
ENDPOINT = "https://translate.test/api/"
TRANSLATE_URL = "https://translate.test/api/translate"
API_KEY = "s3cret-key"
NOW = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)

type Handler = Callable[[httpx.Request], httpx.Response]


# Batching


def test_make_batches_respects_the_batch_size() -> None:
    """Texts are split into consecutive batches of at most ``batch_size``, the last one partial."""
    assert make_batches(["a", "b", "c", "d", "e"], batch_size=2) == [["a", "b"], ["c", "d"], ["e"]]


def test_make_batches_respects_max_chars() -> None:
    """A batch never exceeds ``max_chars`` characters in total."""
    assert make_batches(["aaa", "bb", "c", "dddd"], batch_size=10, max_chars=5) == [["aaa", "bb"], ["c", "dddd"]]


def test_make_batches_sends_an_oversized_text_alone() -> None:
    """A single text longer than ``max_chars`` forms its own batch instead of failing."""
    assert make_batches(["a", "x" * 10, "b"], batch_size=10, max_chars=5) == [["a"], ["x" * 10], ["b"]]


def test_make_batches_of_nothing() -> None:
    """No texts, no batches."""
    assert make_batches([], batch_size=3, max_chars=10) == []


@pytest.mark.parametrize(("batch_size", "max_chars"), [(0, None), (1, 0), (-1, 10)])
def test_make_batches_rejects_invalid_limits(batch_size: int, max_chars: int | None) -> None:
    """Limits below 1 are configuration errors."""
    with pytest.raises(ConfigError, match="at least 1"):
        make_batches(["a"], batch_size=batch_size, max_chars=max_chars)


@given(
    texts=st.lists(st.text(max_size=30), max_size=40),
    batch_size=st.integers(min_value=1, max_value=10),
    max_chars=st.one_of(st.none(), st.integers(min_value=1, max_value=60)),
)
def test_make_batches_properties(texts: list[str], batch_size: int, max_chars: int | None) -> None:
    """Batches keep every text in order and stay within both limits, except for a lone oversized text."""
    batches = make_batches(texts, batch_size=batch_size, max_chars=max_chars)

    assert [text for batch in batches for text in batch] == texts
    for batch in batches:
        assert 1 <= len(batch) <= batch_size
        if max_chars is not None and len(batch) > 1:
            assert sum(map(len, batch)) <= max_chars


# Argos


def test_argos_translator_translates_each_text(tmp_path: Path) -> None:
    """Each text goes through the installed package, in order."""
    translator: Translator = ArgosTranslator(ModelRoute((EN_FR,)), FakeLibrary({EN_FR}, sbd_dir=tmp_path))

    assert translator.translate_batch(["Hello", "", "Bye"]) == ["fr(Hello)", "fr()", "fr(Bye)"]


def test_argos_translator_chains_a_pivot(tmp_path: Path) -> None:
    """When pivoting, each text is translated into English, then into the target language."""
    route = ModelRoute((DE_EN, LanguagePair("en", "fr")))
    translator = ArgosTranslator(route, FakeLibrary({DE_EN, EN_FR}, sbd_dir=tmp_path))

    assert translator.translate_batch(["Hallo"]) == ["fr(en(Hallo))"]
    assert translator.route is route


def test_open_argos_translator_installs_then_loads(tmp_path: Path) -> None:
    """The library is loaded for the models dir, the models are checked, and the route is exposed."""
    library = FakeLibrary({DE_EN, EN_FR}, sbd_dir=tmp_path)
    for language in ("de", "en"):
        (tmp_path / f"{language}.onnx").write_bytes(b"model")
    loaded: list[Path] = []

    def load_library(models_dir: Path) -> FakeLibrary:
        loaded.append(models_dir)
        return library

    with httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(500))) as client:
        translator = open_argos_translator(DE_FR, models_dir=tmp_path, client=client, load_library=load_library)

    assert loaded == [tmp_path]
    assert translator.route.pivot == "en"
    assert translator.translate_batch(["Hallo"]) == ["fr(en(Hallo))"]


# HTTP client and settings


def test_http_client_has_bounded_timeouts() -> None:
    """Remote requests never wait forever: connect and read timeouts are set."""
    with make_http_client() as client:
        assert client.timeout == httpx.Timeout(DEFAULT_READ_TIMEOUT, connect=CONNECT_TIMEOUT)
    with make_http_client(5) as client:
        assert client.timeout.read == 5  # noqa: PLR2004  # the value just passed
        assert client.timeout.connect == CONNECT_TIMEOUT


@pytest.mark.parametrize("endpoint", ["localhost:5000", "ftp://translate.test", "https://", "", "/translate"])
def test_remote_settings_reject_non_http_endpoints(endpoint: str) -> None:
    """The endpoint must be an absolute HTTP(S) URL."""
    with pytest.raises(ConfigError, match="must be an http:// or https:// URL"):
        RemoteSettings(endpoint, EN_FR)


@pytest.mark.parametrize(
    ("retries", "batch_size", "max_chars", "message"),
    [(-1, 1, 1, "cannot be negative"), (0, 0, 1, "at least 1"), (0, 1, 0, "at least 1")],
)
def test_remote_settings_reject_invalid_limits(retries: int, batch_size: int, max_chars: int, message: str) -> None:
    """Negative retries and limits below 1 are configuration errors."""
    with pytest.raises(ConfigError, match=message):
        RemoteSettings(ENDPOINT, EN_FR, retries=retries, batch_size=batch_size, max_chars=max_chars)


def test_remote_settings_reject_the_same_language() -> None:
    """Translating into the source language is a configuration error, as in local mode."""
    with pytest.raises(ConfigError, match=r"The source and target languages are the same \(fr\)\."):
        RemoteSettings(ENDPOINT, LanguagePair("fr", "fr"))


def test_remote_settings_hide_the_api_key() -> None:
    """The API key does not appear in the settings' representation (e.g. in tracebacks or logs)."""
    assert API_KEY not in repr(RemoteSettings(ENDPOINT, EN_FR, api_key=API_KEY))


# LibreTranslate HTTP translator


class FakeService:
    """A LibreTranslate-compatible service: answers each request with the next queued response."""

    def __init__(self, *responses: httpx.Response | Exception | None) -> None:
        """Queue responses; ``None`` means a normal translation that upper-cases each text."""
        self.responses = list(responses)
        self.requests: list[httpx.Request] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        """Answer one request."""
        self.requests.append(request)
        response = self.responses.pop(0) if self.responses else None
        if isinstance(response, Exception):
            raise response
        if response is None:
            texts = json.loads(request.content)["q"]
            return httpx.Response(200, json={"translatedText": [text.upper() for text in texts]})
        return response

    def payloads(self) -> list[dict[str, object]]:
        """The JSON bodies sent so far."""
        return [json.loads(request.content) for request in self.requests]


class Sleeps:
    """Records requested sleeps instead of waiting."""

    def __init__(self) -> None:
        """Start with no sleeps."""
        self.delays: list[float] = []

    def __call__(self, delay: float) -> None:
        """Record a sleep."""
        self.delays.append(delay)


def remote(  # noqa: PLR0913  # mirrors the RemoteSettings fields
    service: FakeService,
    sleeps: Sleeps | None = None,
    *,
    endpoint: str = ENDPOINT,
    api_key: str | None = None,
    batch_size: int = DEFAULT_BATCH_SIZE,
    max_chars: int = DEFAULT_MAX_CHARS,
    retries: int = DEFAULT_RETRIES,
) -> LibreTranslateHttpTranslator:
    """A remote translator talking to ``service``."""
    settings = RemoteSettings(
        endpoint, EN_FR, api_key=api_key, batch_size=batch_size, max_chars=max_chars, retries=retries
    )
    client = httpx.Client(transport=httpx.MockTransport(service.handle))
    return LibreTranslateHttpTranslator(settings, client=client, sleep=sleeps or Sleeps(), now=lambda: NOW)


def test_remote_sends_texts_as_a_list() -> None:
    """Texts go in one ``POST <endpoint>/translate`` with the pair, plain-text format and API key."""
    service = FakeService()
    translator: Translator = remote(service, api_key=API_KEY)

    assert translator.translate_batch(["hello", "bye"]) == ["HELLO", "BYE"]

    assert [str(request.url) for request in service.requests] == [TRANSLATE_URL]
    assert service.payloads() == [
        {"q": ["hello", "bye"], "source": "en", "target": "fr", "format": "text", "api_key": API_KEY}
    ]


def test_remote_omits_a_missing_api_key() -> None:
    """Without an API key, the body has no ``api_key`` field."""
    service = FakeService()

    remote(service, endpoint="http://localhost:5000").translate_batch(["hi"])

    assert str(service.requests[0].url) == "http://localhost:5000/translate"
    assert "api_key" not in service.payloads()[0]


def test_remote_splits_requests_by_both_limits() -> None:
    """Requests are bounded by the batch size and by the character limit."""
    service = FakeService()
    texts = ["aa", "bb", "cc", "dddddd", "e"]

    result = remote(service, batch_size=2, max_chars=5).translate_batch(texts)

    assert result == [text.upper() for text in texts]
    assert [payload["q"] for payload in service.payloads()] == [["aa", "bb"], ["cc"], ["dddddd"], ["e"]]


def test_remote_sends_nothing_for_no_texts() -> None:
    """An empty batch needs no request."""
    service = FakeService()

    assert remote(service).translate_batch([]) == []
    assert service.requests == []


@pytest.mark.parametrize(
    ("response", "message"),
    [
        (httpx.Response(400, json={"error": "Invalid request: missing q"}), "HTTP 400: Invalid request: missing q"),
        (httpx.Response(403, json={"error": "Invalid API key"}), "HTTP 403: Invalid API key"),
        (httpx.Response(404, text="Not Found"), "HTTP 404: Not Found"),
        (httpx.Response(413, json=["unexpected"]), r"HTTP 413: \[\"unexpected\"\]"),
        (httpx.Response(400, text=""), r"returned HTTP 400$"),
        (httpx.Response(400, text="x" * 500), r"HTTP 400: x{200}\.\.\.$"),
    ],
)
def test_remote_client_errors_fail_immediately(response: httpx.Response, message: str) -> None:
    """4xx responses other than 429 are not retried, and the server's explanation is shown."""
    service = FakeService(response)
    sleeps = Sleeps()

    with pytest.raises(TranslationError, match=message):
        remote(service, sleeps).translate_batch(["hello"])

    assert len(service.requests) == 1
    assert sleeps.delays == []


def test_remote_retries_server_errors_with_exponential_backoff() -> None:
    """5xx responses are retried with doubling delays; the last error is reported with the attempt count."""
    service = FakeService(*(httpx.Response(503, text="Service Unavailable") for _ in range(4)))
    sleeps = Sleeps()

    with pytest.raises(TranslationError, match=r"HTTP 503: Service Unavailable \(4 attempts\)"):
        remote(service, sleeps).translate_batch(["hello"])

    assert sleeps.delays == [1.0, 2.0, 4.0]


def test_remote_recovers_after_transient_errors() -> None:
    """A request that succeeds on retry returns its translations."""
    service = FakeService(httpx.Response(502), httpx.Response(500), None)
    sleeps = Sleeps()

    assert remote(service, sleeps).translate_batch(["hello"]) == ["HELLO"]
    assert sleeps.delays == [1.0, 2.0]


def test_remote_backoff_is_capped() -> None:
    """Backoff delays stop growing at 30 seconds."""
    service = FakeService(*(httpx.Response(500) for _ in range(7)), None)
    sleeps = Sleeps()

    remote(service, sleeps, retries=7).translate_batch(["hello"])

    assert sleeps.delays == [1.0, 2.0, 4.0, 8.0, 16.0, 30.0, 30.0]


@pytest.mark.parametrize(
    ("retry_after", "delay"),
    [
        ("7", 7.0),
        ("0", 0.0),
        ("100000", 120.0),
        (format_datetime(NOW + timedelta(seconds=42), usegmt=True), 42.0),
        ("soon", 1.0),
    ],
)
def test_remote_honours_retry_after(retry_after: str, delay: float) -> None:
    """HTTP 429 waits as long as ``Retry-After`` says (capped at 2 minutes), else uses the backoff."""
    service = FakeService(httpx.Response(429, headers={"Retry-After": retry_after}), None)
    sleeps = Sleeps()

    assert remote(service, sleeps).translate_batch(["hello"]) == ["HELLO"]
    assert sleeps.delays == [delay]


def test_remote_without_retries_fails_on_the_first_transient_error() -> None:
    """With ``retries=0``, a single attempt is made."""
    service = FakeService(httpx.Response(429))

    with pytest.raises(TranslationError, match=r"HTTP 429 \(1 attempt\)\.$"):
        remote(service, retries=0).translate_batch(["hello"])


def test_remote_retries_timeouts_and_suggests_a_longer_timeout() -> None:
    """Timeouts are retried; the final error suggests ``--timeout``."""
    service = FakeService(*(httpx.ReadTimeout("timed out") for _ in range(2)))
    sleeps = Sleeps()

    with pytest.raises(TranslationError, match=r"did not answer in time \(ReadTimeout\) \(2 attempts\)\. Increase"):
        remote(service, sleeps, retries=1).translate_batch(["hello"])

    assert sleeps.delays == [1.0]


def test_remote_retries_connection_errors() -> None:
    """Connection errors are retried, then reported with the endpoint."""
    service = FakeService(httpx.ConnectError("Connection refused"), httpx.ConnectError("Connection refused"))

    with pytest.raises(TranslationError, match=f"Could not connect to {TRANSLATE_URL}: Connection refused"):
        remote(service, retries=1).translate_batch(["hello"])


def test_remote_recovers_after_a_connection_error() -> None:
    """A transient connection error followed by success is invisible to the caller."""
    service = FakeService(httpx.ConnectError("Connection reset"), None)

    assert remote(service).translate_batch(["hello"]) == ["HELLO"]


def test_remote_does_not_retry_other_request_errors() -> None:
    """Request errors that are not transport problems fail immediately."""
    service = FakeService(httpx.DecodingError("bad gzip"))

    with pytest.raises(TranslationError, match=r"request to .* failed: bad gzip"):
        remote(service).translate_batch(["hello"])

    assert len(service.requests) == 1


@pytest.mark.parametrize(
    ("response", "message"),
    [
        (httpx.Response(200, text="<html>"), r"not JSON \(HTTP 200\)"),
        (httpx.Response(200, json={"translatedText": "one string"}), "no list of translations"),
        (httpx.Response(200, json=["HELLO"]), "no list of translations"),
        (httpx.Response(200, json={"translatedText": ["HELLO", None]}), "values that are not text"),
        (httpx.Response(200, json={"translatedText": ["HELLO"]}), "returned 1 translations for 2 texts"),
    ],
)
def test_remote_rejects_malformed_responses(response: httpx.Response, message: str) -> None:
    """Unexpected payloads are errors, never silently empty translations."""
    with pytest.raises(TranslationError, match=message):
        remote(FakeService(response)).translate_batch(["hello", "bye"])


def test_remote_never_reveals_the_api_key(caplog: pytest.LogCaptureFixture) -> None:
    """The API key appears neither in error messages nor in debug logs."""
    caplog.set_level(logging.DEBUG)
    service = FakeService(httpx.Response(503), httpx.Response(401, json={"error": "Unauthorized"}))

    with pytest.raises(TranslationError) as excinfo:
        remote(service, api_key=API_KEY).translate_batch(["hello"])

    assert service.payloads()[0]["api_key"] == API_KEY
    assert API_KEY not in str(excinfo.value)
    assert API_KEY not in caplog.text
    assert "retry 1 of 3" in caplog.text


def test_remote_uses_the_real_clock_by_default() -> None:
    """Without an injected clock, a ``Retry-After`` date in the past means retrying at once."""
    service = FakeService(httpx.Response(503, headers={"Retry-After": "Sat, 01 Jan 2000 00:00:00 GMT"}), None)
    sleeps = Sleeps()
    client = httpx.Client(transport=httpx.MockTransport(service.handle))

    LibreTranslateHttpTranslator(RemoteSettings(ENDPOINT, EN_FR), client=client, sleep=sleeps).translate_batch(["a"])

    assert sleeps.delays == [0.0]


# Retry-After


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (None, None),
        (" 12 ", 12.0),
        ("-5", None),
        ("1.5", None),
        ("not a date", None),
        (format_datetime(NOW - timedelta(minutes=1), usegmt=True), 0.0),
        ("Sat, 05 Dec 2026 12:00:30 -0000", 30.0),
    ],
)
def test_parse_retry_after(value: str | None, expected: float | None) -> None:
    """Seconds and HTTP dates are understood; past dates mean now; anything else is ignored."""
    assert parse_retry_after(value, NOW) == expected
