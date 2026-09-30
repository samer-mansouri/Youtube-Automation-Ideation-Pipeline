"""Audit-Repair Milestone 3: Truthful Machine-Acceptance & Semantic Grounding Test Suite.

NOTE ON CONTRACT TESTS:
These tests verify deterministic contracts, gating rules, schema integrity, and policy
enforcement of the validation subsystem completely offline. They serve as contract and
regression verifications, not proof of model reasoning quality (which is evaluated in
live/human assessment under Prompt 12).

Verifies:
1. Rejection of the exact audited empty-research pattern and plausible unverified claims.
2. Rejection of unknown / misattached source document IDs.
3. BLOCKED semantic review execution when evidence prerequisites are absent.
4. Detection of numerical distortions (0.5 nm vs 5 nm) and dropped simulation qualifiers.
5. Invalidation of reviews when content versions outpace review versions (script_v > review_v).
6. Preservation of honestly supported one-source packages without arbitrary thresholds.
7. Preservation of explicit degraded-source policy (404 primary with verified fallback).
8. Strict enforcement of independent gating and the human review gate (editorial cannot bypass factual).
9. Independent historical revalidation writing separate reports without mutating historical files.
10. CLI validation integration and round-trip serialization of SemanticAuditFinding.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import pytest
from pydantic import HttpUrl

from app.cli import handle_validate
from app.export.exporter import (
    export_production_package,
    revalidate_historical_package,
    validate_exported_package,
)
from app.models.candidate import Candidate, OriginMode
from app.models.coordinator import CoordinatorActionType
from app.models.diagnostics import (
    SemanticAuditStatus,
    ValidationLayerStatus,
)
from app.models.drafts import ScriptClaimAuditDraft, SemanticAuditFinding
from app.models.hook import HookArchetype, HookCandidate
from app.models.research import (
    ClaimEvidence,
    EvidenceReference,
    EvidenceStatus,
    ResearchPacket,
)
from app.models.script import (
    NarrativeRole,
    ScriptBeat,
    ScriptVariant,
)
from app.models.source import ExtractedPassage, ExtractionStatus, SourceDocument, SourceType
from app.validation.claim_audit import ClaimAuditContext, audit_script_claims
from app.workflow.coordinator import CoordinatorPolicyEngine
from app.workflow.graph import route_after_reviews
from app.workflow.orchestrator import WorkflowResult
from app.workflow.state import CandidateWorkflowState

AUDIT_EVIDENCE_DIR = Path(
    "data/audit_evidence/batch_20260924_180345_680936/batch_20260924_180345_680936"
)


pytest_plugins = ["tests.test_exporter"]


@pytest.fixture
def sample_valid_package_result(sample_ready_workflow_result: WorkflowResult) -> WorkflowResult:
    return sample_ready_workflow_result


# ---------------------------------------------------------------------------
# Test Cases
# ---------------------------------------------------------------------------


def test_reject_exact_audited_empty_research_pattern() -> None:
    """Requirement: Reject the exact audited empty-research pattern.

    Layers 6 (evidence_excerpts) must evaluate to FAIL and Layer 7 (factual_audit)
    must evaluate to BLOCKED; is_valid must be False.
    """
    if not AUDIT_EVIDENCE_DIR.exists():
        pytest.skip("Audit evidence directory not present; skipping.")

    is_valid, issues, layers = validate_exported_package(AUDIT_EVIDENCE_DIR, return_layers=True)
    assert is_valid is False
    assert layers["evidence_excerpts"]["status"] == ValidationLayerStatus.FAIL.value
    assert layers["factual_audit"]["status"] == ValidationLayerStatus.BLOCKED.value
    assert any("ERR_EMPTY_SOURCE_DOCUMENTS" in i for i in issues)
    assert any("ERR_EMPTY_EVIDENCE_LEDGER" in i for i in issues)


def test_reject_plausible_unsupported_claim(sample_candidate: Candidate) -> None:
    """Requirement: Reject a plausible natural-language claim with no references.

    A plausible claim that sounds scientifically sound but lacks verbatim grounding
    in source documents must fail factual claim audit (ERR_UNSUPPORTED_ASSERTION).
    """
    ungrounded_claim = ClaimEvidence(
        claim_id="claim_gas_inflow",
        claim_text="Radial gas migration inward at 6 kilometers per second directly triggers rapid central starbursts within 10 million years.",
        status=EvidenceStatus.SUPPORTED,
        evidence_references=[],  # No references provided
    )

    doc = SourceDocument(
        id="src_doc_gas_01",
        url=HttpUrl("https://arxiv.org/abs/2609.26884"),
        publisher="MNRAS",
        source_type=SourceType.ACADEMIC_PAPER,
        content_hash="hash_gas_paper",
        relevant_passages=[
            ExtractedPassage(
                passage_id="pass_1",
                text="We observe radial motions of approximately 6 km/s in the extended UV disk. Future work is needed to constrain central accretion timescales.",
                locator="Section 4",
            )
        ],
        extraction_status=ExtractionStatus.EXTRACTED,
        origin_mode=OriginMode.FIXTURE,
    )

    research_packet = ResearchPacket(
        candidate_id=sample_candidate.id,
        central_claim=ungrounded_claim,
        claim_ledger=[ungrounded_claim],
        source_documents=[doc],
        decision="proceed",
    )

    hook = HookCandidate(
        id="hook_gas",
        text="A galaxy's outer gas is falling into its core.",
        archetype=HookArchetype.HOSTILE_ENVIRONMENT,
        curiosity_gap="Why is outer gas moving inward?",
        promised_payoff="Radial gas flows drive starbursts.",
        opening_visual_concept="Galaxy disk with spiral arms.",
        claim_references=["claim_gas_inflow"],
    )

    beat = ScriptBeat(
        beat_id="beat_1",
        narrative_role=NarrativeRole.HOOK,
        exact_narration="Radial gas migration inward at 6 kilometers per second directly triggers rapid central starbursts within 10 million years.",
        claim_references=["claim_gas_inflow"],
    )

    script = ScriptVariant.from_beats(
        variant_id="variant_1",
        narrative_angle="gas_inflow",
        selected_hook_id=hook.id,
        beats=[beat],
    )

    passed, issues, draft = audit_script_claims(
        script=script,
        hook=hook,
        research_packet=research_packet,
        context=ClaimAuditContext(run_id="test_run"),
    )

    assert passed is False
    assert draft.unsupported_claims_detected is True
    assert draft.semantic_status in (
        SemanticAuditStatus.FAIL,
        SemanticAuditStatus.BLOCKED,
        SemanticAuditStatus.UNAVAILABLE,
    )
    assert any("ERR_UNSUPPORTED_ASSERTION" in iss.code for iss in issues) or any(
        f.issue_type == "ERR_UNSUPPORTED_ASSERTION" for f in draft.findings
    )


def test_reject_unknown_or_misattached_source_document_id(
    sample_valid_package_result: WorkflowResult, tmp_path: Path
) -> None:
    """Requirement: Reject unknown or misattached source document IDs.

    When an evidence reference cites a source document ID not in source_documents,
    both atomic exporter pre-validation and standalone validate_exported_package must fail
    with ERR_UNKNOWN_SOURCE_DOCUMENT.
    """
    res = sample_valid_package_result
    # Alter the claim to cite a non-existent source document ID
    res.research_packet.claim_ledger[0].evidence_references[
        0
    ].source_document_id = "src_phantom_999"

    # 1. Atomic exporter must refuse export due to validation failure
    with pytest.raises(RuntimeError) as exc_info:
        export_production_package(res, base_output_dir=tmp_path / "attempt")
    assert "ERR_UNKNOWN_SOURCE_DOCUMENT" in str(exc_info.value)

    # 2. Standalone package validator must also flag unknown source ID
    # Reset to valid and export
    res.research_packet.claim_ledger[0].evidence_references[0].source_document_id = "src_doc_1"
    pkg_dir = export_production_package(res, base_output_dir=tmp_path / "valid")

    # Tamper with research.json to inject unknown source ID
    res_path = pkg_dir / "research.json"
    with open(res_path, encoding="utf-8") as f:
        res_data = json.load(f)
    res_data["claim_ledger"][0]["evidence_references"][0]["source_document_id"] = "src_phantom_999"
    with open(res_path, "w", encoding="utf-8") as f:
        json.dump(res_data, f, indent=2)

    is_valid, issues, layers = validate_exported_package(pkg_dir, return_layers=True)
    assert is_valid is False
    assert layers["evidence_excerpts"]["status"] == ValidationLayerStatus.FAIL.value
    assert any("ERR_UNKNOWN_SOURCE_DOCUMENT" in i for i in issues)


def test_block_semantic_review_when_evidence_absent(sample_candidate: Candidate) -> None:
    """Requirement: Block semantic review when evidence is absent.

    When research evidence is missing or has empty citations, claim audit must
    immediately return BLOCKED without synthesizing a passing or evaluated review.
    """
    empty_claim = ClaimEvidence(
        claim_id="claim_empty",
        claim_text="Some ungrounded assertion.",
        status=EvidenceStatus.SUPPORTED,
        evidence_references=[],
    )
    research_packet = ResearchPacket(
        candidate_id=sample_candidate.id,
        central_claim=empty_claim,
        claim_ledger=[empty_claim],
        source_documents=[],  # Empty sources
        decision="needs_more_evidence",
    )
    hook = HookCandidate(
        id="hook_1",
        text="Sample hook text.",
        archetype=HookArchetype.INVERSE_REALITY,
        curiosity_gap="gap",
        promised_payoff="payoff",
        opening_visual_concept="visual",
        claim_references=[],
    )
    script = ScriptVariant.from_beats(
        variant_id="variant_1",
        narrative_angle="mystery",
        selected_hook_id=hook.id,
        beats=[
            ScriptBeat(
                beat_id="beat_1",
                narrative_role=NarrativeRole.HOOK,
                exact_narration="Sample hook text.",
                claim_references=[],
            )
        ],
    )

    passed, issues, draft = audit_script_claims(
        script=script,
        hook=hook,
        research_packet=research_packet,
        context=ClaimAuditContext(run_id="test_run"),
    )

    assert passed is False
    assert draft.semantic_status == SemanticAuditStatus.BLOCKED
    assert draft.execution_state == "BLOCKED"
    assert any("ERR_EMPTY_SOURCE_DOCUMENTS" in iss.code for iss in issues)


def test_catch_numerical_distortion_and_dropped_qualifiers(sample_candidate: Candidate) -> None:
    """Requirement: Catch changed numbers and removed material qualifiers.

    - Case 05: 0.5 nm distorted to 5 nm (ERR_DISTORTED_NUMBERS / ERR_NUMERICAL_DISTORTION).
    - Case 04: Dropped AMBRA simulation qualifier (ERR_DROPPED_QUALIFICATION).
    """
    # 1. Numerical Distortion Check (0.5 nm -> 5 nm)
    num_doc = SourceDocument(
        id="src_doc_num",
        url=HttpUrl("https://arxiv.org/abs/2609.28096"),
        publisher="Nature Materials",
        source_type=SourceType.ACADEMIC_PAPER,
        content_hash="hash_num_doc",
        relevant_passages=[
            ExtractedPassage(
                passage_id="pass_num",
                text="Engineers achieved 0.5 nm diffraction contrast resolution.",
                locator="Abstract",
            )
        ],
        extraction_status=ExtractionStatus.EXTRACTED,
        origin_mode=OriginMode.FIXTURE,
    )
    num_claim = ClaimEvidence(
        claim_id="claim_num",
        claim_text="Engineers achieved 0.5 nm diffraction contrast resolution.",
        status=EvidenceStatus.SUPPORTED,
        evidence_references=[
            EvidenceReference(
                source_document_id="src_doc_num",
                exact_excerpt="Engineers achieved 0.5 nm diffraction contrast resolution.",
                locator="Abstract",
            )
        ],
    )
    num_packet = ResearchPacket(
        candidate_id=sample_candidate.id,
        central_claim=num_claim,
        claim_ledger=[num_claim],
        source_documents=[num_doc],
        decision="proceed",
    )
    hook = HookCandidate(
        id="h_num",
        text="Engineers hit a new milestone.",
        archetype=HookArchetype.ENGINEERING_AGAINST_NATURE,
        curiosity_gap="How small can we see?",
        promised_payoff="Record resolution.",
        opening_visual_concept="Atomic imaging.",
        claim_references=["claim_num"],
    )
    distorted_script = ScriptVariant.from_beats(
        variant_id="variant_1",
        narrative_angle="breakthrough",
        selected_hook_id=hook.id,
        beats=[
            ScriptBeat(
                beat_id="beat_1",
                narrative_role=NarrativeRole.HOOK,
                exact_narration="Engineers hit a new milestone.",
                claim_references=["claim_num"],
            ),
            ScriptBeat(
                beat_id="beat_2",
                narrative_role=NarrativeRole.SETUP,
                exact_narration="Engineers achieved a record-breaking 5 nanometer resolution, revealing microscopic defects.",
                claim_references=["claim_num"],
            ),
        ],
    )

    passed_num, issues_num, draft_num = audit_script_claims(
        script=distorted_script,
        hook=hook,
        research_packet=num_packet,
        context=ClaimAuditContext(run_id="test_run_num"),
    )
    assert passed_num is False
    assert any(
        "ERR_DISTORTED_NUMBERS" in iss.code or "ERR_NUMERICAL_DISTORTION" in iss.code
        for iss in issues_num
    )

    # 2. Dropped Simulation Qualifier Check (AMBRA simulation)
    sim_doc = SourceDocument(
        id="src_doc_sim",
        url=HttpUrl("https://arxiv.org/abs/2609.26999"),
        publisher="ApJ",
        source_type=SourceType.ACADEMIC_PAPER,
        content_hash="hash_sim_doc",
        relevant_passages=[
            ExtractedPassage(
                passage_id="pass_sim",
                text="In the AMBRA cosmological simulation, Little Red Dots correspond to a transient phase with modeled lifetimes between 50 and 150 Myr.",
                locator="Section 2",
            )
        ],
        extraction_status=ExtractionStatus.EXTRACTED,
        origin_mode=OriginMode.FIXTURE,
    )
    sim_claim = ClaimEvidence(
        claim_id="claim_sim",
        claim_text="In the AMBRA cosmological simulation, Little Red Dots correspond to a transient phase with modeled lifetimes between 50 and 150 Myr.",
        status=EvidenceStatus.SUPPORTED,
        evidence_references=[
            EvidenceReference(
                source_document_id="src_doc_sim",
                exact_excerpt="In the AMBRA cosmological simulation, Little Red Dots correspond to a transient phase with modeled lifetimes between 50 and 150 Myr.",
                locator="Section 2",
            )
        ],
        qualification="Based on numerical simulations, not directly confirmed by observational spectra.",
    )
    sim_packet = ResearchPacket(
        candidate_id=sample_candidate.id,
        central_claim=sim_claim,
        claim_ledger=[sim_claim],
        source_documents=[sim_doc],
        decision="proceed",
    )
    dropped_sim_script = ScriptVariant.from_beats(
        variant_id="variant_1",
        narrative_angle="discovery",
        selected_hook_id=hook.id,
        beats=[
            ScriptBeat(
                beat_id="beat_1",
                narrative_role=NarrativeRole.HOOK,
                exact_narration="Astronomers made an empirical discovery.",
                claim_references=["claim_sim"],
            ),
            ScriptBeat(
                beat_id="beat_2",
                narrative_role=NarrativeRole.SETUP,
                exact_narration="Astronomers discovered that Little Red Dots are compact galaxies that live for 100 million years.",
                claim_references=["claim_sim"],
            ),
        ],
    )

    passed_sim, issues_sim, draft_sim = audit_script_claims(
        script=dropped_sim_script,
        hook=hook,
        research_packet=sim_packet,
        context=ClaimAuditContext(run_id="test_run_sim"),
    )
    assert passed_sim is False
    assert any("ERR_DROPPED_QUALIFICATION" in iss.code for iss in issues_sim)


def test_invalidate_review_after_content_revision(
    sample_valid_package_result: WorkflowResult, tmp_path: Path
) -> None:
    """Requirement: Invalidate reviews after content revision (script_v > review_v).

    If script is revised to version 2 while review remains at version 1,
    validator Layer 7 must flag 'Stale review detected', LangGraph review router
    must not route to export, and CoordinatorPolicyEngine must mandate REQUIRED_REVIEW.
    """
    res = sample_valid_package_result
    pkg_dir = export_production_package(res, base_output_dir=tmp_path)

    # Mutate validation.json to simulate content revision without re-review
    val_path = pkg_dir / "validation.json"
    with open(val_path, encoding="utf-8") as f:
        val_data = json.load(f)
    val_data["artifact_versions"] = {"script_v": 2, "review_v": 1}
    with open(val_path, "w", encoding="utf-8") as f:
        json.dump(val_data, f, indent=2)

    # Exporter validation check
    is_valid, issues, layers = validate_exported_package(pkg_dir, return_layers=True)
    assert is_valid is False
    assert layers["factual_audit"]["status"] == ValidationLayerStatus.FAIL.value
    assert any("Stale review detected" in i for i in issues)

    # Router check
    stale_state: CandidateWorkflowState = {
        "candidate_id": res.candidate.id,
        "research_packet": res.research_packet.model_dump(),
        "hook_result": res.hooks_result.model_dump(),
        "script_result": res.script_result.model_dump(),
        "storyboard_result": res.storyboard_result.model_dump(),
        "quality_assessment": res.quality_assessment.model_dump(),
        "artifact_versions": {"script_v": 2, "review_v": 1},
        "revision_counters": {"content_rewrites": 0},
        "claim_audit": {"passed": True},
        "structural_validation": {"issues": []},
        "routing_mode": "fixed",
    }
    routed = route_after_reviews(stale_state)
    assert routed == "targeted_revision", "Stale review must route to revision, never export"

    # Coordinator check
    policy = CoordinatorPolicyEngine()
    actions = policy.compute_permissible_actions(stale_state)
    action_types = {a.action_type for a in actions}
    assert CoordinatorActionType.REQUIRED_REVIEW in action_types
    assert CoordinatorActionType.RECOMMEND_COMPLETION not in action_types


def test_preserve_honestly_supported_one_source_example(
    sample_valid_package_result: WorkflowResult, tmp_path: Path
) -> None:
    """Requirement: Preserve an honestly supported one-source example.

    An ideation package grounded in a single, verified academic source document
    with complete evidence coverage must pass machine validation without requiring
    an arbitrary minimum number of sources or claims.
    """
    res = sample_valid_package_result
    assert len(res.research_packet.source_documents) == 1
    assert len(res.research_packet.claim_ledger) == 1

    pkg_dir = export_production_package(res, base_output_dir=tmp_path)
    is_valid, issues, layers = validate_exported_package(pkg_dir, return_layers=True)

    assert is_valid is True, f"Expected valid package, got issues: {issues}"
    assert layers["package_files"]["status"] == ValidationLayerStatus.PASS.value
    assert layers["schemas"]["status"] == ValidationLayerStatus.PASS.value
    assert layers["cross_file_checks"]["status"] == ValidationLayerStatus.PASS.value
    assert layers["topic_consistency"]["status"] == ValidationLayerStatus.PASS.value
    assert layers["claim_references"]["status"] == ValidationLayerStatus.PASS.value
    assert layers["evidence_excerpts"]["status"] == ValidationLayerStatus.PASS.value
    assert layers["factual_audit"]["status"] == ValidationLayerStatus.PASS.value
    assert layers["source_integrity"]["status"] == ValidationLayerStatus.PASS.value
    assert layers["overall_status"] == "MACHINE_VALID_READY_FOR_REVIEW"


def test_preserve_degraded_source_policy(
    sample_valid_package_result: WorkflowResult, tmp_path: Path
) -> None:
    """Requirement: Preserve degraded-source policy.

    When the primary candidate URL returned HTTP 404, but sources.md explicitly documents
    the degraded status and verified fallback sources, Layer 10 (source_integrity)
    evaluates to DEGRADED (passing), and the package status is DEGRADED_READY_FOR_REVIEW.
    """
    res = sample_valid_package_result
    pkg_dir = export_production_package(res, base_output_dir=tmp_path)

    # Mark degraded in research.json
    res_path = pkg_dir / "research.json"
    with open(res_path, encoding="utf-8") as f:
        res_data = json.load(f)
    res_data["primary_source_status"] = "DEGRADED_404"
    with open(res_path, "w", encoding="utf-8") as f:
        json.dump(res_data, f, indent=2)

    # Document degraded 404 status in sources.md
    sources_md = pkg_dir / "sources.md"
    degraded_content = (
        "# Sources & Evidence Lineage\n\n"
        "## Source Documents\n"
        "- **Primary Source Status**: [DEGRADED / 404] Primary Source URL unreachable; using fallback corroborating sources.\n"
        "- **Fallback Source**: arXiv:2609.28096 (Astrophysical Journal)\n\n"
        "## Grounding Claim Ledger\n"
        "- claim_01: Energy dissipation spans 250 light-years.\n"
    )
    sources_md.write_text(degraded_content, encoding="utf-8")

    is_valid, issues, layers = validate_exported_package(pkg_dir, return_layers=True)
    assert is_valid is True
    assert layers["source_integrity"]["status"] == ValidationLayerStatus.DEGRADED.value
    assert layers["source_integrity"]["passed"] is True
    assert layers["overall_status"] == "DEGRADED_READY_FOR_REVIEW"


def test_enforce_human_review_gate(
    sample_valid_package_result: WorkflowResult, tmp_path: Path
) -> None:
    """Requirement: Enforce the human review gate.

    - High editorial scores (e.g. 98/100) cannot offset failed scientific support.
    - requires_human_review must remain strictly True across all layers.
    - Production approval remains NO / False until human signoff.
    """
    res = sample_valid_package_result
    # Inject high editorial score
    res.quality_assessment.overall_score = 98.0

    # Export valid package first
    pkg_dir = export_production_package(res, base_output_dir=tmp_path)

    # Invalidate scientific evidence in package files (empty source documents)
    res_path = pkg_dir / "research.json"
    with open(res_path, encoding="utf-8") as f:
        res_data = json.load(f)
    res_data["source_documents"] = []
    with open(res_path, "w", encoding="utf-8") as f:
        json.dump(res_data, f, indent=2)

    is_valid, issues, layers = validate_exported_package(pkg_dir, return_layers=True)

    assert is_valid is False, "High editorial score must NOT override failed scientific support"
    assert layers["evidence_excerpts"]["status"] == ValidationLayerStatus.FAIL.value
    assert layers["factual_audit"]["status"] == ValidationLayerStatus.BLOCKED.value
    assert layers["human_review"]["status"] == "REQUIRED"
    assert layers["production_valid"] is False


def test_cli_validate_and_independent_historical_revalidation(
    sample_valid_package_result: WorkflowResult, tmp_path: Path
) -> None:
    """Requirement: CLI validation integration and separate revalidation reports.

    Revalidating historical outputs must write a separate report with missing-evidence/legacy
    status and NEVER mutate historical package files in place.
    """
    res = sample_valid_package_result
    pkg_dir = export_production_package(res, base_output_dir=tmp_path / "pkg")

    report_dir = tmp_path / "reports"
    report_dir.mkdir(parents=True, exist_ok=True)

    # 1. Test CLI with --report-out
    args = argparse.Namespace(
        path=str(pkg_dir),
        refresh_sources=False,
        report_out=str(report_dir),
        json=True,
    )
    exit_code = handle_validate(args)
    assert exit_code == 0

    # Verify report was written to report_dir
    expected_report = report_dir / f"revalidation_report_{pkg_dir.name}.json"
    assert expected_report.exists()

    with open(expected_report, encoding="utf-8") as f:
        rep_data = json.load(f)

    assert rep_data["revalidation_contract"] == "PROMPT_03_INDEPENDENT_EVIDENCE_GATED"
    assert rep_data["is_valid"] is True
    assert rep_data["overall_status"] == "MACHINE_VALID_READY_FOR_REVIEW"

    # 2. Test revalidating historical package without modifying original files
    if AUDIT_EVIDENCE_DIR.exists():
        # Record mtime of files before revalidation
        mtimes_before = {
            f.name: f.stat().st_mtime_ns for f in AUDIT_EVIDENCE_DIR.iterdir() if f.is_file()
        }

        hist_report = revalidate_historical_package(
            AUDIT_EVIDENCE_DIR, report_output_dir=report_dir
        )
        assert hist_report["is_valid"] is False
        assert hist_report["overall_status"] in ("INVALID", "BLOCKED")
        assert hist_report["revalidation_contract"] == "PROMPT_03_INDEPENDENT_EVIDENCE_GATED"

        # Check mtimes unchanged (zero in-place mutation)
        mtimes_after = {
            f.name: f.stat().st_mtime_ns for f in AUDIT_EVIDENCE_DIR.iterdir() if f.is_file()
        }
        assert mtimes_before == mtimes_after, (
            "Historical package files must NOT be mutated in place"
        )


def test_audit_draft_and_findings_round_trip_serialization() -> None:
    """Requirement: Round-trip serialization of ScriptClaimAuditDraft and SemanticAuditFinding."""
    finding = SemanticAuditFinding(
        finding_id="find_01",
        claim_id="claim_01",
        source_document_id="src_doc_01",
        artifact_location="script.beats[1]",
        issue_type="ERR_DROPPED_QUALIFICATION",
        severity="error",
        explanation="Simulation context omitted from empirical claim.",
        requested_correction="Add simulation qualifier 'In cosmological simulations'.",
    )

    draft = ScriptClaimAuditDraft(
        candidate_id="cand_123",
        findings=[finding],
        passed=False,
        semantic_status=SemanticAuditStatus.FAIL,
        unsupported_claims_detected=True,
        dropped_uncertainty=True,
        distorted_numbers_or_units=False,
        unfulfilled_payoff=False,
        audit_findings=["[ERR_DROPPED_QUALIFICATION] Simulation context omitted"],
        evidence_packet_hash="hash_evidence_packet",
        reviewed_content_hash="hash_reviewed_content",
        artifact_versions={"script_v": 1, "review_v": 1},
        reviewer_identity="deterministic_offline_semantic_auditor_v2.1",
        execution_state="COMPLETED",
        audit_notes="Simulation context was omitted from empirical claim.",
    )

    # Model dump and JSON round-trip
    dumped = draft.model_dump(mode="json")
    json_str = json.dumps(dumped)
    loaded = json.loads(json_str)

    restored = ScriptClaimAuditDraft.model_validate(loaded)
    assert restored.candidate_id == "cand_123"
    assert len(restored.findings) == 1
    assert restored.findings[0].issue_type == "ERR_DROPPED_QUALIFICATION"
    assert (
        restored.findings[0].requested_correction
        == "Add simulation qualifier 'In cosmological simulations'."
    )
    assert restored.semantic_status == SemanticAuditStatus.FAIL
    assert restored.reviewer_identity == "deterministic_offline_semantic_auditor_v2.1"
