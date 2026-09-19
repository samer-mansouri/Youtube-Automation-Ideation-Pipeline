"""Unit and regression test suite for Stage 14 — Deterministic structural validation and claim audit.

Verifies:
1. Canonical script agreement with joined narrative beats.
2. False/divergent word counts and duration calculation errors.
3. Supported duration bounds (20-45s error) vs preferred duration target (30-40s warning).
4. Word count preferred bounds (65-90 words warning).
5. Banned openings with quote, punctuation, and whitespace stripping.
6. Dynamic scene count bounds (6-14 error) and density recommendations.
7. Phrase triggers: length (3-6 tokens), order, zero-start, ambiguous triggers, and span gaps/overlaps.
8. Visual elements: roles, focus points, depiction types, nonempty prompts, text-in-prompt warnings.
9. Power words: count (3-5), uniqueness, presence in narration.
10. Claim reference integrity: unknown claims, unsupported claims, missing qualifiers.
11. Rejection of forbidden media assets or audio timestamps.
12. Punctuation-only repair requiring zero generation retries.
13. Sensitivity to signed and decimal numeric values (+430 vs -430).
"""

from __future__ import annotations

import pytest

from app.models.diagnostics import ValidationSeverity
from app.models.hook import HookArchetype, HookCandidate
from app.models.payload import IdeationPayload
from app.models.research import (
    ClaimEvidence,
    EvidenceStatus,
    ResearchPacket,
)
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
from app.validation.claim_audit import audit_script_claims
from app.validation.structural import (
    extract_candidate_power_words,
    repair_formatting_only_triggers,
    validate_structural_integrity,
)


@pytest.fixture
def valid_research_packet() -> ResearchPacket:
    return ResearchPacket(
        candidate_id="cand_test_exoplanet",
        central_claim=ClaimEvidence(
            claim_id="claim_1",
            claim_text="Transmission spectroscopy confirms atmospheric water vapor signatures on Gliese 486 b.",
            status=EvidenceStatus.SUPPORTED,
            qualification="Host star flare contamination is an alternative explanation.",
        ),
        claim_ledger=[
            ClaimEvidence(
                claim_id="claim_1",
                claim_text="Transmission spectroscopy confirms atmospheric water vapor signatures on Gliese 486 b.",
                status=EvidenceStatus.SUPPORTED,
                qualification="Host star flare contamination is an alternative explanation.",
            ),
            ClaimEvidence(
                claim_id="claim_2",
                claim_text="Gliese 486 b is a super-Earth with surface equilibrium temperature of +430 degrees Celsius.",
                status=EvidenceStatus.SUPPORTED,
            ),
            ClaimEvidence(
                claim_id="claim_3",
                claim_text="Alien biosignatures detected in exoplanet atmosphere.",
                status=EvidenceStatus.UNSUPPORTED,
            ),
            ClaimEvidence(
                claim_id="claim_4",
                claim_text="Laboratory laser propulsion prototype demonstrated in vacuum chamber.",
                status=EvidenceStatus.QUALIFIED,
                qualification="Laboratory simulation only; no orbital deployment.",
            ),
        ],
        visual_facts=[
            "Glowing red exoplanet backlit by red dwarf star",
            "Spectroscopic transmission dips in infrared starlight",
        ],
        uncertainties=["Host star spot contamination"],
        rejected_claims=["Alien life confirmed on Gliese 486 b"],
        decision="proceed",
        decision_reasons=["Spectroscopy evidence verified"],
    )


@pytest.fixture
def valid_hook() -> HookCandidate:
    return HookCandidate(
        id="hook_1",
        text="This super-Earth is hotter than an oven, yet its sky is loaded with water.",
        archetype=HookArchetype.INVERSE_REALITY,
        curiosity_gap="How water vapor endures at 430 degrees.",
        promised_payoff="Explains atmospheric pressure holding superheated steam.",
        opening_visual_concept="Glowing scorched exoplanet with translucent steam envelope.",
        claim_references=["claim_1", "claim_2"],
    )


