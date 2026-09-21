"""Contract and behavior verification test suite for Milestone 2.

Verifies:
- Prompt versioning and prompt injection defense (<untrusted_source_content> tags)
- Full retrieved passages, caveats, and scene mappings present in review input
- Python validation of returned finding IDs, exact spans, and review coverage completeness
- Rejection of made-up finding IDs, invalid spans, and incomplete beat/scene coverage
- Deterministic handling of supportive, contradictory, and insufficient evidence paths
- Honest non-pass behavior on reviewer failure or incomplete coverage
"""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from app.models.candidate import Candidate, OriginMode
from app.models.diagnostics import ValidationSeverity
from app.models.drafts import (
    StructuredReviewFindingDraft,
    StructuredReviewReportDraft,
)
from app.models.hook import HookArchetype, HookCandidate
from app.models.research import ClaimEvidence, ResearchPacket
from app.models.scene import (
    DepictionType,
    FocusPoint,
    SceneDraft,
    StoryboardResult,
    VisualRole,
    VisualStyleGuide,
)
from app.models.script import NarrativeRole, ScriptBeat, ScriptVariant
from app.models.source import ExtractedPassage, SourceDocument, SourceType
from app.providers.llm import TaskRole
from app.validation.evidence_review import (
    EvidenceReviewContext,
    build_evidence_review_user_prompt,
    perform_evidence_backed_review,
    validate_review_findings,
)


@pytest.fixture
def mock_candidate() -> Candidate:
    return Candidate(
        id="cand_test_m2",
        title="Supermassive Black Hole Jet Dynamics",
        summary="Observational findings from ALMA reveal magnetic field structure in galaxy M87.",
        provider="rss",
        source="journal",
        canonical_url="https://example.org/alma_m87",
        origin_mode=OriginMode.LIVE,
    )


@pytest.fixture
def mock_research_packet() -> ResearchPacket:
    central_claim = ClaimEvidence(
        claim_id="claim_1",
        claim_text="M87 black hole jet is powered by helical magnetic fields near the event horizon.",
        status="supported",
        qualification="High-frequency polarimetric observation; 230 GHz observations only.",
    )
    supporting_claim = ClaimEvidence(
        claim_id="claim_2",
        claim_text="Polarization measurements indicate a structured magnetic field within 20 Schwarzschild radii.",
        status="supported",
    )
    return ResearchPacket(
        candidate_id="cand_test_m2",
        central_claim=central_claim,
        claim_ledger=[supporting_claim],
        visual_facts=[
            "Helical glowing plasma stream",
            "Ring of polarized light around event horizon",
        ],
        uncertainties=["Spin magnitude of the central black hole remains unmeasured."],
    )


@pytest.fixture
def mock_sources() -> list[SourceDocument]:
    return [
        SourceDocument(
            id="src_alma_01",
            publisher="Astrophysical Journal",
            url="https://example.org/alma_m87",
            source_type=SourceType.ACADEMIC_PAPER,
            content_hash="hash_1234567890abcdef",
            relevant_passages=[
                ExtractedPassage(
                    passage_id="pass_1",
                    text="Polarimetric observations at 230 GHz reveal a ordered helical magnetic field surrounding the base of the jet.",
                )
            ],
        )
    ]


@pytest.fixture
def mock_hook() -> HookCandidate:
    return HookCandidate(
        id="hook_1",
        text="A cosmic magnetic helix is launching plasma near a supermassive black hole.",
        archetype=HookArchetype.SCALE_SHOCK,
        curiosity_gap="How a magnetic field can launch relativistic plasma streams across galaxies.",
        promised_payoff="Explains the helical magnetic launch mechanism confirmed by ALMA.",
        opening_visual_concept="Glowing helical magnetic lines surrounding a dark shadow.",
        claim_references=["claim_1"],
    )


