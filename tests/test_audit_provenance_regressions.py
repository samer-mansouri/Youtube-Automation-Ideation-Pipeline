"""Regression tests for audit, provenance, export consistency, and image reuse.

Verifies:
1. Demo candidate and research packet coherence with fixture generation (Gliese 486 b).
2. Mismatched research topic rejection in claim audit.
3. Feasible image reuse passes structural validation.
4. Infeasible image reuse fails structural validation (exterior view -> internal sensor).
5. Invalid reuse targets fail structural validation (future or missing scene).
6. Live token usage and call provenance tracked into manifest.
7. Mode indicator transparency (offline vs live).
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from unittest.mock import MagicMock

from app.cli import handle_demo
from app.config import Settings
from app.export.exporter import validate_exported_package
from app.models.diagnostics import ValidationSeverity
from app.models.hook import HookCandidate
from app.models.research import (
    ClaimEvidence,
    EvidenceStatus,
    ResearchPacket,
)
from app.models.scene import DepictionType, FocusPoint, SceneDraft, VisualRole
from app.models.script import CreativeBrief, NarrativeRole, ScriptBeat, ScriptVariant
from app.providers.llm import FixtureLLMProvider, OpenAITextGateway, TaskRole
from app.validation.claim_audit import audit_script_claims
from app.validation.structural import validate_structural_integrity


def test_regression_1_demo_packet_and_fixture_coherence(tmp_path: Path):
    """Test that python -m app demo produces 100% coherent Gliese 486 b artifacts."""
    demo_out = tmp_path / "demo_output"
    args = argparse.Namespace(output_dir=str(demo_out), json=True)
    code = handle_demo(args)
    assert code == 0

    subdirs = [d for d in demo_out.iterdir() if d.is_dir()]
    assert len(subdirs) == 1
    pkg_dir = subdirs[0]

    # Validate package integrity
    is_valid, issues = validate_exported_package(pkg_dir)
    assert is_valid, f"Demo package failed validation: {issues}"

    # Verify all artifacts reflect Gliese 486 b
    candidate_data = json.loads((pkg_dir / "candidate.json").read_text(encoding="utf-8"))
    assert "gliese" in candidate_data["title"].lower() or "gliese" in candidate_data["id"].lower()

    research_data = json.loads((pkg_dir / "research.json").read_text(encoding="utf-8"))
    assert "gliese" in research_data["central_claim"]["claim_text"].lower()

    script_md = (pkg_dir / "script.md").read_text(encoding="utf-8")
    assert "gliese" in script_md.lower() or "super-earth" in script_md.lower()

    manifest_data = json.loads((pkg_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest_data["is_fixture_demo"] is True
    assert manifest_data["ready_for_review"] is True


def test_regression_2_mismatched_research_topic_rejected_in_claim_audit():
    """Test that a script about Gliese 486 b is rejected if evaluated against graphene research."""
    # Build mismatched graphene research packet
    graphene_packet = ResearchPacket(
        candidate_id="cand_graphene_test",
        central_claim=ClaimEvidence(
            claim_id="claim_1",
            claim_text="Solid-state graphene supercapacitors achieve battery-level density with ultra-fast charging for electric flight.",
            evidence_references=[],
            status=EvidenceStatus.SUPPORTED,
        ),
        claim_ledger=[
            ClaimEvidence(
                claim_id="claim_1",
                claim_text="Solid-state graphene supercapacitors achieve battery-level density with ultra-fast charging for electric flight.",
                status=EvidenceStatus.SUPPORTED,
            ),
            ClaimEvidence(
                claim_id="claim_2",
                claim_text="The graphene matrix withstands 100,000 rapid charge cycles with zero thermal runaway risk.",
                status=EvidenceStatus.SUPPORTED,
            ),
        ],
        visual_facts=["Graphene matrix honeycomb"],
        uncertainties=["High volume costs"],
        decision="proceed",
    )

    # Gliese 486 b script
    from app.models.script import NarrativeRole

    script = ScriptVariant.from_beats(
        variant_id="variant_exoplanet",
        narrative_angle="mind-bending mechanism",
        selected_hook_id="hook_1",
        beats=[
            ScriptBeat(
                beat_id="beat_1",
                narrative_role=NarrativeRole.HOOK,
                exact_narration="This super-Earth is hotter than an oven, yet its sky is loaded with water.",
                claim_references=["claim_1"],
            ),
            ScriptBeat(
                beat_id="beat_2",
                narrative_role=NarrativeRole.SETUP,
                exact_narration="Twenty-six light years away, Gliese 486 b bakes under a red dwarf star at four hundred thirty degrees.",
                claim_references=["claim_2"],
            ),
            ScriptBeat(
                beat_id="beat_3",
                narrative_role=NarrativeRole.ESCALATION,
                exact_narration="At that searing temperature liquid oceans are impossible, yet Webb caught moisture absorption dips.",
                claim_references=["claim_1"],
            ),
            ScriptBeat(
                beat_id="beat_4",
                narrative_role=NarrativeRole.PAYOFF,
                exact_narration="The secret is atmospheric pressure and volatile chemistry, trapping superheated steam within a heavy atmosphere.",
                claim_references=["claim_1"],
            ),
            ScriptBeat(
                beat_id="beat_5",
                narrative_role=NarrativeRole.RESOLUTION,
                exact_narration="Unless host starspots contaminated the signal, this boiling world proves atmospheres can endure cosmic infernos.",
                claim_references=["claim_1"],
            ),
        ],
    )

    hook = HookCandidate(
        id="hook_1",
        text="This super-Earth is hotter than an oven, yet its sky is loaded with water.",
        archetype="inverse_reality",
        curiosity_gap="Why water on hot planet?",
        promised_payoff="Explains atmospheric pressure.",
        opening_visual_concept="Red exoplanet rim",
        claim_references=["claim_1"],
    )

    passed, issues, draft = audit_script_claims(
        script=script,
        hook=hook,
        research_packet=graphene_packet,
    )

    assert not passed
    assert len(issues) > 0
    issue_codes = {i.code for i in issues}
    assert (
        "ERR_UNRELATED_RESEARCH_TOPIC" in issue_codes
        or "ERR_UNSUPPORTED_ASSERTION" in issue_codes
        or "ERR_FACTUAL_AUDIT_FINDING" in issue_codes
    )


def test_regression_3_feasible_image_reuse_passes():
    """Test that a feasible crop/zoom reuse of a scene passes structural validation."""
    from app.models.script import NarrativeRole

    brief = CreativeBrief(
        candidate_id="cand_galaxy",
        topic_title="Galaxy Core",
        topic_summary="Observation of galactic core",
        selected_hook_id="hook_1",
        selected_hook_text="Webb observes the distant galaxy.",
        promised_payoff="Reveals bright core",
    )
    variant = ScriptVariant.from_beats(
        variant_id="var_1",
        narrative_angle="discovery",
        selected_hook_id="hook_1",
        beats=[
            ScriptBeat(
                beat_id="beat_1",
                narrative_role=NarrativeRole.HOOK,
                exact_narration="Webb observes the distant galaxy.",
                claim_references=[],
            ),
            ScriptBeat(
                beat_id="beat_2",
                narrative_role=NarrativeRole.SETUP,
                exact_narration="A closer look reveals the central core shining brightly.",
                claim_references=[],
            ),
        ],
    )

    # 6 scenes covering narration
    scenes = [
        SceneDraft(
            scene_id=1,
            spoken_phrase_trigger="Webb observes the distant",
            token_start_offset=0,
            token_end_offset=3,
            char_start_offset=0,
            char_end_offset=24,
            visual_role=VisualRole.ESTABLISHING,
            focus_point=FocusPoint.CENTER,
            depiction_type=DepictionType.CONCEPTUAL_VISUALIZATION,
            image_prompt="Wide view of distant spiral galaxy with glowing golden arms in deep space, vertical 9:16.",
            is_reused=False,
        ),
        SceneDraft(
            scene_id=2,
            spoken_phrase_trigger="galaxy. A closer look",
            token_start_offset=4,
            token_end_offset=7,
            char_start_offset=25,
            char_end_offset=46,
            visual_role=VisualRole.DETAIL,
            focus_point=FocusPoint.CENTER,
            depiction_type=DepictionType.CONCEPTUAL_VISUALIZATION,
            image_prompt="Tight crop and zoom into the central galactic core of the spiral galaxy, vertical 9:16.",
            suggested_camera_motion="Static reframe cropping into the galactic center",
            is_reused=True,
            reused_from_scene_id=1,
        ),
        SceneDraft(
            scene_id=3,
            spoken_phrase_trigger="reveals the central core",
            token_start_offset=8,
            token_end_offset=11,
            char_start_offset=47,
            char_end_offset=71,
            visual_role=VisualRole.DETAIL,
            focus_point=FocusPoint.CENTER,
            depiction_type=DepictionType.CONCEPTUAL_VISUALIZATION,
            image_prompt="Extreme macro detail of stellar density at galactic core, vertical 9:16.",
            is_reused=False,
        ),
        SceneDraft(
            scene_id=4,
            spoken_phrase_trigger="shining brightly.",
            token_start_offset=12,
            token_end_offset=13,
            char_start_offset=72,
            char_end_offset=89,
            visual_role=VisualRole.CINEMATIC_PAYOFF,
            focus_point=FocusPoint.CENTER,
            depiction_type=DepictionType.CONCEPTUAL_VISUALIZATION,
            image_prompt="Spectacular radiant emission from active core, vertical 9:16.",
            is_reused=False,
        ),
        SceneDraft(
            scene_id=5,
            spoken_phrase_trigger="shining brightly.",
            token_start_offset=12,
            token_end_offset=13,
            char_start_offset=72,
            char_end_offset=89,
            visual_role=VisualRole.OUTRO,
            focus_point=FocusPoint.CENTER,
            depiction_type=DepictionType.CONCEPTUAL_VISUALIZATION,
            image_prompt="Fade out from galactic core into black cosmic void, vertical 9:16.",
            is_reused=False,
        ),
        SceneDraft(
            scene_id=6,
            spoken_phrase_trigger="shining brightly.",
            token_start_offset=12,
            token_end_offset=13,
            char_start_offset=72,
            char_end_offset=89,
            visual_role=VisualRole.OUTRO,
            focus_point=FocusPoint.CENTER,
            depiction_type=DepictionType.CONCEPTUAL_VISUALIZATION,
            image_prompt="Final cosmic parting view, vertical 9:16.",
            is_reused=False,
        ),
    ]

    issues = validate_structural_integrity(
        brief=brief,
        variant=variant,
        storyboard=scenes,
    )
    reuse_errors = [
        i for i in issues if i.severity == ValidationSeverity.ERROR and "REUSE" in i.code
    ]
    assert len(reuse_errors) == 0


def test_regression_4_infeasible_image_reuse_fails():
    """Test that reusing an exterior telescope array view as an internal sensor triggers ERR_INFEASIBLE_IMAGE_REUSE."""
    from app.models.script import NarrativeRole

    variant = ScriptVariant.from_beats(
        variant_id="var_test",
        narrative_angle="discovery",
        selected_hook_id="hook_1",
        beats=[
            ScriptBeat(
                beat_id="beat_1",
                narrative_role=NarrativeRole.HOOK,
                exact_narration="Test trigger one two Test trigger three four",
                claim_references=[],
            )
        ],
    )

    scenes = [
        SceneDraft(
            scene_id=1,
            spoken_phrase_trigger="Test trigger one two",
            token_start_offset=0,
            token_end_offset=3,
            char_start_offset=0,
            char_end_offset=20,
            visual_role=VisualRole.ESTABLISHING,
            focus_point=FocusPoint.CENTER,
            depiction_type=DepictionType.OPERATIONAL_HARDWARE,
            image_prompt="Exterior view of space telescope mirror array floating in space, vertical 9:16.",
            is_reused=False,
        ),
        SceneDraft(
            scene_id=2,
            spoken_phrase_trigger="Test trigger three four",
            token_start_offset=4,
            token_end_offset=7,
            char_start_offset=21,
            char_end_offset=44,
            visual_role=VisualRole.DETAIL,
            focus_point=FocusPoint.CENTER,
            depiction_type=DepictionType.OPERATIONAL_HARDWARE,
            image_prompt="Tight crop on internal spectrograph diffraction sensor grating, vertical 9:16.",
            suggested_camera_motion="Static zoom on internal sensor",
            is_reused=True,
            reused_from_scene_id=1,
        ),
    ]

    issues = validate_structural_integrity(variant=variant, storyboard=scenes)
    issue_codes = {i.code for i in issues if i.severity == ValidationSeverity.ERROR}
    assert "ERR_INFEASIBLE_IMAGE_REUSE" in issue_codes


def test_regression_5_invalid_reuse_target_fails():
    """Test that referencing a non-existent or future scene ID triggers ERR_INVALID_REUSE_TARGET."""
    from app.models.script import NarrativeRole

    variant = ScriptVariant.from_beats(
        variant_id="var_test",
        narrative_angle="discovery",
        selected_hook_id="hook_1",
        beats=[
            ScriptBeat(
                beat_id="beat_1",
                narrative_role=NarrativeRole.HOOK,
                exact_narration="Trigger one two three Trigger four five six",
                claim_references=[],
            )
        ],
    )

    scenes = [
        SceneDraft(
            scene_id=1,
            spoken_phrase_trigger="Trigger one two three",
            token_start_offset=0,
            token_end_offset=3,
            char_start_offset=0,
            char_end_offset=21,
            visual_role=VisualRole.ESTABLISHING,
            focus_point=FocusPoint.CENTER,
            depiction_type=DepictionType.CONCEPTUAL_VISUALIZATION,
            image_prompt="Scene 1 prompt, vertical 9:16.",
            is_reused=True,
            reused_from_scene_id=99,  # Non-existent
        ),
        SceneDraft(
            scene_id=2,
            spoken_phrase_trigger="Trigger four five six",
            token_start_offset=4,
            token_end_offset=7,
            char_start_offset=22,
            char_end_offset=43,
            visual_role=VisualRole.DETAIL,
            focus_point=FocusPoint.CENTER,
            depiction_type=DepictionType.CONCEPTUAL_VISUALIZATION,
            image_prompt="Scene 2 prompt, vertical 9:16.",
            is_reused=True,
            reused_from_scene_id=2,  # Self or future
        ),
    ]

    issues = validate_structural_integrity(variant=variant, storyboard=scenes)
    target_errors = [
        i
        for i in issues
        if i.code == "ERR_INVALID_REUSE_TARGET" and i.severity == ValidationSeverity.ERROR
    ]
    assert len(target_errors) == 2


def test_regression_6_live_token_usage_and_call_provenance_in_manifest():
    """Test that OpenAITextGateway tracks usage_records and populate manifest.json correctly."""
    mock_client = MagicMock()
    mock_completion = MagicMock()
    mock_choice = MagicMock()
    mock_choice.message.refusal = None
    mock_choice.finish_reason = "stop"

    from app.models.drafts import HookCandidateDraft, HookGenerationDraft

    mock_draft = HookGenerationDraft(
        hooks=[
            HookCandidateDraft(
                id="hook_1",
                text="Test hook text about space exploration.",
                archetype="inverse_reality",
                curiosity_gap="Curiosity gap",
                promised_payoff="Payoff",
                opening_visual_concept="Visual concept",
                claim_references=["claim_1"],
            )
        ]
    )
    mock_choice.message.parsed = mock_draft

    mock_usage = MagicMock()
    mock_usage.prompt_tokens = 500
    mock_usage.completion_tokens = 150
    mock_usage.prompt_tokens_details = None

    mock_completion.choices = [mock_choice]
    mock_completion.usage = mock_usage
    mock_client.beta.chat.completions.parse.return_value = mock_completion

    settings = Settings(
        OPENAI_API_KEY="sk-mock-key-for-unit-test-only",
        EXTRACTION_MODEL="gpt-4o-mini",
        CREATIVE_MODEL="gpt-4o",
    )
    gateway = OpenAITextGateway(client=mock_client, settings=settings)

    # Invoke structured generation
    res = gateway.generate_structured(
        task_role=TaskRole.CREATIVE,
        response_model=HookGenerationDraft,
        system_prompt="Test system",
        user_prompt="Test user",
        run_id="test_run_123",
    )
    assert res == mock_draft
    assert len(gateway.usage_records) == 1
    rec = gateway.usage_records[0]
    assert rec.provider == "openai"
    assert rec.model == "gpt-4o"
    assert rec.input_tokens == 500
    assert rec.output_tokens == 150
    assert rec.total_calls == 1
    assert rec.estimated_cost_usd is not None and rec.estimated_cost_usd > 0


def test_regression_7_mode_indicator_transparency(tmp_path: Path):
    """Test that offline demo explicitly records is_fixture_demo=True and fixture_simulation provider."""
    fixture_llm = FixtureLLMProvider()
    from app.models.drafts import HookGenerationDraft

    fixture_llm.generate_structured(
        task_role=TaskRole.CREATIVE,
        response_model=HookGenerationDraft,
        system_prompt="Test system",
        user_prompt="Test user",
        run_id="test_fixture_run",
    )

    assert len(fixture_llm.usage_records) == 1
    rec = fixture_llm.usage_records[0]
    assert rec.provider == "fixture_simulation"
    assert rec.estimated_cost_usd == 0.0


def test_regression_8_rewrite_sanitizes_unknown_claim_ids(tmp_path: Path):
    """Test that _attempt_content_rewrite strips hallucinated claim IDs and passes allowed claim list."""
    from unittest.mock import MagicMock

    from app.models.drafts import ScriptBeatDraft, ScriptGenerationDraft, ScriptVariantDraft
    from app.models.script import CreativeBrief, NarrativeRole, ScriptBeat, ScriptVariant
    from app.storage.db import DatabaseManager
    from app.validation.structural import ValidationIssue, ValidationSeverity
    from app.workflow.orchestrator import WorkflowContext, WorkflowOrchestrator

    db_path = tmp_path / "test_reg8.db"
    db_manager = DatabaseManager(db_path)
    db_manager.initialize()

    mock_llm = MagicMock()
    # Mock LLM returning draft citing both a valid claim ('claim_1') and a hallucinated claim ('claim_hallucinated')
    script_draft = ScriptGenerationDraft(
        variants=[
            ScriptVariantDraft(
                id="var_repair_01",
                selected_hook_id="hook_1",
                narrative_angle="scientific mechanism",
                beats=[
                    ScriptBeatDraft(
                        beat_id="beat_1",
                        narrative_role="hook",
                        exact_narration="A strange signal from the void.",
                        claim_references=["claim_1"],
                    ),
                    ScriptBeatDraft(
                        beat_id="beat_2",
                        narrative_role="setup",
                        exact_narration="Astronomers detected an anomalous pulse in the data.",
                        claim_references=["claim_1", "claim_hallucinated"],
                    ),
                    ScriptBeatDraft(
                        beat_id="beat_3",
                        narrative_role="escalation",
                        exact_narration="Further analysis showed the pulse repeats with precision.",
                        claim_references=["claim_fake_99"],
                    ),
                    ScriptBeatDraft(
                        beat_id="beat_4",
                        narrative_role="payoff",
                        exact_narration="This confirms a newly theorized magnetar mechanism.",
                        claim_references=["claim_1"],
                    ),
                    ScriptBeatDraft(
                        beat_id="beat_5",
                        narrative_role="resolution",
                        exact_narration="More observations will map the magnetic field limits.",
                        claim_references=[],
                    ),
                ],
            )
        ]
    )

    from app.models.drafts import SceneDraftItem, StoryboardDraft, VisualStyleGuideDraft

    storyboard_draft = StoryboardDraft(
        scenes=[
            SceneDraftItem(
                scene_id=1,
                spoken_phrase_trigger="A strange signal from",
                visual_role="establishing",
                focus_point="center",
                image_prompt="Cosmic void with distant stars, vertical 9:16.",
                depiction_type="conceptual_visualization",
                claim_references=["claim_1", "claim_hallucinated_scene"],
            ),
            SceneDraftItem(
                scene_id=2,
                spoken_phrase_trigger="the void. Astronomers detected",
                visual_role="action_mechanism",
                focus_point="center",
                image_prompt="Pulsing magnetar emitting radio waves, vertical 9:16.",
                depiction_type="simulation_reconstruction",
                claim_references=["claim_1"],
            ),
        ],
        style_guide=VisualStyleGuideDraft(
            subject_design="Magnetar",
            materials="Plasma",
            environment="Deep space",
            lighting="Radiant",
            color_language="Blue/violet",
            scale_cues="Kilometer scale",
        ),
    )

    def mock_structured(*args, **kwargs):
        resp_model = kwargs.get("response_model")
        if resp_model == ScriptGenerationDraft:
            return script_draft
        if resp_model == StoryboardDraft:
            return storyboard_draft
        raise ValueError(f"Unexpected response_model: {resp_model}")

    mock_llm.generate_structured.side_effect = mock_structured

    ctx = WorkflowContext(
        run_id="run_reg8",
        project_id="proj_reg8",
        db_manager=db_manager,
        llm_gateway=mock_llm,
    )
    orch = WorkflowOrchestrator(ctx)

    cbrief = CreativeBrief(
        candidate_id="cand_test",
        topic_title="Anomalous Magnetar Pulse",
        topic_summary="Detection of periodic radio bursts from magnetar.",
        selected_hook_id="hook_1",
        selected_hook_text="A strange signal from the void.",
        promised_payoff="New magnetar physics unveiled.",
        supported_claims=[
            {
                "claim_id": "claim_1",
                "claim_text": "Periodic radio emissions observed from magnetar.",
                "status": "supported",
                "qualification": None,
            }
        ],
        uncertainties=["Requires additional telescope confirmation."],
        visual_facts=["Radio telescope dishes pointing at the galactic core."],
    )

    old_beats = [
        ScriptBeat(
            beat_id="beat_1",
            narrative_role=NarrativeRole.HOOK,
            exact_narration="A strange signal from the void.",
            claim_references=["claim_1"],
        ),
        ScriptBeat(
            beat_id="beat_2",
            narrative_role=NarrativeRole.SETUP,
            exact_narration="Astronomers found an unexplained radio pulse.",
            claim_references=["claim_1"],
        ),
        ScriptBeat(
            beat_id="beat_3",
            narrative_role=NarrativeRole.ESCALATION,
            exact_narration="It pulses with unusual regularity.",
            claim_references=["claim_1"],
        ),
        ScriptBeat(
            beat_id="beat_4",
            narrative_role=NarrativeRole.PAYOFF,
            exact_narration="A magnetar produces the burst.",
            claim_references=["claim_1"],
        ),
        ScriptBeat(
            beat_id="beat_5",
            narrative_role=NarrativeRole.RESOLUTION,
            exact_narration="More telescopes will track it.",
            claim_references=[],
        ),
    ]
    old_variant = ScriptVariant.from_beats(
        variant_id="var_orig",
        narrative_angle="awe",
        selected_hook_id="hook_1",
        beats=old_beats,
        target_wpm=155,
    )

    mock_issues = [
        ValidationIssue(
            code="ERR_DROPPED_UNCERTAINTY",
            field_path="narration",
            severity=ValidationSeverity.ERROR,
            message="Script omitted telescope confirmation caveat.",
            repair_hint="Include caveat in narration.",
        )
    ]

    new_variant, _ = orch._attempt_content_rewrite(
        brief=cbrief,
        variant=old_variant,
        scenes=[],
        issues=mock_issues,
        run_id="run_reg8",
    )

    # 1. Verify user prompt for script rewrite contained allowed claim IDs, claim text, and uncertainties
    assert len(mock_llm.generate_structured.call_args_list) == 2
    script_call_kwargs = mock_llm.generate_structured.call_args_list[0].kwargs
    assert "Allowed Claim IDs to cite: [claim_1]" in script_call_kwargs["user_prompt"]
    assert "claim_1" in script_call_kwargs["user_prompt"]
    assert "Periodic radio emissions observed" in script_call_kwargs["user_prompt"]
    assert "Requires additional telescope confirmation." in script_call_kwargs["user_prompt"]
    assert (
        "STRICT REQUIREMENT: Only cite claim IDs from the allowed list [claim_1]"
        in script_call_kwargs["user_prompt"]
    )

    # Verify storyboard prompt also contained allowed claim IDs
    storyboard_call_kwargs = mock_llm.generate_structured.call_args_list[1].kwargs
    assert "Allowed Claim IDs: [claim_1]" in storyboard_call_kwargs["user_prompt"]

    # 2. Narrative roles should be preserved, not hardcoded to SETUP
    assert new_variant.beats[0].narrative_role == NarrativeRole.HOOK
    assert new_variant.beats[1].narrative_role == NarrativeRole.SETUP
    assert new_variant.beats[2].narrative_role == NarrativeRole.ESCALATION
    assert new_variant.beats[3].narrative_role == NarrativeRole.PAYOFF
    assert new_variant.beats[4].narrative_role == NarrativeRole.RESOLUTION


def test_regression_9_cross_file_consistency_validation(tmp_path: Path):
    """Test that validate_exported_package catches cross-file inconsistencies."""
    import shutil

    # Generate a valid baseline demo package
    demo_out = tmp_path / "valid_demo"
    args = argparse.Namespace(output_dir=str(demo_out), json=True)
    assert handle_demo(args) == 0
    pkg_dir = next(demo_out.iterdir())

    # Baseline is valid
    is_valid, issues = validate_exported_package(pkg_dir)
    assert is_valid, f"Baseline demo should be valid: {issues}"

    # 1. Test candidate_id mismatch
    mismatch_cand_dir = tmp_path / "mismatch_cand"
    shutil.copytree(pkg_dir, mismatch_cand_dir)
    manifest_file = mismatch_cand_dir / "manifest.json"
    m_data = json.loads(manifest_file.read_text(encoding="utf-8"))
    m_data["candidate_id"] = "cand_mismatched_id_999"
    manifest_file.write_text(json.dumps(m_data), encoding="utf-8")
    val_ok, val_issues = validate_exported_package(mismatch_cand_dir)
    assert not val_ok
    assert any("Mismatched candidate_id in manifest.json" in iss for iss in val_issues)

    # 2. Test project_id mismatch
    mismatch_pid_dir = tmp_path / "mismatch_pid"
    shutil.copytree(pkg_dir, mismatch_pid_dir)
    val_file = mismatch_pid_dir / "validation.json"
    v_data = json.loads(val_file.read_text(encoding="utf-8"))
    v_data["project_id"] = "proj_alien_id_123"
    val_file.write_text(json.dumps(v_data), encoding="utf-8")
    val_ok, val_issues = validate_exported_package(mismatch_pid_dir)
    assert not val_ok
    assert any("Mismatched project_id in validation.json" in iss for iss in val_issues)

    # 3. Test teleprompter mismatch in script.md
    mismatch_tele_dir = tmp_path / "mismatch_tele"
    shutil.copytree(pkg_dir, mismatch_tele_dir)
    s_file = mismatch_tele_dir / "script.md"
    s_content = s_file.read_text(encoding="utf-8")
    tampered_script = s_content.replace(
        "## Voiceover Teleprompter Text\n\n",
        "## Voiceover Teleprompter Text\n\nTampered teleprompter narration text.\n\n",
    )
    s_file.write_text(tampered_script, encoding="utf-8")
    val_ok, val_issues = validate_exported_package(mismatch_tele_dir)
    assert not val_ok
    assert any(
        "Voiceover Teleprompter Text does not match payload.narration" in iss for iss in val_issues
    )

    # 4. Test scene count mismatch in image_prompts.md
    mismatch_scenes_dir = tmp_path / "mismatch_scenes"
    shutil.copytree(pkg_dir, mismatch_scenes_dir)
    ip_file = mismatch_scenes_dir / "image_prompts.md"
    ip_content = ip_file.read_text(encoding="utf-8")
    # Delete Scene 2 header
    tampered_ip = ip_content.replace("### Scene 2\n\n", "### Omitted Scene\n\n")
    ip_file.write_text(tampered_ip, encoding="utf-8")
    val_ok, val_issues = validate_exported_package(mismatch_scenes_dir)
    assert not val_ok
    assert any("scene heading count" in iss for iss in val_issues)

    # 5. Test topical dissonance (graphene candidate paired with exoplanet payload)
    mismatch_topic_dir = tmp_path / "mismatch_topic"
    shutil.copytree(pkg_dir, mismatch_topic_dir)
    cand_file = mismatch_topic_dir / "candidate.json"
    c_data = json.loads(cand_file.read_text(encoding="utf-8"))
    c_data["title"] = "Solid-State Graphene Supercapacitors for Electric Aviation"
    cand_file.write_text(json.dumps(c_data), encoding="utf-8")
    val_ok, val_issues = validate_exported_package(mismatch_topic_dir)
    assert not val_ok
    assert any("Topical dissonance" in iss for iss in val_issues)


def test_regression_10_multi_passage_research_extraction_prompt_assembly():
    """Test that all passages from a source document are assembled into the extraction prompt."""
    from app.models.candidate import Candidate
    from app.models.drafts import (
        ClaimDraft,
        EvidenceReferenceDraft,
        ResearchSynthesisDraft,
    )
    from app.models.source import ExtractedPassage, ExtractionStatus, SourceDocument, SourceType
    from app.research.service import ResearchService

    candidate = Candidate(
        id="cand_multi_pass",
        provider="rss",
        source="Nature Astronomy",
        canonical_url="https://example.org/multi-passage-galaxy",
        title="NGC 4698 Galaxy Dynamics",
        summary="A galaxy spinning out of sync",
        preliminary_score=85.0,
    )

    doc = SourceDocument(
        id="src_doc_1",
        url="https://example.org/multi-passage-galaxy",
        publisher="Nature",
        source_type=SourceType.ACADEMIC_PAPER,
        content_hash="mock_hash_12345",
        extraction_status=ExtractionStatus.EXTRACTED,
        relevant_passages=[
            ExtractedPassage(
                passage_id="p1",
                text="Passage 1: The core rotates perpendicular to the main disk.",
                relevance_score=90.0,
            ),
            ExtractedPassage(
                passage_id="p2",
                text="Passage 2: Spectroscopy indicates a merger remnant origin.",
                relevance_score=85.0,
            ),
            ExtractedPassage(
                passage_id="p3",
                text="Passage 3: Star formation rates remained unexpectedly quiescent.",
                relevance_score=80.0,
            ),
        ],
    )

    mock_llm = MagicMock()
    mock_llm.generate_structured.return_value = ResearchSynthesisDraft(
        central_claim=ClaimDraft(
            claim_id="claim_1",
            claim_text="The core rotates perpendicular to the main disk.",
            evidence_references=[
                EvidenceReferenceDraft(
                    source_document_id="src_doc_1",
                    exact_excerpt="The core rotates perpendicular to the main disk.",
                )
            ],
            status="supported",
        ),
        supporting_claims=[
            ClaimDraft(
                claim_id="claim_2",
                claim_text="Spectroscopy indicates a merger remnant origin.",
                evidence_references=[
                    EvidenceReferenceDraft(
                        source_document_id="src_doc_1",
                        exact_excerpt="Spectroscopy indicates a merger remnant origin.",
                    )
                ],
                status="supported",
            )
        ],
        visual_facts=["Perpendicular rotating core disk"],
        uncertainties=[],
        rejected_claims=[],
        decision_recommendation="proceed",
        decision_reasons=["Fully grounded in multi-passage evidence."],
    )

    svc = ResearchService(llm_gateway=mock_llm)
    # Mock fetcher to return our multi-passage document
    svc.fetcher.fetch_url = MagicMock(return_value=doc)

    packet, docs = svc.conduct_research(candidate, run_id="run_reg10")

    # Verify prompt received by LLM contained all 3 passages
    assert mock_llm.generate_structured.call_count == 1
    call_kwargs = mock_llm.generate_structured.call_args.kwargs
    prompt = call_kwargs["user_prompt"]
    assert "Passage 1: The core rotates perpendicular to the main disk." in prompt
    assert "Passage 2: Spectroscopy indicates a merger remnant origin." in prompt
    assert "Passage 3: Star formation rates remained unexpectedly quiescent." in prompt
    assert packet.decision == "proceed"
    assert len(packet.claim_ledger) == 2


def test_regression_11_punctuation_tolerant_excerpt_verification():
    """Test that verify_excerpt_in_source handles punctuation and quote variations."""
    from app.research.service import verify_excerpt_in_source

    source = (
        "Astronomers analyzing Hubble data discovered that the bulge of NGC 4698 "
        "spins perpendicular to its outer stellar disk. This 'out-of-sync' dynamic "
        "suggests an ancient galactic merger, though questions remain."
    )

    # 1. Exact match
    assert verify_excerpt_in_source("spins perpendicular to its outer stellar disk", source)

    # 2. Punctuation variations (commas, periods, quotes)
    assert verify_excerpt_in_source("spins perpendicular to its outer stellar disk.", source)
    assert verify_excerpt_in_source("spins perpendicular to its outer stellar disk,", source)
    assert verify_excerpt_in_source("This out-of-sync dynamic suggests", source)
    assert verify_excerpt_in_source('This "out-of-sync" dynamic suggests', source)
    assert verify_excerpt_in_source("This “out-of-sync” dynamic suggests", source)

    # 3. Minor word variations with high overlap (>= 60%) are classified as FUZZY_CANDIDATE
    # and strictly rejected by verify_excerpt_in_source to prevent fabricated or drifted quotes
    from app.models.research import ExcerptMatchClassification
    from app.research.service import classify_excerpt_match

    classification, _ = classify_excerpt_match(
        "bulge of NGC 4698 spins perpendicular to outer stellar disk", source
    )
    assert classification == ExcerptMatchClassification.FUZZY_CANDIDATE
    assert not verify_excerpt_in_source(
        "bulge of NGC 4698 spins perpendicular to outer stellar disk", source
    )

    # 4. Completely fabricated assertion fails
    assert not verify_excerpt_in_source(
        "Alien megastructure detected orbiting neutron star", source
    )


def _make_script_variant(
    id: str,
    selected_hook_id: str,
    beats: list[ScriptBeat],
    narrative_angle: str = "science",
) -> ScriptVariant:
    text = " ".join(b.exact_narration for b in beats)
    words = len(text.split())
    return ScriptVariant(
        id=id,
        narrative_angle=narrative_angle,
        selected_hook_id=selected_hook_id,
        beats=beats,
        full_script_continuous=text,
        word_count=words,
        estimated_duration_seconds=round(words / 2.5, 1),
    )


def test_regression_12_numerical_distortion_detection():
    """1. Test that 100 cycles vs 100,000 cycles triggers ERR_DISTORTED_NUMBERS."""
    from app.models.research import EvidenceReference, ExcerptMatchClassification

    claim = ClaimEvidence(
        claim_id="claim_cycles",
        claim_text="Prototype batteries maintained stability across 100 cycles in laboratory tests.",
        evidence_references=[
            EvidenceReference(
                source_document_id="src_1",
                exact_excerpt="maintained stability across 100 cycles in laboratory tests",
                match_classification=ExcerptMatchClassification.EXACT,
            )
        ],
        status=EvidenceStatus.SUPPORTED,
    )
    packet = ResearchPacket(
        candidate_id="cand_test",
        central_claim=claim,
        claim_ledger=[claim],
        decision="proceed",
    )
    hook = HookCandidate(
        id="h1",
        text="A revolutionary battery lasts 100,000 cycles.",
        archetype="scale_shock",
        curiosity_gap="How?",
        promised_payoff="Explains battery.",
        opening_visual_concept="Battery glowing.",
        claim_references=["claim_cycles"],
    )
    script = _make_script_variant(
        id="v1",
        selected_hook_id="h1",
        beats=[
            ScriptBeat(
                beat_id="beat_1",
                narrative_role=NarrativeRole.HOOK,
                exact_narration="This prototype lasts 100,000 cycles before degrading.",
                claim_references=["claim_cycles"],
            )
        ],
    )
    passed, issues, draft = audit_script_claims(script, hook, packet)
    assert not passed
    assert any(i.code == "ERR_DISTORTED_NUMBERS" for i in issues)


def test_regression_13_negation_mismatch_detection():
    """2. Test that 'atmosphere not detected' vs 'atmosphere detected' triggers ERR_FACTUAL_AUDIT_FINDING."""
    from app.models.research import EvidenceReference, ExcerptMatchClassification

    claim = ClaimEvidence(
        claim_id="claim_neg",
        claim_text="Spectroscopic observation reveals atmosphere not detected on LHS 3844 b.",
        evidence_references=[
            EvidenceReference(
                source_document_id="src_1",
                exact_excerpt="Thermal emission shows atmosphere not detected on rocky exoplanet LHS 3844 b.",
                match_classification=ExcerptMatchClassification.EXACT,
            )
        ],
        status=EvidenceStatus.SUPPORTED,
    )
    packet = ResearchPacket(
        candidate_id="cand_test",
        central_claim=claim,
        claim_ledger=[claim],
        decision="proceed",
    )
    hook = HookCandidate(
        id="h1",
        text="Astronomers detected a thick atmosphere around LHS 3844 b.",
        archetype="scale_shock",
        curiosity_gap="How?",
        promised_payoff="Explains atmosphere.",
        opening_visual_concept="Glowing globe.",
        claim_references=["claim_neg"],
    )
    script = _make_script_variant(
        id="v1",
        selected_hook_id="h1",
        beats=[
            ScriptBeat(
                beat_id="beat_1",
                narrative_role=NarrativeRole.HOOK,
                exact_narration="Space telescopes detected a thick atmosphere on this scorched exoplanet.",
                claim_references=["claim_neg"],
            )
        ],
    )
    passed, issues, draft = audit_script_claims(script, hook, packet)
    assert not passed
    assert any(i.code == "ERR_FACTUAL_AUDIT_FINDING" for i in issues)


def test_regression_14_possibility_vs_confirmation_detection():
    """3. Test that unconfirmed hypothesis presented as definitive proof triggers ERR_POSSIBILITY_CONFIRMED."""
    from app.models.research import EvidenceReference, ExcerptMatchClassification

    claim = ClaimEvidence(
        claim_id="claim_hypo",
        claim_text="Perpendicular core rotation is a possible explanation from galactic merger hypothesis.",
        evidence_references=[
            EvidenceReference(
                source_document_id="src_1",
                exact_excerpt="perpendicular core rotation suggests possible explanation from galactic merger hypothesis",
                match_classification=ExcerptMatchClassification.EXACT,
            )
        ],
        status=EvidenceStatus.SUPPORTED,
        qualification="Hypothesis only; unconfirmed pending direct stellar kinematics.",
    )
    packet = ResearchPacket(
        candidate_id="cand_test",
        central_claim=claim,
        claim_ledger=[claim],
        decision="proceed",
    )
    hook = HookCandidate(
        id="h1",
        text="This galaxy spins completely backwards.",
        archetype="inverse_reality",
        curiosity_gap="Why?",
        promised_payoff="Explains merger.",
        opening_visual_concept="Galaxy spiral.",
        claim_references=["claim_hypo"],
    )
    script = _make_script_variant(
        id="v1",
        selected_hook_id="h1",
        beats=[
            ScriptBeat(
                beat_id="beat_1",
                narrative_role=NarrativeRole.RESOLUTION,
                exact_narration="This definitively proves that an ancient cosmic merger created the perpendicular disk.",
                claim_references=["claim_hypo"],
            )
        ],
    )
    passed, issues, draft = audit_script_claims(script, hook, packet)
    assert not passed
    assert any(i.code == "ERR_POSSIBILITY_CONFIRMED" for i in issues)


def test_regression_15_correlation_vs_causation_detection():
    """4. Test that statistical correlation asserted as causal link triggers ERR_CORRELATION_CAUSATION."""
    from app.models.research import EvidenceReference, ExcerptMatchClassification

    claim = ClaimEvidence(
        claim_id="claim_corr",
        claim_text="Observational data shows strong correlation between flare frequency and stellar age.",
        evidence_references=[
            EvidenceReference(
                source_document_id="src_1",
                exact_excerpt="strong correlation between flare frequency and stellar age",
                match_classification=ExcerptMatchClassification.EXACT,
            )
        ],
        status=EvidenceStatus.SUPPORTED,
        qualification="Correlation only; underlying magnetic causation unverified.",
    )
    packet = ResearchPacket(
        candidate_id="cand_test",
        central_claim=claim,
        claim_ledger=[claim],
        decision="proceed",
    )
    hook = HookCandidate(
        id="h1",
        text="Stellar age causes extreme magnetic flares.",
        archetype="scale_shock",
        curiosity_gap="How?",
        promised_payoff="Explains flares.",
        opening_visual_concept="Star flare.",
        claim_references=["claim_corr"],
    )
    script = _make_script_variant(
        id="v1",
        selected_hook_id="h1",
        beats=[
            ScriptBeat(
                beat_id="beat_1",
                narrative_role=NarrativeRole.HOOK,
                exact_narration="Stellar age directly creates violent super-flares in old red dwarfs.",
                claim_references=["claim_corr"],
            )
        ],
    )
    passed, issues, draft = audit_script_claims(script, hook, packet)
    assert not passed
    assert any(i.code == "ERR_CORRELATION_CAUSATION" for i in issues)


def test_regression_16_general_tech_claimed_for_aviation():
    """5. Test that general laboratory tech asserted for electric flight triggers ERR_UNSUPPORTED_ASSERTION."""
    from app.models.research import EvidenceReference, ExcerptMatchClassification

    claim = ClaimEvidence(
        claim_id="claim_graphene",
        claim_text="Graphene supercapacitors demonstrated 10,000 W/kg in coin-cell laboratory benchmark.",
        evidence_references=[
            EvidenceReference(
                source_document_id="src_1",
                exact_excerpt="demonstrated 10,000 W/kg in coin-cell laboratory benchmark",
                match_classification=ExcerptMatchClassification.EXACT,
            )
        ],
        status=EvidenceStatus.SUPPORTED,
        qualification="Laboratory prototype only; untested in flight or aviation systems.",
    )
    packet = ResearchPacket(
        candidate_id="cand_test",
        central_claim=claim,
        claim_ledger=[claim],
        decision="proceed",
    )
    hook = HookCandidate(
        id="h1",
        text="A new supercapacitor powers commercial electric aviation.",
        archetype="engineering_against_nature",
        curiosity_gap="How?",
        promised_payoff="Explains aviation battery.",
        opening_visual_concept="Electric airplane.",
        claim_references=["claim_graphene"],
    )
    script = _make_script_variant(
        id="v1",
        selected_hook_id="h1",
        beats=[
            ScriptBeat(
                beat_id="beat_1",
                narrative_role=NarrativeRole.PAYOFF,
                exact_narration="This breakthrough achieves electric aviation performance enabling transcontinental passenger flight.",
                claim_references=["claim_graphene"],
            )
        ],
    )
    passed, issues, draft = audit_script_claims(script, hook, packet)
    assert not passed
    assert any(i.code == "ERR_UNSUPPORTED_ASSERTION" for i in issues)


def test_regression_17_valid_claim_id_unrelated_evidence():
    """6. Test that valid claim ID citing completely unrelated evidence triggers ERR_MISATTRIBUTED_CLAIM_REF."""
    from app.models.research import EvidenceReference, ExcerptMatchClassification

    claim = ClaimEvidence(
        claim_id="claim_rover",
        claim_text="Curiosity rover titanium wheels suffered tread punctures from sharp Martian basalt rocks.",
        evidence_references=[
            EvidenceReference(
                source_document_id="src_1",
                exact_excerpt="titanium wheels suffered tread punctures from sharp Martian basalt rocks",
                match_classification=ExcerptMatchClassification.EXACT,
            )
        ],
        status=EvidenceStatus.SUPPORTED,
    )
    packet = ResearchPacket(
        candidate_id="cand_test",
        central_claim=claim,
        claim_ledger=[claim],
        decision="proceed",
    )
    hook = HookCandidate(
        id="h1",
        text="NASA discovered water vapor in the upper atmosphere of a distant exoplanet.",
        archetype="scale_shock",
        curiosity_gap="How?",
        promised_payoff="Explains exoplanet.",
        opening_visual_concept="Exoplanet.",
        claim_references=["claim_rover"],
    )
    script = _make_script_variant(
        id="v1",
        selected_hook_id="h1",
        beats=[
            ScriptBeat(
                beat_id="beat_1",
                narrative_role=NarrativeRole.HOOK,
                exact_narration="Spectroscopes detected high-altitude steam clouds drifting across an alien sky.",
                claim_references=["claim_rover"],
            )
        ],
    )
    passed, issues, draft = audit_script_claims(script, hook, packet)
    assert not passed
    assert any(i.code == "ERR_MISATTRIBUTED_CLAIM_REF" for i in issues)


def test_regression_18_semantic_audit_unavailable_handling():
    """7. Test that provider failure during claim audit marks semantic status UNAVAILABLE without crash."""
    from app.models.diagnostics import SemanticAuditStatus
    from app.validation.claim_audit import ClaimAuditContext

    claim = ClaimEvidence(
        claim_id="claim_test",
        claim_text="Webb telescope observed infrared spectra.",
        status=EvidenceStatus.SUPPORTED,
    )
    packet = ResearchPacket(
        candidate_id="cand_test",
        central_claim=claim,
        claim_ledger=[claim],
        decision="proceed",
    )
    hook = HookCandidate(
        id="h1",
        text="Webb telescope observed infrared spectra.",
        archetype="scale_shock",
        curiosity_gap="How?",
        promised_payoff="Explains spectra.",
        opening_visual_concept="Telescope.",
        claim_references=["claim_test"],
    )
    script = _make_script_variant(
        id="v1",
        selected_hook_id="h1",
        beats=[
            ScriptBeat(
                beat_id="beat_1",
                narrative_role=NarrativeRole.HOOK,
                exact_narration="Webb telescope observed infrared spectra across deep space.",
                claim_references=["claim_test"],
            )
        ],
    )

    class FailingLLM:
        def generate_structured(self, **kwargs):
            raise RuntimeError("Provider connection timeout: 504 Gateway Timeout")

    ctx = ClaimAuditContext(llm_gateway=FailingLLM())
    passed, issues, draft = audit_script_claims(script, hook, packet, context=ctx)
    assert not passed
    assert draft.semantic_status == SemanticAuditStatus.UNAVAILABLE
    assert any(i.code == "ERR_CLAIM_AUDIT_UNAVAILABLE" for i in issues)


def test_regression_19_fuzzy_only_evidence_rejected():
    """8. Test that claims supported only by fuzzy candidates trigger ERR_FUZZY_EVIDENCE_ONLY."""
    from app.models.research import EvidenceReference, ExcerptMatchClassification

    claim = ClaimEvidence(
        claim_id="claim_fuzzy",
        claim_text="Galactic core rotates perpendicular to outer disk.",
        evidence_references=[
            EvidenceReference(
                source_document_id="src_1",
                exact_excerpt="core rotates perpendicular to outer disk",
                match_classification=ExcerptMatchClassification.FUZZY_CANDIDATE,
            )
        ],
        has_fuzzy_only_excerpt=True,
        status=EvidenceStatus.SUPPORTED,
    )
    packet = ResearchPacket(
        candidate_id="cand_test",
        central_claim=claim,
        claim_ledger=[claim],
        decision="proceed",
    )
    hook = HookCandidate(
        id="h1",
        text="Galactic core rotates perpendicular to outer disk.",
        archetype="scale_shock",
        curiosity_gap="Why?",
        promised_payoff="Explains rotation.",
        opening_visual_concept="Galaxy.",
        claim_references=["claim_fuzzy"],
    )
    script = _make_script_variant(
        id="v1",
        selected_hook_id="h1",
        beats=[
            ScriptBeat(
                beat_id="beat_1",
                narrative_role=NarrativeRole.HOOK,
                exact_narration="The galactic core rotates perpendicular to the outer disk.",
                claim_references=["claim_fuzzy"],
            )
        ],
    )
    passed, issues, draft = audit_script_claims(script, hook, packet)
    assert not passed
    assert any(i.code == "ERR_FUZZY_EVIDENCE_ONLY" for i in issues)


def test_regression_20_dropped_qualification_detection():
    """9. Test that omitting a mandatory scientific qualification triggers ERR_DROPPED_QUALIFICATION."""
    from app.models.research import EvidenceReference, ExcerptMatchClassification

    claim = ClaimEvidence(
        claim_id="claim_qual",
        claim_text="Transmission spectroscopy indicates atmospheric water vapor on Gliese 486 b.",
        evidence_references=[
            EvidenceReference(
                source_document_id="src_1",
                exact_excerpt="Transmission spectroscopy indicates atmospheric water vapor on Gliese 486 b.",
                match_classification=ExcerptMatchClassification.EXACT,
            )
        ],
        status=EvidenceStatus.SUPPORTED,
        qualification="Contamination from host starspot magnetic activity cannot yet be excluded.",
    )
    packet = ResearchPacket(
        candidate_id="cand_test",
        central_claim=claim,
        claim_ledger=[claim],
        decision="proceed",
    )
    hook = HookCandidate(
        id="h1",
        text="This super-Earth is hotter than an oven, yet holding pure water vapor.",
        archetype="inverse_reality",
        curiosity_gap="Why?",
        promised_payoff="Explains water.",
        opening_visual_concept="Water exoplanet.",
        claim_references=["claim_qual"],
    )
    script = _make_script_variant(
        id="v1",
        selected_hook_id="h1",
        beats=[
            ScriptBeat(
                beat_id="beat_1",
                narrative_role=NarrativeRole.HOOK,
                exact_narration="This super-Earth is hotter than an oven, yet holding pure water vapor.",
                claim_references=["claim_qual"],
            ),
            ScriptBeat(
                beat_id="beat_2",
                narrative_role=NarrativeRole.PAYOFF,
                exact_narration="Webb confirmed an unquestionable water atmosphere enshrouding the exoplanet.",
                claim_references=["claim_qual"],
            ),
        ],
    )
    passed, issues, draft = audit_script_claims(script, hook, packet)
    assert not passed
    assert any(i.code == "ERR_DROPPED_QUALIFICATION" for i in issues)


def test_regression_21_contradicted_research_detection():
    """10. Test that asserting explicitly rejected/contradicted research triggers ERR_CONTRADICTED_FACT."""
    from app.models.research import EvidenceReference, ExcerptMatchClassification

    claim = ClaimEvidence(
        claim_id="claim_real",
        claim_text="Gliese 486 b surface bakes at 430 degrees Celsius.",
        evidence_references=[
            EvidenceReference(
                source_document_id="src_1",
                exact_excerpt="Gliese 486 b surface bakes at 430 degrees Celsius.",
                match_classification=ExcerptMatchClassification.EXACT,
            )
        ],
        status=EvidenceStatus.SUPPORTED,
    )
    packet = ResearchPacket(
        candidate_id="cand_test",
        central_claim=claim,
        claim_ledger=[claim],
        rejected_claims=[
            "liquid oceans and biological life discovered",
        ],
        decision="proceed",
    )
    hook = HookCandidate(
        id="h1",
        text="Astronomers discovered liquid oceans and biological life on Gliese 486 b.",
        archetype="scale_shock",
        curiosity_gap="Life?",
        promised_payoff="Shows life.",
        opening_visual_concept="Ocean.",
        claim_references=["claim_real"],
    )
    script = _make_script_variant(
        id="v1",
        selected_hook_id="h1",
        beats=[
            ScriptBeat(
                beat_id="beat_1",
                narrative_role=NarrativeRole.HOOK,
                exact_narration="Sensational news confirms liquid oceans and biological life discovered on Gliese 486 b.",
                claim_references=["claim_real"],
            )
        ],
    )
    passed, issues, draft = audit_script_claims(script, hook, packet)
    assert not passed
    assert any(i.code == "ERR_CONTRADICTED_FACT" for i in issues)


def test_regression_22_percentage_distortion_detection():
    """11. Test that 5% in research claim distorted to 50% in script triggers ERR_DISTORTED_NUMBERS."""
    from app.models.research import EvidenceReference, ExcerptMatchClassification

    claim = ClaimEvidence(
        claim_id="claim_pct",
        claim_text="The prototype system improved energy conversion efficiency by 5% over baseline.",
        evidence_references=[
            EvidenceReference(
                source_document_id="src_1",
                exact_excerpt="improved energy conversion efficiency by 5% over baseline",
                match_classification=ExcerptMatchClassification.EXACT,
            )
        ],
        status=EvidenceStatus.SUPPORTED,
    )
    packet = ResearchPacket(
        candidate_id="cand_test",
        central_claim=claim,
        claim_ledger=[claim],
        decision="proceed",
    )
    hook = HookCandidate(
        id="h1",
        text="A new energy system boosts efficiency by 50%.",
        archetype="scale_shock",
        curiosity_gap="How?",
        promised_payoff="Explains efficiency.",
        opening_visual_concept="Energy grid.",
        claim_references=["claim_pct"],
    )
    script = _make_script_variant(
        id="v1",
        selected_hook_id="h1",
        beats=[
            ScriptBeat(
                beat_id="beat_1",
                narrative_role=NarrativeRole.HOOK,
                exact_narration="Engineers created a system that boosts efficiency by 50% overnight.",
                claim_references=["claim_pct"],
            )
        ],
    )
    passed, issues, draft = audit_script_claims(script, hook, packet)
    assert not passed
    assert any(i.code == "ERR_DISTORTED_NUMBERS" for i in issues)


def test_regression_23_units_distortion_detection():
    """12. Test that distorted units reported during semantic audit trigger ERR_DISTORTED_NUMBERS."""
    from app.models.drafts import ScriptClaimAuditDraft
    from app.models.research import EvidenceReference, ExcerptMatchClassification
    from app.validation.claim_audit import ClaimAuditContext

    claim = ClaimEvidence(
        claim_id="claim_units",
        claim_text="The core temperature reached 430 degrees Celsius during stellar flares.",
        evidence_references=[
            EvidenceReference(
                source_document_id="src_1",
                exact_excerpt="core temperature reached 430 degrees Celsius during stellar flares",
                match_classification=ExcerptMatchClassification.EXACT,
            )
        ],
        status=EvidenceStatus.SUPPORTED,
    )
    packet = ResearchPacket(
        candidate_id="cand_test",
        central_claim=claim,
        claim_ledger=[claim],
        decision="proceed",
    )
    hook = HookCandidate(
        id="h1",
        text="A scorching exoplanet reaches 430 degrees Fahrenheit.",
        archetype="scale_shock",
        curiosity_gap="How hot?",
        promised_payoff="Explains temperature.",
        opening_visual_concept="Planet.",
        claim_references=["claim_units"],
    )
    script = _make_script_variant(
        id="v1",
        selected_hook_id="h1",
        beats=[
            ScriptBeat(
                beat_id="beat_1",
                narrative_role=NarrativeRole.HOOK,
                exact_narration="Temperatures spike to 430 degrees Fahrenheit across the scorched plains.",
                claim_references=["claim_units"],
            )
        ],
    )

    class MockUnitsLLM:
        def generate_structured(self, **kwargs):
            return ScriptClaimAuditDraft(
                unsupported_claims_detected=False,
                dropped_uncertainty=False,
                distorted_numbers_or_units=True,
                unfulfilled_payoff=False,
                passed=False,
                audit_findings=[
                    "Distorted units: script states Fahrenheit while research specifies Celsius."
                ],
                audit_notes="Units mismatch detected.",
            )

    ctx = ClaimAuditContext(llm_gateway=MockUnitsLLM())
    passed, issues, draft = audit_script_claims(script, hook, packet, context=ctx)
    assert not passed
    assert any(i.code == "ERR_DISTORTED_NUMBERS" for i in issues)


def test_regression_24_malformed_semantic_audit_response():
    """13. Test that malformed semantic audit responses fail gracefully with UNAVAILABLE status."""
    from app.models.diagnostics import SemanticAuditStatus
    from app.providers.llm import LLMResponseValidationError
    from app.validation.claim_audit import ClaimAuditContext

    claim = ClaimEvidence(
        claim_id="claim_malformed",
        claim_text="Infrared spectroscopy detects carbon monoxide.",
        status=EvidenceStatus.SUPPORTED,
    )
    packet = ResearchPacket(
        candidate_id="cand_test",
        central_claim=claim,
        claim_ledger=[claim],
        decision="proceed",
    )
    hook = HookCandidate(
        id="h1",
        text="Infrared spectroscopy detects carbon monoxide.",
        archetype="scale_shock",
        curiosity_gap="How?",
        promised_payoff="Explains detection.",
        opening_visual_concept="Spectra.",
        claim_references=["claim_malformed"],
    )
    script = _make_script_variant(
        id="v1",
        selected_hook_id="h1",
        beats=[
            ScriptBeat(
                beat_id="beat_1",
                narrative_role=NarrativeRole.HOOK,
                exact_narration="Infrared spectroscopy detects carbon monoxide across deep space.",
                claim_references=["claim_malformed"],
            )
        ],
    )

    class MalformedLLM:
        def generate_structured(self, **kwargs):
            raise LLMResponseValidationError(
                "Model returned invalid JSON or truncated Pydantic schema"
            )

    ctx = ClaimAuditContext(llm_gateway=MalformedLLM())
    passed, issues, draft = audit_script_claims(script, hook, packet, context=ctx)
    assert not passed
    assert draft.semantic_status == SemanticAuditStatus.UNAVAILABLE
    assert any(i.code == "ERR_CLAIM_AUDIT_UNAVAILABLE" for i in issues)


def test_regression_25_unsupported_causal_claim_entailment():
    """25. Verify claim entailment rejection: thick atmosphere retention claim vs escaping material evidence."""
    from app.models.drafts import ScriptClaimAuditDraft
    from app.models.research import EvidenceReference, EvidenceStatus
    from app.validation.claim_audit import ClaimAuditContext

    claim = ClaimEvidence(
        claim_id="claim_causal_mismatch",
        claim_text="The thick atmosphere helps explain the planet's ability to retain gas.",
        evidence_references=[
            EvidenceReference(
                source_document_id="src_1",
                exact_excerpt="Some material is likely escaping into space, but perhaps not as quickly as expected.",
                locator="Paragraph 4",
            )
        ],
        status=EvidenceStatus.SUPPORTED,
    )
    packet = ResearchPacket(
        candidate_id="cand_toi561b",
        central_claim=claim,
        claim_ledger=[claim],
        decision="proceed",
    )
    hook = HookCandidate(
        id="h1",
        text="The thick atmosphere helps explain the planet's ability to retain gas.",
        archetype="hostile_environment",
        curiosity_gap="How can gas be retained?",
        promised_payoff="Explains gas retention.",
        opening_visual_concept="Planet in space.",
        claim_references=["claim_causal_mismatch"],
    )
    script = _make_script_variant(
        id="v1",
        selected_hook_id="h1",
        beats=[
            ScriptBeat(
                beat_id="beat_1",
                narrative_role=NarrativeRole.HOOK,
                exact_narration="The thick atmosphere helps explain the planet's ability to retain gas.",
                claim_references=["claim_causal_mismatch"],
            )
        ],
    )

    class CausalMismatchLLM:
        def generate_structured(self, **kwargs):
            return ScriptClaimAuditDraft(
                unsupported_claims_detected=True,
                dropped_uncertainty=False,
                distorted_numbers_or_units=False,
                unfulfilled_payoff=False,
                passed=False,
                audit_findings=[
                    "Circular/unsupported causal claim: an atmosphere escaping into space cannot explain its own retention ability."
                ],
                audit_notes="Non-entailment detected between claim and cited evidence passage.",
            )

    ctx = ClaimAuditContext(llm_gateway=CausalMismatchLLM())
    passed, issues, draft = audit_script_claims(script, hook, packet, context=ctx)
    assert not passed
    assert any(i.code in ("ERR_UNSUPPORTED_ASSERTION", "ERR_FACTUAL_AUDIT_FINDING") for i in issues)
    assert any(
        "circular" in i.message.lower() or "unsupported" in i.message.lower() for i in issues
    )


def test_draft_models_openai_structured_outputs_compliance():
    """Verify that all structured output draft models comply strictly with OpenAI Structured Output schema rules."""
    from openai.lib._parsing._completions import type_to_response_format_param

    from app.models.coordinator import CoordinatorProposal
    from app.models.drafts import (
        HookBatchCritiqueDraft,
        HookGenerationDraft,
        QualityAuditDraft,
        ResearchSynthesisDraft,
        ScriptClaimAuditDraft,
        ScriptGenerationDraft,
        ScriptSelectionDraft,
        StoryboardDraft,
        StructuredReviewReportDraft,
        TargetedRevisionDraft,
    )

    models = [
        HookGenerationDraft,
        HookBatchCritiqueDraft,
        TargetedRevisionDraft,
        ScriptGenerationDraft,
        ScriptSelectionDraft,
        StoryboardDraft,
        ResearchSynthesisDraft,
        ScriptClaimAuditDraft,
        StructuredReviewReportDraft,
        QualityAuditDraft,
        CoordinatorProposal,
    ]

    for m in models:
        param = type_to_response_format_param(m)
        assert param.get("type") == "json_schema"
        json_schema = param.get("json_schema", {})
        assert json_schema.get("strict") is True
        schema = json_schema.get("schema", {})
        props = set(schema.get("properties", {}).keys())
        reqs = set(schema.get("required", []))
        assert props == reqs, f"{m.__name__}: required keys must exactly match properties"
        for p_name, p_schema in schema.get("properties", {}).items():
            if p_schema.get("type") == "object":
                assert p_schema.get("additionalProperties") is False, (
                    f"{m.__name__}.{p_name} has non-false additionalProperties, which causes OpenAI HTTP 400"
                )
