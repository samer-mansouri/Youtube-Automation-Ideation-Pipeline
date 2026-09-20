"""Focused regression tests for non-Boolean validation layer statuses.

Covers the 10 mandatory conditions:
1. Incomplete diagnostic package receives BLOCKED/FAIL dependent layers.
2. Stored factual failure remains FAIL after export.
3. Missing hooks produces BLOCKED claim references.
4. Missing payload produces BLOCKED topic and cross-file checks.
5. Empty claim collection cannot pass vacuously.
6. Legacy package without SemanticAuditStatus receives LEGACY_UNVERIFIED.
7. Deterministic checks remain reportable for legacy package.
8. Complete current-schema package passes all applicable layers.
9. CLI text and validation.json agree on layer statuses.
10. Overall production readiness (is_valid) is False when any layer is FAIL/BLOCKED/LEGACY_UNVERIFIED.
"""

from __future__ import annotations

import argparse
import io
import json
from pathlib import Path
from unittest.mock import patch

from app.cli import handle_validate
from app.export.exporter import (
    export_failure_diagnostics,
    export_production_package,
    validate_exported_package,
)
from app.models.candidate import Candidate
from app.models.diagnostics import (
    PackageValidationStatus,
    ValidationIssue,
    ValidationLayerStatus,
    ValidationSeverity,
)
from app.workflow.orchestrator import WorkflowResult, WorkflowStatus

pytest_plugins = ["tests.test_exporter"]


def test_1_incomplete_diagnostic_package_receives_blocked_and_fail_layers(
    tmp_path: Path,
    sample_candidate: Candidate,
) -> None:
    """1. Incomplete diagnostic package receives BLOCKED/FAIL dependent layers."""
    issue = ValidationIssue(
        code="ERR_FACTUAL_AUDIT_FINDING",
        field_path="narration",
        severity=ValidationSeverity.ERROR,
        message="Novel scientific assertions unsupported by research evidence were detected.",
        repair_hint="Ground all script claims in verified research packet.",
    )
    result = WorkflowResult(
        status=WorkflowStatus.NEEDS_REVIEW,
        project_id="proj_diag_test_001",
        candidate=sample_candidate,
        validation_issues=[issue],
        failure_reason="Claim audit issues remained unresolved after 2 rewrites.",
        rewrite_count=2,
    )
    diag_dir = export_failure_diagnostics(result, tmp_path)

    is_valid, issues, layers = validate_exported_package(diag_dir, return_layers=True)
    assert is_valid is False
    assert layers["overall_status"] == PackageValidationStatus.NEEDS_REVIEW.value
    assert layers["package_files"]["status"] == ValidationLayerStatus.FAIL.value
    assert layers["schemas"]["status"] == ValidationLayerStatus.BLOCKED.value
    assert layers["cross_file_checks"]["status"] == ValidationLayerStatus.BLOCKED.value
    assert layers["topic_consistency"]["status"] == ValidationLayerStatus.BLOCKED.value
    assert layers["claim_references"]["status"] == ValidationLayerStatus.BLOCKED.value
    assert layers["factual_audit"]["status"] == ValidationLayerStatus.FAIL.value
    assert layers["editorial_assessment"]["status"] == ValidationLayerStatus.NOT_APPLICABLE.value


def test_2_stored_factual_failure_remains_fail_after_export(
    tmp_path: Path,
    sample_candidate: Candidate,
) -> None:
    """2. Stored factual failure remains FAIL after export."""
    issue = ValidationIssue(
        code="ERR_UNSUPPORTED_ASSERTION",
        field_path="narration",
        severity=ValidationSeverity.ERROR,
        message="Unsupported claim detected in narration.",
    )
    result = WorkflowResult(
        status=WorkflowStatus.FAILED,
        project_id="proj_fail_audit_002",
        candidate=sample_candidate,
        validation_issues=[issue],
        failure_reason="Factual claim audit rejected assertions.",
        rewrite_count=1,
    )
    diag_dir = export_failure_diagnostics(result, tmp_path)

    is_valid, issues, layers = validate_exported_package(diag_dir, return_layers=True)
    assert is_valid is False
    assert layers["factual_audit"]["status"] == ValidationLayerStatus.FAIL.value
    assert any("ERR_UNSUPPORTED_ASSERTION" in iss for iss in layers["factual_audit"]["issues"])