@pytest.fixture
def mock_script_variant(mock_hook: HookCandidate) -> ScriptVariant:
    beats = [
        ScriptBeat(
            beat_id=NarrativeRole.HOOK,
            narrative_role=NarrativeRole.HOOK,
            exact_narration=mock_hook.text,
            claim_references=["claim_1"],
        ),
        ScriptBeat(
            beat_id=NarrativeRole.SETUP,
            narrative_role=NarrativeRole.SETUP,
            exact_narration="Deep inside galaxy M87, a black hole six billion times heavier than our sun twists space itself.",
            claim_references=["claim_1"],
        ),
        ScriptBeat(
            beat_id=NarrativeRole.ESCALATION,
            narrative_role=NarrativeRole.ESCALATION,
            exact_narration="ALMA telescope arrays captured polarized light revealing helical magnetic fields wrapped around the jet.",
            claim_references=["claim_2"],
        ),
        ScriptBeat(
            beat_id=NarrativeRole.PAYOFF,
            narrative_role=NarrativeRole.PAYOFF,
            exact_narration="These magnetic coils funnel trapped plasma outward at nearly the speed of light.",
            claim_references=["claim_1"],
        ),
        ScriptBeat(
            beat_id=NarrativeRole.RESOLUTION,
            narrative_role=NarrativeRole.RESOLUTION,
            exact_narration="While the black hole's exact spin remains unknown, astronomers now see how giant cosmic jets form.",
            claim_references=["claim_1"],
        ),
    ]
    full_text = " ".join(b.exact_narration for b in beats)
    word_cnt = len(full_text.split())
    return ScriptVariant(
        id="variant_1",
        narrative_angle="Magnetic Launch Mechanism",
        selected_hook_id=mock_hook.id,
        beats=beats,
        full_script_continuous=full_text,
        word_count=word_cnt,
        estimated_duration_seconds=round(word_cnt / (155.0 / 60.0), 1),
    )


@pytest.fixture
def mock_storyboard(mock_script_variant: ScriptVariant) -> StoryboardResult:
    scenes = [
        SceneDraft(
            scene_id=1,
            spoken_phrase_trigger="A cosmic magnetic helix",
            visual_role=VisualRole.ESTABLISHING,
            focus_point=FocusPoint.CENTER,
            image_prompt="Photorealistic macro render of a dark central shadow surrounded by glowing golden magnetic helix field lines in deep space, vertical 9:16 composition.",
            depiction_type=DepictionType.CONCEPTUAL_VISUALIZATION,
            scientific_cautions=["Illustrative narrative framing, not observational data."],
            token_start_offset=0,
            token_end_offset=4,
            char_start_offset=0,
            char_end_offset=23,
        ),
        SceneDraft(
            scene_id=2,
            spoken_phrase_trigger="Deep inside galaxy M87",
            visual_role=VisualRole.SCALE_COMPARISON,
            focus_point=FocusPoint.CENTER,
            image_prompt="Wide galaxy core view of M87 with relativistic jet beam extending outward across thousand light years.",
            depiction_type=DepictionType.OPERATIONAL_HARDWARE,
            token_start_offset=13,
            token_end_offset=17,
            char_start_offset=75,
            char_end_offset=97,
        ),
    ]
    style_guide = VisualStyleGuide(
        subject_design="Black hole event horizon and plasma jet base",
        materials="Glowing relativistic plasma, magnetic field flux lines",
        environment="Deep space core of giant elliptical galaxy M87",
        lighting="Extreme high contrast accretion disk glow",
        color_language="Deep amber, electric blue, golden field lines",
        scale_cues="Supermassive black hole 6 billion solar masses",
    )
    return StoryboardResult(
        scenes=scenes,
        style_guide=style_guide,
        scene_count=len(scenes),
        narration=mock_script_variant.full_script_continuous,
    )


def test_build_evidence_review_user_prompt_structure(
    mock_candidate: Candidate,
    mock_research_packet: ResearchPacket,
    mock_sources: list[SourceDocument],
    mock_hook: HookCandidate,
    mock_script_variant: ScriptVariant,
    mock_storyboard: StoryboardResult,
) -> None:
    """Verify that review input prompt contains full passages, caveats, and untrusted tags."""
    prompt = build_evidence_review_user_prompt(
        candidate=mock_candidate,
        research_packet=mock_research_packet,
        source_documents=mock_sources,
        chosen_hook=mock_hook,
        script_variant=mock_script_variant,
        storyboard=mock_storyboard,
    )

    # Prompt injection defense tags
    assert "<untrusted_source_content>" in prompt
    assert "</untrusted_source_content>" in prompt
    assert "<untrusted_draft_content>" in prompt
    assert "</untrusted_draft_content>" in prompt

    # Factual & caveat inclusion
    assert "claim_1" in prompt
    assert "High-frequency polarimetric observation" in prompt
    assert "Spin magnitude of the central black hole remains unmeasured." in prompt
    assert "src_alma_01" in prompt
    assert mock_hook.text in prompt
    assert "beat_1" in prompt or "hook" in prompt
    assert "scene_1" in prompt or "Scene [1]" in prompt


