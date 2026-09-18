"""Unit and integration test suite for Stage 13 — Script variants and adaptive image prompts.

Verifies:
1. Building structured creative brief from topic, research packet, and chosen hook.
2. Generating distinct script variants with strict 5-beat narrative structure.
3. Beat 1 verbatim hook enforcement.
4. Python derivation of continuous narration, word count, and duration (155 WPM).
5. Grounding of factual beats in research claim IDs.
6. Duration bounds and adaptive scene count bands (6-8, 8-12, 10-14).
7. Trigger re-anchoring and adjacent spans partitioning narration with zero gaps and zero overlaps.
8. Zero-LLM handling of typography and punctuation variants in triggers.
9. Rejection of ambiguous triggers, out-of-order triggers, and triggers skipping leading words.
10. Visual style guide completeness across all 6 aesthetic dimensions.
11. Tracking intentional image reuse (crop/zoom) with source scene IDs.
12. Vertical 9:16 framing and relegation of text/charts to manual overlay notes.
13. Model routing through CREATIVE_MODEL (gpt-4o) for both scripts and storyboards.
14. Storyboard invalidation on narration rewriting.
15. Zero external media/image/video/audio generation calls.
16. Persistence of script variants and storyboards to SQLite.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from app.generation.scripts import (
    ScriptGenerationContext,
    build_creative_brief,
    generate_script_variants,
)
from app.generation.storyboard import (
    StoryboardGenerationContext,
    generate_storyboard,
    get_suggested_scene_count_bounds,
    is_storyboard_valid_for_narration,
    resolve_and_reanchor_triggers,
)
from app.models.drafts import (
    SceneDraftItem,
    ScriptBeatDraft,
    ScriptGenerationDraft,
    ScriptVariantDraft,
)
from app.models.hook import HookArchetype, HookCandidate
from app.models.research import (
    ClaimEvidence,
    EvidenceReference,
    EvidenceStatus,
    ResearchPacket,
)
from app.models.scene import (
    FocusPoint,
    VisualStyleGuide,
)
from app.models.script import (
    NarrativeRole,
    ScriptSelectionResult,
)
from app.providers.llm import (
    FixtureLLMProvider,
    LLMGatewayInterface,
    TaskRole,
)
from app.storage.db import DatabaseManager
from app.storage.repository import ContentRepository
from app.text import calculate_estimated_duration, count_words


class TrackingLLMGateway:
    """Mock LLM gateway that records task roles and structured call arguments."""

    def __init__(self, inner: LLMGatewayInterface) -> None:
        self.inner = inner
        self.calls: list[dict[str, Any]] = []

    def generate_structured(
        self,
        task_role: TaskRole | str,
        response_model: type[Any],
        system_prompt: str,
        user_prompt: str,
        run_id: str,
        prompt_version: str = "1.0",
        schema_version: str = "1.0",
        max_output_tokens: int | None = None,
        temperature: float = 0.2,
    ) -> Any:
        self.calls.append(
            {
                "task_role": task_role,
                "response_model": response_model,
                "system_prompt": system_prompt,
                "user_prompt": user_prompt,
            }
        )
        return self.inner.generate_structured(
            task_role=task_role,
            response_model=response_model,
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            run_id=run_id,
            prompt_version=prompt_version,
            schema_version=schema_version,
            max_output_tokens=max_output_tokens,
            temperature=temperature,
        )


@pytest.fixture
def sample_research_packet() -> ResearchPacket:
    """Provide a verified research packet with supported claims, uncertainties, and visual facts."""
    return ResearchPacket(
        candidate_id="cand_gliese_486b",
        central_claim=ClaimEvidence(
            claim_id="claim_1",
            claim_text="Transmission spectroscopy confirms atmospheric water vapor signatures on Gliese 486 b.",
            evidence_references=[
                EvidenceReference(
                    source_document_id="src_1",
                    exact_excerpt="Spectroscopy confirms atmospheric water vapor signatures on Gliese 486 b.",
                )
            ],
            status=EvidenceStatus.SUPPORTED,
            qualification="Host star flares could mimic water absorption signatures.",
        ),
        claim_ledger=[
            ClaimEvidence(
                claim_id="claim_1",
                claim_text="Transmission spectroscopy confirms atmospheric water vapor signatures on Gliese 486 b.",
                status=EvidenceStatus.SUPPORTED,
                qualification="Host star flares could mimic water absorption signatures.",
            ),
            ClaimEvidence(
                claim_id="claim_2",
                claim_text="Gliese 486 b is an infernal super-Earth with surface equilibrium temperature of 430 degrees Celsius.",
                status=EvidenceStatus.SUPPORTED,
            ),
            ClaimEvidence(
                claim_id="claim_3",
                claim_text="Laser sail propulsion is a theoretical laboratory proposal with no deployed space hardware.",
                status=EvidenceStatus.QUALIFIED,
                qualification="Theoretical prototype and laboratory simulation only.",
            ),
        ],
        visual_facts=[
            "Glowing red exoplanet backlit by red dwarf flare star",
            "Spectroscopic transmission dips in infrared starlight",
        ],
        uncertainties=["Host star spots could mimic planetary atmospheric signatures"],
        rejected_claims=["Alien civilization detected on Gliese 486 b"],
        decision="proceed",
        decision_reasons=["Authoritative spectroscopy with clear visual mechanics"],
    )


@pytest.fixture
def sample_hook() -> HookCandidate:
    """Provide a winning hook candidate."""
    return HookCandidate(
        id="hook_1",
        text="This super-Earth is hotter than an oven, yet its sky is loaded with water.",
        archetype=HookArchetype.INVERSE_REALITY,
        curiosity_gap="How can water vapor endure on a planet hot enough to melt lead?",
        promised_payoff="Explains atmospheric pressure holding superheated steam.",
        opening_visual_concept="Glowing scorched exoplanet with translucent steam envelope.",
        claim_references=["claim_1", "claim_2"],
        qualification="Host starspot contamination is an alternative explanation.",
    )


def test_build_creative_brief(
    sample_research_packet: ResearchPacket,
    sample_hook: HookCandidate,
) -> None:
    """Verify CreativeBrief builds structural fields, preserves uncertainties and supported claims."""
    brief = build_creative_brief(
        research_packet=sample_research_packet,
        chosen_hook=sample_hook,
        topic_title="Boiling Water Exoplanet Gliese 486 b",
        topic_summary="JWST observes steam atmosphere on 430C exoplanet.",
    )

    assert brief.candidate_id == "cand_gliese_486b"
    assert brief.topic_title == "Boiling Water Exoplanet Gliese 486 b"
    assert brief.selected_hook_id == "hook_1"
    assert (
        brief.selected_hook_text
        == "This super-Earth is hotter than an oven, yet its sky is loaded with water."
    )
    assert brief.audience == "global English"
    assert brief.target_duration_seconds == 35
    assert brief.target_wpm == 155
    assert brief.allowed_duration_bounds == (20, 45)
    assert len(brief.supported_claims) >= 2
    assert "Host star spots could mimic planetary atmospheric signatures" in brief.uncertainties
    assert len(brief.visual_facts) == 2


def test_generate_script_variants_count_and_angles(
    sample_research_packet: ResearchPacket,
    sample_hook: HookCandidate,
) -> None:
    """Verify generation produces 2 variants by default with distinct narrative angles."""
    brief = build_creative_brief(
        research_packet=sample_research_packet,
        chosen_hook=sample_hook,
    )
    ctx = ScriptGenerationContext()
    result = generate_script_variants(brief=brief, context=ctx)

    assert isinstance(result, ScriptSelectionResult)
    assert len(result.variants) == 2
    assert result.chosen_variant in result.variants
    assert result.selection_reason != ""

    angles = {v.narrative_angle for v in result.variants}
    assert len(angles) == 2  # Distinct storytelling angles


def test_generate_script_variants_configured_three(
    sample_research_packet: ResearchPacket,
    sample_hook: HookCandidate,
) -> None:
    """Verify configured third variant is supported when custom fixture provides 3."""
    custom_draft = ScriptGenerationDraft(
        variants=[
            ScriptVariantDraft(
                id="variant_1",
                narrative_angle="awe and scale",
                selected_hook_id="hook_1",
                beats=[
                    ScriptBeatDraft(
                        beat_id=f"beat_{i}",
                        narrative_role="setup" if i > 1 else "hook",
                        exact_narration=f"Beat {i} narration sentence here for script.",
                        claim_references=["claim_1"],
                    )
                    for i in range(1, 6)
                ],
            ),
            ScriptVariantDraft(
                id="variant_2",
                narrative_angle="engineering challenge",
                selected_hook_id="hook_1",
                beats=[
                    ScriptBeatDraft(
                        beat_id=f"beat_{i}",
                        narrative_role="setup" if i > 1 else "hook",
                        exact_narration=f"Beat {i} engineering narration sentence here.",
                        claim_references=["claim_1"],
                    )
                    for i in range(1, 6)
                ],
            ),
            ScriptVariantDraft(
                id="variant_3",
                narrative_angle="physical mechanism",
                selected_hook_id="hook_1",
                beats=[
                    ScriptBeatDraft(
                        beat_id=f"beat_{i}",
                        narrative_role="setup" if i > 1 else "hook",
                        exact_narration=f"Beat {i} mechanism narration sentence here.",
                        claim_references=["claim_1"],
                    )
                    for i in range(1, 6)
                ],
            ),
        ]
    )
    fixture_provider = FixtureLLMProvider(custom_fixtures={"ScriptGenerationDraft": custom_draft})
    brief = build_creative_brief(sample_research_packet, sample_hook)
    ctx = ScriptGenerationContext(
        llm_gateway=fixture_provider,
        variant_count=3,
    )
    result = generate_script_variants(brief=brief, context=ctx)
    assert len(result.variants) == 3


def test_verbatim_hook_in_first_beat(
    sample_research_packet: ResearchPacket,
    sample_hook: HookCandidate,
) -> None:
    """Verify Beat 1 strictly contains the chosen hook verbatim, even if LLM slightly rephrases."""
    # Create LLM response where beat 1 narration was rephrased
    imperfect_draft = ScriptGenerationDraft(
        variants=[
            ScriptVariantDraft(
                id="variant_bad_beat1",
                narrative_angle="scale",
                selected_hook_id="hook_1",
                beats=[
                    ScriptBeatDraft(
                        beat_id="beat_1",
                        narrative_role="hook",
                        exact_narration="Here is an altered opening hook that should be overwritten.",
                        claim_references=["claim_1"],
                    ),
                    ScriptBeatDraft(
                        beat_id="beat_2",
                        narrative_role="setup",
                        exact_narration="Twenty-six light years away, Gliese 486 b bakes under an intense star.",
                        claim_references=["claim_2"],
                    ),
                    ScriptBeatDraft(
                        beat_id="beat_3",
                        narrative_role="escalation",
                        exact_narration="At this temperature, liquid water boils instantly into steam.",
                        claim_references=["claim_1"],
                    ),
                    ScriptBeatDraft(
                        beat_id="beat_4",
                        narrative_role="payoff",
                        exact_narration="Webb detected water absorption dips through the scorched atmosphere.",
                        claim_references=["claim_1"],
                    ),
                    ScriptBeatDraft(
                        beat_id="beat_5",
                        narrative_role="resolution",
                        exact_narration="This proves planetary atmospheres can survive cosmic infernos.",
                        claim_references=["claim_1"],
                    ),
                ],
            )
        ]
    )
    fixture_provider = FixtureLLMProvider(
        custom_fixtures={"ScriptGenerationDraft": imperfect_draft}
    )
    brief = build_creative_brief(sample_research_packet, sample_hook)
    ctx = ScriptGenerationContext(llm_gateway=fixture_provider, variant_count=1)

    result = generate_script_variants(brief=brief, context=ctx)
    variant = result.variants[0]

    # Beat 1 must be overwritten with exact hook text verbatim
    assert variant.beats[0].narrative_role == NarrativeRole.HOOK
    assert variant.beats[0].exact_narration == sample_hook.text
    assert variant.full_script_continuous.startswith(sample_hook.text)


def test_derived_continuous_narration_metrics(
    sample_research_packet: ResearchPacket,
    sample_hook: HookCandidate,
) -> None:
    """Verify continuous text, word count, and duration are derived strictly in Python at 155 WPM."""
    brief = build_creative_brief(sample_research_packet, sample_hook)
    result = generate_script_variants(brief=brief)
    variant = result.chosen_variant

    expected_continuous = " ".join(b.exact_narration.strip() for b in variant.beats)
    expected_words = count_words(expected_continuous)
    expected_duration = calculate_estimated_duration(expected_words, target_wpm=155)

    assert variant.full_script_continuous == expected_continuous
    assert variant.word_count == expected_words
    assert variant.estimated_duration_seconds == expected_duration
    # Bounds check: 20-45s
    assert 20.0 <= variant.estimated_duration_seconds <= 45.0


def test_claim_references_in_beats(
    sample_research_packet: ResearchPacket,
    sample_hook: HookCandidate,
) -> None:
    """Verify factual beats cite valid claim IDs from research packet."""
    brief = build_creative_brief(sample_research_packet, sample_hook)
    result = generate_script_variants(brief=brief)

    valid_claim_ids = {c["claim_id"] for c in brief.supported_claims}
    for variant in result.variants:
        cited_claims = {cid for b in variant.beats for cid in b.claim_references}
        assert cited_claims.issubset(valid_claim_ids)
        assert len(cited_claims) > 0


def test_suggested_scene_count_bounds() -> None:
    """Verify adaptive density bounds: 20-25s -> 6-8, 25-35s -> 8-12, 35-45s -> 10-14."""
    assert get_suggested_scene_count_bounds(20.0) == (6, 8)
    assert get_suggested_scene_count_bounds(24.9) == (6, 8)
    assert get_suggested_scene_count_bounds(25.0) == (6, 8)
    assert get_suggested_scene_count_bounds(28.0) == (8, 12)
    assert get_suggested_scene_count_bounds(35.0) == (8, 12)
    assert get_suggested_scene_count_bounds(36.0) == (10, 14)
    assert get_suggested_scene_count_bounds(45.0) == (10, 14)


def test_storyboard_trigger_resolution_and_adjacent_spans(
    sample_research_packet: ResearchPacket,
    sample_hook: HookCandidate,
) -> None:
    """Verify scene triggers are re-anchored and adjacent spans partition narration with zero gaps."""
    brief = build_creative_brief(sample_research_packet, sample_hook)
    script_res = generate_script_variants(brief=brief)
    storyboard_res = generate_storyboard(
        chosen_variant=script_res.chosen_variant,
        brief=brief,
    )

    narration = script_res.chosen_variant.full_script_continuous
    scenes = storyboard_res.scenes
    total_tokens = count_words(narration)

    # 1. Scene 1 starts at token 0 and character 0
    assert scenes[0].scene_id == 1
    assert scenes[0].token_start_offset == 0
    assert scenes[0].char_start_offset == 0

    # 2. Adjacent spans have ZERO gaps and ZERO overlaps
    for i in range(len(scenes) - 1):
        curr_scene = scenes[i]
        next_scene = scenes[i + 1]

        # Token continuity: next scene starts immediately after current scene ends
        assert curr_scene.token_end_offset + 1 == next_scene.token_start_offset
        # Character continuity: next scene starts at exact char offset current ends
        assert curr_scene.char_end_offset == next_scene.char_start_offset
        # Ordering check
        assert curr_scene.scene_id < next_scene.scene_id

    # 3. Final scene covers to the exact end of narration
    assert scenes[-1].token_end_offset == total_tokens - 1
    assert scenes[-1].char_end_offset == len(narration)


def test_formatting_only_trigger_reanchoring_zero_llm() -> None:
    """Verify re-anchoring resolves typographic differences (quotes, commas, hyphens) in Python."""
    narration = "This super-Earth's atmosphere is burning, yet Webb's mirrors detect water vapor."
    items = [
        SceneDraftItem(
            scene_id=1,
            # Uses curly apostrophe and omitted comma in draft trigger
            spoken_phrase_trigger="This super-Earth’s atmosphere is burning",
            visual_role="establishing",
            focus_point="center",
            image_prompt="Extreme wide shot of scorching super-Earth limb, vertical 9:16.",
            depiction_type="conceptual_visualization",
        ),
        SceneDraftItem(
            scene_id=2,
            spoken_phrase_trigger="yet Webb’s mirrors detect water",
            visual_role="detail",
            focus_point="top",
            image_prompt="Close up on golden telescope mirror hexagonal facets, vertical 9:16.",
            depiction_type="operational_hardware",
        ),
    ]

    scenes = resolve_and_reanchor_triggers(narration, items)
    assert len(scenes) == 2
    # Trigger matched original narration typography
    assert scenes[0].spoken_phrase_trigger == "This super-Earth's atmosphere is burning"
    assert scenes[0].token_start_offset == 0
    assert scenes[1].token_start_offset > 0
    assert scenes[0].token_end_offset + 1 == scenes[1].token_start_offset


def test_ambiguous_trigger_detection() -> None:
    """Verify repeated triggers raise ValueError to prevent silent corruption."""
    narration = "Warning: reactor is hot. The mission is critical. Warning: reactor is hot."
    items = [
        SceneDraftItem(
            scene_id=1,
            spoken_phrase_trigger="Warning: reactor is hot",
            visual_role="establishing",
            focus_point="center",
            image_prompt="Establishing shot of reactor, vertical 9:16.",
            depiction_type="conceptual_visualization",
        ),
        SceneDraftItem(
            scene_id=2,
            spoken_phrase_trigger="The mission is critical",
            visual_role="detail",
            focus_point="top",
            image_prompt="Detail shot of console, vertical 9:16.",
            depiction_type="conceptual_visualization",
        ),
    ]

    with pytest.raises(ValueError, match="ambiguous: matches 2 times"):
        resolve_and_reanchor_triggers(narration, items)


def test_triggers_drift_out_of_order_rejected() -> None:
    """Verify triggers that appear in reverse chronological order raise ValueError."""
    narration = "First sentence introduces the star. Second sentence describes the planet."
    items = [
        SceneDraftItem(
            scene_id=1,
            spoken_phrase_trigger="Second sentence describes the",
            visual_role="establishing",
            focus_point="center",
            image_prompt="Prompt 1, vertical 9:16.",
            depiction_type="conceptual_visualization",
        ),
        SceneDraftItem(
            scene_id=2,
            spoken_phrase_trigger="First sentence introduces the",
            visual_role="detail",
            focus_point="center",
            image_prompt="Prompt 2, vertical 9:16.",
            depiction_type="conceptual_visualization",
        ),
    ]
    with pytest.raises(ValueError, match="Scene 1 must start at token 0|drift out of order"):
        resolve_and_reanchor_triggers(narration, items)


def test_scene_1_skipped_leading_words_rejected() -> None:
    """Verify Scene 1 triggers that skip opening words raise ValueError."""
    narration = "In the deep void of space, stars collapse into singularity."
    items = [
        SceneDraftItem(
            scene_id=1,
            spoken_phrase_trigger="stars collapse into singularity",  # Skips first 6 words
            visual_role="establishing",
            focus_point="center",
            image_prompt="Prompt 1, vertical 9:16.",
            depiction_type="conceptual_visualization",
        ),
    ]
    with pytest.raises(ValueError, match="Scene 1 must start at token 0"):
        resolve_and_reanchor_triggers(narration, items)


def test_visual_style_guide_continuity(
    sample_research_packet: ResearchPacket,
    sample_hook: HookCandidate,
) -> None:
    """Verify visual style guide includes all 6 required aesthetic continuity dimensions."""
    brief = build_creative_brief(sample_research_packet, sample_hook)
    script_res = generate_script_variants(brief=brief)
    storyboard_res = generate_storyboard(chosen_variant=script_res.chosen_variant, brief=brief)

    guide = storyboard_res.style_guide
    assert isinstance(guide, VisualStyleGuide)
    assert len(guide.subject_design) > 5
    assert len(guide.materials) > 5
    assert len(guide.environment) > 5
    assert len(guide.lighting) > 5
    assert len(guide.color_language) > 5
    assert len(guide.scale_cues) > 5


def test_image_reuse_tracking(
    sample_research_packet: ResearchPacket,
    sample_hook: HookCandidate,
) -> None:
    """Verify intentional image reuse (crop/zoom) preserves is_reused flag and source scene ID."""
    brief = build_creative_brief(sample_research_packet, sample_hook)
    script_res = generate_script_variants(brief=brief)
    storyboard_res = generate_storyboard(chosen_variant=script_res.chosen_variant, brief=brief)

    reused_scenes = [s for s in storyboard_res.scenes if s.is_reused]
    assert len(reused_scenes) >= 1
    reused = reused_scenes[0]
    assert reused.reused_from_scene_id is not None
    assert reused.reused_from_scene_id < reused.scene_id


def test_vertical_916_and_no_text_in_prompts(
    sample_research_packet: ResearchPacket,
    sample_hook: HookCandidate,
) -> None:
    """Verify all visual prompts target 9:16 vertical and relegate charts/text to manual overlay notes."""
    brief = build_creative_brief(sample_research_packet, sample_hook)
    script_res = generate_script_variants(brief=brief)
    storyboard_res = generate_storyboard(chosen_variant=script_res.chosen_variant, brief=brief)

    for scene in storyboard_res.scenes:
        # Check vertical framing cue
        assert "9:16" in scene.image_prompt or "vertical" in scene.image_prompt.lower()
        # Focus point is valid
        assert scene.focus_point in (FocusPoint.TOP, FocusPoint.CENTER, FocusPoint.BOTTOM)
        # Negative exclusions present
        if scene.negative_prompt:
            assert "text" in scene.negative_prompt.lower()

    # Verify manual overlay notes are used for graphics instead of prompts
    scenes_with_notes = [s for s in storyboard_res.scenes if s.manual_overlay_notes]
    assert len(scenes_with_notes) >= 1
    assert "diagram" in scenes_with_notes[0].manual_overlay_notes.lower()


def test_creative_model_routing_both_subsystems(
    sample_research_packet: ResearchPacket,
    sample_hook: HookCandidate,
) -> None:
    """Verify script variants and storyboard generation both route through TaskRole.CREATIVE (gpt-4o)."""
    inner_provider = FixtureLLMProvider()
    tracker = TrackingLLMGateway(inner_provider)

    brief = build_creative_brief(sample_research_packet, sample_hook)

    script_ctx = ScriptGenerationContext(llm_gateway=tracker)
    script_res = generate_script_variants(brief=brief, context=script_ctx)

    storyboard_ctx = StoryboardGenerationContext(llm_gateway=tracker)
    generate_storyboard(
        chosen_variant=script_res.chosen_variant,
        brief=brief,
        context=storyboard_ctx,
    )

    # Verify all calls were TaskRole.CREATIVE
    assert len(tracker.calls) >= 3  # script generation + script selection + storyboard
    for call in tracker.calls:
        assert call["task_role"] == TaskRole.CREATIVE


def test_narration_rewrite_invalidates_storyboard(
    sample_research_packet: ResearchPacket,
    sample_hook: HookCandidate,
) -> None:
    """Verify that altering or rewriting narration invalidates the dependent storyboard."""
    brief = build_creative_brief(sample_research_packet, sample_hook)
    script_res = generate_script_variants(brief=brief)
    storyboard_res = generate_storyboard(chosen_variant=script_res.chosen_variant, brief=brief)

    original_narration = script_res.chosen_variant.full_script_continuous
    # Check valid initially
    is_valid, reason = is_storyboard_valid_for_narration(storyboard_res, original_narration)
    assert is_valid is True
    assert reason is None

    # Alter narration
    rewritten_narration = original_narration + " An entirely new conclusion has been appended."
    is_valid_after, reason_after = is_storyboard_valid_for_narration(
        storyboard_res, rewritten_narration
    )
    assert is_valid_after is False
    assert "rewritten" in reason_after.lower() or "does not match" in reason_after.lower()


def test_zero_media_generation_calls(
    sample_research_packet: ResearchPacket,
    sample_hook: HookCandidate,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Assert zero network calls to image, video, audio, or rendering endpoints."""
    # Patch socket to guarantee completely offline execution
    import socket

    def mock_connect(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("Network socket access forbidden during offline generation.")

    monkeypatch.setattr(socket.socket, "connect", mock_connect)

    brief = build_creative_brief(sample_research_packet, sample_hook)
    script_res = generate_script_variants(brief=brief)
    storyboard_res = generate_storyboard(chosen_variant=script_res.chosen_variant, brief=brief)

    assert len(script_res.variants) >= 2
    assert len(storyboard_res.scenes) >= 6


def test_sqlite_persistence_variants_and_storyboard(
    sample_research_packet: ResearchPacket,
    sample_hook: HookCandidate,
    tmp_path: Path,
) -> None:
    """Verify end-to-end SQLite persistence of script variants, evaluations, and storyboard."""
    from datetime import UTC, datetime

    from app.models.candidate import Candidate
    from app.storage.models import ScriptVariantModel
    from app.storage.repository import CandidateRepository

    db_file = tmp_path / "test_generation.db"
    db_manager = DatabaseManager(db_file)
    db_manager.initialize()

    # Create candidate in database to satisfy foreign key constraint
    with db_manager.session() as session:
        cand_repo = CandidateRepository(session)
        cand = Candidate(
            id=sample_research_packet.candidate_id,
            canonical_url="https://nasa.gov/gliese486b",
            title="Boiling Super-Earth Gliese 486 b",
            provider="nasa",
            source="apod",
            retrieved_at=datetime.now(UTC),
        )
        cand_repo.upsert_candidate(cand)

    brief = build_creative_brief(sample_research_packet, sample_hook)

    script_ctx = ScriptGenerationContext(db_manager=db_manager)
    script_res = generate_script_variants(brief=brief, context=script_ctx)

    storyboard_ctx = StoryboardGenerationContext(db_manager=db_manager)
    storyboard_res = generate_storyboard(
        chosen_variant=script_res.chosen_variant,
        brief=brief,
        context=storyboard_ctx,
    )
    assert storyboard_res.scene_count >= 6

    # Verify directly from repository
    with db_manager.session() as session:
        repo = ContentRepository(session)
        variants = repo.get_script_variants_for_candidate(brief.candidate_id)
        assert len(variants) == 2

        # Verify saved storyboard in winning variant
        winning_model = session.get(ScriptVariantModel, script_res.chosen_variant.id)
        assert winning_model is not None
        assert winning_model.scenes_json is not None
        assert "spoken_phrase_trigger" in winning_model.scenes_json
        assert winning_model.style_guide_json is not None
    db_manager.close()