def test_3_missing_hooks_produces_blocked_claim_references(
    tmp_path: Path,
    sample_ready_workflow_result: WorkflowResult,
) -> None:
    """3. Missing hooks produces BLOCKED claim references."""
    pkg_dir = export_production_package(sample_ready_workflow_result, tmp_path)
    (pkg_dir / "hooks.json").unlink()

    is_valid, issues, layers = validate_exported_package(pkg_dir, return_layers=True)
    assert is_valid is False
    assert layers["claim_references"]["status"] == ValidationLayerStatus.BLOCKED.value
    assert layers["package_files"]["status"] == ValidationLayerStatus.FAIL.value


def test_4_missing_payload_produces_blocked_topic_and_cross_file_checks(
    tmp_path: Path,
    sample_ready_workflow_result: WorkflowResult,
) -> None:
    """4. Missing payload produces BLOCKED topic and cross-file checks."""
    pkg_dir = export_production_package(sample_ready_workflow_result, tmp_path)
    (pkg_dir / "payload.json").unlink()

    is_valid, issues, layers = validate_exported_package(pkg_dir, return_layers=True)
    assert is_valid is False
    assert layers["topic_consistency"]["status"] == ValidationLayerStatus.BLOCKED.value
    assert layers["cross_file_checks"]["status"] == ValidationLayerStatus.BLOCKED.value


def test_5_empty_claim_collection_cannot_pass_vacuously(
    tmp_path: Path,
    sample_ready_workflow_result: WorkflowResult,
) -> None:
    """5. Empty claim collection cannot pass vacuously."""
    pkg_dir = export_production_package(sample_ready_workflow_result, tmp_path)

    # Empty the claim_ledger in research.json
    res_path = pkg_dir / "research.json"
    res_data = json.loads(res_path.read_text(encoding="utf-8"))
    res_data["claim_ledger"] = []
    res_path.write_text(json.dumps(res_data, indent=2), encoding="utf-8")

    is_valid, issues, layers = validate_exported_package(pkg_dir, return_layers=True)
    assert is_valid is False
    assert layers["claim_references"]["status"] == ValidationLayerStatus.FAIL.value
    assert layers["evidence_excerpts"]["status"] == ValidationLayerStatus.FAIL.value
    assert any("empty claim collection" in i.lower() for i in layers["claim_references"]["issues"])


def test_6_legacy_package_without_semantic_audit_status_receives_legacy_unverified(
    tmp_path: Path,
    sample_ready_workflow_result: WorkflowResult,
) -> None:
    """6. Legacy package without SemanticAuditStatus receives LEGACY_UNVERIFIED."""
    pkg_dir = export_production_package(sample_ready_workflow_result, tmp_path)

    # Strip factual_audit_status from validation.json to simulate legacy export
    val_path = pkg_dir / "validation.json"
    val_data = json.loads(val_path.read_text(encoding="utf-8"))
    val_data.pop("factual_audit_status", None)
    val_path.write_text(json.dumps(val_data, indent=2), encoding="utf-8")

    is_valid, issues, layers = validate_exported_package(pkg_dir, return_layers=True)
    assert is_valid is False
    assert (
        layers["overall_status"]
        == PackageValidationStatus.STRUCTURALLY_VALID_REQUIRES_REAUDIT.value
    )
    assert layers["factual_audit"]["status"] == ValidationLayerStatus.LEGACY_UNVERIFIED.value


def test_7_deterministic_checks_remain_reportable_for_legacy_package(
    tmp_path: Path,
    sample_ready_workflow_result: WorkflowResult,
) -> None:
    """7. Deterministic checks remain reportable for legacy package."""
    pkg_dir = export_production_package(sample_ready_workflow_result, tmp_path)

    # Strip factual_audit_status from validation.json
    val_path = pkg_dir / "validation.json"
    val_data = json.loads(val_path.read_text(encoding="utf-8"))
    val_data.pop("factual_audit_status", None)
    val_path.write_text(json.dumps(val_data, indent=2), encoding="utf-8")

    is_valid, issues, layers = validate_exported_package(pkg_dir, return_layers=True)
    assert is_valid is False
    # All other 8 layers should remain reportable and passing
    assert layers["package_files"]["status"] == ValidationLayerStatus.PASS.value
    assert layers["schemas"]["status"] == ValidationLayerStatus.PASS.value
    assert layers["cross_file_checks"]["status"] == ValidationLayerStatus.PASS.value
    assert layers["topic_consistency"]["status"] == ValidationLayerStatus.PASS.value
    assert layers["claim_references"]["status"] == ValidationLayerStatus.PASS.value
    assert layers["evidence_excerpts"]["status"] == ValidationLayerStatus.PASS.value
    assert layers["editorial_assessment"]["status"] == ValidationLayerStatus.PASS.value
    assert layers["human_review"]["status"] == ValidationLayerStatus.REQUIRED.value


