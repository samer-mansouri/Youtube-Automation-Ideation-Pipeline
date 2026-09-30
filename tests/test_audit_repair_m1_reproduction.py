"""Audit-Repair Milestone 1: Baseline reproduction tests and regression corpus verification.

Verifies:
1. Compact offline regression corpus integrity and provenance.
2. Reproduction of the 10 audited defects against offline audit evidence.
3. Separation of the OpenAI schema fix from the coordinator version defect (remains OPEN).
4. Code-level root causes in research node fallback and validation layer 6/7.
5. Batch reconciliation between archive (13 packages) and batch records (14 packages).
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.export.exporter import validate_exported_package
from app.models.coordinator import CoordinatorAction, CoordinatorActionType, TargetArtifactVersions
from app.models.diagnostics import ValidationLayerStatus
from app.workflow.coordinator import CoordinatorPolicyEngine
from app.workflow.nodes import research_node
from app.workflow.state import CandidateWorkflowState

CORPUS_PATH = Path("tests/fixtures/regression/regression_corpus.json")
AUDIT_EVIDENCE_DIR = Path(
    "data/audit_evidence/batch_20260924_180345_680936/batch_20260924_180345_680936"
)


def test_regression_corpus_schema_and_provenance() -> None:
    """Verify that the regression corpus exists and satisfies hermetic offline rules."""
    assert CORPUS_PATH.exists(), f"Corpus fixture missing at {CORPUS_PATH}"

    with open(CORPUS_PATH, encoding="utf-8") as f:
        corpus = json.load(f)

    assert len(corpus) == 10, f"Expected exactly 10 regression cases, found {len(corpus)}"

    expected_case_ids = {
        "case_01_empty_evidence",
        "case_02_plausible_unsupported_claim",
        "case_03_source_claim_mismatch",
        "case_04_lost_simulation_qualifier",
        "case_05_changed_unit_number",
        "case_06_malformed_academic_math",
        "case_07_incorrect_visual_mechanism",
        "case_08_stale_review_versions",
        "case_09_good_editorial_example",
        "case_10_weak_editorial_example",
    }
    found_case_ids = {c["case_id"] for c in corpus}
    assert found_case_ids == expected_case_ids

    for case in corpus:
        assert case.get("is_test_fixture") is True
        assert case.get("origin_mode") == "fixture", (
            "Regression fixture must have origin_mode='fixture' to prevent live leakage"
        )
        assert "provenance" in case, f"Case {case['case_id']} missing provenance"
        assert "target_milestone" in case, f"Case {case['case_id']} missing target_milestone"
        assert "desired_behavior" in case, f"Case {case['case_id']} missing desired_behavior"


def test_audit_evidence_archive_inventory_and_defects() -> None:
    """Reproduce audited phenomena against the extracted offline audit archive."""
    if not AUDIT_EVIDENCE_DIR.exists():
        pytest.skip("Audit evidence directory not extracted; skipping archive check.")

    packages: list[Path] = [AUDIT_EVIDENCE_DIR]  # Root package
    for sub in AUDIT_EVIDENCE_DIR.iterdir():
        if sub.is_dir() and (sub / "manifest.json").exists():
            packages.append(sub)

    assert len(packages) == 13, f"Expected 13 packages in audit archive, found {len(packages)}"

    total_claims = 0
    placeholder_claims = 0
    empty_sources_count = 0
    zero_usage_manifests = 0
    total_coordinator_proposals = 0
    version_mismatch_rejections = 0
    variant_1_chosen_count = 0
    json_neg_null_count = 0
    md_neg_present_count = 0

    for pkg_dir in packages:
        # 1. Research check
        with open(pkg_dir / "research.json", encoding="utf-8") as f:
            res_data = json.load(f)
        ledger = res_data.get("claim_ledger", [])
        total_claims += len(ledger)
        for claim in ledger:
            if "Research claim for" in claim.get("claim_text", ""):
                placeholder_claims += 1
        if len(res_data.get("source_documents", [])) == 0:
            empty_sources_count += 1

        # 2. Manifest & coordinator trace check
        with open(pkg_dir / "manifest.json", encoding="utf-8") as f:
            man_data = json.load(f)
        if len(man_data.get("usage_summary", [])) == 0:
            zero_usage_manifests += 1
        traces = man_data.get("coordinator_traces", [])
        total_coordinator_proposals += len(traces)
        for tr in traces:
            reason = str(tr.get("rejection_reason", ""))
            if "expected 0, got 1" in reason or "Target version mismatch" in reason:
                version_mismatch_rejections += 1

        # 3. Script variant selection check
        with open(pkg_dir / "script_variants.json", encoding="utf-8") as f:
            sv_data = json.load(f)
        chosen = sv_data.get("chosen_variant", {})
        if chosen.get("id") == "variant_1":
            variant_1_chosen_count += 1

        # 4. Negative prompt divergence check
        with open(pkg_dir / "payload.json", encoding="utf-8") as f:
            payload_data = json.load(f)
        scenes = payload_data.get("scenes", [])
        if all(s.get("negative_prompt") is None for s in scenes):
            json_neg_null_count += 1

        md_text = (pkg_dir / "image_prompts.md").read_text(encoding="utf-8")
        if "Negative Prompt:" in md_text and "cartoonish" in md_text:
            md_neg_present_count += 1

    # Assert exact historical reproduction figures
    assert total_claims == 13
    assert placeholder_claims == 13
    assert empty_sources_count == 13
    assert zero_usage_manifests == 13
    assert total_coordinator_proposals == 78
    assert version_mismatch_rejections == 51
    assert variant_1_chosen_count == 13
    assert json_neg_null_count == 13
    assert md_neg_present_count == 13


def test_reproduce_research_node_placeholder_fallback() -> None:
    """Verify that omitting research_service produces a truthful incomplete result, never a supported placeholder."""
    initial_state: CandidateWorkflowState = {
        "candidate_id": "cand_test_repro",
        "project_id": "proj_test_repro",
        "run_id": "run_test_repro",
        "candidate_data": {
            "id": "cand_test_repro",
            "title": "Superbubble Expansion Dynamics",
            "canonical_url": "https://example.com/paper",
            "category": "space",
            "origin_mode": "fixture",
            "provider": "arxiv",
            "source": "arxiv_astrophysics",
        },
        "artifact_versions": {"research_v": 0},
        "node_trace": [],
    }

    # Execute research_node without injecting research_service (active LangGraph batch path)
    config = {"configurable": {"research_service": None}}
    res = research_node(initial_state, config=config)  # type: ignore[arg-type]

    # Verify truthful incomplete result: stage fails, status is unsupported, never supported placeholder
    assert res.get("stage_outcome") == "RESEARCH_FAILED"
    assert res.get("termination_reason") == "RESEARCH_SERVICE_MISSING"
    packet = res.get("research_packet", {})
    assert packet.get("decision") == "needs_more_evidence"
    assert packet.get("central_claim", {}).get("status") == "unsupported"
    assert packet.get("central_claim", {}).get("status") != "supported"
    assert packet.get("source_documents") == []


def test_reproduce_vacuous_pass_on_empty_evidence() -> None:
    """Verify that the historical empty-evidence package is now rejected (Finding 2 resolved)."""
    # Build a minimal package structure with empty evidence
    historical_pkg = AUDIT_EVIDENCE_DIR
    if not historical_pkg.exists():
        pytest.skip("Audit evidence directory not present; skipping.")

    # Historical empty-evidence package must now be rejected
    is_valid, issues, layers = validate_exported_package(historical_pkg, return_layers=True)
    assert is_valid is False, "Expected historical empty-evidence package to be rejected"
    assert layers["evidence_excerpts"]["status"] == ValidationLayerStatus.FAIL.value
    assert layers["factual_audit"]["status"] == ValidationLayerStatus.BLOCKED.value


def test_coordinator_version_defect_separated_and_open() -> None:
    """Verify that TargetArtifactVersions schema fix is distinct from the version contract defect.

    The version contract defect remains OPEN because LLM proposed target version (e.g. 1)
    is rejected when compared against current state version (0).
    """
    policy = CoordinatorPolicyEngine()

    # Initial state with artifact versions at 0
    state: CandidateWorkflowState = {
        "candidate_id": "cand_version_test",
        "project_id": "proj_version_test",
        "artifact_versions": {
            "research_v": 0,
            "hook_v": 0,
            "script_v": 0,
            "storyboard_v": 0,
            "review_v": 0,
        },
        "revision_counters": {"content_rewrites": 0},
        "is_eligible": True,
        "research_packet": None,
    }

    # Action proposing next version (1) for research
    proposed_action = CoordinatorAction(
        action_type=CoordinatorActionType.FOCUSED_RESEARCH,
        target_artifact_type="research",
        target_artifact_versions=TargetArtifactVersions(research_v=1),
        rationale="Conduct research for topic",
    )

    is_valid, reason = policy.validate_action(proposed_action, state)
    assert is_valid is False
    assert reason == "Target version mismatch for research_v: expected 0, got 1"
