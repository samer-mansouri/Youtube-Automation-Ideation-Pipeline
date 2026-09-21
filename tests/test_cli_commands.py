"""Tests for CLI subcommands: health, demo, discover, shortlist, generate, validate.

Ensures offline safety, secret redaction, argument validation, and contract compliance.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from app.cli import main
from app.config import reset_settings
from app.export.exporter import REQUIRED_PACKAGE_FILES

# =============================================================================
# 1. Health Command Tests
# =============================================================================


def test_cli_health_offline_default(capsys: pytest.CaptureFixture[str]) -> None:
    """Verify python -m app health defaults to offline diagnostics without paid/network calls."""
    exit_code = main(["health"])
    assert exit_code == 0
    captured = capsys.readouterr()
    assert "Health Check" in captured.out
    assert "Database:" in captured.out
    assert "OFFLINE_DEFAULT" in captured.out


def test_cli_health_json_format(capsys: pytest.CaptureFixture[str]) -> None:
    """Verify python -m app health --json outputs valid parseable JSON."""
    exit_code = main(["health", "--json"])
    assert exit_code == 0
    captured = capsys.readouterr()
    data = json.loads(captured.out)
    assert data["status"] in ("ok", "degraded")
    assert "app_version" in data
    assert "checks" in data
    assert "database" in data["checks"]
    assert data["checks"]["database"]["wal_mode"] is True
    assert data["checks"]["filesystem"]["directories_ready"] is True


def test_cli_health_redacts_keys_in_subprocess() -> None:
    """Verify health command never prints secret API keys in terminal output."""
    test_key = "sk-proj-SUPER_SECRET_VALUE_DO_NOT_LEAK_1234567890"
    env = os.environ.copy()
    env["OPENAI_API_KEY"] = test_key

    result = subprocess.run(
        [sys.executable, "-m", "app", "health"],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    assert result.returncode == 0
    assert test_key not in result.stdout
    assert test_key not in result.stderr
    assert "SUPER_SECRET" not in result.stdout


def test_cli_health_live_invalid_provider(capsys: pytest.CaptureFixture[str]) -> None:
    """Verify --live with unknown provider rejects with error and non-zero exit."""
    with pytest.raises(SystemExit) as exc_info:
        main(["health", "--live", "--provider", "invalid_prov"])
    assert exc_info.value.code != 0
    captured = capsys.readouterr()
    assert "invalid choice" in captured.err or "invalid_prov" in captured.err


# =============================================================================
# 2. Demo Command Tests
# =============================================================================


def test_cli_demo_offline_execution(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Verify demo executes 100% offline, exports all 10 files, and validates them."""
    demo_output_dir = tmp_path / "demo_output"

    exit_code = main(["demo", "--output-dir", str(demo_output_dir)])
    assert exit_code == 0
    captured = capsys.readouterr()
    assert "Offline Demo Run" in captured.out
    assert "Package Valid:    YES" in captured.out

    # Find demo output directory
    demo_dirs = list(demo_output_dir.glob("demo_proj_*"))
    assert len(demo_dirs) >= 1
    demo_dir = demo_dirs[0]

    for fname in REQUIRED_PACKAGE_FILES:
        fpath = demo_dir / fname
        assert fpath.exists(), f"Demo package missing {fname}"
        assert fpath.stat().st_size > 0, f"Demo package file {fname} is empty"


# =============================================================================
# 3. Shortlist Command Tests
# =============================================================================


def test_cli_shortlist_missing_snapshot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Verify shortlist fails gracefully when no prior discovery runs have occurred."""
    empty_db = f"sqlite:///{tmp_path}/empty_ideation.db"
    monkeypatch.setenv("DATABASE_URL", empty_db)
    reset_settings()

    exit_code = main(["shortlist"])
    assert exit_code == 1
    captured = capsys.readouterr()
    assert "No shortlist snapshot found" in captured.err


# =============================================================================
# 4. Generate Command Tests (Argument Validation & Bounds)
# =============================================================================


def test_cli_generate_requires_selector(capsys: pytest.CaptureFixture[str]) -> None:
    """Verify generate rejects when neither --rank nor --candidate-id is provided."""
    with pytest.raises(SystemExit) as exc_info:
        main(["generate"])
    assert exc_info.value.code != 0


def test_cli_generate_mutually_exclusive_selectors(capsys: pytest.CaptureFixture[str]) -> None:
    """Verify generate rejects when both --rank and --candidate-id are provided."""
    with pytest.raises(SystemExit) as exc_info:
        main(["generate", "--rank", "1", "--candidate-id", "cand_123"])
    assert exc_info.value.code == 2
    captured = capsys.readouterr()
    assert "not allowed with argument" in captured.err or "mutually exclusive" in captured.err


@pytest.mark.parametrize("invalid_rank", [0, -1])
def test_cli_generate_rank_non_positive(
    invalid_rank: int, capsys: pytest.CaptureFixture[str]
) -> None:
    """Verify generate rejects non-positive rank integers immediately."""
    exit_code = main(["generate", "--rank", str(invalid_rank)])
    assert exit_code == 1
    captured = capsys.readouterr()
    assert "Rank must be a positive integer" in captured.err


def test_cli_generate_rank_out_of_range_with_shortlist(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Verify generate rejects rank values exceeding available shortlist size."""
    db_url = f"sqlite:///{tmp_path}/discover_rank.db"
    monkeypatch.setenv("DATABASE_URL", db_url)
    reset_settings()

    # 1. Populate shortlist using offline fixtures
    assert main(["discover", "--fixtures", "--no-enrich"]) == 0
    capsys.readouterr()

    # 2. Query out of bounds rank
    exit_code = main(["generate", "--rank", "6"])
    assert exit_code == 1
    captured = capsys.readouterr()
    assert "out of range" in captured.err


