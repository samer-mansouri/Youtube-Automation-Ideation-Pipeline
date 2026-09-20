"""Unit and regression tests for storyboard trigger auto-repair and diagnostic persistence.

Verifies:
1. Paraphrased triggers (such as 'more than 100 times' vs script narration) auto-repair cleanly.
2. Chronological disambiguation of repeated phrases.
3. Sub-phrase matching and lexical similarity recovery.
4. Complete trigger hallucination recovery via proportional placement.
5. Strict mode (auto_repair=False) preserves exact ValueError contract.
6. Failure diagnostics export preserves hooks.json and script_variants.json.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.export.exporter import export_failure_diagnostics
from app.generation.storyboard import resolve_and_reanchor_triggers
from app.models.candidate import Candidate
from app.models.drafts import SceneDraftItem
from app.text import count_words, find_phrase_matches
from app.workflow import WorkflowResult, WorkflowStatus

pytest_plugins = ["tests.test_exporter"]


def test_exact_valid_triggers_preserved_as_is() -> None:
    """Verify verbatim, well-ordered triggers are preserved without alteration."""
    narration = (
        "Astronomers analyzing Webb telescope data discovered an atmospheric anomaly. "
        "This extreme finding forces us to rewrite planetary evolution."
    )
    items = [
        SceneDraftItem(
            scene_id=1,
            spoken_phrase_trigger="Astronomers analyzing Webb telescope",
            visual_role="establishing",
            focus_point="center",
            image_prompt="Telescope shot, vertical 9:16.",
            depiction_type="conceptual_visualization",
        ),
        SceneDraftItem(
            scene_id=2,
            spoken_phrase_trigger="forces us to rewrite",
            visual_role="climax",
            focus_point="top",
            image_prompt="Atmosphere render, vertical 9:16.",
            depiction_type="conceptual_visualization",
        ),
    ]

    scenes = resolve_and_reanchor_triggers(narration, items, auto_repair=True)
    assert len(scenes) == 2
    assert scenes[0].spoken_phrase_trigger == "Astronomers analyzing Webb telescope"
    assert scenes[1].spoken_phrase_trigger == "forces us to rewrite"
    assert scenes[0].token_start_offset == 0
    assert scenes[0].token_end_offset + 1 == scenes[1].token_start_offset
    assert scenes[1].token_end_offset == count_words(narration) - 1


def test_out_of_order_triggers_auto_repaired() -> None:
    """Verify reverse chronological triggers are auto-repaired in auto_repair=True mode."""
    narration = (
        "First sentence introduces the star. "
        "Second sentence describes the planet. "
        "Third sentence explores the atmosphere."
    )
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

    # Strict mode raises
    with pytest.raises(ValueError, match="Scene 1 must start at token 0|drift out of order"):
        resolve_and_reanchor_triggers(narration, items, auto_repair=False)

    # Auto-repair mode fixes ordering and ensures scene 1 at token 0
    scenes = resolve_and_reanchor_triggers(narration, items, auto_repair=True)
    assert len(scenes) == 2
    assert scenes[0].token_start_offset == 0
    assert scenes[1].token_start_offset > scenes[0].token_start_offset
    assert scenes[0].token_end_offset + 1 == scenes[1].token_start_offset


def test_paraphrased_trigger_auto_repaired_regression() -> None:
    """Reproduces and verifies fix for live run failure:

    Trigger 'more than 100 times' paraphrased when script says 'over 100 times'.
    """
    narration = (
        "Astronomers analyzing Webb telescope data discovered an atmospheric anomaly "
        "that exceeds previous models by over 100 times in density. "
        "This extreme finding forces us to rewrite planetary evolution."
    )

    items = [
        SceneDraftItem(
            scene_id=1,
            spoken_phrase_trigger="Astronomers analyzing Webb telescope",
            visual_role="establishing",
            focus_point="center",
            image_prompt="Astronomers with deep space telescopes, vertical 9:16.",
            depiction_type="conceptual_visualization",
        ),
        SceneDraftItem(
            scene_id=2,
            # Paraphrase: LLM wrote 'more than 100 times', script has 'over 100 times'
            spoken_phrase_trigger="more than 100 times",
            visual_role="detail",
            focus_point="center",
            image_prompt="Atmospheric density graphic, vertical 9:16.",
            depiction_type="conceptual_visualization",
        ),
        SceneDraftItem(
            scene_id=3,
            spoken_phrase_trigger="forces us to rewrite",
            visual_role="climax",
            focus_point="top",
            image_prompt="Planetary atmosphere simulation, vertical 9:16.",
            depiction_type="conceptual_visualization",
        ),
    ]

    # In strict mode (auto_repair=False), it must raise ValueError
    with pytest.raises(ValueError, match="not found in script narration"):
        resolve_and_reanchor_triggers(narration, items, auto_repair=False)

    # In auto-repair mode (auto_repair=True), it resolves cleanly
    scenes = resolve_and_reanchor_triggers(narration, items, auto_repair=True)
    assert len(scenes) == 3

    # Scene 1 starts at token 0
    assert scenes[0].token_start_offset == 0
    assert scenes[0].char_start_offset == 0

    # Scene 2 was repaired to an exact contiguous slice in narration
    scene_2_trigger = scenes[1].spoken_phrase_trigger
    s2_matches = find_phrase_matches(narration, scene_2_trigger)
    assert len(s2_matches) == 1
    assert "100 times" in scene_2_trigger or "over 100" in scene_2_trigger

    # Chronological ordering and zero-gap span invariants
    assert (
        scenes[0].token_start_offset < scenes[1].token_start_offset < scenes[2].token_start_offset
    )
    assert scenes[0].token_end_offset + 1 == scenes[1].token_start_offset
    assert scenes[1].token_end_offset + 1 == scenes[2].token_start_offset
    assert scenes[2].token_end_offset == count_words(narration) - 1


def test_subphrase_trigger_recovery() -> None:
    """Verify trigger with extra trailing words recovers via sub-phrase matching."""
    narration = (
        "When massive stars implode into singularities, gravity becomes infinite. "
        "Nothing, not even light, escapes the cosmic event horizon."
    )
    items = [
        SceneDraftItem(
            scene_id=1,
            spoken_phrase_trigger="When massive stars implode",
            visual_role="establishing",
            focus_point="center",
            image_prompt="Dying massive star, vertical 9:16.",
            depiction_type="conceptual_visualization",
        ),
        SceneDraftItem(
            scene_id=2,
            # 'implode into singularities quickly' has 'quickly' which is not in script
            spoken_phrase_trigger="implode into singularities quickly",
            visual_role="detail",
            focus_point="center",
            image_prompt="Singularity collapse, vertical 9:16.",
            depiction_type="conceptual_visualization",
        ),
        SceneDraftItem(
            scene_id=3,
            spoken_phrase_trigger="escapes the cosmic event",
            visual_role="climax",
            focus_point="top",
            image_prompt="Event horizon shadow, vertical 9:16.",
            depiction_type="conceptual_visualization",
        ),
    ]

    scenes = resolve_and_reanchor_triggers(narration, items, auto_repair=True)
    assert len(scenes) == 3
    assert (
        scenes[0].token_start_offset < scenes[1].token_start_offset < scenes[2].token_start_offset
    )
    assert scenes[0].token_end_offset + 1 == scenes[1].token_start_offset
    assert scenes[1].token_end_offset + 1 == scenes[2].token_start_offset


def test_ambiguous_repeated_phrases_disambiguated() -> None:
    """Verify identical phrases repeated in narration are disambiguated chronologically."""
    narration = "Deep space is silent. The expedition ship powers forward. Deep space is silent."
    items = [
        SceneDraftItem(
            scene_id=1,
            spoken_phrase_trigger="Deep space is silent",
            visual_role="establishing",
            focus_point="center",
            image_prompt="Silent void, vertical 9:16.",
            depiction_type="conceptual_visualization",
        ),
        SceneDraftItem(
            scene_id=2,
            spoken_phrase_trigger="expedition ship powers forward",
            visual_role="detail",
            focus_point="center",
            image_prompt="Ship engines firing, vertical 9:16.",
            depiction_type="conceptual_visualization",
        ),
        SceneDraftItem(
            scene_id=3,
            spoken_phrase_trigger="Deep space is silent",
            visual_role="outro",
            focus_point="bottom",
            image_prompt="Ship disappearing into the void, vertical 9:16.",
            depiction_type="conceptual_visualization",
        ),
    ]

    # Strict mode raises error on ambiguous trigger
    with pytest.raises(ValueError, match="ambiguous: matches 2 times"):
        resolve_and_reanchor_triggers(narration, items, auto_repair=False)

    # Auto-repair mode disambiguates
    scenes = resolve_and_reanchor_triggers(narration, items, auto_repair=True)
    assert len(scenes) == 3
    assert scenes[0].token_start_offset == 0
    assert scenes[1].token_start_offset > 0
    assert scenes[2].token_start_offset > scenes[1].token_start_offset


def test_completely_hallucinated_trigger_proportional_recovery() -> None:
    """Verify completely hallucinated trigger with 0 word overlap places proportionally."""
    narration = (
        "Beneath the ice of Europa lies a vast salty ocean warmed by tidal friction. "
        "Hydrothermal vents could support exotic extraterrestrial ecosystems."
    )
    items = [
        SceneDraftItem(
            scene_id=1,
            spoken_phrase_trigger="Beneath the ice of",
            visual_role="establishing",
            focus_point="center",
            image_prompt="Europa surface ice, vertical 9:16.",
            depiction_type="conceptual_visualization",
        ),
        SceneDraftItem(
            scene_id=2,
            # Completely hallucinated words not anywhere in script
            spoken_phrase_trigger="quantum computer mainframe boot",
            visual_role="detail",
            focus_point="center",
            image_prompt="Interior ocean, vertical 9:16.",
            depiction_type="conceptual_visualization",
        ),
        SceneDraftItem(
            scene_id=3,
            spoken_phrase_trigger="support exotic extraterrestrial ecosystems",
            visual_role="climax",
            focus_point="bottom",
            image_prompt="Hydrothermal vents glowing, vertical 9:16.",
            depiction_type="conceptual_visualization",
        ),
    ]

    scenes = resolve_and_reanchor_triggers(narration, items, auto_repair=True)
    assert len(scenes) == 3
    assert scenes[0].token_start_offset == 0
    assert 0 < scenes[1].token_start_offset < scenes[2].token_start_offset
    assert scenes[0].token_end_offset + 1 == scenes[1].token_start_offset
    assert scenes[1].token_end_offset + 1 == scenes[2].token_start_offset

    # Trigger for scene 2 is now a valid contiguous slice of the narration
    s2_matches = find_phrase_matches(narration, scenes[1].spoken_phrase_trigger)
    assert len(s2_matches) == 1


def test_scene_1_skipped_opening_words_repaired() -> None:
    """Verify Scene 1 trigger that skips first words is auto-reanchored to token 0."""
    narration = "In the deep void of space, stars collapse into singularity."
    items = [
        SceneDraftItem(
            scene_id=1,
            spoken_phrase_trigger="stars collapse into singularity",  # Skips 'In the deep void of space'
            visual_role="establishing",
            focus_point="center",
            image_prompt="Stars collapsing, vertical 9:16.",
            depiction_type="conceptual_visualization",
        ),
    ]

    with pytest.raises(ValueError, match="Scene 1 must start at token 0"):
        resolve_and_reanchor_triggers(narration, items, auto_repair=False)

    scenes = resolve_and_reanchor_triggers(narration, items, auto_repair=True)
    assert len(scenes) == 1
    assert scenes[0].token_start_offset == 0
    assert scenes[0].char_start_offset == 0
    assert scenes[0].token_end_offset == count_words(narration) - 1


def test_export_failure_diagnostics_preserves_hooks_and_scripts(
    tmp_path: Path,
    sample_candidate: Candidate,
    sample_ready_workflow_result: WorkflowResult,
) -> None:
    """Verify failure diagnostics preserve hooks.json and script_variants.json if present."""
    output_dir = tmp_path / "output"

    result = WorkflowResult(
        status=WorkflowStatus.FAILED,
        project_id="proj_fail_test_002",
        candidate=sample_candidate,
        hooks_result=sample_ready_workflow_result.hooks_result,
        script_result=sample_ready_workflow_result.script_result,
        failure_reason="Storyboard generation failed: Trigger phrase not found.",
    )

    diag_path = export_failure_diagnostics(result, output_dir)
    assert diag_path.exists()
    assert (diag_path / "diagnostics.txt").exists()
    assert (diag_path / "hooks.json").exists()
    assert (diag_path / "script_variants.json").exists()

    hooks_data = json.loads((diag_path / "hooks.json").read_text(encoding="utf-8"))
    assert hooks_data["chosen_hook"]["id"] == "hook_1"

    scripts_data = json.loads((diag_path / "script_variants.json").read_text(encoding="utf-8"))
    assert scripts_data["chosen_variant"]["id"] == "variant_1"
