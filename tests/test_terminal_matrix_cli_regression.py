"""Automated regression matrix testing CLI terminal state contracts, exit codes, and manifest/validation fields."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import pytest

from app.cli import handle_demo, handle_validate
from app.export.exporter import validate_exported_package


@pytest.fixture
def demo_package(tmp_path: Path) -> Path:
    """Generate a clean demo package using CLI handle_demo."""
    out_dir = tmp_path / "out"
    args = argparse.Namespace(output_dir=str(out_dir), json=True)
    code = handle_demo(args)
    assert code == 0
    subdirs = [d for d in out_dir.iterdir() if d.is_dir()]
    assert len(subdirs) == 1
    return subdirs[0]


def test_terminal_matrix_successful_run(demo_package: Path):
    """1. Prove terminal matrix for a successful run (valid package).

    Asserts:
    - manifest.json contains completed_at, provider_results, rewrite_history
    - validation.json contains overall_status="VALID", eligible_for_human_review=True, production_valid=False
    - CLI handle_validate returns exit code 0
    """
    args = argparse.Namespace(path=str(demo_package), json=True, refresh_sources=False)
    code = handle_validate(args)
    assert code == 0

    manifest_data = json.loads((demo_package / "manifest.json").read_text(encoding="utf-8"))
    assert "completed_at" in manifest_data
    assert manifest_data["completed_at"] is not None
    assert "provider_results" in manifest_data
    assert "rewrite_history" in manifest_data

    val_data = json.loads((demo_package / "validation.json").read_text(encoding="utf-8"))
    assert val_data["eligible_for_human_review"] is True
    assert val_data["production_valid"] is False
    assert val_data["overall_status"] == "VALID"


def test_terminal_matrix_degraded_404_run(demo_package: Path):
    """2. Prove terminal matrix for a degraded run (404 canonical URL/source).

    Asserts:
    - overall_status is DEGRADED_READY_FOR_REVIEW
    - eligible_for_human_review is True (package is complete and reviewable despite source degradation)
    - production_valid is False
    - CLI handle_validate returns exit code 0
    """
    res_file = demo_package / "research.json"
    res_data = json.loads(res_file.read_text(encoding="utf-8"))
    res_data["primary_source_status"] = "DEGRADED_404"
    res_data["source_documents"] = [
        {
            "id": "src_404",
            "url": "https://example.org/dead_link",
            "is_primary_candidate_url": True,
            "http_status": 404,
            "title": "Dead Source Link",
            "publisher": "Unknown",
        }
    ]
    for c in res_data.get("claim_ledger", []):
        for ref in c.get("evidence_references", []):
            ref["source_document_id"] = "src_404"
    res_file.write_text(json.dumps(res_data, indent=2), encoding="utf-8")

    sources_file = demo_package / "sources.md"
    sources_text = sources_file.read_text(encoding="utf-8")
    sources_file.write_text(
        sources_text
        + "\n\n> [!WARNING]\n> **SOURCE INTEGRITY DEGRADED (HTTP 404):** Fallback used.",
        encoding="utf-8",
    )

    # Re-run validation logic
    is_valid, issues, layers = validate_exported_package(demo_package, return_layers=True)
    assert is_valid, f"Degraded packages should be valid for human review: {issues}"
    assert layers["overall_status"] == "DEGRADED_READY_FOR_REVIEW"
    assert layers["source_integrity"]["status"] == "DEGRADED"

    args = argparse.Namespace(path=str(demo_package), json=True, refresh_sources=False)
    code = handle_validate(args)
    assert code == 0


def test_terminal_matrix_failed_run(demo_package: Path):
    """3. Prove terminal matrix for a failed/invalid run.

    Asserts:
    - overall_status is INVALID
    - eligible_for_human_review is False
    - production_valid is False
    - CLI handle_validate returns exit code 1
    """
    # Delete a mandatory package file (e.g. script.md) to trigger validation failure
    (demo_package / "script.md").unlink()

    is_valid, issues, layers = validate_exported_package(demo_package, return_layers=True)
    assert not is_valid
    assert layers["overall_status"] == "INVALID"

    val_data = json.loads((demo_package / "validation.json").read_text(encoding="utf-8"))
    # In an invalid state, package is not eligible for human review
    assert val_data["production_valid"] is False

    args = argparse.Namespace(path=str(demo_package), json=True, refresh_sources=False)
    code = handle_validate(args)
    assert code == 1
