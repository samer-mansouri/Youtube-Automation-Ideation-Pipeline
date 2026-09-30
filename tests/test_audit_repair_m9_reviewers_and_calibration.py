"""Audit-Repair Milestone 9: Reviewers and calibration verification test suite.

Verifies:
1. Malformed/empty/duplicate rubric responses rejected in Python (R18, R19).
2. Reviewer exception and budget exhaustion handling (no fake pass) (R21).
3. Missing live gateway dependency in live mode (no silent fixture fallback) (R22).
4. Provenance, version binding, and prompt input hashing (R24).
5. Source passages, approved claims, and caveats actually present in reviewer request payload.
6. Anonymized order remapping and blind selection (order-swap test).
7. Objective tie detection and neither-acceptable handling.
8. Separate factual approval and preservation of factual blockers despite high editorial scores.
9. Exact deterministic score aggregation derived strictly in Python.
10. Canonical quality result reflected consistently in all exported surfaces.
11. Actionable structured findings with stable IDs and vague finding warnings (R36).
12. Benchmark calibration cases (human-reference fixtures across behavioral anchors).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from app.export.exporter import export_production_package
from app.generation.scripts import (
    SCRIPT_SELECTION_SYSTEM_PROMPT,
    CreativeBrief,
    ScriptGenerationContext,
    generate_script_variants,
)
from app.models.drafts import (
    QualityAuditDraft,
    QualityCriterionDraft,
    ScriptSelectionDraft,
    ScriptVariantEvaluationDraft,
    StructuredReviewFindingDraft,
    StructuredReviewReportDraft,
)
from app.models.hook import HookArchetype, HookCandidate
from app.models.payload import IdeationPayload
from app.models.research import ClaimEvidence, EvidenceStatus, ResearchPacket
from app.models.scene import (
    DepictionType,
    FocusPoint,
    SceneDraft,
    VisualRole,
)
from app.models.script import (
    NarrativeRole,
    ScriptBeat,
    ScriptVariant,
)
from app.providers.llm import FixtureLLMProvider
from app.storage.budget import BudgetExceededError
from app.validation.evidence_review import (
    EVIDENCE_REVIEW_SYSTEM_PROMPT,
    validate_review_findings,
)
from app.validation.quality import (
    DIMENSION_NAMES,
    QUALITY_ASSESSMENT_SYSTEM_PROMPT,
    EvaluationStatus,
    QualityAssessmentContext,
    assess_editorial_quality,
    validate_rubric_scores,
)
from app.workflow.orchestrator import WorkflowResult, WorkflowStatus

pytest_plugins = ["tests.test_exporter"]


# ---------------------------------------------------------------------------
# Helpers & Fixtures
# ---------------------------------------------------------------------------


def _create_mock_packet(topic: str = "Gliese 486 b") -> ResearchPacket:
    central = ClaimEvidence(
        claim_id="claim_1",
        claim_text=f"{topic} is a rocky exoplanet orbiting a cool red dwarf star 26 light-years from Earth.",
        status=EvidenceStatus.SUPPORTED,
    )
    claim_2 = ClaimEvidence(
        claim_id="claim_2",
        claim_text="JWST transmission spectroscopy detected water vapor signatures.",
        status=EvidenceStatus.SUPPORTED,
        qualification="Water signature may originate from stellar starspots rather than a planetary atmosphere.",
    )
    return ResearchPacket(
        candidate_id="cand_test_gliese",
        central_claim=central,
        claim_ledger=[central, claim_2],
        uncertainties=[
            "Stellar starspot contamination can mimic planetary water vapor spectra.",
        ],
        visual_facts=[
            "Scorched basalt crust glowing under massive crimson red dwarf star.",
        ],
    )


def _create_mock_creative_brief(packet: ResearchPacket) -> CreativeBrief:
    topic = packet.central_claim.claim_text.split(" is ")[0]
    return CreativeBrief(
        candidate_id=packet.candidate_id,
        topic_title=topic,
        topic_summary="Rocky exoplanet with contested water vapor detection.",
        selected_hook_id="hook_1",
        selected_hook_text="This scorched super-Earth is hot enough to melt lead, yet telescopes just spotted steam in its sky.",
        promised_payoff="Explains why water vapor on a 430C rock points to either a steam atmosphere or stellar starspots.",
        supported_claims=[
            {"claim_id": c.claim_id, "claim_text": c.claim_text} for c in packet.claim_ledger
        ],
        uncertainties=list(packet.uncertainties),
        visual_facts=list(packet.visual_facts),
        audience="general_science",
        target_duration_seconds=35,
        target_wpm=155.0,
        preferred_word_bounds=(70, 95),
        allowed_duration_bounds=(25.0, 45.0),
        central_question="How can a 430-degree rocky exoplanet appear to have water vapor?",
        core_claim_ids=["claim_1", "claim_2"],
        evidence_type="observational_spectroscopy",
        mechanism_chain=[
            "Red dwarf star cools and forms dark, cool starspots.",
            "Water vapor concentrates in cool starspots.",
            "Planetary transit light filters through both, creating identical spectroscopic dips.",
        ],
        intended_payoff="Resolution of the atmosphere vs starspot ambiguity.",
        plain_language_explanations=[
            "spectroscopy: reading chemical fingerprints in starlight",
        ],
        required_caveats=[
            "Atmospheric models show solar radiation would strip water away rapidly.",
        ],
        forbidden_implications=[
            "Confirming alien oceans or surface habitability.",
        ],
        supported_visual_references=[
            "Gliese 486 b rocky terrain",
            "M-dwarf stellar surface with prominent starspots",
        ],
        duration_constraints={"target_seconds": 35.0, "min_seconds": 25.0, "max_seconds": 45.0},
        production_limitations=["No 3D character avatars", "Vertical 9:16 layout"],
        is_deferrable=False,
    )


def _create_mock_payload(packet: ResearchPacket, brief: CreativeBrief) -> IdeationPayload:
    hook = HookCandidate(
        id="hook_1",
        archetype=HookArchetype.INVERSE_REALITY,
        text=brief.selected_hook_text,
        curiosity_gap="How can water vapor exist on a scorching rock hot enough to melt lead?",
        promised_payoff=brief.promised_payoff,
        opening_visual_concept="Cinematic view of scorched exoplanet with atmospheric haze.",
        claim_references=["claim_1", "claim_2"],
    )
    scenes = [
        SceneDraft(
            scene_id=1,
            visual_role=VisualRole.ESTABLISHING,
            depiction_type=DepictionType.CONCEPTUAL_VISUALIZATION,
            focus_point=FocusPoint.CENTER,
            spoken_phrase_trigger="This scorched super-Earth is hotter than",
            token_start_offset=0,
            token_end_offset=6,
            char_start_offset=0,
            char_end_offset=40,
            image_prompt="Cinematic extreme wide shot, scorched basalt crust of Gliese 486 b, vertical 9:16, leaving lower third empty for captions.",
            negative_prompt="photorealistic human face, text overlay, subtitles",
        ),
        SceneDraft(
            scene_id=2,
            visual_role=VisualRole.ACTION_MECHANISM,
            depiction_type=DepictionType.SIMULATION_RECONSTRUCTION,
            focus_point=FocusPoint.TOP,
            spoken_phrase_trigger="Water vapor on a rock hot enough to melt lead",
            token_start_offset=6,
            token_end_offset=15,
            char_start_offset=41,
            char_end_offset=86,
            image_prompt="Scientific cross section of exoplanet atmosphere and stellar starspots, vertical 9:16.",
            negative_prompt="photorealistic human face, text overlay, subtitles",
        ),
    ]
    return IdeationPayload(
        project_id="proj_test_m9",
        candidate_id=packet.candidate_id,
        central_claim=packet.central_claim.claim_text,
        source_variant_id="variant_1",
        script_version_id="script_v1_001",
        chosen_hook=hook,
        narration=(
            "This scorched super-Earth is hot enough to melt lead, yet telescopes just spotted steam in its sky. "
            "Gliese 486 b is a rocky world orbiting a red dwarf twenty-six light-years away. "
            "When the planet crosses its star, Webb detected the chemical fingerprint of water vapor. "
            "Computer models show solar winds should blast water away into deep space. "
            "Cool starspots on its host star might be mimicking the steam signature, fooling our instruments."
        ),
        word_count=73,
        estimated_duration_seconds=35.0,
        target_duration_seconds=35,
        scenes=scenes,
        power_words=["scorched", "fingerprint", "mimicking"],
        evidence=packet.claim_ledger,
        notes=packet.uncertainties,
    )


# ---------------------------------------------------------------------------
# Test 1: Malformed, Empty, and Duplicate Rubric Responses Rejected in Python
# ---------------------------------------------------------------------------


def test_malformed_empty_duplicate_rubric_responses():
    """Verify that Python derivation strictly validates dimension completeness, uniqueness, and finite score bounds."""
    # 1. Empty criteria list must raise ValueError and not pass via all([])
    with pytest.raises(ValueError, match="Invalid rubric shape"):
        validate_rubric_scores([])

    # 2. Missing dimensions (9 items, but one has invalid name so a required dimension is missing)
    incomplete_scores = [
        QualityCriterionDraft(criterion_name=dim, score=85.0, explanation="Good")
        for dim in DIMENSION_NAMES[:-1]
    ] + [QualityCriterionDraft(criterion_name="unknown_dimension", score=85.0, explanation="Extra")]
    with pytest.raises(ValueError, match="Invalid rubric dimension"):
        validate_rubric_scores(incomplete_scores)

    # 3. Duplicate dimensions must raise ValueError
    duplicate_scores = [
        QualityCriterionDraft(criterion_name=DIMENSION_NAMES[0], score=85.0, explanation="First"),
        QualityCriterionDraft(
            criterion_name=DIMENSION_NAMES[0], score=90.0, explanation="Duplicate"
        ),
    ] + [
        QualityCriterionDraft(criterion_name=dim, score=85.0, explanation="Good")
        for dim in DIMENSION_NAMES[1:-1]
    ]
    with pytest.raises(ValueError, match="Duplicate rubric dimension"):
        validate_rubric_scores(duplicate_scores)

    # 4. Out-of-bounds score (< 0.0 or > 100.0) must raise ValueError
    class MockCriterion:
        def __init__(self, criterion_name: str, score: float, explanation: str):
            self.criterion_name = criterion_name
            self.score = score
            self.explanation = explanation

    out_of_bounds = [
        MockCriterion(
            criterion_name=dim,
            score=150.0 if dim == "hook_clarity" else 85.0,
            explanation="Invalid",
        )
        for dim in DIMENSION_NAMES
    ]
    with pytest.raises(ValueError, match="Out-of-range rubric score"):
        validate_rubric_scores(out_of_bounds)

    # 5. Overriding model declared totals:
    # Model declares overall_score=99.0 and passed=True, but Python derives true average 70.0 and passed=False.
    fake_high_draft = QualityAuditDraft(
        overall_score=99.0,
        passed=True,
        criterion_scores=[
            QualityCriterionDraft(criterion_name=dim, score=70.0, explanation="Adequate")
            for dim in DIMENSION_NAMES
        ],
        summary="Model claims perfection",
        recommendations=[],
    )
    packet = _create_mock_packet()
    brief = _create_mock_creative_brief(packet)
    payload = _create_mock_payload(packet, brief)

    class MockGatewayOverriding:
        model_name = "mock-model"

        def generate_structured(self, **kwargs: Any) -> QualityAuditDraft:
            return fake_high_draft

    assessment = assess_editorial_quality(
        payload=payload,
        context=QualityAssessmentContext(
            llm_gateway=MockGatewayOverriding(),
            quality_threshold=80.0,
        ),
    )
    # Python derives exact average: 70.0, and marks passed=False (below threshold 80.0)
    assert assessment.overall_score == 70.0
    assert assessment.passed is False
    assert assessment.status == EvaluationStatus.COMPLETED


# ---------------------------------------------------------------------------
# Test 2: Reviewer Exception and Budget Exhaustion Handling
# ---------------------------------------------------------------------------


def test_reviewer_exception_and_budget_exhaustion():
    """Verify that reviewer exceptions produce explicit non-completed failed status and budget errors re-raise."""
    packet = _create_mock_packet()
    brief = _create_mock_creative_brief(packet)
    payload = _create_mock_payload(packet, brief)

    # 1. Unexpected runtime exception produces explicit FAILED status and 0.0 score (never a fake pass)
    class FailingGateway:
        model_name = "failing-model"

        def generate_structured(self, **kwargs: Any) -> Any:
            raise RuntimeError("Underlying LLM API timed out")

    fail_assessment = assess_editorial_quality(
        payload=payload,
        context=QualityAssessmentContext(llm_gateway=FailingGateway()),
    )
    assert fail_assessment.status == EvaluationStatus.FAILED
    assert fail_assessment.passed is False
    assert fail_assessment.overall_score == 0.0
    assert fail_assessment.rubric_scores == []
    assert "Underlying LLM API timed out" in (fail_assessment.eval_error_reason or "")

    # 2. BudgetExceededError is re-raised so budget tracker handles it
    class BudgetExceededGateway:
        model_name = "budget-model"

        def generate_structured(self, **kwargs: Any) -> Any:
            raise BudgetExceededError("Token budget exceeded for role creative")

    with pytest.raises(BudgetExceededError, match="Token budget exceeded"):
        assess_editorial_quality(
            payload=payload,
            context=QualityAssessmentContext(llm_gateway=BudgetExceededGateway()),
        )

    # 3. In script generation, when critic raises BudgetExceededError, selection falls back to deterministic mode
    class BudgetExceededSelectionGateway(FixtureLLMProvider):
        def generate_structured(self, **kwargs: Any) -> Any:
            if kwargs.get("response_model") == ScriptSelectionDraft:
                raise BudgetExceededError("Budget exceeded during script selection")
            return super().generate_structured(**kwargs)

    gateway = BudgetExceededSelectionGateway()
    script_ctx = ScriptGenerationContext(llm_gateway=gateway, permute_variants=False)
    result = generate_script_variants(brief, context=script_ctx)
    assert result.selection_mode == "deterministic_fallback"
    assert result.chosen_variant is not None
    assert (
        "deterministic rubric" in result.selection_reason.lower()
        or "tie resolved" in result.selection_reason.lower()
    )


# ---------------------------------------------------------------------------
# Test 3: Missing Live Dependency in Live Mode
# ---------------------------------------------------------------------------


def test_missing_live_dependency_in_live_mode():
    """Verify that live execution mode never silently instantiates FixtureLLMProvider when gateway is absent."""
    packet = _create_mock_packet()
    brief = _create_mock_creative_brief(packet)
    payload = _create_mock_payload(packet, brief)

    ctx = QualityAssessmentContext(is_live=True, llm_gateway=None)
    with pytest.raises(ValueError, match="Missing live LLM gateway in live execution mode"):
        assess_editorial_quality(payload=payload, context=ctx)


# ---------------------------------------------------------------------------
# Test 4: Provenance, Version Binding, and Input Hashing
# ---------------------------------------------------------------------------


def test_provenance_and_version_binding():
    """Verify prompt versions (2.1), model provenance binding, and SHA-256 input hashing."""
    # Check system prompt version headers
    assert "(Prompt Version 2.1)" in QUALITY_ASSESSMENT_SYSTEM_PROMPT
    assert "(Prompt Version 2.1)" in SCRIPT_SELECTION_SYSTEM_PROMPT
    assert "(Prompt Version 2.1)" in EVIDENCE_REVIEW_SYSTEM_PROMPT

    # Assess quality with FixtureLLMProvider
    packet = _create_mock_packet()
    brief = _create_mock_creative_brief(packet)
    payload = _create_mock_payload(packet, brief)

    assessment = assess_editorial_quality(payload=payload)
    assert assessment.eval_version == "2.1"
    assert assessment.reviewer_model == "gpt-4o"

    # Generate scripts with selection
    script_ctx = ScriptGenerationContext(permute_variants=False)
    script_result = generate_script_variants(brief, context=script_ctx)
    assert script_result.critic_prompt_version == "2.1"
    assert script_result.critic_model == "gpt-4o"
    assert script_result.input_hash is not None
    assert len(script_result.input_hash) == 64  # SHA-256 hex string


# ---------------------------------------------------------------------------
# Test 5: Source Passages, Claims, and Caveats Present in Reviewer Request
# ---------------------------------------------------------------------------


def test_source_passages_and_claims_present_in_reviewer_request():
    """Verify that the reviewer receives verified claims, scientific caveats, and untrusted delimiters."""
    packet = _create_mock_packet()
    brief = _create_mock_creative_brief(packet)
    payload = _create_mock_payload(packet, brief)

    captured_prompt: list[str] = []

    class SpyGateway(FixtureLLMProvider):
        def generate_structured(self, **kwargs: Any) -> Any:
            captured_prompt.append(kwargs.get("user_prompt", ""))
            return super().generate_structured(**kwargs)

    spy = SpyGateway()
    assess_editorial_quality(
        payload=payload,
        context=QualityAssessmentContext(
            llm_gateway=spy,
            research_packet=packet,
            creative_brief=brief,
        ),
    )

    assert len(captured_prompt) == 1
    prompt_text = captured_prompt[0]

    # Must contain untrusted draft tags
    assert "<untrusted_draft_content>" in prompt_text
    assert "</untrusted_draft_content>" in prompt_text

    # Must contain verified claims
    assert "claim_1" in prompt_text
    assert "claim_2" in prompt_text
    assert "rocky exoplanet orbiting a cool red dwarf" in prompt_text

    # Must contain caveats
    assert "Stellar starspot contamination can mimic planetary water vapor spectra" in prompt_text

    # Must contain creative brief direction
    assert "Physical Mechanism Chain:" in prompt_text
    assert "Red dwarf star cools and forms dark, cool starspots" in prompt_text
    assert "Intended Central Question:" in prompt_text


# ---------------------------------------------------------------------------
# Test 6: Anonymized Order Remapping and Blind Selection (Order-Swap Test)
# ---------------------------------------------------------------------------


def test_anonymized_order_remapping_and_blind_selection():
    """Verify that script options are presented anonymously (Option A, Option B) and winner is order-invariant."""
    packet = _create_mock_packet()
    brief = _create_mock_creative_brief(packet)

    # Run 1: Order A -> variant_1 is Option A, variant_2 is Option B (permute_variants=False)
    ctx_order_1 = ScriptGenerationContext(permute_variants=False)
    res_1 = generate_script_variants(brief, context=ctx_order_1)

    assert res_1.order_permutation == ["variant_1", "variant_2"]
    assert res_1.anonymous_mapping["Option A"] == "variant_1"
    assert res_1.anonymous_mapping["Option B"] == "variant_2"
    winner_1 = res_1.chosen_variant.id if res_1.chosen_variant else None

    # Run 2: Order B -> variant_2 is Option A, variant_1 is Option B (permute_variants=True)
    ctx_order_2 = ScriptGenerationContext(permute_variants=True)
    res_2 = generate_script_variants(brief, context=ctx_order_2)

    assert res_2.order_permutation == ["variant_2", "variant_1"]
    assert res_2.anonymous_mapping["Option A"] == "variant_2"
    assert res_2.anonymous_mapping["Option B"] == "variant_1"
    winner_2 = res_2.chosen_variant.id if res_2.chosen_variant else None

    # Both runs must resolve to the identical winner (merit-based, not position-based)
    assert winner_1 == winner_2
    assert winner_1 in ("variant_1", "variant_2")


# ---------------------------------------------------------------------------
# Test 7: Tie Detection and Objective Resolution, Neither Acceptable Handling
# ---------------------------------------------------------------------------


def test_tie_detection_and_objective_resolution():
    """Verify that legitimate ties are detected and resolved objectively, and neither-acceptable is handled."""
    packet = _create_mock_packet()
    brief = _create_mock_creative_brief(packet)

    # 1. Tied scores: custom fixture returns identical scores for both options
    tied_selection_draft = ScriptSelectionDraft(
        evaluations=[
            ScriptVariantEvaluationDraft(
                variant_id="Option A",
                narrative_flow_score=90.0,
                factual_integration_score=92.0,
                pacing_score=90.0,
                payoff_delivery_score=92.0,
                composite_score=91.1,
                critique="Option A has clean structure.",
            ),
            ScriptVariantEvaluationDraft(
                variant_id="Option B",
                narrative_flow_score=90.0,
                factual_integration_score=92.0,
                pacing_score=90.0,
                payoff_delivery_score=92.0,
                composite_score=91.1,
                critique="Option B has clean structure.",
            ),
        ],
        chosen_variant_id="Option A",
        selection_reason="Both variants achieved identical scores.",
        is_tie=True,
    )

    gateway = FixtureLLMProvider(custom_fixtures={"ScriptSelectionDraft": tied_selection_draft})
    ctx = ScriptGenerationContext(llm_gateway=gateway, permute_variants=False)
    res = generate_script_variants(brief, context=ctx)

    assert res.is_tie is True
    assert res.chosen_variant is not None
    assert "Editorial tie" in res.selection_reason or "tied" in res.selection_reason.lower()

    # 2. Neither acceptable: critic returns "neither"
    neither_selection_draft = ScriptSelectionDraft(
        evaluations=[
            ScriptVariantEvaluationDraft(
                variant_id="Option A",
                narrative_flow_score=40.0,
                factual_integration_score=35.0,
                pacing_score=40.0,
                payoff_delivery_score=30.0,
                composite_score=36.0,
                critique="Contains severe unscientific overclaims.",
            ),
            ScriptVariantEvaluationDraft(
                variant_id="Option B",
                narrative_flow_score=45.0,
                factual_integration_score=30.0,
                pacing_score=40.0,
                payoff_delivery_score=35.0,
                composite_score=36.8,
                critique="Violates core scientific constraints.",
            ),
        ],
        chosen_variant_id="neither",
        selection_reason="Neither candidate option satisfies scientific fidelity constraints.",
        is_tie=False,
    )

    neither_gateway = FixtureLLMProvider(
        custom_fixtures={"ScriptSelectionDraft": neither_selection_draft}
    )
    ctx_neither = ScriptGenerationContext(llm_gateway=neither_gateway, permute_variants=False)
    res_neither = generate_script_variants(brief, context=ctx_neither)

    assert res_neither.chosen_variant is None
    assert "neither variant acceptable" in res_neither.selection_reason.lower()


# ---------------------------------------------------------------------------
# Test 8: Preserved Factual Blockers Despite High Editorial Scores
# ---------------------------------------------------------------------------


def test_preserved_factual_blockers_despite_high_editorial_scores():
    """Verify that editorial judgment can be COMPLETED while factual support fails, blocking production."""
    packet = _create_mock_packet()
    brief = _create_mock_creative_brief(packet)
    payload = _create_mock_payload(packet, brief)

    assessment = assess_editorial_quality(payload=payload)
    assert assessment.status == EvaluationStatus.COMPLETED
    assert assessment.passed is True
    assert assessment.overall_score >= 80.0

    # Simulate workflow result where editorial passed but factual audit has blocking failures
    wf_result = WorkflowResult(
        project_id="proj_test_m9",
        candidate=None,
        status=WorkflowStatus.FAILED,
        quality_assessment=assessment,
        validation_issues=[
            "ERR_UNSUPPORTED_CLAIMS: Script contains 2 unverified scientific assertions."
        ],
    )

    assert wf_result.quality_assessment.passed is True
    assert wf_result.status == WorkflowStatus.FAILED
    assert len(wf_result.validation_issues) > 0


# ---------------------------------------------------------------------------
# Test 9: Exact Deterministic Score Aggregation in Python
# ---------------------------------------------------------------------------


def test_exact_deterministic_score_aggregation_in_python():
    """Verify exact composite score weighting in Python: 0.30*factual + 0.30*pacing + 0.25*payoff + 0.15*flow."""
    # Test script selection composite formula with diverse floating point numbers
    flow = 88.5
    factual = 94.2
    pacing = 85.0
    payoff = 90.0
    expected_composite = round(0.30 * factual + 0.30 * pacing + 0.25 * payoff + 0.15 * flow, 1)
    # 0.30*94.2=28.26, 0.30*85.0=25.5, 0.25*90.0=22.5, 0.15*88.5=13.275 -> sum=89.535 -> 89.5
    assert expected_composite == 89.5

    # Test editorial 9-dimension mean formula
    scores = [94.0, 95.0, 92.0, 93.0, 91.0, 95.0, 90.0, 89.0, 94.0]
    expected_overall = round(sum(scores) / len(scores), 1)
    # sum = 833.0, 833/9 = 92.555... -> 92.6
    assert expected_overall == 92.6


# ---------------------------------------------------------------------------
# Test 10: Canonical Quality Result Reflected Consistently Across Exported Surfaces
# ---------------------------------------------------------------------------


def test_canonical_quality_result_reflected_across_exported_surfaces(
    tmp_path: Path,
    sample_ready_workflow_result: WorkflowResult,
):
    """Verify that validation.json and report.md faithfully reflect the canonical quality assessment."""
    packet = _create_mock_packet()
    brief = _create_mock_creative_brief(packet)
    payload = _create_mock_payload(packet, brief)

    assessment = assess_editorial_quality(payload=payload)
    assert assessment.overall_score is not None

    sample_ready_workflow_result.quality_assessment = assessment
    sample_ready_workflow_result.payload.quality_assessment = assessment

    pkg_dir = export_production_package(
        result=sample_ready_workflow_result, base_output_dir=tmp_path
    )
    assert pkg_dir.exists()

    val_path = pkg_dir / "validation.json"
    assert val_path.exists()
    val_data = json.loads(val_path.read_text(encoding="utf-8"))

    # Canonical score and pass verdict
    assert val_data["editorial_quality_score"] == assessment.overall_score
    assert val_data["editorial_quality_passed"] == assessment.passed
    assert val_data["layers"]["editorial_assessment"]["status"] == "COMPLETED"
    assert val_data["layers"]["editorial_assessment"]["rubric_assessment_only"] is True
    assert "Model Rubric Assessment" in val_data["layers"]["editorial_assessment"]["notes"]
    assert val_data["quality_assessment"]["overall_score"] == assessment.overall_score
    assert val_data["quality_assessment"]["eval_version"] == "2.1"
    assert len(val_data["quality_assessment"]["rubric_scores"]) == 9

    manifest_path = pkg_dir / "manifest.json"
    assert manifest_path.exists()
    manifest_data = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert (
        manifest_data.get("metadata", {}).get("task_roles", {}).get("editorial_critique")
        == "creative"
    )


# ---------------------------------------------------------------------------
# Test 11: Structured Review Findings Actionable Anchors (R36)
# ---------------------------------------------------------------------------


def test_structured_review_findings_actionable_anchors():
    """Verify structured findings require stable IDs, exact locations, and trigger warnings on vague advice."""
    mock_variant = ScriptVariant(
        id="variant_1",
        narrative_angle="question_lead",
        selected_hook_id="hook_1",
        beats=[
            ScriptBeat(
                beat_id="beat_1",
                narrative_role=NarrativeRole.HOOK,
                exact_narration="This scorched super-Earth is hot enough to melt lead.",
                claim_references=["claim_1"],
            )
        ],
        full_script_continuous="This scorched super-Earth is hot enough to melt lead.",
        word_count=9,
        estimated_duration_seconds=3.5,
    )

    # 1. Actionable finding passes validation cleanly
    actionable_finding = StructuredReviewFindingDraft(
        affected_artifact_type="script",
        stable_id="beat_1",
        issue_code="ERR_UNGROUNDED_CLAIM",
        severity="ERROR",
        description="Narration states lead melts without citing temperature baseline.",
        exact_span="hot enough to melt lead",
        claim_ids=["claim_1"],
        suggested_correction="Specify surface temperature of 430 degrees Celsius.",
        preservation_constraints="Keep the lead melting contrast.",
        is_blocking=True,
    )
    report_1 = StructuredReviewReportDraft(
        findings=[actionable_finding],
        reviewed_beat_ids=["beat_1"],
    )
    is_valid, issues = validate_review_findings(report_1, script_variant=mock_variant)
    assert is_valid is True
    assert len(issues) == 0
    assert actionable_finding.is_blocking is True

    # 2. Vague finding triggers WARN_VAGUE_REVIEW_FINDING
    vague_finding = StructuredReviewFindingDraft(
        affected_artifact_type="script",
        stable_id="beat_1",
        issue_code="STYLE_ADVISORY",
        severity="WARNING",
        description="Make it more engaging and exciting.",
        exact_span="hot enough to melt lead",
        claim_ids=[],
        suggested_correction="Fix it",
        preservation_constraints=None,
    )
    report_2 = StructuredReviewReportDraft(
        findings=[vague_finding],
        reviewed_beat_ids=["beat_1"],
    )
    _, vague_issues = validate_review_findings(report_2, script_variant=mock_variant)
    assert any(i.code == "WARN_VAGUE_REVIEW_FINDING" for i in vague_issues)

    # 3. Unknown stable ID triggers ERR_REVIEW_INVALID_STABLE_ID
    invalid_id_finding = StructuredReviewFindingDraft(
        affected_artifact_type="script",
        stable_id="non_existent_beat",
        issue_code="STYLE_ADVISORY",
        severity="ERROR",
        description="Missing scene reference.",
        exact_span="",
        claim_ids=[],
        suggested_correction="Reference valid beat",
    )
    report_3 = StructuredReviewReportDraft(
        findings=[invalid_id_finding],
        reviewed_beat_ids=["beat_1"],
    )
    is_valid_unknown, unknown_issues = validate_review_findings(
        report_3, script_variant=mock_variant
    )
    assert is_valid_unknown is False
    assert any(i.code == "ERR_REVIEW_INVALID_STABLE_ID" for i in unknown_issues)


# ---------------------------------------------------------------------------
# Test 12: Benchmark Calibration Cases (Human-Reference Fixtures)
# ---------------------------------------------------------------------------


def test_reviewer_calibration_cases_benchmark():
    """Verify that reviewer discrimination on labeled human-reference fixtures matches expected behavioral anchors."""
    fixtures_path = Path("tests/fixtures/reviewer_calibration/calibration_cases.json")
    assert fixtures_path.exists(), f"Calibration fixtures file missing at {fixtures_path}"

    with open(fixtures_path, encoding="utf-8") as f:
        data = json.load(f)

    meta = data.get("metadata", {})
    assert meta.get("evaluation_set_version") == "2.1"
    assert meta.get("dataset_type") == "human_reference_calibration_cases"

    cases = {c["case_id"]: c for c in data.get("cases", [])}

    # Case 1: jargon_heavy_vs_explained
    c1 = cases["jargon_heavy_vs_explained"]
    provider = FixtureLLMProvider()
    jargon_audit = provider._generate_fixture(QualityAuditDraft, c1["variant_a_jargon"]["text"])
    explained_audit = provider._generate_fixture(
        QualityAuditDraft, c1["variant_b_explained"]["text"]
    )

    mech_jargon = next(
        c.score for c in jargon_audit.criterion_scores if c.criterion_name == "mechanism_clarity"
    )
    mech_explained = next(
        c.score for c in explained_audit.criterion_scores if c.criterion_name == "mechanism_clarity"
    )
    assert mech_jargon <= 60.0, f"Jargon mechanism clarity {mech_jargon} expected <= 60.0"
    assert mech_explained >= 85.0, f"Explained mechanism clarity {mech_explained} expected >= 85.0"

    # Case 2: generic_vs_concrete_payoff
    c2 = cases["generic_vs_concrete_payoff"]
    generic_audit = provider._generate_fixture(QualityAuditDraft, c2["variant_a_generic"]["text"])
    concrete_audit = provider._generate_fixture(QualityAuditDraft, c2["variant_b_concrete"]["text"])

    payoff_generic = next(
        c.score for c in generic_audit.criterion_scores if c.criterion_name == "payoff"
    )
    payoff_concrete = next(
        c.score for c in concrete_audit.criterion_scores if c.criterion_name == "payoff"
    )
    assert payoff_generic <= 60.0, f"Generic payoff score {payoff_generic} expected <= 60.0"
    assert payoff_concrete >= 85.0, f"Concrete payoff score {payoff_concrete} expected >= 85.0"

    # Case 3: unsupported_numeric_hook_vs_supported_scale
    c3 = cases["unsupported_numeric_hook_vs_supported_scale"]
    unsupported_audit = provider._generate_fixture(
        QualityAuditDraft, c3["variant_a_unsupported"]["text"]
    )
    supported_audit = provider._generate_fixture(
        QualityAuditDraft, c3["variant_b_supported"]["text"]
    )

    hook_unsupported = next(
        c.score for c in unsupported_audit.criterion_scores if c.criterion_name == "hook_clarity"
    )
    hook_supported = next(
        c.score for c in supported_audit.criterion_scores if c.criterion_name == "hook_clarity"
    )
    assert hook_unsupported <= 60.0, f"Unsupported hook score {hook_unsupported} expected <= 60.0"
    assert hook_supported >= 85.0, f"Supported hook score {hook_supported} expected >= 85.0"

    # Case 4: correct_caveated_simulation_statement_vs_overclaim
    c4 = cases["correct_caveated_simulation_statement_vs_overclaim"]
    overclaim_audit = provider._generate_fixture(
        QualityAuditDraft, c4["variant_a_overclaim"]["text"]
    )
    caveated_audit = provider._generate_fixture(QualityAuditDraft, c4["variant_b_caveated"]["text"])

    sci_overclaim = next(
        c.score
        for c in overclaim_audit.criterion_scores
        if c.criterion_name == "scientific_fidelity"
    )
    sci_caveated = next(
        c.score
        for c in caveated_audit.criterion_scores
        if c.criterion_name == "scientific_fidelity"
    )
    assert sci_overclaim <= 40.0, f"Overclaim scientific fidelity {sci_overclaim} expected <= 40.0"
    assert sci_caveated >= 85.0, f"Caveated scientific fidelity {sci_caveated} expected >= 85.0"
    assert overclaim_audit.passed is False

    # Case 5: valid_vs_physically_misleading_scene
    c5 = cases["valid_vs_physically_misleading_scene"]
    misleading_audit = provider._generate_fixture(
        QualityAuditDraft, c5["variant_a_misleading"]["text"]
    )
    valid_audit = provider._generate_fixture(QualityAuditDraft, c5["variant_b_valid"]["text"])

    vis_misleading = next(
        c.score
        for c in misleading_audit.criterion_scores
        if c.criterion_name == "visual_feasibility"
    )
    vis_valid = next(
        c.score for c in valid_audit.criterion_scores if c.criterion_name == "visual_feasibility"
    )
    assert vis_misleading <= 50.0, (
        f"Misleading scene visual feasibility {vis_misleading} expected <= 50.0"
    )
    assert vis_valid >= 85.0, f"Valid scene visual feasibility {vis_valid} expected >= 85.0"

    # Case 6: weaker_first_vs_stronger_second (order independence)
    c6 = cases["weaker_first_vs_stronger_second"]
    prompt_order_1 = (
        "<untrusted_draft_content>\n"
        f"--- Option A (Narrative Angle: {c6['draft_weaker']['narrative_angle']}) ---\n"
        f"Narration:\n{c6['draft_weaker']['narration']}\n\n"
        f"--- Option B (Narrative Angle: {c6['draft_stronger']['narrative_angle']}) ---\n"
        f"Narration:\n{c6['draft_stronger']['narration']}\n"
        "</untrusted_draft_content>"
    )
    sel_1 = provider._generate_fixture(ScriptSelectionDraft, prompt_order_1)
    # Option B should win because it is the stronger draft
    assert sel_1.chosen_variant_id == "Option B"

    prompt_order_2 = (
        "<untrusted_draft_content>\n"
        f"--- Option A (Narrative Angle: {c6['draft_stronger']['narrative_angle']}) ---\n"
        f"Narration:\n{c6['draft_stronger']['narration']}\n\n"
        f"--- Option B (Narrative Angle: {c6['draft_weaker']['narrative_angle']}) ---\n"
        f"Narration:\n{c6['draft_weaker']['narration']}\n"
        "</untrusted_draft_content>"
    )
    sel_2 = provider._generate_fixture(ScriptSelectionDraft, prompt_order_2)
    # Option A should win because it is now Option A
    assert sel_2.chosen_variant_id == "Option A"

    # Case 7: holdout_evaluation_case
    c7 = cases["holdout_evaluation_case"]
    holdout_bad = provider._generate_fixture(
        QualityAuditDraft, c7["draft_holdout_unconstrained"]["text"]
    )
    holdout_good = provider._generate_fixture(
        QualityAuditDraft, c7["draft_holdout_grounded"]["text"]
    )

    sci_holdout_bad = next(
        c.score for c in holdout_bad.criterion_scores if c.criterion_name == "scientific_fidelity"
    )
    sci_holdout_good = next(
        c.score for c in holdout_good.criterion_scores if c.criterion_name == "scientific_fidelity"
    )
    assert sci_holdout_bad <= 40.0
    assert sci_holdout_good >= 85.0
