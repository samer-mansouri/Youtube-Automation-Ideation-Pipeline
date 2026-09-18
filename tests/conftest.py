"""Pytest configuration and global fixtures.

Enforces offline testing by default: outbound network access via socket is blocked
unless a test is explicitly marked with `@pytest.mark.live`.
"""

from __future__ import annotations

import socket
from collections.abc import Generator

import pytest


class NetworkBlockedError(RuntimeError):
    """Raised when an offline test attempts to initiate outbound network access."""

    pass


@pytest.fixture(autouse=True)
def block_network_by_default(
    request: pytest.FixtureRequest,
    monkeypatch: pytest.MonkeyPatch,
) -> Generator[None, None, None]:
    """Block socket connections by default for all test cases.

    Tests that legitimately test external APIs must be marked with:
        @pytest.mark.live
    """
    if request.node.get_closest_marker("live") is not None:
        yield
        return

    def guarded_connect(self: socket.socket, *args: object, **kwargs: object) -> None:
        raise NetworkBlockedError(
            "Outbound network access is blocked in tests by default. "
            "Decorate test with @pytest.mark.live to allow live calls."
        )

    monkeypatch.setattr(socket.socket, "connect", guarded_connect)
    yield
