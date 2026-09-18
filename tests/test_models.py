"""Tests for domain models, JSON round-tripping, constraints, and validation boundaries."""

from __future__ import annotations

from datetime import datetime

import pytest
from pydantic import ValidationError

from app.models import (
    Candidate,
    CandidateProvenance,
    CandidateScore,
    ClaimEvidence,
    DepictionType,
    EvidenceReference,
    EvidenceStatus,
    ExtractionStatus,
    FocusPoint,
    HookArchetype,
    HookCandidate,
    IdeationPayload,
    NarrativeRole,
    ProcessingStatus,
    ProviderResult,
    ProviderStatusEnum,
    ResearchPacket,
    RubricScores,
    RunManifest,
    SceneDraft,
    SceneDraftItem,
    ScriptBeat,
    ScriptVariant,
    SourceDocument,
    SourceType,
    UsageRecord,
    ValidationIssue,
    ValidationSeverity,
    VisualRole,
    utc_now,
)

# Synthetic reserved URLs for testing
SYNTHETIC_URL = "https://example.com/synthetic/research/paper"
SYNTHETIC_SOURCE_URL = "https://example.org/synthetic/source/doc"


def test_candidate_model_roundtrip_and_constraints() -> None:
    """Verify Candidate model JSON round-trip and validation rules."""
    now = utc_now()
    cand = Candidate(
        id="cand_12345678abcdef00",
        provider="rss",
        source="arxiv_astrophysics",
        canonical_url=SYNTHETIC_URL,
        title="Synthetic Dyson Swarm Megastructure Feasibility Study",
        summary="A theoretical analysis of megastructure engineering using stellar radiation pressure.",
        published_at=now,
        retrieved_at=now,
        category="future_engineering",
        provenance=[
            CandidateProvenance(
                provider_name="rss",
                provider_item_id="arxiv:2609.99999",
                retrieved_at=now,
                raw_metadata={"feed": "astro-ph"},
            )
        ],
        preliminary_score=88.5,
        enriched_score=None,  # Missing measurement is None, not 0
        score_details=CandidateScore(
            novelty=90.0,
            visual_potential=85.0,
            scientific_depth=90.0,
            feasibility=70.0,
            public_curiosity=85.0,
            composite_score=84.0,
            score_explanations={"novelty": "First detailed thermal dissipation model"},
        ),
        status=ProcessingStatus.DISCOVERED,
    )

    # JSON round-trip
    dumped = cand.model_dump_json()
    loaded = Candidate.model_validate_json(dumped)
    assert loaded.id == cand.id
    assert loaded.preliminary_score == 88.5
    assert loaded.enriched_score is None
    assert loaded.score_details is not None
    assert loaded.score_details.novelty == 90.0

    # Forbid unexpected extra fields
    with pytest.raises(ValidationError):
        Candidate(
            id="cand_extra",
            provider="rss",
            source="test",
            canonical_url=SYNTHETIC_URL,
            title="Title",
            unexpected_field="disallowed",
        )

    # Reject non-timezone-aware datetime
    with pytest.raises(ValidationError):
        Candidate(
            id="cand_tz",
            provider="rss",
            source="test",
            canonical_url=SYNTHETIC_URL,
            title="Title",
            retrieved_at=datetime(2026, 9, 18, 12, 0, 0),  # Naive datetime
        )


def test_source_document_roundtrip() -> None:
    """Verify SourceDocument model round-trip and validation."""
    now = utc_now()
    doc = SourceDocument(
        id="src_9876543210fedcba",
        url=SYNTHETIC_SOURCE_URL,
        publisher="European Space Agency",
        retrieved_at=now,
        source_type=SourceType.INSTITUTIONAL_RELEASE,
        content_hash="e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
        relevant_passages=[],
        extraction_status=ExtractionStatus.EXTRACTED,
    )
    dumped = doc.model_dump_json()
    loaded = SourceDocument.model_validate_json(dumped)
    assert loaded.id == doc.id
    assert loaded.source_type == SourceType.INSTITUTIONAL_RELEASE


def test_claim_evidence_and_research_packet_roundtrip() -> None:
    """Verify ClaimEvidence and ResearchPacket models."""
    claim = ClaimEvidence(
        claim_id="claim_1",
        claim_text="Stellar radiation pressure can stabilize solar sail mirrors.",
        evidence_references=[
            EvidenceReference(
                source_document_id="src_9876543210fedcba",
                exact_excerpt="Radiation pressure calculations demonstrate passive alignment.",
                locator="Section 4.1",
            )
        ],
        status=EvidenceStatus.SUPPORTED,
        qualification="Valid only inside 0.5 AU of solar radius.",
    )

    packet = ResearchPacket(
        candidate_id="cand_12345678abcdef00",
        central_claim=claim,
        claim_ledger=[claim],
        visual_facts=["Ultra-thin reflective graphene film mirrors", "Solar corona background"],
        uncertainties=["High velocity micrometeorite erosion rates remain unmodeled"],
        rejected_claims=["Claims of interstellar travel using this mirror array"],
        decision="proceed",
        decision_reasons=["Core physics verified by institutional source"],
    )

    dumped = packet.model_dump_json()
    loaded = ResearchPacket.model_validate_json(dumped)
    assert loaded.central_claim.claim_id == "claim_1"
    assert loaded.central_claim.status == EvidenceStatus.SUPPORTED
    assert len(loaded.claim_ledger) == 1


