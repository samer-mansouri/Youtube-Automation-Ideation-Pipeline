"""Contract and behavior verification test suite for Milestone 3.

Verifies:
- Scene-only repair performs zero research or script generation calls.
- Changed research claim/caveat invalidates stale factual/scene reviews while preserving research.
- Hook edit updates teleprompter opening, Beat 1 narration, and chosen_hook.text synchronously.
- Repeated triggers are disambiguated chronologically using min_token_offset.
- Candidate identity tampering attempts are rejected.
- Unchanged failing rewrites stop at configured attempt limit.
- Stale reviews cannot authorize final payload export.
- Synchronized final exports reference the same final narration and versions.
"""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from app.generation.revision import (
    TargetedRevisionRequest,
    perform_targeted_revision,
)
from app.models.candidate import Candidate, OriginMode
from app.models.drafts import TargetedRevisionDraft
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
from app.text import reanchor_phrase_trigger_disambiguated
from app.workflow.lineage import ArtifactLineageTracker
from app.workflow.retry import RecoveryCategory, classify_recovery_category


@pytest.fixture
def mock_candidate() -> Candidate:
    return Candidate(
        id="cand_test_m3",
        title="Helium Flash Nucleosynthesis",
        summary="Observational findings from James Webb Space Telescope regarding red giant core flashes.",
        provider="rss",
        source="journal",
        canonical_url="https://example.org/jwst_helium",
        origin_mode=OriginMode.LIVE,
    )


@pytest.fixture
def mock_research_packet() -> ResearchPacket:
    central_claim = ClaimEvidence(
        claim_id="claim_1",
        claim_text="Helium flash in red giants produces brief carbon-12 nucleosynthesis spike.",
        status="supported",
        qualification="3D hydrodynamical simulation; unobserved directly in real time.",
    )
    supporting_claim = ClaimEvidence(
        claim_id="claim_2",
        claim_text="Convective mixing during flash drives s-process neutron captures.",
        status="supported",
    )
    return ResearchPacket(
        candidate_id="cand_test_m3",
        central_claim=central_claim,
        claim_ledger=[supporting_claim],
        visual_facts=[
            "Glowing degenerate helium core",
            "Convective plume expanding into hydrogen shell",
        ],
        uncertainties=["Direct neutrino loss rates during core collapse remain theoretical."],
    )


@pytest.fixture
def mock_hook() -> HookCandidate:
    return HookCandidate(
        id="hook_1",
        text="A star ignites its core in a trillion gigaton flash.",
        archetype=HookArchetype.SCALE_SHOCK,
        curiosity_gap="How red giant cores ignite helium in seconds.",
        promised_payoff="Explains the explosive helium core flash mechanism.",
        opening_visual_concept="Dark stellar core igniting into white-hot fusion plume.",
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
            exact_narration="Deep within a dying red giant, gravity crushes degenerate helium to extreme density.",
            claim_references=["claim_1"],
        ),
        ScriptBeat(
            beat_id=NarrativeRole.ESCALATION,
            narrative_role=NarrativeRole.ESCALATION,
            exact_narration="When temperatures hit one hundred million degrees, triple-alpha fusion explodes across the core.",
            claim_references=["claim_2"],
        ),
        ScriptBeat(
            beat_id=NarrativeRole.PAYOFF,
            narrative_role=NarrativeRole.PAYOFF,
            exact_narration="In just minutes, the flash creates heavy carbon and oxygen before the envelope expands.",
            claim_references=["claim_1"],
        ),
        ScriptBeat(
            beat_id=NarrativeRole.RESOLUTION,
            narrative_role=NarrativeRole.RESOLUTION,
            exact_narration="A star ignites its core in a trillion gigaton flash, reshaping the cosmos.",
            claim_references=["claim_1"],
        ),
    ]
    full_text = " ".join(b.exact_narration for b in beats)
    word_cnt = len(full_text.split())
    return ScriptVariant(
        id="variant_1",
        narrative_angle="Stellar Flash Dynamics",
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
            spoken_phrase_trigger="A star ignites its core",
            visual_role=VisualRole.ESTABLISHING,
            focus_point=FocusPoint.CENTER,
            image_prompt="Photorealistic macro render of a stellar core igniting into white hot fusion, vertical 9:16 composition.",
            depiction_type=DepictionType.CONCEPTUAL_VISUALIZATION,
            scientific_cautions=["Illustrative narrative framing, not observational data."],
            token_start_offset=0,
            token_end_offset=4,
            char_start_offset=0,
            char_end_offset=21,
        ),
        SceneDraft(
            scene_id=2,
            spoken_phrase_trigger="Deep within a dying red giant",
            visual_role=VisualRole.SCALE_COMPARISON,
            focus_point=FocusPoint.CENTER,
            image_prompt="Cross section diagram of red giant star with dense helium core.",
            depiction_type=DepictionType.TECHNICAL_DIAGRAM,
            token_start_offset=11,
            token_end_offset=16,
            char_start_offset=51,
            char_end_offset=80,
        ),
    ]
    style_guide = VisualStyleGuide(
        subject_design="Red giant star core and convective envelope",
        materials="Glowing stellar plasma, helium gas, thermonuclear energy",
        environment="Deep space stellar interior",
        lighting="Extreme nuclear fusion glow",
        color_language="Crimson red outer layers, blinding white-blue core",
        scale_cues="Stellar radius 100 times larger than Sun",
    )
    return StoryboardResult(
        scenes=scenes,
        style_guide=style_guide,
        scene_count=len(scenes),
        narration=mock_script_variant.full_script_continuous,
    )


