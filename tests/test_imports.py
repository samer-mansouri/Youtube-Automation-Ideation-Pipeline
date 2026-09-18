"""Tests ensuring all required app packages and modules are cleanly importable."""

from __future__ import annotations

import importlib

import pytest


@pytest.mark.parametrize(
    "module_name",
    [
        "app",
        "app.__main__",
        "app.cli",
        "app.config",
        "app.models",
        "app.providers",
        "app.discovery",
        "app.research",
        "app.generation",
        "app.validation",
        "app.storage",
    ],
)
def test_package_modules_importable(module_name: str) -> None:
    """Verify that every package module can be imported without side effects or errors."""
    mod = importlib.import_module(module_name)
    assert mod is not None


def test_version_attribute() -> None:
    """Verify package version is defined and formatted as semantic version."""
    import app

    assert hasattr(app, "__version__")
    parts = app.__version__.split(".")
    assert len(parts) >= 2
    for part in parts:
        assert part.isdigit()
