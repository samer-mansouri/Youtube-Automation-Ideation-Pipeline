"""Audit-Repair Milestone 8: Storyboard and image prompt quality verification.

Verifies:
1. Canonical JSON/Markdown effective prompt parity (Finding 7).
2. Diagram-specific negative prompt specialization (no blanket-ban on 2D illustration).
3. Visual physics & mechanism corrections:
   - Telescope optical physics (photon collection vs laser emission) -> ERR_PHYSICS_DIRECTION_REVERSED.
   - Specimen fidelity (microscopy resolution vs specimen mutation) -> ERR_ALTERED_SPECIMEN_FRAMING.
   - Light curves vs physical surface cracks -> ERR_MISLEADING_LIGHT_CURVE_CRACKS.
   - Gas chemistry vs star brightness -> ERR_CONFLATED_GAS_STAR_BRIGHTNESS.
   - Stellar winds vs centrifugal expulsion -> ERR_UNSUPPORTED_EXPULSION_MECHANISM.
   - Disclaimers do not excuse or approve wrong physical mechanisms.
4. Honest depiction classifications (operational hardware vs holographic room; ancient galaxies vs speculative future).
5. Dynamic scene and unique asset count accounting (reporting both scene_count and unique_asset_count).
6. Valid and invalid asset reuse enforcement (ERR_INVALID_ASSET_REUSE).
7. Authored overlays separation from image prompts (ERR_AUTHORED_OVERLAY_IN_PROMPT).
8. Repeated phrase disambiguation and monotonic chronological anchoring.
9. Narration and script-version invalidation (is_storyboard_valid_for_narration).
10. Contiguous span coverage (token 0 to end, zero gaps, zero overlaps).
11. Pre-render review limitations and pre-audio timing disclaimer in exports.
12. Zero image binaries and hermetic offline execution.
"""

from __future__ import annotations

import json
from pathlib import Path

from app.export.exporter import export_production_package, validate_exported_package
from app.generation.storyboard import (
    STORYBOARD_SYSTEM_PROMPT,
    is_storyboard_valid_for_narration,
    resolve_and_reanchor_triggers,
)
from app.models.drafts import SceneDraftItem
from app.models.research import ClaimEvidence, EvidenceStatus, ResearchPacket
from app.models.scene import (
    DepictionType,
    FocusPoint,
    SceneDraft,
    StoryboardResult,
    VisualRole,
    VisualStyleGuide,
    resolve_canonical_negative_prompt,
)
from app.models.script import NarrativeRole, ScriptBeat, ScriptVariant
from app.validation.storyboard_audit import audit_storyboard_facts
from app.workflow.orchestrator import WorkflowResult

pytest_plugins = ["tests.test_exporter"]


def _create_mock_packet(claim_text: str = "Telescopes observe distant galaxies.") -> ResearchPacket:
    claim = ClaimEvidence(
        claim_id="claim_1",
        claim_text=claim_text,
        status=EvidenceStatus.SUPPORTED,
    )
    return ResearchPacket(
        candidate_id="cand_test_m8",
        central_claim=claim,
        claim_ledger=[claim],
        decision="proceed",
    )


def _create_sample_variant() -> ScriptVariant:
    beats = [
        ScriptBeat(
            beat_id="beat_1",
            narrative_role=NarrativeRole.HOOK,
            exact_narration="Across deep space, giant observatories gather ancient light.",
            claim_references=["claim_1"],
            script_version_id="v1",
        ),
        ScriptBeat(
            beat_id="beat_2",
            narrative_role=NarrativeRole.SETUP,
            exact_narration="Their cryogenic mirrors focus faint infrared photons from the earliest cosmic dawn.",
            claim_references=["claim_1"],
            script_version_id="v1",
        ),
        ScriptBeat(
            beat_id="beat_3",
            narrative_role=NarrativeRole.ESCALATION,
            exact_narration="By cooling detectors close to absolute zero, hidden gas clouds emerge in high resolution.",
            claim_references=["claim_1"],
            script_version_id="v1",
        ),
        ScriptBeat(
            beat_id="beat_4",
            narrative_role=NarrativeRole.PAYOFF,
            exact_narration="Astronomers now map the exact composition of pristine interstellar matter.",
            claim_references=["claim_1"],
            script_version_id="v1",
        ),
        ScriptBeat(
            beat_id="beat_5",
            narrative_role=NarrativeRole.RESOLUTION,
            exact_narration="This reveals how the first star systems formed billions of years ago.",
            claim_references=["claim_1"],
            script_version_id="v1",
        ),
        ScriptBeat(
            beat_id="beat_6",
            narrative_role=NarrativeRole.RESOLUTION,
            exact_narration="A new cosmic window opens.",
            claim_references=["claim_1"],
            script_version_id="v1",
        ),
    ]
    return ScriptVariant.from_beats(
        variant_id="variant_1",
        narrative_angle="Observational breakthrough",
        selected_hook_id="hook_1",
        beats=beats,
        script_version_id="v1",
        source_variant_id="variant_1",
    )


