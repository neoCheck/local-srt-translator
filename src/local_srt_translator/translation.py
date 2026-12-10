"""Translate texts locally with Argos Translate, or remotely with a LibreTranslate-compatible HTTP API.

Both translators implement :class:`Translator`. Neither starts a server: Argos runs in-process, and the remote service
is managed by someone else. A failed translation always raises
:class:`~local_srt_translator.errors.TranslationError`; it is never replaced by an empty string.
"""

import email.utils
import logging
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol
from urllib.parse import urlsplit

import httpx

from local_srt_translator.errors import ConfigError, TranslationError
from local_srt_translator.models import (
    ArgosLibrary,
    DownloadProgress,
    LanguagePair,
    ModelRoute,
    ensure_models,
    load_argos,
)

logger = logging.getLogger(__name__)

DEFAULT_READ_TIMEOUT = 60.0
CONNECT_TIMEOUT = 10.0
DEFAULT_RETRIES = 3
DEFAULT_BATCH_SIZE = 32
DEFAULT_MAX_CHARS = 2000

_BACKOFF_BASE = 1.0
_MAX_BACKOFF = 30.0
_MAX_RETRY_AFTER = 120.0
_TOO_MANY_REQUESTS = 429
_SERVER_ERROR = 500
_MAX_ERROR_DETAIL = 200


class Translator(Protocol):
    """Translates texts from one language to another."""

    def translate_batch(self, texts: Sequence[str]) -> list[str]:
        """Translate texts.

        Args:
            texts: The texts to translate.

        Returns:
            One translation per text, in the same order.

        Raises:
            TranslationError: If any text cannot be translated.
        """
        ...


def make_http_client(read_timeout: float = DEFAULT_READ_TIMEOUT) -> httpx.Client:
    """Create the HTTP client for model downloads and remote translation.

    Args:
        read_timeout: Seconds to wait for data; connecting times out after ``CONNECT_TIMEOUT`` seconds.

    Returns:
        A client with bounded timeouts; close it when done.
    """
    return httpx.Client(timeout=httpx.Timeout(read_timeout, connect=CONNECT_TIMEOUT))


def make_batches(texts: Sequence[str], *, batch_size: int, max_chars: int | None = None) -> list[list[str]]:
    """Split texts into consecutive batches.

    Each batch has at most ``batch_size`` texts and, if ``max_chars`` is given, at most ``max_chars`` characters in
    total, except that a single text longer than ``max_chars`` forms a batch on its own.

    Args:
        texts: The texts to split.
        batch_size: Maximum number of texts per batch.
        max_chars: Maximum number of characters per batch, or ``None`` for no limit.

    Returns:
        Non-empty batches that, concatenated, give ``texts``.

    Raises:
        ConfigError: If a limit is smaller than 1.
    """
    if batch_size < 1:
        msg = f"The batch size must be at least 1, not {batch_size}."
        raise ConfigError(msg)
    if max_chars is not None and max_chars < 1:
        msg = f"The maximum number of characters per request must be at least 1, not {max_chars}."
        raise ConfigError(msg)
    batches: list[list[str]] = []
    batch: list[str] = []
    chars = 0
    for text in texts:
        too_long = max_chars is not None and chars + len(text) > max_chars
        if batch and (len(batch) == batch_size or too_long):
            batches.append(batch)
            batch, chars = [], 0
        batch.append(text)
        chars += len(text)
    if batch:
        batches.append(batch)
    return batches


class ArgosTranslator:
    """Translates in-process with installed Argos Translate packages, one text at a time.

    argostranslate has no public batch API, so :meth:`translate_batch` loops over its single-text ``translate()``.
    When the route pivots through English, each text is translated by both packages in turn.

    Attributes:
        route: The packages used, in order.
    """

    def __init__(self, route: ModelRoute, library: ArgosLibrary) -> None:
        """Load the packages of ``route``.

        Args:
            route: Installed packages to translate with, as returned by ``ensure_models``.
            library: The installed argostranslate library.
        """
        self.route = route
        self._steps = [library.load_translation(hop) for hop in route.hops]

    def translate_batch(self, texts: Sequence[str]) -> list[str]:
        """Translate texts.

        Args:
            texts: The texts to translate.

        Returns:
            One translation per text, in the same order.
        """
        return [self._translate(text) for text in texts]

    def _translate(self, text: str) -> str:
        for step in self._steps:
            text = step(text)
        return text


