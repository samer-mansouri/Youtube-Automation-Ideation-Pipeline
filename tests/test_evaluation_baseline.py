"""Milestone 1 — Comprehensive test suite for trustworthy evaluation and reproducible baseline.

Verifies acceptance criteria M1-01 through M1-05:
- M1-01: Honest evaluator failure (Failed/missing reviewer cannot produce an editorial PASS)
- M1-02: Complete rubric (Missing/duplicate/unknown/nonfinite scores rejected; Python aggregate verified)
- M1-03: Explicit live provider (Missing live gateway cannot instantiate fixtures in live mode)
- M1-04: Layered package status (Structural-only or legacy-unverified package is not accepted)
- M1-05: Baseline integrity (Labeled local examples, expected issues, held-out subset, provenance)
"""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from app.config import Settings
from app.export.exporter import validate_exported_package
from app.models.diagnostics import EvaluationStatus, ValidationLayerStatus
from app.models.drafts import QualityAuditDraft, QualityCriterionDraft
from app.models.hook import HookArchetype, HookCandidate
from app.models.payload import IdeationPayload
from app.models.scene import DepictionType, FocusPoint, SceneDraft, VisualRole
from app.storage.budget import BudgetExceededError
from app.validation.quality import (
    DIMENSION_NAMES,
    QualityAssessmentContext,
    assess_editorial_quality,
    validate_rubric_scores,
)
from app.workflow.orchestrator import WorkflowContext, WorkflowOrchestrator


class DummyCriterion:
    def __init__(self, criterion_name: str, score: float, explanation: str = "OK"):
        self.criterion_name = criterion_name
        self.score = score
        self.explanation = explanation


@pytest.fixture
def dummy_payload() -> IdeationPayload:
    """Create a minimal valid IdeationPayload for evaluation testing."""
    return IdeationPayload(
        candidate_id="cand_test_m1",
        project_id="proj_test_m1",
        central_claim="Superconductors exhibit flux pinning below critical temperature.",
        chosen_hook=HookCandidate(
            id="hook_1",
            text="How can a ceramic disk hover motionless in mid-air?",
            archetype=HookArchetype.INVERSE_REALITY,
            curiosity_gap="How ceramics can float above magnets",
            promised_payoff="Flux pinning locks magnetic field lines",
            opening_visual_concept="Cinematic macro shot of hovering ceramic disk",
        ),
        narration="Below 93 Kelvin, YBCO becomes a superconductor. Magnetic flux lines pin directly into microscopic defects.",
        word_count=18,
        estimated_duration_seconds=8.0,
        power_words=["superconductor", "magnetic", "pinning"],
        scenes=[
            SceneDraft(
                scene_id=1,
                visual_role=VisualRole.ESTABLISHING,
                focus_point=FocusPoint.CENTER,
                depiction_type=DepictionType.CONCEPTUAL_VISUALIZATION,
                spoken_phrase_trigger="Below 93 Kelvin",
                token_start_offset=0,
                token_end_offset=3,
                char_start_offset=0,
                char_end_offset=15,
                image_prompt="Cinematic macro shot of hovering ceramic disk, 9:16 vertical.",
            )
        ],
    )


# -----------------------------------------------------------------------------
# M1-01: Honest Evaluator Failure
# -----------------------------------------------------------------------------
def test_evaluator_failure_cannot_produce_editorial_pass(dummy_payload: IdeationPayload) -> None:
    """M1-01: Model failure/exception produces status=FAILED and passed=False, never an editorial PASS."""
    mock_gateway = MagicMock()
    mock_gateway.generate_structured.side_effect = RuntimeError("API service connection reset")
    mock_gateway.model_name = "gpt-4o"

    ctx = QualityAssessmentContext(llm_gateway=mock_gateway)
    res = assess_editorial_quality(dummy_payload, ctx)

    assert res.status == EvaluationStatus.FAILED
    assert res.passed is False
    assert res.overall_score == 0.0
    assert res.rubric_scores == []
    assert res.eval_error_reason is not None
    assert "API service connection reset" in res.eval_error_reason


def test_evaluator_budget_exhaustion_reraises(dummy_payload: IdeationPayload) -> None:
    """M1-01: BudgetExceededError is re-raised so workflow budget handlers capture it, never producing fake PASS."""
    mock_gateway = MagicMock()
    mock_gateway.generate_structured.side_effect = BudgetExceededError(
        "OpenAI call ceiling reached"
    )
    mock_gateway.model_name = "gpt-4o"

    ctx = QualityAssessmentContext(llm_gateway=mock_gateway)
    with pytest.raises(BudgetExceededError, match="OpenAI call ceiling reached"):
        assess_editorial_quality(dummy_payload, ctx)


