"""Record, with a Python audit hook, whether code starts processes or opens network connections."""

import sys
from collections.abc import Iterator
from contextlib import contextmanager

AUDITED_EVENTS = frozenset(
    {
        "os.exec",
        "os.fork",
        "os.posix_spawn",
        "os.spawn",
        "os.startfile",
        "os.system",
        "socket.connect",
        "socket.getaddrinfo",
        "subprocess.Popen",
    }
)
_log: list[str] | None = None


def _audit(event: str, _args: tuple[object, ...]) -> None:
    if _log is not None and event in AUDITED_EVENTS:
        _log.append(event)


# An audit hook cannot be removed, so it is added once and records only inside process_and_network_events().
sys.addaudithook(_audit)


@contextmanager
def process_and_network_events() -> Iterator[list[str]]:
    """Record the process and network audit events raised in the body.

    Yields:
        The events, e.g. ``subprocess.Popen`` or ``socket.connect``, filled in as they happen.
    """
    global _log  # noqa: PLW0603  # the audit hook cannot be removed, so it reads a module-level switch
    events: list[str] = []
    _log = events
    try:
        yield events
    finally:
        _log = None
