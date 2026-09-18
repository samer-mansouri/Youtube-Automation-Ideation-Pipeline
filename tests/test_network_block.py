"""Tests verifying network blocking fixture behavior."""

from __future__ import annotations

import socket

import pytest


def test_network_access_blocked_by_default() -> None:
    """Verify socket.connect raises NetworkBlockedError when test is not marked live."""
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    with pytest.raises(RuntimeError, match="Outbound network access is blocked"):
        s.connect(("1.1.1.1", 80))


@pytest.mark.live
def test_network_access_allowed_when_marked_live() -> None:
    """Verify that socket.connect is not replaced by the blocking mock in live tests."""
    # Under @pytest.mark.live, the guard should not raise network blocked error.
    # Note: we do not actually need to connect to an external server; we only verify
    # that the monkeypatch did not replace socket.connect with the guard that raises NetworkBlockedError.
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.connect(("127.0.0.1", 65534))  # Port unlikely to be open
    except RuntimeError as exc:
        if "Outbound network access is blocked" in str(exc):
            pytest.fail("Network blocked error was raised even though test was marked live")
    except OSError:
        # Expected connection failure from closed port, proving socket was unblocked
        pass
    finally:
        s.close()