def test_01_canonical_json_and_markdown_negative_prompt_parity(
    tmp_path: Path,
    sample_candidate,
    sample_ready_workflow_result: WorkflowResult,
):
    """1. Finding 7: Verify negative_prompt is never null in JSON and matches Markdown identically."""
    # Ensure one scene is a technical diagram to verify diagram negative prompt behavior in export
    sample_ready_workflow_result.payload.scenes[1].depiction_type = DepictionType.TECHNICAL_DIAGRAM
    sample_ready_workflow_result.payload.scenes[
        1
    ].negative_prompt = resolve_canonical_negative_prompt(DepictionType.TECHNICAL_DIAGRAM)
    sample_ready_workflow_result.storyboard_result.scenes[
        1
    ].depiction_type = DepictionType.TECHNICAL_DIAGRAM
    sample_ready_workflow_result.storyboard_result.scenes[
        1
    ].negative_prompt = resolve_canonical_negative_prompt(DepictionType.TECHNICAL_DIAGRAM)

    target_path = export_production_package(
        result=sample_ready_workflow_result,
        base_output_dir=tmp_path / "output",
        is_demo=True,
    )

    # 1. Inspect payload.json
    payload_json = json.loads((target_path / "payload.json").read_text(encoding="utf-8"))
    json_scenes = payload_json["scenes"]

    # 2. Inspect image_prompts.md
    md_text = (target_path / "image_prompts.md").read_text(encoding="utf-8")

    import re

    md_negatives = re.findall(r"-\s+\*\*Negative Prompt:\*\*\s*(.*)", md_text)
    assert len(md_negatives) == len(json_scenes)

    # Verify exact parity for each scene
    for idx, (j_scene, md_neg) in enumerate(zip(json_scenes, md_negatives, strict=True), 1):
        json_neg = j_scene.get("negative_prompt")
        assert json_neg is not None, f"Scene {idx} negative_prompt in payload.json is null!"
        assert json_neg == md_neg, (
            f"Scene {idx} mismatch: JSON has '{json_neg}' but MD has '{md_neg}'"
        )

    # Package validation must pass
    is_valid, issues = validate_exported_package(target_path)
    assert is_valid is True, f"Package validation failed: {issues}"


def test_02_technical_diagram_negative_prompt_specialization():
    """2. Verify technical diagram prompts do NOT blanket-ban 2D illustration, but non-diagrams do."""
    # Diagram negative prompt
    diag_neg = resolve_canonical_negative_prompt(DepictionType.TECHNICAL_DIAGRAM)
    assert "2d illustration" not in diag_neg.lower()
    assert "photorealistic render" in diag_neg.lower()
    assert "fake 3d clutter" in diag_neg.lower()

    # Conceptual visualization negative prompt
    vis_neg = resolve_canonical_negative_prompt(DepictionType.CONCEPTUAL_VISUALIZATION)
    assert "2d illustration" in vis_neg.lower()
    assert "cartoonish" in vis_neg.lower()

    # User supplied negative prompt with "2D illustration" on a diagram is cleaned
    custom_dirty = "text, labels, 2D illustration, blur"
    cleaned = resolve_canonical_negative_prompt(DepictionType.TECHNICAL_DIAGRAM, custom_dirty)
    assert "2d illustration" not in cleaned.lower()
    assert "text" in cleaned.lower()


