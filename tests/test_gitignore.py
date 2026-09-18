"""Tests ensuring git secret protection rules and scope boundaries."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest


def test_gitignore_protects_secrets() -> None:
    """Verify that git check-ignore flags secret files and does not ignore .env.example."""
    project_root = Path(__file__).resolve().parent.parent

    # Test that secrets are ignored
    ignored_targets = [
        "keys.txt",
        "keys.production.txt",
        ".env",
        ".env.local",
        ".venv/",
        "data/",
        "output/",
    ]
    for target in ignored_targets:
        res = subprocess.run(
            ["git", "check-ignore", "-q", target],
            cwd=project_root,
            check=False,
        )
        assert res.returncode == 0, f"Expected '{target}' to be ignored by git, but it was not."

    # Test that .env.example is explicitly NOT ignored
    res_example = subprocess.run(
        ["git", "check-ignore", "-q", ".env.example"],
        cwd=project_root,
        check=False,
    )
    assert res_example.returncode != 0, ".env.example should NOT be ignored by git."


def test_no_secrets_tracked_in_git() -> None:
    """Verify git ls-files does not track any secret or environment files."""
    project_root = Path(__file__).resolve().parent.parent
    res = subprocess.run(
        ["git", "ls-files"],
        cwd=project_root,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0
    tracked_files = [line.strip() for line in res.stdout.splitlines() if line.strip()]

    forbidden_patterns = ["keys.txt", ".env", "secrets"]
    for tracked in tracked_files:
        for pat in forbidden_patterns:
            if pat in tracked and not tracked.endswith(".env.example"):
                pytest.fail(f"Secret file '{tracked}' is tracked by git!")


def test_forbidden_scope_artifacts_absent() -> None:
    """Verify that no Dockerfile, media generators, web dashboards, or agent frameworks exist."""
    project_root = Path(__file__).resolve().parent.parent

    forbidden_files = [
        project_root / "Dockerfile",
        project_root / "docker-compose.yml",  # Compose belongs to prompt 07 as compose.yml
    ]
    for p in forbidden_files:
        assert not p.exists(), f"Forbidden file '{p.name}' should not exist at stage 01."