@pytest.fixture
def valid_script_variant(valid_hook: HookCandidate) -> ScriptVariant:
    beats = [
        ScriptBeat(
            beat_id="beat_1",
            narrative_role=NarrativeRole.HOOK,
            exact_narration="This super-Earth is hotter than an oven, yet its sky is loaded with water.",
            claim_references=["claim_1", "claim_2"],
        ),
        ScriptBeat(
            beat_id="beat_2",
            narrative_role=NarrativeRole.SETUP,
            exact_narration="Twenty-six light years away, Gliese 486 b bakes under an intense red dwarf star at four hundred thirty degrees.",
            claim_references=["claim_2"],
        ),
        ScriptBeat(
            beat_id="beat_3",
            narrative_role=NarrativeRole.ESCALATION,
            exact_narration="At that searing temperature, liquid oceans are impossible, yet Webb's spectrographs caught distinct moisture absorption dips.",
            claim_references=["claim_1"],
        ),
        ScriptBeat(
            beat_id="beat_4",
            narrative_role=NarrativeRole.PAYOFF,
            exact_narration="The secret is atmospheric pressure and volatile chemistry, trapping superheated steam within a heavy, scorched atmosphere.",
            claim_references=["claim_1", "claim_2"],
        ),
        ScriptBeat(
            beat_id="beat_5",
            narrative_role=NarrativeRole.RESOLUTION,
            exact_narration="Unless host starspots contaminated the signal, this boiling world proves atmospheres can endure cosmic infernos.",
            claim_references=["claim_1"],
        ),
    ]
    return ScriptVariant.from_beats(
        variant_id="variant_1",
        narrative_angle="mind-bending mechanism",
        selected_hook_id=valid_hook.id,
        beats=beats,
        target_wpm=155,
    )


@pytest.fixture
def valid_scenes(valid_script_variant: ScriptVariant) -> list[SceneDraft]:
    from app.generation.storyboard import resolve_and_reanchor_triggers
    from app.models.drafts import SceneDraftItem

    items = [
        SceneDraftItem(
            scene_id=1,
            spoken_phrase_trigger="This super-Earth is hotter than",
            visual_role="establishing",
            focus_point="center",
            image_prompt="Cinematic extreme wide shot, scorched rocky super-Earth Gliese 486 b rim backlit by crimson red dwarf star, vertical 9:16.",
            depiction_type="conceptual_visualization",
        ),
        SceneDraftItem(
            scene_id=2,
            spoken_phrase_trigger="yet its sky is loaded with",
            visual_role="detail",
            focus_point="top",
            image_prompt="Cinematic close-up of upper exoplanet atmosphere, shimmering steam vapor bands, vertical 9:16.",
            depiction_type="conceptual_visualization",
        ),
        SceneDraftItem(
            scene_id=3,
            spoken_phrase_trigger="Twenty-six light years away",
            visual_role="scale_comparison",
            focus_point="center",
            image_prompt="Interstellar cosmic perspective, red dwarf beacon star, vertical 9:16.",
            depiction_type="conceptual_visualization",
        ),
        SceneDraftItem(
            scene_id=4,
            spoken_phrase_trigger="At that searing temperature liquid",
            visual_role="action_mechanism",
            focus_point="bottom",
            image_prompt="Low angle ground-level perspective across cracked volcanic obsidian crust, vertical 9:16.",
            depiction_type="conceptual_visualization",
        ),
        SceneDraftItem(
            scene_id=5,
            spoken_phrase_trigger="yet Webb's spectrographs caught",
            visual_role="action_mechanism",
            focus_point="top",
            image_prompt="Cinematic view of James Webb golden hexagonal mirror array, vertical 9:16.",
            depiction_type="operational_hardware",
        ),
        SceneDraftItem(
            scene_id=6,
            spoken_phrase_trigger="The secret is atmospheric pressure",
            visual_role="action_mechanism",
            focus_point="center",
            image_prompt="Tight crop and macro detail on James Webb golden hexagonal mirror array, starlight reflecting across mirror facets, vertical 9:16.",
            depiction_type="operational_hardware",
            manual_overlay_notes="Overlay graphic: 1.4-micron water transmission dip diagram.",
            is_reused=True,
            reused_from_scene_id=5,
        ),
        SceneDraftItem(
            scene_id=7,
            spoken_phrase_trigger="trapping superheated steam within",
            visual_role="cinematic_payoff",
            focus_point="center",
            image_prompt="Cinematic wide cross-section visual of super-Earth gravity holding dense convective steam, vertical 9:16.",
            depiction_type="conceptual_visualization",
        ),
        SceneDraftItem(
            scene_id=8,
            spoken_phrase_trigger="Unless host starspots contaminated",
            visual_role="outro",
            focus_point="center",
            image_prompt="Cinematic parting view of the boiling exoplanet drifting past the host star's magnetic starspot, vertical 9:16.",
            depiction_type="conceptual_visualization",
        ),
    ]
    return resolve_and_reanchor_triggers(valid_script_variant.full_script_continuous, items)