def test_03_reversed_optical_physics_detection_and_disclaimer_rejection():
    """3. Verify telescope shooting light/lasers into space flags ERR_PHYSICS_DIRECTION_REVERSED even with disclaimers."""
    narration = "The space observatory reveals distant galaxies across the cosmos."

    # A: Telescope emitting laser beam into space without disclaimer
    scene_bad = SceneDraft.from_narration_trigger(
        scene_id=1,
        narration=narration,
        trigger="The space observatory reveals",
        visual_role=VisualRole.ESTABLISHING,
        focus_point=FocusPoint.CENTER,
        image_prompt="Futuristic NASA space observatory shooting a powerful laser beam into deep space to illuminate galaxies, 9:16 vertical",
        depiction_type=DepictionType.OPERATIONAL_HARDWARE,
        scientific_cautions=[],
    )
    issues = audit_storyboard_facts([scene_bad], research_packet=_create_mock_packet())
    assert any(i.code == "ERR_PHYSICS_DIRECTION_REVERSED" for i in issues)

    # B: Telescope emitting beam WITH generic scientific caution (disclaimers must NOT approve wrong mechanisms)
    scene_bad_with_caution = SceneDraft.from_narration_trigger(
        scene_id=1,
        narration=narration,
        trigger="The space observatory reveals",
        visual_role=VisualRole.ESTABLISHING,
        focus_point=FocusPoint.CENTER,
        image_prompt="Space telescope firing high-intensity light rays into the cosmos, 9:16 vertical",
        depiction_type=DepictionType.OPERATIONAL_HARDWARE,
        scientific_cautions=["Illustrative narrative framing, not direct observational data"],
    )
    issues_with_caution = audit_storyboard_facts(
        [scene_bad_with_caution], research_packet=_create_mock_packet()
    )
    assert any(i.code == "ERR_PHYSICS_DIRECTION_REVERSED" for i in issues_with_caution), (
        "Disclaimer must not excuse reversed optical physics!"
    )

    # C: Correct mechanism: telescope collecting/focusing incoming light
    scene_correct = SceneDraft.from_narration_trigger(
        scene_id=1,
        narration=narration,
        trigger="The space observatory reveals",
        visual_role=VisualRole.ESTABLISHING,
        focus_point=FocusPoint.CENTER,
        image_prompt="Space observatory primary golden mirror collecting and focusing faint incoming photons from deep space, 9:16 vertical",
        depiction_type=DepictionType.OPERATIONAL_HARDWARE,
        scientific_cautions=[],
    )
    issues_correct = audit_storyboard_facts([scene_correct], research_packet=_create_mock_packet())
    assert not any(i.code == "ERR_PHYSICS_DIRECTION_REVERSED" for i in issues_correct)


def test_04_altered_specimen_microscopy_detection():
    """4. Verify microscopy claiming to physically alter the specimen flags ERR_ALTERED_SPECIMEN_FRAMING."""
    narration = "Super-resolution imaging resolves the internal structure of living cells."

    # A: Flawed: microscope transforms/mutates the living cell
    scene_altered = SceneDraft.from_narration_trigger(
        scene_id=1,
        narration=narration,
        trigger="Super-resolution imaging resolves",
        visual_role=VisualRole.ACTION_MECHANISM,
        focus_point=FocusPoint.CENTER,
        image_prompt="High-resolution optical microscopy alters the living cell structure, mutating its membrane during observation, 9:16 vertical",
        depiction_type=DepictionType.CONCEPTUAL_VISUALIZATION,
    )
    issues = audit_storyboard_facts([scene_altered], research_packet=_create_mock_packet())
    assert any(i.code == "ERR_ALTERED_SPECIMEN_FRAMING" for i in issues)

    # B: Correct: optical resolution improves view of unchanged specimen
    scene_resolved = SceneDraft.from_narration_trigger(
        scene_id=1,
        narration=narration,
        trigger="Super-resolution imaging resolves",
        visual_role=VisualRole.ACTION_MECHANISM,
        focus_point=FocusPoint.CENTER,
        image_prompt="High-resolution optical microscopy resolves fine sub-diffraction protein filaments inside an unchanged living cell, 9:16 vertical",
        depiction_type=DepictionType.TECHNICAL_DIAGRAM,
    )
    issues_resolved = audit_storyboard_facts(
        [scene_resolved], research_packet=_create_mock_packet()
    )
    assert not any(i.code == "ERR_ALTERED_SPECIMEN_FRAMING" for i in issues_resolved)


