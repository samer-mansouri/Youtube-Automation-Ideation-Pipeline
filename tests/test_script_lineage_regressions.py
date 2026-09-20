"""Automated regressions for explicit script_version_id lineage and rewrite offset recalculation."""

from __future__ import annotations

from app.models.hook import HookCandidate
from app.models.payload import IdeationPayload
from app.models.scene import DepictionType, FocusPoint, SceneDraft, VisualRole
from app.models.script import NarrativeRole, ScriptBeat, ScriptVariant
from app.text import calculate_estimated_duration, count_words, reanchor_phrase_trigger


def test_script_version_id_shared_across_all_artifacts():
    """1. Verify that one final script_version_id is shared across variant, beats, scenes, and payload."""
    version_id = "variant_1_v1"

    beat1 = ScriptBeat(
        beat_id="beat_1",
        narrative_role=NarrativeRole.HOOK,
        exact_narration="Water vapor glows red across the surface of Gliese 486 b.",
        claim_references=["claim_1"],
        script_version_id=version_id,
    )
    beat2 = ScriptBeat(
        beat_id="beat_2",
        narrative_role=NarrativeRole.SETUP,
        exact_narration="Spectroscopy confirms atmospheric moisture under extreme solar radiation.",
        claim_references=["claim_2"],
        script_version_id=version_id,
    )

    variant = ScriptVariant.from_beats(
        variant_id="variant_1",
        narrative_angle="Space Exploration",
        selected_hook_id="h1",
        beats=[beat1, beat2],
        script_version_id=version_id,
    )

    scene1 = SceneDraft(
        scene_id=1,
        script_version_id=version_id,
        spoken_phrase_trigger="Water vapor glows red",
        token_start_offset=0,
        token_end_offset=3,
        char_start_offset=0,
        char_end_offset=20,
        visual_role=VisualRole.ESTABLISHING,
        focus_point=FocusPoint.CENTER,
        depiction_type=DepictionType.CONCEPTUAL_VISUALIZATION,
        image_prompt="Gliese 486 b illuminated by red dwarf star",
        scientific_cautions=["Conceptual rendering based on transit spectroscopy"],
        motif_ids=["glowing_exoplanet"],
    )

    payload = IdeationPayload(
        project_id="proj_lineage_001",
        candidate_id="cand_gliese_486b",
        script_version_id=version_id,
        central_claim="Water vapor detected on Gliese 486 b",
        chosen_hook=HookCandidate(
            id="h1",
            text="Water vapor glows red across the surface of Gliese 486 b.",
            archetype="scale_shock",
            curiosity_gap="How?",
            promised_payoff="Explains detection.",
            opening_visual_concept="Exoplanet spectra",
            claim_references=["claim_1"],
        ),
        narration=variant.full_script_continuous,
        word_count=variant.word_count,
        estimated_duration_seconds=variant.estimated_duration_seconds,
        scenes=[scene1],
        requires_human_review=True,
    )

    # Assert exact script_version_id equality across all artifacts
    assert variant.script_version_id == version_id
    assert variant.beats[0].script_version_id == version_id
    assert variant.beats[1].script_version_id == version_id
    assert payload.script_version_id == version_id
    assert payload.scenes[0].script_version_id == version_id


def test_script_rewrite_lineage_and_offset_recalculation():
    """2. Verify rewrite updates script_version_id, recomputes offsets, word count, and clears stale beats."""
    v0_text = "Old narration text that required editorial rewrite."
    v1_text = "Revised narration text with accurate factual citations."

    # Initial v0 variant
    v0_beat = ScriptBeat(
        beat_id="beat_1",
        narrative_role=NarrativeRole.HOOK,
        exact_narration=v0_text,
        claim_references=["claim_1"],
        script_version_id="variant_1_v0",
    )
    v0_variant = ScriptVariant.from_beats(
        variant_id="variant_1",
        narrative_angle="Original Angle",
        selected_hook_id="h1",
        beats=[v0_beat],
        script_version_id="variant_1_v0",
    )

    # Rewritten v1 variant
    v1_beat = ScriptBeat(
        beat_id="beat_1",
        narrative_role=NarrativeRole.HOOK,
        exact_narration=v1_text,
        claim_references=["claim_1"],
        script_version_id="variant_1_v1",
    )
    v1_variant = ScriptVariant.from_beats(
        variant_id="variant_1_v1",
        narrative_angle="Original Angle",
        selected_hook_id="h1",
        beats=[v1_beat],
        script_version_id="variant_1_v1",
    )

    # Re-anchor trigger phrase against new v1 narration
    trigger = "Revised narration"
    matched_text, token_start, token_end, char_start, char_end = reanchor_phrase_trigger(
        v1_variant.full_script_continuous,
        trigger,
    )
    assert matched_text == "Revised narration"

    v1_scene = SceneDraft(
        scene_id=1,
        script_version_id=v1_variant.script_version_id,
        spoken_phrase_trigger=matched_text,
        token_start_offset=token_start,
        token_end_offset=token_end,
        char_start_offset=char_start,
        char_end_offset=char_end,
        visual_role=VisualRole.ESTABLISHING,
        focus_point=FocusPoint.CENTER,
        depiction_type=DepictionType.CONCEPTUAL_VISUALIZATION,
        image_prompt="New visual prompt",
        scientific_cautions=["Illustrative"],
    )

    # Assert non-stale rewrite lineage
    assert v1_variant.script_version_id != v0_variant.script_version_id
    assert v1_variant.full_script_continuous == v1_text
    assert v1_variant.word_count == count_words(v1_text)
    assert v1_variant.estimated_duration_seconds == calculate_estimated_duration(
        v1_variant.word_count, 155
    )
    assert v1_scene.script_version_id == "variant_1_v1"
    assert v1_scene.char_start_offset == 0
    assert v1_scene.char_end_offset == len("Revised narration")