def open_argos_translator(
    pair: LanguagePair,
    *,
    models_dir: Path,
    client: httpx.Client,
    progress: DownloadProgress | None = None,
    load_library: Callable[[Path], ArgosLibrary] = load_argos,
) -> ArgosTranslator:
    """Install what ``pair`` needs if missing, then create an :class:`ArgosTranslator`.

    Args:
        pair: The requested direction.
        models_dir: The model directory.
        client: HTTP client for downloads.
        progress: Receives download progress.
        load_library: Configures the environment and imports argostranslate.

    Returns:
        The translator; its ``route.pivot`` tells whether it pivots through English.
    """
    library = load_library(models_dir)
    route = ensure_models(pair, library=library, client=client, models_dir=models_dir, progress=progress)
    return ArgosTranslator(route, library)


@dataclass(frozen=True, slots=True)
class RemoteSettings:
    """How to reach a LibreTranslate-compatible service.

    Attributes:
        endpoint: Base URL of the service, e.g. ``http://localhost:5000``; requests go to ``<endpoint>/translate``.
        pair: The requested direction.
        api_key: Optional API key, sent in the JSON body. It is never logged or shown.
        batch_size: Maximum number of texts per request.
        max_chars: Maximum number of characters per request (a longer single text is sent alone).
        retries: How many times to retry a request after a transient failure.
    """

    endpoint: str
    pair: LanguagePair
    api_key: str | None = field(default=None, repr=False)
    batch_size: int = DEFAULT_BATCH_SIZE
    max_chars: int = DEFAULT_MAX_CHARS
    retries: int = DEFAULT_RETRIES

    def __post_init__(self) -> None:
        """Validate the settings.

        Raises:
            ConfigError: If the endpoint is not an HTTP(S) URL, both languages are the same, or a limit is out of range.
        """
        url = urlsplit(self.endpoint)
        if url.scheme not in {"http", "https"} or not url.netloc:
            msg = f"The endpoint must be an http:// or https:// URL, not {self.endpoint!r}."
            raise ConfigError(msg)
        if self.pair.source == self.pair.target:
            msg = f"The source and target languages are the same ({self.pair.source})."
            raise ConfigError(msg)
        if self.retries < 0:
            msg = f"The number of retries cannot be negative ({self.retries})."
            raise ConfigError(msg)
        make_batches([], batch_size=self.batch_size, max_chars=self.max_chars)


def _utc_now() -> datetime:
    return datetime.now(UTC)