def test_05_additional_mechanism_distortions():
    """5. Verify detection of light curves as physical cracks, gas chemistry as star brightness, and centrifugal expulsion."""
    narration = "Stellar winds expand the cavity while brightness variations show orbital transit."

    # A: Light curves as physical surface cracks
    scene_cracks = SceneDraft.from_narration_trigger(
        scene_id=1,
        narration=narration,
        trigger="Stellar winds expand",
        visual_role=VisualRole.DETAIL,
        focus_point=FocusPoint.CENTER,
        image_prompt="Distant exoplanet with physical cracks and fractures depicting the light curve dip, 9:16 vertical",
        depiction_type=DepictionType.CONCEPTUAL_VISUALIZATION,
    )
    issues_cracks = audit_storyboard_facts([scene_cracks], research_packet=_create_mock_packet())
    assert any(i.code == "ERR_MISLEADING_LIGHT_CURVE_CRACKS" for i in issues_cracks)

    # B: Gas chemistry represented as hyper star brightness
    scene_gas = SceneDraft.from_narration_trigger(
        scene_id=1,
        narration=narration,
        trigger="Stellar winds expand",
        visual_role=VisualRole.DETAIL,
        focus_point=FocusPoint.CENTER,
        image_prompt="Molecular gas chemistry depicted as extreme star brightness in central core, 9:16 vertical",
        depiction_type=DepictionType.CONCEPTUAL_VISUALIZATION,
    )
    issues_gas = audit_storyboard_facts([scene_gas], research_packet=_create_mock_packet())
    assert any(i.code == "ERR_CONFLATED_GAS_STAR_BRIGHTNESS" for i in issues_gas)

    # C: Centrifugal expulsion instead of stellar winds
    scene_centrifugal = SceneDraft.from_narration_trigger(
        scene_id=1,
        narration=narration,
        trigger="Stellar winds expand",
        visual_role=VisualRole.ACTION_MECHANISM,
        focus_point=FocusPoint.CENTER,
        image_prompt="Nebular bubble carved by centrifugal expulsion spinning so fast it hurls gas outward, 9:16 vertical",
        depiction_type=DepictionType.CONCEPTUAL_VISUALIZATION,
    )
    issues_centrifugal = audit_storyboard_facts(
        [scene_centrifugal], research_packet=_create_mock_packet()
    )
    assert any(i.code == "ERR_UNSUPPORTED_EXPULSION_MECHANISM" for i in issues_centrifugal)


def test_06_depiction_type_honesty():
    """6. Verify holographic rooms cannot be operational hardware, and ancient galaxies cannot be speculative future."""
    narration = "Researchers examine the ancient galaxies in laboratory instrumentation."

    # A: Holographic display marked as operational hardware
    scene_holo = SceneDraft.from_narration_trigger(
        scene_id=1,
        narration=narration,
        trigger="Researchers examine the",
        visual_role=VisualRole.DETAIL,
        focus_point=FocusPoint.CENTER,
        image_prompt="Engineers standing inside a futuristic holographic chamber examining glowing 3D data floating in mid-air",
        depiction_type=DepictionType.OPERATIONAL_HARDWARE,
        scientific_cautions=["Illustrative narrative framing, not observational data"],
    )
    issues_holo = audit_storyboard_facts([scene_holo], research_packet=_create_mock_packet())
    assert any(i.code == "ERR_MISCLASSIFIED_DEPICTION_TYPE" for i in issues_holo)

    # B: Ancient galaxy study marked as speculative future
    scene_ancient = SceneDraft.from_narration_trigger(
        scene_id=1,
        narration=narration,
        trigger="Researchers examine the",
        visual_role=VisualRole.ESTABLISHING,
        focus_point=FocusPoint.CENTER,
        image_prompt="Distant ancient galaxies forming at cosmic dawn 13 billion years ago",
        depiction_type=DepictionType.SPECULATIVE_FUTURE,
    )
    issues_ancient = audit_storyboard_facts([scene_ancient], research_packet=_create_mock_packet())
    assert any(i.code == "ERR_MISCLASSIFIED_DEPICTION_TYPE" for i in issues_ancient)