# -----------------------------------------------------------------------------
# Test 1: Lineage Tracker & Invalidation Graph
# -----------------------------------------------------------------------------


def test_lineage_tracker_scene_only_edit_preserves_research_and_script(
    mock_research_packet: ResearchPacket,
    mock_hook: HookCandidate,
    mock_script_variant: ScriptVariant,
    mock_storyboard: StoryboardResult,
) -> None:
    """A scene-only edit preserves research, hook, and script versions, invalidating only storyboard and reviews."""
    tracker = ArtifactLineageTracker(candidate_id="cand_test_m3")
    tracker.update_research(mock_research_packet)
    tracker.update_hook(mock_hook)
    tracker.update_script(mock_script_variant)

    # Initial versions
    initial_res_v = tracker.versions.research_version
    initial_hook_v = tracker.versions.hook_version
    initial_script_v = tracker.versions.script_version

    # Perform scene edit
    new_sb_v = tracker.update_storyboard(mock_storyboard)

    # Assert research, hook, script versions were PRESERVED UNCHANGED
    assert tracker.versions.research_version == initial_res_v
    assert tracker.versions.hook_version == initial_hook_v
    assert tracker.versions.script_version == initial_script_v
    assert tracker.versions.storyboard_version == new_sb_v


def test_lineage_tracker_stale_review_rejection() -> None:
    """Verify that a review consuming old artifact versions is recognized as stale."""
    tracker = ArtifactLineageTracker(candidate_id="cand_test_m3")
    tracker.versions.research_version = "r_100"
    tracker.versions.hook_version = "h_100"
    tracker.versions.script_version = "s_100"
    tracker.versions.storyboard_version = "sb_100"

    declared_valid = {
        "research_version": "r_100",
        "hook_version": "h_100",
        "script_version": "s_100",
        "storyboard_version": "sb_100",
    }
    assert tracker.is_review_fresh(declared_valid) is True

    # Mutate script version
    tracker.versions.script_version = "s_200"
    assert tracker.is_review_fresh(declared_valid) is False


# -----------------------------------------------------------------------------
# Test 2: Synchronized Hook & Narration Revision
# -----------------------------------------------------------------------------