class LibreTranslateHttpTranslator:
    """Translates with a LibreTranslate-compatible ``POST /translate`` API.

    Texts are sent in batches bounded by ``batch_size`` and ``max_chars``. HTTP 429, 5xx, timeouts and connection
    errors are retried with exponential backoff, honouring ``Retry-After``; other errors fail immediately.
    """

    def __init__(
        self,
        settings: RemoteSettings,
        *,
        client: httpx.Client,
        sleep: Callable[[float], None] = time.sleep,
        now: Callable[[], datetime] = _utc_now,
    ) -> None:
        """Create the translator.

        Args:
            settings: The service and request limits.
            client: HTTP client, with bounded timeouts (see :func:`make_http_client`).
            sleep: Waits between retries.
            now: Current time, to interpret a ``Retry-After`` date.
        """
        self._settings = settings
        self._url = f"{settings.endpoint.rstrip('/')}/translate"
        self._client = client
        self._sleep = sleep
        self._now = now

    def translate_batch(self, texts: Sequence[str]) -> list[str]:
        """Translate texts, in as many requests as the limits require.

        Args:
            texts: The texts to translate.

        Returns:
            One translation per text, in the same order.
        """
        settings = self._settings
        translations: list[str] = []
        for batch in make_batches(texts, batch_size=settings.batch_size, max_chars=settings.max_chars):
            translations.extend(self._translate(batch))
        return translations

    def _translate(self, batch: list[str]) -> list[str]:
        settings = self._settings
        payload: dict[str, object] = {
            "q": batch,
            "source": settings.pair.source,
            "target": settings.pair.target,
            "format": "text",
        }
        if settings.api_key:
            payload["api_key"] = settings.api_key
        attempt = 1
        while True:
            outcome = self._post(payload)
            if isinstance(outcome, httpx.Response) and not _is_transient(outcome.status_code):
                return self._parse(outcome, len(batch))
            if attempt > settings.retries:
                raise TranslationError(self._failure_message(outcome, attempt))
            delay = self._retry_delay(outcome, attempt)
            logger.debug("%s; retry %d of %d in %.1f s", self._describe(outcome), attempt, settings.retries, delay)
            self._sleep(delay)
            attempt += 1

    def _post(self, payload: dict[str, object]) -> httpx.Response | httpx.TransportError:
        try:
            return self._client.post(self._url, json=payload)
        except httpx.TransportError as exc:
            return exc
        except httpx.RequestError as exc:
            msg = f"The request to {self._url} failed: {exc}"
            raise TranslationError(msg) from exc

    def _parse(self, response: httpx.Response, expected: int) -> list[str]:
        if response.is_error:
            raise TranslationError(self._describe(response))
        try:
            data = response.json()
        except ValueError as exc:
            msg = f"{self._url} returned a response that is not JSON (HTTP {response.status_code})."
            raise TranslationError(msg) from exc
        translated = data.get("translatedText") if isinstance(data, dict) else None
        if not isinstance(translated, list):
            msg = f"{self._url} returned an unexpected response: no list of translations in 'translatedText'."
            raise TranslationError(msg)
        texts = [text for text in translated if isinstance(text, str)]
        if len(texts) != len(translated):
            msg = f"{self._url} returned an unexpected response: 'translatedText' contains values that are not text."
            raise TranslationError(msg)
        if len(texts) != expected:
            msg = f"{self._url} returned {len(texts)} translations for {expected} texts."
            raise TranslationError(msg)
        return texts

    def _describe(self, outcome: httpx.Response | httpx.TransportError) -> str:
        if isinstance(outcome, httpx.TimeoutException):
            return f"{self._url} did not answer in time ({type(outcome).__name__})"
        if isinstance(outcome, httpx.TransportError):
            return f"Could not connect to {self._url}: {outcome}"
        return f"{self._url} returned HTTP {outcome.status_code}{_error_detail(outcome)}"

    def _failure_message(self, outcome: httpx.Response | httpx.TransportError, attempts: int) -> str:
        message = f"{self._describe(outcome)} ({attempts} attempt{'s' if attempts > 1 else ''})."
        if isinstance(outcome, httpx.TimeoutException):
            message += " Increase --timeout or check the server."
        return message

    def _retry_delay(self, outcome: httpx.Response | httpx.TransportError, attempt: int) -> float:
        if isinstance(outcome, httpx.Response):
            retry_after = parse_retry_after(outcome.headers.get("Retry-After"), self._now())
            if retry_after is not None:
                return min(retry_after, _MAX_RETRY_AFTER)
        return min(_BACKOFF_BASE * 2.0 ** (attempt - 1), _MAX_BACKOFF)


def parse_retry_after(value: str | None, now: datetime) -> float | None:
    """Read an HTTP ``Retry-After`` header.

    Args:
        value: The header value: a number of seconds or an HTTP date, or ``None`` if absent.
        now: The current time, for a date.

    Returns:
        Seconds to wait (0 for a date in the past), or ``None`` if the header is absent or invalid.
    """
    if value is None:
        return None
    value = value.strip()
    if value.isdigit():
        return float(value)
    try:
        when = email.utils.parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    return max((when - now).total_seconds(), 0.0)


def _is_transient(status_code: int) -> bool:
    return status_code == _TOO_MANY_REQUESTS or status_code >= _SERVER_ERROR


def _error_detail(response: httpx.Response) -> str:
    try:
        data = response.json()
    except ValueError:
        detail = response.text.strip()
    else:
        error = data.get("error") if isinstance(data, dict) else None
        detail = error if isinstance(error, str) else response.text.strip()
    if len(detail) > _MAX_ERROR_DETAIL:
        detail = f"{detail[:_MAX_ERROR_DETAIL]}..."
    return f": {detail}" if detail else ""