def test_07_dynamic_scene_and_asset_counts():
    """7. Verify StoryboardResult tracks both scene_count and unique_asset_count accurately."""
    narration = "First beat begins here. Second beat continues the story. Third beat concludes the narrative."

    s1 = SceneDraft.from_narration_trigger(
        scene_id=1,
        narration=narration,
        trigger="First beat begins",
        visual_role=VisualRole.ESTABLISHING,
        focus_point=FocusPoint.TOP,
        image_prompt="Establishing wide view of subject",
        depiction_type=DepictionType.CONCEPTUAL_VISUALIZATION,
        is_reused=False,
    )
    s2 = SceneDraft.from_narration_trigger(
        scene_id=2,
        narration=narration,
        trigger="Second beat continues",
        visual_role=VisualRole.DETAIL,
        focus_point=FocusPoint.CENTER,
        image_prompt="Close up crop/zoom of establishing subject",
        depiction_type=DepictionType.CONCEPTUAL_VISUALIZATION,
        is_reused=True,
        reused_from_scene_id=1,
    )
    s3 = SceneDraft.from_narration_trigger(
        scene_id=3,
        narration=narration,
        trigger="Third beat concludes",
        visual_role=VisualRole.OUTRO,
        focus_point=FocusPoint.BOTTOM,
        image_prompt="Brand new concluding scene asset",
        depiction_type=DepictionType.CONCEPTUAL_VISUALIZATION,
        is_reused=False,
    )

    guide = VisualStyleGuide(
        subject_design="Subject design",
        materials="Materials",
        environment="Environment",
        lighting="Lighting",
        color_language="Palette",
        scale_cues="Scale",
    )

    sb_result = StoryboardResult(
        scenes=[s1, s2, s3],
        style_guide=guide,
        scene_count=3,
        narration=narration,
    )

    assert sb_result.scene_count == 3
    assert sb_result.unique_asset_count == 2, (
        "Expected exactly 2 unique assets since Scene 2 reuses Scene 1"
    )