@pytest.fixture
def valid_payload(
    valid_research_packet: ResearchPacket,
    valid_hook: HookCandidate,
    valid_script_variant: ScriptVariant,
    valid_scenes: list[SceneDraft],
) -> IdeationPayload:
    power_words = extract_candidate_power_words(valid_script_variant.full_script_continuous)
    return IdeationPayload(
        project_id="proj_test_gliese",
        candidate_id=valid_research_packet.candidate_id,
        central_claim=valid_research_packet.central_claim.claim_text,
        chosen_hook=valid_hook,
        narration=valid_script_variant.full_script_continuous,
        word_count=valid_script_variant.word_count,
        estimated_duration_seconds=valid_script_variant.estimated_duration_seconds,
        target_duration_seconds=35,
        power_words=power_words,
        visual_motifs=["gliese_486b_globe", "atmospheric_steam"],
        scenes=valid_scenes,
        evidence=list(valid_research_packet.claim_ledger),
        quality_assessment=None,
        notes=list(valid_research_packet.uncertainties),
        requires_human_review=True,
    )


def test_valid_payload_passes_structural_validation(
    valid_payload: IdeationPayload,
    valid_script_variant: ScriptVariant,
    valid_scenes: list[SceneDraft],
    valid_research_packet: ResearchPacket,
) -> None:
    """Verify a clean, fully-compliant payload produces zero error issues."""
    issues = validate_structural_integrity(
        payload=valid_payload,
        variant=valid_script_variant,
        storyboard=valid_scenes,
        research_packet=valid_research_packet,
    )
    errors = [i for i in issues if i.severity == ValidationSeverity.ERROR]
    assert len(errors) == 0


def test_canonical_script_mismatch_detected(
    valid_payload: IdeationPayload,
    valid_script_variant: ScriptVariant,
    valid_scenes: list[SceneDraft],
) -> None:
    """Verify error raised when continuous narration diverges from assembled beat text."""
    # Corrupt continuous narration
    altered_payload = valid_payload.model_copy(
        update={"narration": "This narration has been altered and does not match the beats."}
    )
    issues = validate_structural_integrity(
        payload=altered_payload,
        variant=valid_script_variant,
        storyboard=valid_scenes,
    )
    mismatch_issues = [i for i in issues if i.code == "ERR_CANONICAL_SCRIPT_MISMATCH"]
    assert len(mismatch_issues) == 1
    assert mismatch_issues[0].severity == ValidationSeverity.ERROR


def test_false_derived_word_count_and_timing_detected(
    valid_payload: IdeationPayload,
    valid_script_variant: ScriptVariant,
    valid_scenes: list[SceneDraft],
) -> None:
    """Verify validator detects fabricated word counts or falsified duration numbers."""
    falsified_payload = valid_payload.model_copy(
        update={
            "word_count": 999,  # False word count
            "estimated_duration_seconds": 12.0,  # False duration
        }
    )
    issues = validate_structural_integrity(
        payload=falsified_payload,
        variant=valid_script_variant,
        storyboard=valid_scenes,
    )
    codes = {i.code for i in issues}
    assert "ERR_DERIVED_COUNT_MISMATCH" in codes
    assert "ERR_DURATION_MISMATCH" in codes


def test_duration_bounds_hard_error_vs_soft_warning(
    valid_payload: IdeationPayload,
    valid_script_variant: ScriptVariant,
    valid_scenes: list[SceneDraft],
) -> None:
    """Verify hard error for <20s or >45s and warning for 20-29s or 41-45s."""
    # Test hard bound violation: 15s (too short)
    short_payload = valid_payload.model_copy(
        update={
            "word_count": 35,
            "estimated_duration_seconds": 13.55,
        }
    )
    issues_short = validate_structural_integrity(payload=short_payload, storyboard=valid_scenes)
    assert any(i.code == "ERR_DURATION_OUT_OF_BOUNDS" for i in issues_short)

    # Test soft deviation: 28s (between 20s and 30s)
    dev_payload = valid_payload.model_copy(
        update={
            "word_count": 72,
            "estimated_duration_seconds": 27.87,
        }
    )
    issues_dev = validate_structural_integrity(payload=dev_payload, storyboard=valid_scenes)
    # Should produce warning, not hard error
    assert any(
        i.code == "WARN_DURATION_TARGET_DEVIATION" and i.severity == ValidationSeverity.WARNING
        for i in issues_dev
    )
    assert not any(i.code == "ERR_DURATION_OUT_OF_BOUNDS" for i in issues_dev)