# -----------------------------------------------------------------------------
# M1-02: Complete 9-Dimension Rubric Boundary Validation
# -----------------------------------------------------------------------------
def test_nine_dimension_rubric_boundary_validation_success() -> None:
    """M1-02: Valid 9-dimension scores pass validation and Python recomputes exact aggregate mean."""
    raw_scores = [
        DummyCriterion(criterion_name=dim, score=80.0, explanation="Good")
        for dim in DIMENSION_NAMES
    ]
    validated = validate_rubric_scores(raw_scores)
    assert len(validated) == 9
    mean_score = sum(s.score for s in validated) / len(validated)
    assert mean_score == 80.0


@pytest.mark.parametrize(
    "invalid_transform,expected_error_substring",
    [
        (lambda scores: scores[:8], "expected exactly 9 criterion scores"),
        (
            lambda scores: (
                scores + [DummyCriterion(criterion_name="extra_dim", score=80.0, explanation="x")]
            ),
            "expected exactly 9 criterion scores",
        ),
        (
            lambda scores: (
                [DummyCriterion(criterion_name="hook_clarity", score=80.0, explanation="x")] * 9
            ),
            "Duplicate rubric dimension",
        ),
        (
            lambda scores: [
                DummyCriterion(
                    criterion_name=d if i != 0 else "unknown_dim", score=80.0, explanation="x"
                )
                for i, d in enumerate(DIMENSION_NAMES)
            ],
            "Invalid rubric dimension",
        ),
        (
            lambda scores: [
                DummyCriterion(
                    criterion_name=d if i != 0 else DIMENSION_NAMES[0],
                    score=float("nan"),
                    explanation="x",
                )
                for i, d in enumerate(DIMENSION_NAMES)
            ],
            "finite number",
        ),
        (
            lambda scores: [
                DummyCriterion(
                    criterion_name=d if i != 0 else DIMENSION_NAMES[0], score=105.0, explanation="x"
                )
                for i, d in enumerate(DIMENSION_NAMES)
            ],
            "outside",
        ),
        (
            lambda scores: [
                DummyCriterion(
                    criterion_name=d if i != 0 else DIMENSION_NAMES[0], score=-5.0, explanation="x"
                )
                for i, d in enumerate(DIMENSION_NAMES)
            ],
            "outside",
        ),
    ],
)
def test_nine_dimension_rubric_boundary_validation_rejections(
    invalid_transform, expected_error_substring: str
) -> None:
    """M1-02: Reject missing, duplicate, unknown, nonfinite, or out-of-range scores."""
    valid_scores = [
        DummyCriterion(criterion_name=dim, score=80.0, explanation="OK") for dim in DIMENSION_NAMES
    ]
    invalid_scores = invalid_transform(valid_scores)

    with pytest.raises(ValueError, match=expected_error_substring):
        validate_rubric_scores(invalid_scores)


def test_rubric_minimum_dimension_rule(dummy_payload: IdeationPayload) -> None:
    """M1-02: High overall score fails editorial verdict if one dimension falls below 50.0."""
    scores = [
        QualityCriterionDraft(criterion_name=dim, score=90.0, explanation="Great")
        for dim in DIMENSION_NAMES
    ]
    # Set one dimension (e.g. scientific_fidelity) to 40.0
    scores[8] = QualityCriterionDraft(
        criterion_name="scientific_fidelity", score=40.0, explanation="Poor"
    )

    mock_draft = QualityAuditDraft(
        overall_score=84.4,
        criterion_scores=scores,
        passed=True,  # Model mistakenly claimed passed=True
        summary="High average but low fidelity",
        recommendations=[],
    )
    mock_gateway = MagicMock()
    mock_gateway.generate_structured.return_value = mock_draft

    ctx = QualityAssessmentContext(llm_gateway=mock_gateway)
    res = assess_editorial_quality(dummy_payload, ctx)

    assert res.status == EvaluationStatus.COMPLETED
    assert res.overall_score == 84.4
    assert res.passed is False  # Python recomputes and fails minimum dimension threshold rule!


# -----------------------------------------------------------------------------
# M1-03: Explicit Live Provider Requirement
# -----------------------------------------------------------------------------
def test_missing_live_gateway_rejects_fixture_instantiation(dummy_payload: IdeationPayload) -> None:
    """M1-03: In live mode, a missing live gateway raises ValueError instead of instantiating FixtureLLMProvider."""
    settings = Settings(IS_LIVE=True)
    ctx = QualityAssessmentContext(llm_gateway=None, settings=settings, is_live=True)

    with pytest.raises(ValueError, match="Missing live LLM gateway in live execution mode"):
        assess_editorial_quality(dummy_payload, ctx)