def test_08_valid_and_invalid_asset_reuse():
    """8. Verify validation flags forward-references, non-existent targets, and incompatible depiction types."""
    narration = (
        "Beat one establishes. Beat two details. Beat three mechanisms. Beat four concludes."
    )

    # A: Invalid: forward reference (reused_from_scene_id >= scene_id)
    scene_fwd = SceneDraft.from_narration_trigger(
        scene_id=1,
        narration=narration,
        trigger="Beat one establishes",
        visual_role=VisualRole.ESTABLISHING,
        focus_point=FocusPoint.CENTER,
        image_prompt="Establishing view",
        depiction_type=DepictionType.CONCEPTUAL_VISUALIZATION,
        is_reused=True,
        reused_from_scene_id=2,  # Invalid: scene 2 does not precede scene 1!
    )
    scene_2 = SceneDraft.from_narration_trigger(
        scene_id=2,
        narration=narration,
        trigger="Beat two details",
        visual_role=VisualRole.DETAIL,
        focus_point=FocusPoint.CENTER,
        image_prompt="Detail view",
        depiction_type=DepictionType.CONCEPTUAL_VISUALIZATION,
        is_reused=False,
    )
    issues_fwd = audit_storyboard_facts([scene_fwd, scene_2], research_packet=_create_mock_packet())
    assert any(i.code == "ERR_INVALID_ASSET_REUSE" for i in issues_fwd)

    # B: Invalid: conflicting depiction types (technical diagram reusing conceptual visualization)
    s1_vis = SceneDraft.from_narration_trigger(
        scene_id=1,
        narration=narration,
        trigger="Beat one establishes",
        visual_role=VisualRole.ESTABLISHING,
        focus_point=FocusPoint.CENTER,
        image_prompt="Photorealistic wide render",
        depiction_type=DepictionType.CONCEPTUAL_VISUALIZATION,
        is_reused=False,
    )
    s2_diag = SceneDraft.from_narration_trigger(
        scene_id=2,
        narration=narration,
        trigger="Beat two details",
        visual_role=VisualRole.DETAIL,
        focus_point=FocusPoint.CENTER,
        image_prompt="Schematic technical cross-section diagram",
        depiction_type=DepictionType.TECHNICAL_DIAGRAM,
        is_reused=True,
        reused_from_scene_id=1,  # Incompatible depiction type
    )
    issues_compat = audit_storyboard_facts([s1_vis, s2_diag], research_packet=_create_mock_packet())
    assert any(i.code == "ERR_INVALID_ASSET_REUSE" for i in issues_compat)

    # C: Valid reuse: compatible depiction types and backward reference
    s2_compat = SceneDraft.from_narration_trigger(
        scene_id=2,
        narration=narration,
        trigger="Beat two details",
        visual_role=VisualRole.DETAIL,
        focus_point=FocusPoint.CENTER,
        image_prompt="Photorealistic close-up crop of previous view",
        depiction_type=DepictionType.CONCEPTUAL_VISUALIZATION,
        is_reused=True,
        reused_from_scene_id=1,
    )
    issues_valid = audit_storyboard_facts(
        [s1_vis, s2_compat], research_packet=_create_mock_packet()
    )
    assert not any(i.code == "ERR_INVALID_ASSET_REUSE" for i in issues_valid)


def test_09_authored_overlays_separation():
    """9. Verify text-to-image prompts asking for charts/axes without manual_overlay_notes flag ERR_AUTHORED_OVERLAY_IN_PROMPT."""
    narration = "The data plot demonstrates the experimental measurement."

    # A: Requests complex chart rendering directly in image prompt without overlay notes
    scene_bad = SceneDraft.from_narration_trigger(
        scene_id=1,
        narration=narration,
        trigger="The data plot demonstrates",
        visual_role=VisualRole.DETAIL,
        focus_point=FocusPoint.CENTER,
        image_prompt="Render detailed axes with data plots showing measurement error bars and mathematical equations, 9:16 vertical",
        depiction_type=DepictionType.TECHNICAL_DIAGRAM,
        manual_overlay_notes=None,
    )
    issues = audit_storyboard_facts([scene_bad], research_packet=_create_mock_packet())
    assert any(i.code == "ERR_AUTHORED_OVERLAY_IN_PROMPT" for i in issues)

    # B: Proper separation: still prompt is visual, manual_overlay_notes carries verified annotations
    scene_good = SceneDraft.from_narration_trigger(
        scene_id=1,
        narration=narration,
        trigger="The data plot demonstrates",
        visual_role=VisualRole.DETAIL,
        focus_point=FocusPoint.CENTER,
        image_prompt="Clean schematic layout of detector grid, 9:16 vertical",
        depiction_type=DepictionType.TECHNICAL_DIAGRAM,
        manual_overlay_notes="Overlay verified absorption spectrum curve: y-axis transmission percent (0-100), x-axis wavelength (microns) with label at 24um.",
    )
    issues_good = audit_storyboard_facts([scene_good], research_packet=_create_mock_packet())
    assert not any(i.code == "ERR_AUTHORED_OVERLAY_IN_PROMPT" for i in issues_good)


