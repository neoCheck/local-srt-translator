"""Tests for the audit-hook recorder used to check that no process or connection is started."""

import sys

from tests.audit import process_and_network_events


def test_records_only_process_and_network_events_inside_the_block() -> None:
    """Process and network events are recorded inside the block; other events and later ones are not."""
    with process_and_network_events() as events:
        sys.audit("subprocess.Popen", "ls", ["ls"], None, None)
        sys.audit("socket.connect", None, ("192.0.2.1", 80))
        sys.audit("open", "file.txt", "r", 0)
    sys.audit("os.system", b"ls")

    assert events == ["subprocess.Popen", "socket.connect"]