def test_orchestrator_rejects_missing_live_gateway() -> None:
    """M1-03: WorkflowOrchestrator rejects execution when live mode is set without an explicit gateway."""
    settings = Settings(IS_LIVE=True)
    wf_ctx = WorkflowContext(llm_gateway=None, settings=settings, is_fixture_demo=False)

    with pytest.raises(ValueError, match="Missing live LLM gateway in live execution mode"):
        WorkflowOrchestrator(context=wf_ctx)


# -----------------------------------------------------------------------------
# M1-04: Layered Package Status Integrity
# -----------------------------------------------------------------------------
def test_layered_package_status_blocks_unreviewed_and_legacy(tmp_path: Path) -> None:
    """M1-04: Unreviewed or legacy packages without required 9-dimension rubric evidence are rejected."""
    pkg_dir = tmp_path / "proj_test_unreviewed"
    pkg_dir.mkdir(parents=True)

    # Write package files
    (pkg_dir / "candidate.json").write_text(
        json.dumps({"id": "cand_1", "title": "Topic", "origin_mode": "live"})
    )
    (pkg_dir / "research.json").write_text(
        json.dumps({"central_claim": {"claim_id": "c1"}, "claim_ledger": []})
    )
    (pkg_dir / "hooks.json").write_text(json.dumps({"chosen_hook": {"id": "h1"}}))
    (pkg_dir / "script.json").write_text(json.dumps({"chosen_variant": {"id": "v1"}}))
    (pkg_dir / "payload.json").write_text(
        json.dumps({"candidate_id": "cand_1", "requires_human_review": True})
    )
    (pkg_dir / "manifest.json").write_text(
        json.dumps({"project_id": "proj_1", "ready_for_review": True})
    )
    (pkg_dir / "sources.md").write_text("# Sources\n| Doc ID |\n")
    (pkg_dir / "diagnostics.log").write_text("Log")

    # 1. Missing quality_assessment -> BLOCKED
    (pkg_dir / "validation.json").write_text(
        json.dumps(
            {
                "status": "valid",
                "quality_assessment": None,
            }
        )
    )

    is_valid, issues, layers = validate_exported_package(pkg_dir, return_layers=True)
    assert is_valid is False
    assert layers["editorial_assessment"]["status"] == ValidationLayerStatus.BLOCKED.value

    # 2. Legacy package missing 9-dimension rubric -> LEGACY_UNVERIFIED
    (pkg_dir / "validation.json").write_text(
        json.dumps(
            {
                "status": "valid",
                "editorial_quality_score": 85.0,
                "quality_assessment": {
                    "overall_score": 85.0,
                    "rubric_scores": [],  # Empty rubric scores!
                    "passed": True,
                },
            }
        )
    )

    is_valid_leg, issues_leg, layers_leg = validate_exported_package(pkg_dir, return_layers=True)
    assert is_valid_leg is False
    assert (
        layers_leg["editorial_assessment"]["status"]
        == ValidationLayerStatus.LEGACY_UNVERIFIED.value
    )


# -----------------------------------------------------------------------------
# M1-05: Baseline Integrity Dataset & Test Cases
# -----------------------------------------------------------------------------
def test_reproducible_evaluation_baseline_dataset() -> None:
    """M1-05: Verify 12 baseline test cases exist, held-out subset is present, and synthetic test data is labeled."""
    baseline_path = Path(__file__).parent / "fixtures" / "baseline_eval" / "12_baseline_cases.json"
    assert baseline_path.exists(), f"Baseline dataset missing at {baseline_path}"

    cases = json.loads(baseline_path.read_text(encoding="utf-8"))
    assert len(cases) == 12, f"Expected 12 baseline cases, got {len(cases)}"

    case_ids = [c["case_id"] for c in cases]
    expected_ids = {
        "valid_paraphrase",
        "unsupported_certainty",
        "wrong_entity",
        "irrelevant_citation",
        "weak_hook",
        "absent_payoff",
        "scene_mismatch",
        "ambiguous_trigger",
        "out_of_range_rubric",
        "missing_rubric_dimension",
        "duplicate_rubric_dimension",
        "budget_exhaustion_eval",
    }
    assert set(case_ids) == expected_ids

    # Verify held-out subset is present and labeled
    held_out = [c for c in cases if c.get("held_out_subset") is True]
    assert len(held_out) >= 2

    # Verify synthetic test data is explicitly labeled
    for c in cases:
        assert c.get("is_test_fixture") is True
        assert "rationale" in c
        assert "expected_issues" in c
        assert c["input"]["candidate_id"].startswith("cand_")