def test_hook_candidate_roundtrip_and_bounded_scores() -> None:
    """Verify HookCandidate scores are bounded 0-100."""
    hook = HookCandidate(
        id="hook_1",
        text="What if we didn't build a Dyson sphere around the Sun, but thousands of autonomous sails?",
        archetype=HookArchetype.CONTRADICTION,
        curiosity_gap="Overturns the solid shell misconception with real swarm physics.",
        promised_payoff="Reveals how radiation pressure makes a swarm physically buildable today.",
        opening_visual_concept="Silvery sails orbiting blinding solar flares.",
        claim_references=["claim_1"],
        rubric_scores=RubricScores(
            curiosity_gap=92.0,
            payoff_strength=88.0,
            scientific_accuracy=95.0,
            visual_intrigue=90.0,
            composite_score=91.2,
        ),
    )
    dumped = hook.model_dump_json()
    loaded = HookCandidate.model_validate_json(dumped)
    assert loaded.id == "hook_1"
    assert loaded.rubric_scores is not None
    assert loaded.rubric_scores.curiosity_gap == 92.0

    # Reject score > 100
    with pytest.raises(ValidationError):
        RubricScores(
            curiosity_gap=150.0,  # Invalid
            payoff_strength=80.0,
            scientific_accuracy=80.0,
            visual_intrigue=80.0,
            composite_score=80.0,
        )


def test_script_variant_and_beat_derivation() -> None:
    """Verify continuous narration and timing metrics are properly derived from beats."""
    beats = [
        ScriptBeat(
            beat_id="beat_1",
            narrative_role=NarrativeRole.HOOK,
            exact_narration="What if a Dyson sphere isn't a solid shell?",
            claim_references=["claim_1"],
        ),
        ScriptBeat(
            beat_id="beat_2",
            narrative_role=NarrativeRole.SETUP,
            exact_narration="A solid megastructure would shatter under gravity.",
            claim_references=["claim_1"],
        ),
        ScriptBeat(
            beat_id="beat_3",
            narrative_role=NarrativeRole.PAYOFF,
            exact_narration="Instead, lightweight autonomous mirrors ride sunlight itself.",
            claim_references=["claim_1"],
        ),
    ]

    variant = ScriptVariant.from_beats(
        variant_id="variant_1",
        narrative_angle="Overcoming gravitational collapse",
        selected_hook_id="hook_1",
        beats=beats,
        target_wpm=155,
    )

    expected_text = (
        "What if a Dyson sphere isn't a solid shell? "
        "A solid megastructure would shatter under gravity. "
        "Instead, lightweight autonomous mirrors ride sunlight itself."
    )
    assert variant.full_script_continuous == expected_text
    assert variant.word_count == 23
    # (23 / 155) * 60 = 8.9s
    assert variant.estimated_duration_seconds == 8.9

    # Reject empty beats list
    with pytest.raises(ValueError, match="at least one ScriptBeat"):
        ScriptVariant.from_beats("v2", "angle", "hook_1", [], 155)


def test_scene_draft_from_narration_trigger() -> None:
    """Verify SceneDraft computes offsets and anchors to narration."""
    narration = (
        "What if a Dyson sphere isn't a solid shell? Autonomous mirrors ride sunlight itself."
    )
    trigger = "Autonomous mirrors ride"

    scene = SceneDraft.from_narration_trigger(
        scene_id=1,
        narration=narration,
        trigger=trigger,
        visual_role=VisualRole.ESTABLISHING,
        focus_point=FocusPoint.CENTER,
        image_prompt="Cinematic wide shot of reflective sails orbiting near a giant star, 8k vertical.",
        depiction_type=DepictionType.CONCEPTUAL_VISUALIZATION,
        scientific_cautions=["Do not depict solid mechanical ring joints."],
    )

    assert scene.scene_id == 1
    assert scene.spoken_phrase_trigger == "Autonomous mirrors ride"
    assert narration[scene.char_start_offset : scene.char_end_offset] == "Autonomous mirrors ride"
    assert scene.token_start_offset == 9
    assert scene.token_end_offset == 11

    # Reject duplicate/invalid scene IDs
    with pytest.raises(ValidationError):
        SceneDraft(
            scene_id=0,  # Must be positive (>0)
            spoken_phrase_trigger="trigger",
            token_start_offset=0,
            token_end_offset=1,
            char_start_offset=0,
            char_end_offset=7,
            visual_role=VisualRole.ESTABLISHING,
            focus_point=FocusPoint.CENTER,
            image_prompt="Prompt",
            depiction_type=DepictionType.CONCEPTUAL_VISUALIZATION,
        )