def test_cli_generate_candidate_not_found(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Verify generate reports clear error when specified candidate ID does not exist."""
    db_url = f"sqlite:///{tmp_path}/empty_gen.db"
    monkeypatch.setenv("DATABASE_URL", db_url)
    reset_settings()

    exit_code = main(["generate", "--candidate-id", "cand_nonexistent_999"])
    assert exit_code == 1
    captured = capsys.readouterr()
    assert "not found" in captured.err


# =============================================================================
# 5. Validate Command Tests
# =============================================================================


def test_cli_validate_nonexistent_directory(capsys: pytest.CaptureFixture[str]) -> None:
    """Verify validate reports error on nonexistent target directory."""
    exit_code = main(["validate", "nonexistent_dir_path_xyz"])
    assert exit_code == 1
    captured = capsys.readouterr()
    combined = captured.out + captured.err
    assert "INVALID" in combined
    assert "not a directory" in combined or "does not exist" in combined


def test_cli_validate_demo_package(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Verify validate command successfully validates a complete production package."""
    demo_output_dir = tmp_path / "valid_demo_output"

    # 1. Run demo to create valid package
    assert main(["demo", "--output-dir", str(demo_output_dir)]) == 0
    demo_dirs = list(demo_output_dir.glob("demo_proj_*"))
    assert len(demo_dirs) >= 1
    demo_dir = demo_dirs[0]
    capsys.readouterr()  # Flush demo logs

    # 2. Run validate CLI on the package
    exit_code = main(["validate", str(demo_dir)])
    assert exit_code == 0
    captured = capsys.readouterr()
    assert "STATUS: MACHINE_VALID_READY_FOR_REVIEW" in captured.out
    assert "requires_human_review=True enforced" in captured.out

    # 3. Corrupt package by deleting one required file and re-validate
    (demo_dir / "script.md").unlink()
    exit_code_corrupt = main(["validate", str(demo_dir)])
    assert exit_code_corrupt == 1
    captured_corrupt = capsys.readouterr()
    assert "STATUS: INVALID" in (captured_corrupt.out + captured_corrupt.err)


def test_subprocess_cli_commands_terminology_and_non_approval(tmp_path: Path) -> None:
    """Subprocess assertions proving STATUS: MACHINE_VALID_READY_FOR_REVIEW and Production approved: NO appear in demo, validate, and generate."""
    import os
    import subprocess
    import sys

    demo_out = tmp_path / "subproc_demo_out"
    gen_out = tmp_path / "subproc_gen_out"
    db_file = tmp_path / "subproc.db"

    env = os.environ.copy()
    env["DATABASE_URL"] = f"sqlite:///{db_file.as_posix()}"

    # 1. Subprocess run demo
    demo_res = subprocess.run(
        [sys.executable, "-m", "app", "demo", "--output-dir", str(demo_out)],
        capture_output=True,
        text=True,
        env=env,
        check=True,
    )
    assert "STATUS: MACHINE_VALID_READY_FOR_REVIEW" in demo_res.stdout
    assert "Production approved: NO" in demo_res.stdout

    pkg_dirs = list(demo_out.glob("demo_proj_*"))
    assert len(pkg_dirs) >= 1
    pkg_dir = pkg_dirs[0]

    # 2. Subprocess run validate
    val_res = subprocess.run(
        [sys.executable, "-m", "app", "validate", str(pkg_dir)],
        capture_output=True,
        text=True,
        env=env,
        check=True,
    )
    assert "STATUS: MACHINE_VALID_READY_FOR_REVIEW" in val_res.stdout
    assert "Production approved: NO" in val_res.stdout

    # 3. Populate subproc.db with a candidate and shortlist snapshot aligned with FixtureLLMProvider for generate
    db_conn_code = (
        "from app.storage.db import DatabaseManager; "
        "from app.models.candidate import Candidate; "
        "from app.storage.repository import CandidateRepository, ShortlistRepository; "
        "from pydantic import HttpUrl; "
        "from datetime import datetime, UTC; "
        f"db = DatabaseManager(r'{db_file}'); "
        "db.initialize(); "
        "cand = Candidate(id='cand_demo_gliese_subproc', provider='rss', source='nature', canonical_url=HttpUrl('https://example.org/gliese_subproc'), title='Atmospheric Water Vapor Detected on Scorched Super-Earth Gliese 486 b', summary='JWST reveals exoplanet atmosphere.', category='space', published_at=datetime.now(UTC), status='shortlisted', preliminary_score=99.0, enriched_score=99.0); "
        "session = db._session_factory(); "
        "repo = CandidateRepository(session); "
        "repo.upsert_candidate(cand); "
        "sl_repo = ShortlistRepository(session); "
        "sl_repo.save_snapshot(['cand_demo_gliese_subproc'], {}); "
        "session.commit(); "
        "session.close()"
    )
    subprocess.run(
        [sys.executable, "-c", db_conn_code],
        capture_output=True,
        text=True,
        env=env,
        check=True,
    )

    # Subprocess run generate
    gen_res = subprocess.run(
        [sys.executable, "-m", "app", "generate", "--rank", "1", "--output-dir", str(gen_out)],
        capture_output=True,
        text=True,
        env=env,
        check=True,
    )
    assert "STATUS: MACHINE_VALID_READY_FOR_REVIEW" in gen_res.stdout
    assert "Production approved: NO" in gen_res.stdout