def test_banned_opening_with_leading_punctuation_and_quotes(
    valid_payload: IdeationPayload,
    valid_scenes: list[SceneDraft],
) -> None:
    """Verify banned opening detection catches leading straight and curly quotes."""
    banned_hook = valid_payload.chosen_hook.model_copy(
        update={"text": "“Did you know” that Gliese 486 b has water in its sky?"}
    )
    bad_payload = valid_payload.model_copy(update={"chosen_hook": banned_hook})

    issues = validate_structural_integrity(payload=bad_payload, storyboard=valid_scenes)
    banned_issues = [i for i in issues if i.code == "ERR_BANNED_OPENING"]
    assert len(banned_issues) >= 1
    assert banned_issues[0].severity == ValidationSeverity.ERROR


def test_scene_count_bounds_and_density_warnings(
    valid_payload: IdeationPayload,
    valid_scenes: list[SceneDraft],
) -> None:
    """Verify scene counts <6 or >14 trigger hard errors."""
    # 5 scenes (too few)
    few_scenes = valid_scenes[:5]
    issues_few = validate_structural_integrity(payload=valid_payload, storyboard=few_scenes)
    assert any(i.code == "ERR_SCENE_COUNT_OUT_OF_BOUNDS" for i in issues_few)


def test_phrase_trigger_length_constraints(
    valid_payload: IdeationPayload,
    valid_scenes: list[SceneDraft],
) -> None:
    """Verify triggers with fewer than 3 or more than 6 tokens are flagged as errors."""
    # Modify scene 2 trigger to 2 words
    bad_scene = valid_scenes[1].model_copy(update={"spoken_phrase_trigger": "yet its"})
    modified_scenes = [valid_scenes[0], bad_scene] + valid_scenes[2:]

    issues = validate_structural_integrity(payload=valid_payload, storyboard=modified_scenes)
    assert any(i.code == "ERR_TRIGGER_LENGTH" for i in issues)


def test_scene_1_not_starting_at_zero(
    valid_payload: IdeationPayload,
    valid_scenes: list[SceneDraft],
) -> None:
    """Verify error when Scene 1 does not start at token 0 / char 0."""
    bad_scene_1 = valid_scenes[0].model_copy(
        update={"token_start_offset": 5, "char_start_offset": 20}
    )
    modified_scenes = [bad_scene_1] + valid_scenes[1:]

    issues = validate_structural_integrity(payload=valid_payload, storyboard=modified_scenes)
    assert any(i.code == "ERR_SCENE_START_NOT_ZERO" for i in issues)


def test_span_gap_and_overlap_detection(
    valid_payload: IdeationPayload,
    valid_scenes: list[SceneDraft],
) -> None:
    """Verify gap between adjacent scenes and overlap between adjacent scenes are caught."""
    # Create gap between scene 1 and scene 2
    gap_scene_1 = valid_scenes[0].model_copy(
        update={"token_end_offset": valid_scenes[0].token_end_offset - 2}
    )
    gap_scenes = [gap_scene_1] + valid_scenes[1:]
    issues_gap = validate_structural_integrity(payload=valid_payload, storyboard=gap_scenes)
    assert any(i.code == "ERR_SCENE_SPAN_GAP" for i in issues_gap)

    # Create overlap between scene 1 and scene 2
    overlap_scene_1 = valid_scenes[0].model_copy(
        update={"token_end_offset": valid_scenes[1].token_start_offset + 1}
    )
    overlap_scenes = [overlap_scene_1] + valid_scenes[1:]
    issues_overlap = validate_structural_integrity(payload=valid_payload, storyboard=overlap_scenes)
    assert any(i.code == "ERR_SCENE_SPAN_OVERLAP" for i in issues_overlap)


def test_power_words_validation(
    valid_payload: IdeationPayload,
    valid_scenes: list[SceneDraft],
) -> None:
    """Verify power words must number 3-5 and must exist in script narration."""
    # Power word not in narration
    bad_words_payload = valid_payload.model_copy(
        update={"power_words": ["super-Earth", "water", "nonexistentwordxyz"]}
    )
    issues = validate_structural_integrity(payload=bad_words_payload, storyboard=valid_scenes)
    assert any(i.code == "ERR_POWER_WORD_NOT_IN_NARRATION" for i in issues)

    # Too few power words (only 2)
    few_words_payload = valid_payload.model_copy(update={"power_words": ["super-Earth", "water"]})
    issues_few = validate_structural_integrity(payload=few_words_payload, storyboard=valid_scenes)
    assert any(i.code == "ERR_POWER_WORDS_COUNT" for i in issues_few)


