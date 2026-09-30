"""Tests for Stage 15 — Output package exporter, crash consistency, and validation."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from pydantic import HttpUrl

from app.export.exporter import (
    REQUIRED_PACKAGE_FILES,
    export_failure_diagnostics,
    export_production_package,
    sanitize_project_id,
    validate_exported_package,
)
from app.models.candidate import Candidate, OriginMode
from app.models.diagnostics import (
    EvaluationStatus,
    QualityAssessment,
    QualityCriterionScore,
    RunManifest,
    ValidationIssue,
    ValidationSeverity,
)
from app.models.hook import HookArchetype, HookCandidate, HookGenerationResult
from app.models.payload import IdeationPayload
from app.models.research import (
    ClaimEvidence,
    EvidenceReference,
    EvidenceStatus,
    ResearchPacket,
)
from app.models.scene import (
    DepictionType,
    FocusPoint,
    SceneDraft,
    StoryboardResult,
    VisualRole,
    VisualStyleGuide,
)
from app.models.script import (
    CreativeBrief,
    NarrativeRole,
    ScriptBeat,
    ScriptSelectionResult,
    ScriptVariant,
    ScriptVariantEvaluation,
)
from app.models.source import ExtractedPassage, ExtractionStatus, SourceDocument, SourceType
from app.workflow.orchestrator import WorkflowResult, WorkflowStatus


@pytest.fixture
def sample_candidate() -> Candidate:
    return Candidate(
        id="cand_test_export_01",
        provider="rss",
        source="Nature Astronomy",
        canonical_url=HttpUrl("https://nature.com/articles/s41550-026-001"),
        title="Atmospheric Anomalies on Gliese 486 b",
        summary="Infrared spectroscopy reveals volatile water vapor on an infernal super-Earth.",
        category="space",
        published_at=datetime.now(UTC),
        preliminary_score=85.0,
        enriched_score=89.0,
    )


@pytest.fixture
def sample_ready_workflow_result(sample_candidate: Candidate) -> WorkflowResult:
    project_id = "proj_test_export_123"

    hook = HookCandidate(
        id="hook_1",
        text="A world of molten rock is boiling its own sky.",
        archetype=HookArchetype.HOSTILE_ENVIRONMENT,
        curiosity_gap="How can a scorched super-Earth sustain atmospheric water?",
        promised_payoff="Spectroscopic detection of water on a scorching super-Earth.",
        opening_visual_concept="Wide view of scorched basalt world orbiting flare star.",
        claim_references=["claim_1"],
    )

    research_packet = ResearchPacket(
        candidate_id=sample_candidate.id,
        central_claim=ClaimEvidence(
            claim_id="claim_1",
            claim_text="Water vapor signatures detected in the atmosphere of Gliese 486 b.",
            status=EvidenceStatus.SUPPORTED,
            evidence_references=[
                EvidenceReference(
                    source_document_id="src_doc_1",
                    exact_excerpt="Water vapor signatures detected in the atmosphere of Gliese 486 b.",
                    locator="Abstract",
                )
            ],
        ),
        claim_ledger=[
            ClaimEvidence(
                claim_id="claim_1",
                claim_text="Water vapor signatures detected in the atmosphere of Gliese 486 b.",
                status=EvidenceStatus.SUPPORTED,
                evidence_references=[
                    EvidenceReference(
                        source_document_id="src_doc_1",
                        exact_excerpt="Water vapor signatures detected in the atmosphere of Gliese 486 b.",
                        locator="Abstract",
                    )
                ],
            )
        ],
        visual_facts=["Glow of red dwarf star illuminating super-Earth atmosphere"],
        uncertainties=["Host star flares could mimic water absorption signatures."],
        source_documents=[
            SourceDocument(
                id="src_doc_1",
                url=HttpUrl("https://example.org/gliese-486b"),
                publisher="Nature Astronomy",
                source_type=SourceType.ACADEMIC_PAPER,
                content_hash="hash_gliese_doc",
                relevant_passages=[
                    ExtractedPassage(
                        passage_id="pass_1",
                        text="Water vapor signatures detected in the atmosphere of Gliese 486 b.",
                        locator="Abstract",
                    )
                ],
                extraction_status=ExtractionStatus.EXTRACTED,
                origin_mode=OriginMode.FIXTURE,
                is_primary_candidate_url=True,
            )
        ],
        decision="proceed",
    )

    from app.models.hook import HookDecisionReport

    decision_report = HookDecisionReport(
        candidate_id=sample_candidate.id,
        status="success",
        chosen_hook_id=hook.id,
        selection_reason="Highest curiosity gap and clean claim grounding.",
        options=[hook],
    )

    hooks_result = HookGenerationResult(
        options=[hook],
        chosen_hook=hook,
        decision_report=decision_report,
    )

    brief = CreativeBrief(
        candidate_id=sample_candidate.id,
        topic_title=sample_candidate.title,
        topic_summary=sample_candidate.summary,
        selected_hook_id=hook.id,
        selected_hook_text=hook.text,
        promised_payoff=hook.promised_payoff,
        supported_claims=[{"claim_id": "claim_1", "claim_text": "Water vapor detected."}],
    )

    beats = [
        ScriptBeat(
            beat_id="beat_1",
            narrative_role=NarrativeRole.HOOK,
            exact_narration="A world of molten rock is boiling its own sky.",
            claim_references=["claim_1"],
        ),
        ScriptBeat(
            beat_id="beat_2",
            narrative_role=NarrativeRole.SETUP,
            exact_narration="Meet Gliese 486 b, an infernal super-Earth roasting under a red dwarf.",
            claim_references=["claim_1"],
        ),
        ScriptBeat(
            beat_id="beat_3",
            narrative_role=NarrativeRole.ESCALATION,
            exact_narration="At four hundred degrees Celsius, any ocean should have vanished billions of years ago.",
            claim_references=["claim_1"],
        ),
        ScriptBeat(
            beat_id="beat_4",
            narrative_role=NarrativeRole.PAYOFF,
            exact_narration="Yet webb telescopes infrared sensors caught unmistakable spectral dips of water vapor.",
            claim_references=["claim_1"],
        ),
        ScriptBeat(
            beat_id="beat_5",
            narrative_role=NarrativeRole.RESOLUTION,
            exact_narration="Either steam is venting from volcanic rock, or the flare star itself is creating atmospheric illusions.",
            claim_references=["claim_1"],
        ),
    ]

    variant = ScriptVariant.from_beats(
        variant_id="variant_1",
        narrative_angle="awe_scale",
        selected_hook_id=hook.id,
        beats=beats,
        target_wpm=155,
    )

    script_result = ScriptSelectionResult(
        creative_brief=brief,
        variants=[variant],
        chosen_variant=variant,
        evaluations=[
            ScriptVariantEvaluation(
                variant_id=variant.id,
                narrative_flow_score=90.0,
                factual_integration_score=95.0,
                pacing_score=88.0,
                payoff_delivery_score=92.0,
                composite_score=91.5,
                critique="Superb tension and tight scientific resolution.",
            )
        ],
        selection_reason="Highest narrative flow and factual clarity.",
    )

    style_guide = VisualStyleGuide(
        subject_design="Scorched terrestrial exoplanet with basalt plains and shimmering atmosphere",
        materials="Basaltic lava flows, vitreous obsidian crust, atmospheric haze",
        environment="Harsh deep-space vista illuminated by an active red dwarf star",
        lighting="Deep crimson rim lighting with specular reflections off obsidian ridges",
        color_language="Deep basalt black, incandescent amber magma, neon cyan spectroscopic overlay",
        scale_cues="Massive planetary curve against towering stellar prominences",
    )

    # 7 Scenes covering continuous narration
    full_text = variant.full_script_continuous
    scenes = [
        SceneDraft.from_narration_trigger(
            scene_id=1,
            narration=full_text,
            trigger="A world of molten rock",
            visual_role=VisualRole.ESTABLISHING,
            focus_point=FocusPoint.CENTER,
            image_prompt="Cinematic wide shot of scorched planet with boiling basalt plains, 9:16 vertical",
            depiction_type=DepictionType.CONCEPTUAL_VISUALIZATION,
        ),
        SceneDraft.from_narration_trigger(
            scene_id=2,
            narration=full_text,
            trigger="boiling its own sky",
            visual_role=VisualRole.DETAIL,
            focus_point=FocusPoint.TOP,
            image_prompt="Atmospheric steam plumes venting into space against starlight, 9:16 vertical",
            depiction_type=DepictionType.CONCEPTUAL_VISUALIZATION,
        ),
        SceneDraft.from_narration_trigger(
            scene_id=3,
            narration=full_text,
            trigger="Meet Gliese 486 b",
            visual_role=VisualRole.DETAIL,
            focus_point=FocusPoint.CENTER,
            image_prompt="Macro view of cracked volcanic crust glowing cherry red, 9:16 vertical",
            depiction_type=DepictionType.CONCEPTUAL_VISUALIZATION,
        ),
        SceneDraft.from_narration_trigger(
            scene_id=4,
            narration=full_text,
            trigger="roasting under a red dwarf",
            visual_role=VisualRole.SCALE_COMPARISON,
            focus_point=FocusPoint.BOTTOM,
            image_prompt="Violent red dwarf stellar flare bursting across foreground, 9:16 vertical",
            depiction_type=DepictionType.CONCEPTUAL_VISUALIZATION,
        ),
        SceneDraft.from_narration_trigger(
            scene_id=5,
            narration=full_text,
            trigger="At four hundred degrees Celsius",
            visual_role=VisualRole.ACTION_MECHANISM,
            focus_point=FocusPoint.CENTER,
            image_prompt="Dry barren planetary horizon with thermal radiation ripples, 9:16 vertical",
            depiction_type=DepictionType.CONCEPTUAL_VISUALIZATION,
        ),
        SceneDraft.from_narration_trigger(
            scene_id=6,
            narration=full_text,
            trigger="Yet webb telescopes infrared sensors",
            visual_role=VisualRole.CINEMATIC_PAYOFF,
            focus_point=FocusPoint.CENTER,
            image_prompt="Space observatory primary golden mirror reflecting starlight, 9:16 vertical",
            depiction_type=DepictionType.CONCEPTUAL_VISUALIZATION,
        ),
        SceneDraft.from_narration_trigger(
            scene_id=7,
            narration=full_text,
            trigger="steam is venting from volcanic rock",
            visual_role=VisualRole.OUTRO,
            focus_point=FocusPoint.BOTTOM,
            image_prompt="Twin theories visualized as geothermal vents beside stellar flare arc, 9:16 vertical",
            depiction_type=DepictionType.CONCEPTUAL_VISUALIZATION,
        ),
    ]

    storyboard_result = StoryboardResult(
        scenes=scenes,
        style_guide=style_guide,
        scene_count=len(scenes),
        narration=full_text,
    )

    from app.validation.quality import DIMENSION_NAMES

    quality_assessment = QualityAssessment(
        status=EvaluationStatus.COMPLETED,
        overall_score=88.0,
        rubric_scores=[
            QualityCriterionScore(criterion_name=dim, score=88.0, explanation=f"High quality {dim}")
            for dim in DIMENSION_NAMES
        ],
        passed=True,
        summary="High-impact science short draft ready for editorial review.",
        recommendations=["Ensure narrator emphasizes 'either' in closing beat."],
        reviewer_model="gpt-4o",
        eval_version="1.0",
    )

    payload = IdeationPayload(
        project_id=project_id,
        candidate_id=sample_candidate.id,
        central_claim=research_packet.central_claim.claim_text,
        chosen_hook=hook,
        narration=full_text,
        word_count=variant.word_count,
        estimated_duration_seconds=variant.estimated_duration_seconds,
        target_duration_seconds=35,
        power_words=["molten", "boiling", "infernal", "spectral"],
        visual_motifs=["basalt", "steam", "crimson"],
        scenes=scenes,
        evidence=research_packet.claim_ledger,
        quality_assessment=quality_assessment,
        notes=["Host star flares caveat."],
        requires_human_review=True,
    )

    manifest = RunManifest(
        project_id=project_id,
        candidate_id=sample_candidate.id,
        created_at=datetime.now(UTC),
        completed_at=datetime.now(UTC),
        app_version="0.1.0",
        ready_for_review=True,
        is_fixture_demo=True,
        settings_snapshot={
            "extraction_model": "gpt-4o-mini",
            "creative_model": "gpt-4o",
            "target_duration": 35,
            "target_wpm": 155,
        },
    )

    return WorkflowResult(
        status=WorkflowStatus.READY_FOR_REVIEW,
        project_id=project_id,
        candidate=sample_candidate,
        payload=payload,
        research_packet=research_packet,
        hooks_result=hooks_result,
        script_result=script_result,
        storyboard_result=storyboard_result,
        quality_assessment=quality_assessment,
        manifest=manifest,
    )


def test_sanitize_project_id() -> None:
    """Verify project ID sanitization prevents path traversal and unsafe characters."""
    assert sanitize_project_id("proj_123_abc") == "proj_123_abc"
    assert sanitize_project_id("demo_run_2026") == "demo_run_2026"

    with pytest.raises(ValueError, match="path characters"):
        sanitize_project_id("../secret")

    with pytest.raises(ValueError, match="path characters"):
        sanitize_project_id("foo/bar")

    with pytest.raises(ValueError, match="path characters"):
        sanitize_project_id("foo\\bar")

    with pytest.raises(ValueError, match="cannot start with"):
        sanitize_project_id(".hidden")

    with pytest.raises(ValueError, match="cannot be empty"):
        sanitize_project_id("   ")


def test_export_production_package_success(
    tmp_path: Path,
    sample_ready_workflow_result: WorkflowResult,
) -> None:
    """Verify complete atomic package export generates all 10 required artifacts."""
    output_dir = tmp_path / "output"
    target_path = export_production_package(
        result=sample_ready_workflow_result,
        base_output_dir=output_dir,
        is_demo=True,
    )

    assert target_path.exists()
    assert target_path.is_dir()

    # 1. Verify all 10 files present
    for fname in REQUIRED_PACKAGE_FILES:
        fpath = target_path / fname
        assert fpath.exists(), f"File {fname} was not exported."
        assert fpath.stat().st_size > 0, f"File {fname} is empty."

    # 2. Check script.md properties
    script_md = (target_path / "script.md").read_text(encoding="utf-8")
    assert "Voiceover Teleprompter Text" in script_md
    assert "[claim_" not in script_md
    assert "FIXTURE DEMO PACKAGE" in script_md

    # 3. Check image_prompts.md properties
    prompts_md = (target_path / "image_prompts.md").read_text(encoding="utf-8")
    assert "### Scene 1" in prompts_md
    assert "### Scene 7" in prompts_md
    assert "Vertical 9:16" in prompts_md
    # Ensure no binary data
    raw_prompts = (target_path / "image_prompts.md").read_bytes()
    assert not raw_prompts.startswith((b"\x89PNG", b"\xff\xd8\xff", b"GIF87a", b"GIF89a"))

    # 4. Check manifest.json metadata
    manifest_data = json.loads((target_path / "manifest.json").read_text(encoding="utf-8"))
    assert manifest_data["ready_for_review"] is True
    assert manifest_data["is_fixture_demo"] is True
    assert "metadata" in manifest_data
    assert "effective_models" in manifest_data["metadata"]
    assert manifest_data["metadata"]["effective_models"]["extraction_model"] == "gpt-4o-mini"
    assert manifest_data["metadata"]["effective_models"]["creative_model"] == "gpt-4o"
    assert manifest_data["metadata"]["human_review_status"] == "MANDATORY_BEFORE_PRODUCTION"

    # 5. Validate package passes validate_exported_package
    is_valid, issues = validate_exported_package(target_path)
    assert is_valid is True
    assert len(issues) == 0


def test_export_production_package_refuses_overwrite(
    tmp_path: Path,
    sample_ready_workflow_result: WorkflowResult,
) -> None:
    """Verify exporter refuses accidental overwrite of an existing project directory."""
    output_dir = tmp_path / "output"
    export_production_package(sample_ready_workflow_result, output_dir)

    with pytest.raises(FileExistsError, match="Refusing to overwrite"):
        export_production_package(sample_ready_workflow_result, output_dir)


def test_export_failure_diagnostics_preserves_error(
    tmp_path: Path,
    sample_candidate: Candidate,
) -> None:
    """Verify failure diagnostics export captures issues without ready-status artifacts."""
    output_dir = tmp_path / "output"
    issue = ValidationIssue(
        code="ERR_TIMING_OUT_OF_BOUNDS",
        field_path="payload.estimated_duration_seconds",
        severity=ValidationSeverity.ERROR,
        message="Narration duration 55.0s exceeds hard bound of 45.0s.",
        repair_hint="Shorten narration beats.",
    )

    failed_result = WorkflowResult(
        status=WorkflowStatus.FAILED,
        project_id="proj_fail_001",
        candidate=sample_candidate,
        validation_issues=[issue],
        failure_reason="Structural validation could not be resolved within 2 rewrites.",
        rewrite_count=2,
    )

    diag_path = export_failure_diagnostics(failed_result, output_dir)
    assert diag_path.exists()
    assert "failed_proj_fail_001" in diag_path.name

    # Check that diagnostics.txt and validation.json exist
    assert (diag_path / "diagnostics.txt").exists()
    assert (diag_path / "validation.json").exists()

    diag_text = (diag_path / "diagnostics.txt").read_text(encoding="utf-8")
    assert "ERR_TIMING_OUT_OF_BOUNDS" in diag_text
    assert "FAILED" in diag_text

    # Verify approved package artifacts are NOT present
    assert not (diag_path / "payload.json").exists()
    assert not (diag_path / "script.md").exists()
    assert not (diag_path / "image_prompts.md").exists()


def test_validate_exported_package_catches_tampering(
    tmp_path: Path,
    sample_ready_workflow_result: WorkflowResult,
) -> None:
    """Verify validate_exported_package catches corrupted or invalid packages."""
    output_dir = tmp_path / "output"
    target_path = export_production_package(sample_ready_workflow_result, output_dir)

    # 1. Missing required file
    (target_path / "hooks.json").unlink()
    is_valid, issues = validate_exported_package(target_path)
    assert is_valid is False
    assert any("hooks.json" in i for i in issues)

    # 2. Corrupted JSON file
    (target_path / "hooks.json").write_text("{corrupted_json", encoding="utf-8")
    is_valid, issues = validate_exported_package(target_path)
    assert is_valid is False
    assert any("invalid JSON" in i for i in issues)