def test_ideation_payload_integrity_and_review_flag() -> None:
    """Verify IdeationPayload validates scene IDs and requires human review."""
    narration = (
        "What if a Dyson sphere isn't a solid shell? Autonomous mirrors ride sunlight itself."
    )
    hook = HookCandidate(
        id="hook_1",
        text="What if a Dyson sphere isn't a solid shell?",
        archetype=HookArchetype.CONTRADICTION,
        curiosity_gap="Gap",
        promised_payoff="Payoff",
        opening_visual_concept="Concept",
    )
    scene1 = SceneDraft.from_narration_trigger(
        scene_id=1,
        narration=narration,
        trigger="What if a Dyson",
        visual_role=VisualRole.ESTABLISHING,
        focus_point=FocusPoint.TOP,
        image_prompt="Prompt 1",
        depiction_type=DepictionType.CONCEPTUAL_VISUALIZATION,
    )
    scene2 = SceneDraft.from_narration_trigger(
        scene_id=2,
        narration=narration,
        trigger="Autonomous mirrors ride",
        visual_role=VisualRole.CINEMATIC_PAYOFF,
        focus_point=FocusPoint.CENTER,
        image_prompt="Prompt 2",
        depiction_type=DepictionType.CONCEPTUAL_VISUALIZATION,
    )

    payload = IdeationPayload(
        project_id="proj_12345",
        candidate_id="cand_12345",
        central_claim="Dyson swarms are physically plausible with radiation pressure.",
        chosen_hook=hook,
        narration=narration,
        word_count=13,
        estimated_duration_seconds=5.03,
        scenes=[scene1, scene2],
        requires_human_review=True,
    )
    assert payload.requires_human_review is True

    # Rejection if requires_human_review is attempted to be set False
    with pytest.raises(ValidationError, match="requires_human_review cannot be False"):
        IdeationPayload(
            project_id="proj_12345",
            candidate_id="cand_12345",
            central_claim="Claim",
            chosen_hook=hook,
            narration=narration,
            word_count=13,
            estimated_duration_seconds=5.03,
            scenes=[scene1, scene2],
            requires_human_review=False,
        )

    # Rejection if duplicate scene IDs exist
    duplicate_scene = SceneDraft.from_narration_trigger(
        scene_id=1,  # Duplicate ID 1
        narration=narration,
        trigger="Autonomous mirrors ride",
        visual_role=VisualRole.CINEMATIC_PAYOFF,
        focus_point=FocusPoint.CENTER,
        image_prompt="Prompt 2",
        depiction_type=DepictionType.CONCEPTUAL_VISUALIZATION,
    )
    with pytest.raises(ValidationError, match="Duplicate scene_id detected"):
        IdeationPayload(
            project_id="proj_12345",
            candidate_id="cand_12345",
            central_claim="Claim",
            chosen_hook=hook,
            narration=narration,
            word_count=13,
            estimated_duration_seconds=5.03,
            scenes=[scene1, duplicate_scene],
            requires_human_review=True,
        )


def test_diagnostics_and_manifest_models() -> None:
    """Verify ValidationIssue, ProviderResult, UsageRecord, and RunManifest."""
    issue = ValidationIssue(
        code="WARN_PACING_DENSITY",
        field_path="scenes",
        severity=ValidationSeverity.WARNING,
        message="Estimated visual scene density is high for a 35s Short.",
        repair_hint="Consolidate two adjacent visual beats.",
    )
    prov = ProviderResult(
        provider_name="youtube",
        status=ProviderStatusEnum.DEGRADED,
        items_count=0,
        error_code="ERR_KEY_MISSING",
        error_message="YouTube API key not configured; skipping enrichment.",
    )
    usage = UsageRecord(
        provider="openai",
        model="gpt-4o",
        task_role="creative",
        input_tokens=1500,
        output_tokens=300,
        cached_tokens=500,
        total_calls=1,
    )
    manifest = RunManifest(
        project_id="proj_abc",
        candidate_id="cand_def",
        settings_snapshot={"TARGET_DURATION_SECONDS": 35},
        provider_results=[prov],
        usage_summary=[usage],
        validation_issues=[issue],
        ready_for_review=True,
        is_fixture_demo=False,
    )

    dumped = manifest.model_dump_json()
    loaded = RunManifest.model_validate_json(dumped)
    assert loaded.project_id == "proj_abc"
    assert loaded.provider_results[0].status == ProviderStatusEnum.DEGRADED
    assert loaded.usage_summary[0].input_tokens == 1500


def test_llm_draft_schemas() -> None:
    """Verify lightweight LLM draft schemas parse correctly without computed values."""
    draft = SceneDraftItem(
        scene_id=1,
        spoken_phrase_trigger="autonomous mirrors ride",
        visual_role="action_mechanism",
        focus_point="center",
        image_prompt="Visual prompt without timestamps or offsets.",
        depiction_type="conceptual_visualization",
    )
    assert draft.scene_id == 1
    assert "token_start_offset" not in draft.model_dump()
    assert "char_start_offset" not in draft.model_dump()
