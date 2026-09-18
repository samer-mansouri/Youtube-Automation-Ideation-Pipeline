"""Tests for CLI interface and offline invocation."""

from __future__ import annotations

import os
import subprocess
import sys

import pytest

from app import __version__
from app.cli import main


def test_cli_version_flag(capsys: pytest.CaptureFixture[str]) -> None:
    """Verify --version returns application version and exits cleanly."""
    with pytest.raises(SystemExit) as exc_info:
        main(["--version"])
    assert exc_info.value.code == 0
    captured = capsys.readouterr()
    assert __version__ in captured.out


def test_cli_help_flag(capsys: pytest.CaptureFixture[str]) -> None:
    """Verify --help outputs usage text and exits cleanly."""
    with pytest.raises(SystemExit) as exc_info:
        main(["--help"])
    assert exc_info.value.code == 0
    captured = capsys.readouterr()
    assert "Future Science Shorts" in captured.out
    assert "health" in captured.out
    assert "demo" in captured.out
    assert "discover" in captured.out
    assert "shortlist" in captured.out
    assert "generate" in captured.out
    assert "validate" in captured.out


def test_cli_no_args_shows_help(capsys: pytest.CaptureFixture[str]) -> None:
    """Verify invoking with no arguments prints help and returns 0."""
    exit_code = main([])
    assert exit_code == 0
    captured = capsys.readouterr()
    assert "Future Science Shorts" in captured.out


def test_cli_subprocess_help_with_cleared_env() -> None:
    """Verify python -m app --help executes successfully with all API keys absent."""
    clean_env = os.environ.copy()
    for key in [
        "OPENAI_API_KEY",
        "YOUTUBE_API_KEY",
        "NASA_API_KEY",
        "TAVILY_API_KEY",
        "EXTRACTION_MODEL",
        "CREATIVE_MODEL",
    ]:
        clean_env.pop(key, None)

    result = subprocess.run(
        [sys.executable, "-m", "app", "--help"],
        capture_output=True,
        text=True,
        env=clean_env,
        check=False,
    )
    assert result.returncode == 0
    assert "Future Science Shorts" in result.stdout
    assert "Commands" in result.stdout


def test_cli_subprocess_version_with_cleared_env() -> None:
    """Verify python -m app --version executes successfully in subprocess."""
    clean_env = os.environ.copy()
    for key in ["OPENAI_API_KEY", "YOUTUBE_API_KEY", "NASA_API_KEY", "TAVILY_API_KEY"]:
        clean_env.pop(key, None)

    result = subprocess.run(
        [sys.executable, "-m", "app", "--version"],
        capture_output=True,
        text=True,
        env=clean_env,
        check=False,
    )
    assert result.returncode == 0
    assert __version__ in result.stdout