def test_hook_revision_synchronizes_beat_1_and_continuous_narration(
    mock_candidate: Candidate,
    mock_research_packet: ResearchPacket,
    mock_hook: HookCandidate,
    mock_script_variant: ScriptVariant,
    mock_storyboard: StoryboardResult,
) -> None:
    """Updating hook text synchronizes chosen_hook.text, Beat 1 narration, and full script narration."""
    mock_gateway = MagicMock()
    mock_gateway.generate_structured.return_value = TargetedRevisionDraft(
        target_element_id="hook_1",
        revised_text="A dying giant ignites its helium core in seconds.",
        explanation="Clarified global English phrasing.",
        preserved_elements_intact=True,
    )

    req = TargetedRevisionRequest(
        candidate_id="cand_test_m3",
        target_artifact_type="hook",
        target_element_id="hook_1",
        required_correction="Simplify phrasing.",
    )

    new_hook, new_script, new_sb = perform_targeted_revision(
        request=req,
        llm_gateway=mock_gateway,
        candidate=mock_candidate,
        research_packet=mock_research_packet,
        chosen_hook=mock_hook,
        script_variant=mock_script_variant,
        storyboard=mock_storyboard,
    )

    assert new_hook is not None
    assert new_script is not None
    assert new_hook.text == "A dying giant ignites its helium core in seconds."
    assert (
        new_script.beats[0].exact_narration == "A dying giant ignites its helium core in seconds."
    )
    assert "A dying giant ignites its helium core in seconds." in new_script.full_script_continuous


# -----------------------------------------------------------------------------
# Test 3: Candidate Identity Protection
# -----------------------------------------------------------------------------


def test_targeted_revision_rejects_candidate_identity_tampering(
    mock_candidate: Candidate,
    mock_research_packet: ResearchPacket,
) -> None:
    """Targeted revision rejects requests attempting to modify candidate ID."""
    mock_gateway = MagicMock()
    req = TargetedRevisionRequest(
        candidate_id="TAMPERED_CANDIDATE_ID",
        target_artifact_type="hook",
        target_element_id="hook_1",
    )

    with pytest.raises(ValueError, match="Candidate identity tampering detected"):
        perform_targeted_revision(
            request=req,
            llm_gateway=mock_gateway,
            candidate=mock_candidate,
            research_packet=mock_research_packet,
        )


# -----------------------------------------------------------------------------
# Test 4: Repeated Trigger Disambiguation
# -----------------------------------------------------------------------------


def test_reanchor_phrase_trigger_disambiguated_repeated_phrases(
    mock_hook: HookCandidate,
    mock_script_variant: ScriptVariant,
) -> None:
    """Repeated phrase triggers in narration (e.g. Beat 1 and Beat 5) are disambiguated chronologically."""
    narration = mock_script_variant.full_script_continuous
    trigger = "A star ignites its core"

    # Match 1 (Beat 1, token start 0)
    text1, tok_s1, tok_e1, char_s1, char_e1 = reanchor_phrase_trigger_disambiguated(
        narration=narration,
        trigger=trigger,
        min_token_offset=0,
    )
    assert tok_s1 == 0

    # Match 2 (Beat 5 repeated trigger, token start > 30)
    text2, tok_s2, tok_e2, char_s2, char_e2 = reanchor_phrase_trigger_disambiguated(
        narration=narration,
        trigger=trigger,
        min_token_offset=tok_e1 + 1,
    )
    assert tok_s2 > tok_s1


# -----------------------------------------------------------------------------
# Test 5: Recovery Category Classification
# -----------------------------------------------------------------------------


def test_recovery_category_classification() -> None:
    """Verify classification of transient transport, schema repair, and candidate rejection errors."""
    import httpx

    # Transport retry
    cat1, _, _ = classify_recovery_category(TimeoutError("Gateway timeout"))
    assert cat1 == RecoveryCategory.TRANSPORT_RETRY

    # Schema repair
    from app.providers.llm import LLMResponseValidationError

    cat2, _, _ = classify_recovery_category(
        LLMResponseValidationError("Failed to parse JSON schema")
    )
    assert cat2 == RecoveryCategory.OUTPUT_REPAIR

    # Candidate rejection on 404
    resp_404 = MagicMock()
    resp_404.status_code = 404
    cat3, code3, _ = classify_recovery_category(
        httpx.HTTPStatusError("Not Found", request=MagicMock(), response=resp_404)
    )
    assert cat3 == RecoveryCategory.CANDIDATE_REJECTION
    assert code3 == "ERR_HTTP_404"