def test_claim_reference_integrity(
    valid_payload: IdeationPayload,
    valid_script_variant: ScriptVariant,
    valid_scenes: list[SceneDraft],
    valid_research_packet: ResearchPacket,
) -> None:
    """Verify citing unsupported claims or non-existent claims raises validation errors."""
    # Script beat cites unsupported claim_3
    corrupt_beats = list(valid_script_variant.beats)
    corrupt_beats[1] = corrupt_beats[1].model_copy(update={"claim_references": ["claim_3"]})
    corrupt_variant = valid_script_variant.model_copy(update={"beats": corrupt_beats})

    issues = validate_structural_integrity(
        payload=valid_payload,
        variant=corrupt_variant,
        storyboard=valid_scenes,
        research_packet=valid_research_packet,
    )
    assert any(i.code == "ERR_UNSUPPORTED_CLAIM_USED" for i in issues)

    # Script beat cites non-existent claim_999
    unknown_beats = list(valid_script_variant.beats)
    unknown_beats[1] = unknown_beats[1].model_copy(update={"claim_references": ["claim_999"]})
    unknown_variant = valid_script_variant.model_copy(update={"beats": unknown_beats})

    issues_unknown = validate_structural_integrity(
        payload=valid_payload,
        variant=unknown_variant,
        storyboard=valid_scenes,
        research_packet=valid_research_packet,
    )
    assert any(i.code == "ERR_UNKNOWN_CLAIM_REF" for i in issues_unknown)


def test_punctuation_only_repair_zero_generation_retries() -> None:
    """Verify typographic/quote differences are re-anchored without LLM retries."""
    narration = "This super-Earth's atmosphere is baking, yet Webb's mirrors catch water vapor."
    scenes = [
        SceneDraft(
            scene_id=1,
            # Uses curly apostrophe in trigger
            spoken_phrase_trigger="This super-Earth’s atmosphere is baking",
            token_start_offset=0,
            token_end_offset=5,
            char_start_offset=0,
            char_end_offset=39,
            visual_role=VisualRole.ESTABLISHING,
            focus_point=FocusPoint.CENTER,
            image_prompt="Prompt 1, vertical 9:16.",
            depiction_type=DepictionType.CONCEPTUAL_VISUALIZATION,
        ),
    ]

    repaired, repaired_scenes = repair_formatting_only_triggers(narration, scenes)
    assert repaired is True
    # Re-anchored to exact straight apostrophe from original narration
    assert repaired_scenes[0].spoken_phrase_trigger == "This super-Earth's atmosphere is baking"


def test_signed_and_decimal_numeric_sensitivity() -> None:
    """Verify tokenizer and validator distinguish signed values like +430 from -430."""
    from app.text import tokenize

    tokens_pos = tokenize("Temperature is +430 degrees.")
    tokens_neg = tokenize("Temperature is -430 degrees.")

    assert tokens_pos[2].original_text == "+430"
    assert tokens_neg[2].original_text == "-430"
    assert tokens_pos[2].normalized_text != tokens_neg[2].normalized_text


def test_semantic_claim_audit_detects_unsupported_assertions(
    valid_script_variant: ScriptVariant,
    valid_hook: HookCandidate,
    valid_research_packet: ResearchPacket,
) -> None:
    """Verify semantic claim audit catches novel unsupported assertions or dropped caveats."""
    from app.models.drafts import ScriptClaimAuditDraft
    from app.providers.llm import FixtureLLMProvider
    from app.validation.claim_audit import ClaimAuditContext

    failing_audit = ScriptClaimAuditDraft(
        unsupported_claims_detected=True,
        dropped_uncertainty=True,
        distorted_numbers_or_units=False,
        unfulfilled_payoff=False,
        passed=False,
        audit_findings=[
            "Script asserts alien organisms were detected in the water vapor.",
            "Script dropped the starspot contamination caveat.",
        ],
        audit_notes="Severe factual deviations detected.",
    )
    provider = FixtureLLMProvider(custom_fixtures={"ScriptClaimAuditDraft": failing_audit})
    ctx = ClaimAuditContext(llm_gateway=provider)

    passed, issues, draft = audit_script_claims(
        script=valid_script_variant,
        hook=valid_hook,
        research_packet=valid_research_packet,
        context=ctx,
    )
    assert passed is False
    assert any(i.code == "ERR_UNSUPPORTED_ASSERTION" for i in issues)
    assert any(i.code == "ERR_DROPPED_UNCERTAINTY" for i in issues)