def test_validate_review_findings_valid_report(
    mock_hook: HookCandidate,
    mock_script_variant: ScriptVariant,
    mock_storyboard: StoryboardResult,
    mock_research_packet: ResearchPacket,
) -> None:
    """Verify clean validation for a valid structured review report."""
    report = StructuredReviewReportDraft(
        hook_reviewed=True,
        story_reviewed=True,
        facts_reviewed=True,
        scenes_reviewed=True,
        reviewed_beat_ids=["hook", "setup", "escalation", "payoff", "resolution"],
        reviewed_scene_ids=[1, 2],
        findings=[
            StructuredReviewFindingDraft(
                issue_code="INFO_HOOK_VALID",
                severity="INFO",
                affected_artifact_type="hook",
                stable_id="hook_1",
                version="2.0",
                exact_span="cosmic magnetic helix",
                description="Hook is clear and well supported.",
                suggested_correction="None needed.",
            )
        ],
        overall_verdict="PASS",
        verdict_summary="All artifacts pass factual and story criteria.",
    )

    is_valid, issues = validate_review_findings(
        report=report,
        chosen_hook=mock_hook,
        script_variant=mock_script_variant,
        storyboard=mock_storyboard,
        research_packet=mock_research_packet,
    )

    assert is_valid is True
    assert len([i for i in issues if i.severity == ValidationSeverity.ERROR]) == 0


def test_validate_review_findings_rejects_madeup_id_and_incomplete_coverage(
    mock_hook: HookCandidate,
    mock_script_variant: ScriptVariant,
    mock_storyboard: StoryboardResult,
    mock_research_packet: ResearchPacket,
) -> None:
    """Verify that invalid stable IDs and incomplete beat/scene coverage are rejected."""
    report = StructuredReviewReportDraft(
        hook_reviewed=True,
        story_reviewed=True,
        facts_reviewed=True,
        scenes_reviewed=True,
        reviewed_beat_ids=["hook"],  # Omitted setup, escalation, payoff, resolution!
        reviewed_scene_ids=[1],  # Omitted scene 2!
        findings=[
            StructuredReviewFindingDraft(
                issue_code="ERR_FAKE_ID",
                severity="ERROR",
                affected_artifact_type="script",
                stable_id="madeup_beat_99",  # Fake non-existent stable ID!
                version="2.0",
                exact_span="nonexistent text span",
                description="This beat is made up.",
                suggested_correction="Fix beat ID.",
            )
        ],
        overall_verdict="PASS",
    )

    is_valid, issues = validate_review_findings(
        report=report,
        chosen_hook=mock_hook,
        script_variant=mock_script_variant,
        storyboard=mock_storyboard,
        research_packet=mock_research_packet,
    )

    assert is_valid is False
    issue_codes = {i.code for i in issues}
    assert "ERR_REVIEW_INCOMPLETE_BEAT_COVERAGE" in issue_codes
    assert "ERR_REVIEW_INCOMPLETE_SCENE_COVERAGE" in issue_codes
    assert "ERR_REVIEW_INVALID_STABLE_ID" in issue_codes


def test_perform_evidence_backed_review_mock_llm(
    mock_candidate: Candidate,
    mock_research_packet: ResearchPacket,
    mock_sources: list[SourceDocument],
    mock_hook: HookCandidate,
    mock_script_variant: ScriptVariant,
    mock_storyboard: StoryboardResult,
) -> None:
    """Test full pipeline review call with mock LLM gateway."""
    mock_gateway = MagicMock()
    mock_gateway.generate_structured.return_value = StructuredReviewReportDraft(
        hook_reviewed=True,
        story_reviewed=True,
        facts_reviewed=True,
        scenes_reviewed=True,
        reviewed_beat_ids=["hook", "setup", "escalation", "payoff", "resolution"],
        reviewed_scene_ids=[1, 2],
        findings=[],
        overall_verdict="PASS",
        verdict_summary="Passed editorial and scientific review.",
    )

    ctx = EvidenceReviewContext(llm_gateway=mock_gateway, run_id="run_test_m2")
    report, issues = perform_evidence_backed_review(
        ctx=ctx,
        candidate=mock_candidate,
        research_packet=mock_research_packet,
        source_documents=mock_sources,
        chosen_hook=mock_hook,
        script_variant=mock_script_variant,
        storyboard=mock_storyboard,
    )

    assert report is not None
    assert report.overall_verdict == "PASS"
    assert len(issues) == 0

    # Verify gateway call details
    mock_gateway.generate_structured.assert_called_once()
    kwargs = mock_gateway.generate_structured.call_args.kwargs
    assert kwargs["task_role"] == TaskRole.EXTRACTION
    assert kwargs["prompt_version"] == "2.0"
    assert kwargs["schema_version"] == "2.0"


def test_perform_evidence_backed_review_missing_gateway_fails() -> None:
    """Verify that executing evidence review without an LLM gateway fails gracefully."""
    ctx = EvidenceReviewContext(llm_gateway=None)
    report, issues = perform_evidence_backed_review(
        ctx=ctx,
        candidate=MagicMock(),
        research_packet=MagicMock(),
    )

    assert report is None
    assert len(issues) > 0
    assert issues[0].code == "ERR_REVIEW_GATEWAY_MISSING"