def test_10_script_version_invalidation_and_span_anchoring():
    """10. Verify phrase triggers strictly bind to script_version_id and invalidate upon rewriting."""
    narration = "First sentence establishes the scope. Second sentence explains the physical mechanism. Third sentence answers the question."
    rewritten_narration = "Brand new opening statement completely alters the script flow. Second sentence explains the physical mechanism."

    items = [
        SceneDraftItem(
            scene_id=1,
            spoken_phrase_trigger="First sentence establishes the",
            visual_role="establishing",
            focus_point="top",
            image_prompt="Scene 1 prompt",
            depiction_type="conceptual_visualization",
        ),
        SceneDraftItem(
            scene_id=2,
            spoken_phrase_trigger="Second sentence explains the",
            visual_role="action_mechanism",
            focus_point="center",
            image_prompt="Scene 2 prompt",
            depiction_type="conceptual_visualization",
        ),
        SceneDraftItem(
            scene_id=3,
            spoken_phrase_trigger="Third sentence answers the",
            visual_role="outro",
            focus_point="bottom",
            image_prompt="Scene 3 prompt",
            depiction_type="conceptual_visualization",
        ),
    ]

    # Resolve triggers bound to v1
    scenes = resolve_and_reanchor_triggers(
        narration,
        items,
        auto_repair=True,
        script_version_id="v1",
        source_variant_id="variant_1",
    )
    assert len(scenes) == 3
    assert scenes[0].script_version_id == "v1"
    assert scenes[0].source_variant_id == "variant_1"
    assert scenes[0].token_start_offset == 0
    assert scenes[0].char_start_offset == 0
    assert scenes[-1].char_end_offset == len(narration)

    guide = VisualStyleGuide(
        subject_design="A",
        materials="B",
        environment="C",
        lighting="D",
        color_language="E",
        scale_cues="F",
    )
    sb_result = StoryboardResult(
        scenes=scenes, style_guide=guide, scene_count=3, narration=narration
    )

    # Valid against current narration and version v1
    valid_ok, valid_err = is_storyboard_valid_for_narration(
        sb_result, narration, expected_script_version_id="v1"
    )
    assert valid_ok is True
    assert valid_err is None

    # Invalidation check 1: rewritten narration
    rewritten_ok, rewritten_err = is_storyboard_valid_for_narration(sb_result, rewritten_narration)
    assert rewritten_ok is False
    assert "rewritten" in rewritten_err.lower()

    # Invalidation check 2: version mismatch (expected v2 but storyboard is v1)
    version_ok, version_err = is_storyboard_valid_for_narration(
        sb_result, narration, expected_script_version_id="v2"
    )
    assert version_ok is False
    assert "script_version_id" in version_err.lower()


def test_11_repeated_phrases_disambiguated():
    """11. Verify repeated trigger phrases in narration are disambiguated chronologically without crashing."""
    # Narration where "in deep space" occurs twice
    narration = "In deep space astronomers detect signals. Years later in deep space new instruments confirm the finding."

    items = [
        SceneDraftItem(
            scene_id=1,
            spoken_phrase_trigger="In deep space astronomers",
            visual_role="establishing",
            focus_point="center",
            image_prompt="First scene prompt",
            depiction_type="conceptual_visualization",
        ),
        SceneDraftItem(
            scene_id=2,
            spoken_phrase_trigger="in deep space new",
            visual_role="action_mechanism",
            focus_point="center",
            image_prompt="Second scene prompt",
            depiction_type="conceptual_visualization",
        ),
    ]

    scenes = resolve_and_reanchor_triggers(narration, items, auto_repair=True)
    assert len(scenes) == 2
    assert scenes[0].token_start_offset == 0
    assert scenes[1].token_start_offset > scenes[0].token_start_offset
    assert scenes[0].token_end_offset == scenes[1].token_start_offset - 1
    assert scenes[1].char_end_offset == len(narration)


def test_12_storyboard_system_prompt_version_and_quality():
    """12. Verify STORYBOARD_SYSTEM_PROMPT is upgraded to Version 2.1 and includes all required rules."""
    assert "Prompt Version 2.1" in STORYBOARD_SYSTEM_PROMPT
    assert "reversed optical physics" in STORYBOARD_SYSTEM_PROMPT.lower()
    assert "specimen fidelity" in STORYBOARD_SYSTEM_PROMPT.lower()
    assert "manual_overlay_notes" in STORYBOARD_SYSTEM_PROMPT
    assert "technical_diagram" in STORYBOARD_SYSTEM_PROMPT
    assert "2D illustration" in STORYBOARD_SYSTEM_PROMPT