def test_8_complete_current_schema_package_passes_all_applicable_layers(
    tmp_path: Path,
    sample_ready_workflow_result: WorkflowResult,
) -> None:
    """8. Complete current-schema package passes all applicable layers."""
    pkg_dir = export_production_package(sample_ready_workflow_result, tmp_path)

    is_valid, issues, layers = validate_exported_package(pkg_dir, return_layers=True)
    assert is_valid is True
    assert len(issues) == 0
    assert layers["overall_status"] == PackageValidationStatus.MACHINE_VALID_READY_FOR_REVIEW.value
    assert layers["package_files"]["status"] == ValidationLayerStatus.PASS.value
    assert layers["schemas"]["status"] == ValidationLayerStatus.PASS.value
    assert layers["cross_file_checks"]["status"] == ValidationLayerStatus.PASS.value
    assert layers["topic_consistency"]["status"] == ValidationLayerStatus.PASS.value
    assert layers["claim_references"]["status"] == ValidationLayerStatus.PASS.value
    assert layers["evidence_excerpts"]["status"] == ValidationLayerStatus.PASS.value
    assert layers["factual_audit"]["status"] == ValidationLayerStatus.PASS.value
    assert layers["editorial_assessment"]["status"] == ValidationLayerStatus.PASS.value
    assert layers["human_review"]["status"] == ValidationLayerStatus.REQUIRED.value


def test_9_cli_text_and_validation_json_agree_on_layer_statuses(
    tmp_path: Path,
    sample_ready_workflow_result: WorkflowResult,
) -> None:
    """9. CLI text and validation.json agree on layer statuses."""
    pkg_dir = export_production_package(sample_ready_workflow_result, tmp_path)

    # Call CLI validate in text mode
    buf_text = io.StringIO()
    with patch("sys.stdout", buf_text):
        args_text = argparse.Namespace(path=str(pkg_dir), json=False)
        code_text = handle_validate(args_text)
    assert code_text == 0
    output_str = buf_text.getvalue()

    # Call CLI validate in JSON mode
    buf_json = io.StringIO()
    with patch("sys.stdout", buf_json):
        args_json = argparse.Namespace(path=str(pkg_dir), json=True)
        code_json = handle_validate(args_json)
    assert code_json == 0
    report_json = json.loads(buf_json.getvalue())

    assert "STATUS: MACHINE_VALID_READY_FOR_REVIEW" in output_str
    assert report_json["overall_status"] == "MACHINE_VALID_READY_FOR_REVIEW"
    assert report_json["is_valid"] is True

    for layer_name in [
        "package_files",
        "schemas",
        "cross_file_checks",
        "topic_consistency",
        "claim_references",
        "evidence_excerpts",
        "factual_audit",
    ]:
        assert report_json["layers"][layer_name]["status"] == "PASS"


def test_10_overall_production_readiness_is_false_when_any_layer_not_valid(
    tmp_path: Path,
    sample_ready_workflow_result: WorkflowResult,
) -> None:
    """10. Overall production readiness (is_valid) is False when any layer is FAIL/BLOCKED/LEGACY_UNVERIFIED."""
    # Test FAIL condition
    pkg_dir_fail = export_production_package(sample_ready_workflow_result, tmp_path / "pkg_fail")
    (pkg_dir_fail / "payload.json").write_text("{corrupted_json", encoding="utf-8")
    is_valid, _, layers = validate_exported_package(pkg_dir_fail, return_layers=True)
    assert is_valid is False
    assert layers["schemas"]["status"] == ValidationLayerStatus.FAIL.value

    # Test BLOCKED condition
    pkg_dir_blocked = export_production_package(
        sample_ready_workflow_result, tmp_path / "pkg_blocked"
    )
    (pkg_dir_blocked / "payload.json").unlink()
    is_valid, _, layers = validate_exported_package(pkg_dir_blocked, return_layers=True)
    assert is_valid is False
    assert layers["cross_file_checks"]["status"] == ValidationLayerStatus.BLOCKED.value

    # Test LEGACY_UNVERIFIED condition
    pkg_dir_legacy = export_production_package(
        sample_ready_workflow_result, tmp_path / "pkg_legacy"
    )
    val_path = pkg_dir_legacy / "validation.json"
    val_data = json.loads(val_path.read_text(encoding="utf-8"))
    val_data.pop("factual_audit_status", None)
    val_path.write_text(json.dumps(val_data, indent=2), encoding="utf-8")
    is_valid, _, layers = validate_exported_package(pkg_dir_legacy, return_layers=True)
    assert is_valid is False
    assert layers["factual_audit"]["status"] == ValidationLayerStatus.LEGACY_UNVERIFIED.value
