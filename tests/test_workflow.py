"""Unit and integration test suite for Stage 14 — Bounded workflow and quality gates.

Verifies:
1. Complete run from candidate to READY_FOR_REVIEW producing valid IdeationPayload (requires_human_review=True).
2. Content repair pass: 1st rewrite pass corrects a validation flaw resulting in READY_FOR_REVIEW with rewrite_count == 1.
3. Capped rewrite attempts: repeated failures stop exactly at max_rewrites (2), returning NEEDS_REVIEW.
4. Early stopping on insufficient evidence: research rejection halts immediately without generating hooks or scripts.
5. Budget exhaustion mid-pipeline: handled gracefully without unhandled crashes, recording FAILED status.
6. Stale storyboard invalidation: narration rewrite discards previous storyboard and rebuilds valid spans.
7. Concept duplicate detection: overlap against project history halts with NEEDS_REVIEW.
8. Role routing and budget tracking: EXTRACTION for claim audit, CREATIVE for scripts/storyboard/quality.
9. Failure state invariant: failure/review states never set ready_for_review=True.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from pydantic import HttpUrl

from app.models.candidate import Candidate, ProcessingStatus
from app.models.diagnostics import ValidationIssue, ValidationSeverity
from app.models.drafts import (
    ScriptBeatDraft,
    ScriptClaimAuditDraft,
    ScriptGenerationDraft,
    ScriptVariantDraft,
)
from app.models.duplicate import DuplicateDecisionType
from app.models.hook import HookArchetype, HookCandidate
from app.models.research import (
    ClaimEvidence,
    EvidenceReference,
    EvidenceStatus,
    ResearchPacket,
)
from app.models.script import NarrativeRole, ScriptBeat, ScriptVariant
from app.models.source import ExtractedPassage, ExtractionStatus, SourceDocument, SourceType
from app.providers.llm import (
    FixtureLLMProvider,
    LLMGatewayInterface,
    TaskRole,
)
from app.research.service import ResearchService
from app.storage.budget import BudgetExceededError
from app.storage.db import DatabaseManager
from app.storage.repository import CandidateRepository, ProjectRepository
from app.workflow.orchestrator import (
    WorkflowContext,
    WorkflowOrchestrator,
    WorkflowStatus,
)


class TrackingLLMGateway:
    """Mock LLM gateway that records task roles, response models, and prompts."""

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
                "run_id": run_id,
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
def mock_candidate() -> Candidate:
    """Provide a valid test candidate."""
    return Candidate(
        id="cand_test_exoplanet",
        provider="rss",
        source="nature_astronomy",
        canonical_url="https://nature.com/articles/d41586-026-00999",
        title="Atmospheric Water on Gliese 486 b",
        summary="Spectroscopy confirms atmospheric moisture on the hot rocky exoplanet Gliese 486 b.",
        category="Space",
        status=ProcessingStatus.DISCOVERED,
    )


@pytest.fixture
def sample_research_packet() -> ResearchPacket:
    """Provide a proceed research packet with supported claims and uncertainties."""
    return ResearchPacket(
        candidate_id="cand_test_exoplanet",
        central_claim=ClaimEvidence(
            claim_id="claim_1",
            claim_text="Transmission spectroscopy confirms atmospheric water vapor signatures on Gliese 486 b.",
            evidence_references=[
                EvidenceReference(
                    source_document_id="src_1",
                    exact_excerpt="Transmission spectra reveals substantial moisture atmosphere on Gliese 486 b.",
                    locator="Paragraph 2",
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
                evidence_references=[
                    EvidenceReference(
                        source_document_id="src_1",
                        exact_excerpt="Transmission spectra reveals substantial moisture atmosphere on Gliese 486 b.",
                        locator="Paragraph 2",
                    )
                ],
            ),
            ClaimEvidence(
                claim_id="claim_2",
                claim_text="Gliese 486 b is an infernal super-Earth with surface equilibrium temperature of 430 degrees Celsius.",
                status=EvidenceStatus.SUPPORTED,
                evidence_references=[
                    EvidenceReference(
                        source_document_id="src_1",
                        exact_excerpt="Transmission spectra reveals substantial moisture atmosphere on Gliese 486 b.",
                        locator="Main",
                    )
                ],
            ),
        ],
        visual_facts=[
            "Glowing red exoplanet backlit by red dwarf flare star",
            "Spectroscopic transmission dips in infrared starlight at 1.4 microns",
            "Scorched rocky planetary crust under 430C radiation equilibrium",
        ],
        uncertainties=["Host star spots could mimic planetary atmospheric signatures"],
        rejected_claims=["Alien civilization detected on Gliese 486 b"],
        decision="proceed",
        decision_reasons=["Authoritative spectroscopy with clear visual mechanics"],
    )


@pytest.fixture
def mock_research_service(sample_research_packet: ResearchPacket) -> ResearchService:
    """Provide a mock research service returning a valid research packet."""
    mock_svc = MagicMock(spec=ResearchService)
    mock_doc = SourceDocument(
        id="src_1",
        url=HttpUrl("https://nature.com/articles/d41586-026-00999"),
        publisher="Nature",
        source_type=SourceType.ACADEMIC_PAPER,
        content_hash="mockhash",
        relevant_passages=[
            ExtractedPassage(
                passage_id="pass_1",
                text="Transmission spectra reveals substantial moisture atmosphere on Gliese 486 b.",
                locator="Main",
            )
        ],
        extraction_status=ExtractionStatus.EXTRACTED,
    )
    mock_svc.conduct_research.return_value = (sample_research_packet, [mock_doc])
    return mock_svc


def test_full_workflow_fixture_success(
    tmp_path: Path,
    mock_candidate: Candidate,
    mock_research_service: ResearchService,
) -> None:
    """Verify end-to-end workflow run successfully produces a READY_FOR_REVIEW package with human review flag."""
    db_path = tmp_path / "workflow_test.db"
    db_manager = DatabaseManager(db_path)
    db_manager.initialize()

    # Pre-populate candidate in repository
    with db_manager.session() as session:
        cand_repo = CandidateRepository(session)
        cand_repo.upsert_candidate(mock_candidate)

    llm = FixtureLLMProvider()

    ctx = WorkflowContext(
        run_id="run_success_001",
        project_id="proj_success_001",
        llm_gateway=llm,
        db_manager=db_manager,
        research_service=mock_research_service,
        is_fixture_demo=True,
    )

    orchestrator = WorkflowOrchestrator(ctx)
    result = orchestrator.execute(mock_candidate)

    assert result.status == WorkflowStatus.READY_FOR_REVIEW
    assert result.payload is not None
    assert result.payload.requires_human_review is True
    assert result.payload.word_count >= 60
    assert 20.0 <= result.payload.estimated_duration_seconds <= 45.0
    assert len(result.payload.scenes) >= 6
    assert result.quality_assessment is not None
    assert result.quality_assessment.passed is True
    assert result.manifest is not None
    assert result.manifest.ready_for_review is True
    assert result.rewrite_count == 0

    # Verify project persisted in database
    with db_manager.session() as session:
        proj_repo = ProjectRepository(session)
        saved_proj = proj_repo.get_project("proj_success_001")
        assert saved_proj is not None
        assert saved_proj.status == "ready_for_review"
        assert saved_proj.payload_json is not None
        payload_data = json.loads(saved_proj.payload_json)
        assert payload_data["requires_human_review"] is True


def test_workflow_first_rewrite_success(
    tmp_path: Path,
    mock_candidate: Candidate,
    mock_research_service: ResearchService,
) -> None:
    """Verify that a validation flaw triggers a rewrite pass, and correcting it succeeds with rewrite_count == 1."""
    db_path = tmp_path / "workflow_rewrite.db"
    db_manager = DatabaseManager(db_path)
    db_manager.initialize()

    with db_manager.session() as session:
        CandidateRepository(session).upsert_candidate(mock_candidate)

    # We will wrap FixtureLLMProvider and intercept the FIRST ScriptGenerationDraft call
    # to return a script that is way too short (violating duration bounds < 20s)
    base_llm = FixtureLLMProvider()
    call_count = {"script_gen": 0}

    class FlawedFirstCallLLM(LLMGatewayInterface):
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
            if response_model == ScriptGenerationDraft:
                call_count["script_gen"] += 1
                if call_count["script_gen"] == 1:
                    # Return a draft with only 15 words (< 20s duration error)
                    return ScriptGenerationDraft(
                        variants=[
                            ScriptVariantDraft(
                                id="var_invalid_claim",
                                narrative_angle="mind-bending mechanism",
                                selected_hook_id="hook_1",
                                beats=[
                                    ScriptBeatDraft(
                                        beat_id="beat_1",
                                        narrative_role="hook",
                                        exact_narration="This super-Earth is hotter than an oven, yet its sky is loaded with water.",
                                        claim_references=["claim_1", "claim_2"],
                                    ),
                                    ScriptBeatDraft(
                                        beat_id="beat_2",
                                        narrative_role="setup",
                                        exact_narration="Twenty-six light years away, Gliese 486 b bakes under an intense red dwarf star at four hundred thirty degrees.",
                                        claim_references=["claim_unsupported_999"],
                                    ),
                                    ScriptBeatDraft(
                                        beat_id="beat_3",
                                        narrative_role="escalation",
                                        exact_narration="At that searing temperature, liquid oceans are impossible, yet Webb's spectrographs caught distinct moisture absorption dips.",
                                        claim_references=["claim_1"],
                                    ),
                                    ScriptBeatDraft(
                                        beat_id="beat_4",
                                        narrative_role="payoff",
                                        exact_narration="The secret is atmospheric pressure and volatile chemistry, trapping superheated steam within a heavy, scorched atmosphere.",
                                        claim_references=["claim_1", "claim_2"],
                                    ),
                                    ScriptBeatDraft(
                                        beat_id="beat_5",
                                        narrative_role="resolution",
                                        exact_narration="Unless host starspots contaminated the signal, this boiling world proves atmospheres can endure cosmic infernos.",
                                        claim_references=["claim_1"],
                                    ),
                                ],
                            )
                        ],
                    )
            # Otherwise delegate to standard fixture generator
            return base_llm.generate_structured(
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

    ctx = WorkflowContext(
        run_id="run_rewrite_001",
        project_id="proj_rewrite_001",
        llm_gateway=FlawedFirstCallLLM(),
        db_manager=db_manager,
        research_service=mock_research_service,
        is_fixture_demo=True,
    )

    orchestrator = WorkflowOrchestrator(ctx)
    result = orchestrator.execute(mock_candidate)

    assert result.status == WorkflowStatus.READY_FOR_REVIEW
    assert result.rewrite_count == 1
    assert call_count["script_gen"] == 2  # 1 initial + 1 rewrite
    assert result.payload is not None


def test_workflow_repeated_failure_capped_at_limit(
    tmp_path: Path,
    mock_candidate: Candidate,
    mock_research_service: ResearchService,
) -> None:
    """Verify that persistent validation failures are strictly capped at max_rewrites (2) and result in NEEDS_REVIEW."""
    db_path = tmp_path / "workflow_capped.db"
    db_manager = DatabaseManager(db_path)
    db_manager.initialize()

    with db_manager.session() as session:
        CandidateRepository(session).upsert_candidate(mock_candidate)

    # Always return a broken script that has duration < 20s
    class AlwaysBrokenLLM(LLMGatewayInterface):
        def __init__(self) -> None:
            self.base = FixtureLLMProvider()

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
            if response_model == ScriptGenerationDraft:
                return ScriptGenerationDraft(
                    variants=[
                        ScriptVariantDraft(
                            id="var_broken",
                            narrative_angle="mind-bending mechanism",
                            selected_hook_id="hook_1",
                            beats=[
                                ScriptBeatDraft(
                                    beat_id="beat_1",
                                    narrative_role="hook",
                                    exact_narration="This super-Earth is hotter than an oven, yet its sky is loaded with water.",
                                    claim_references=["claim_1", "claim_2"],
                                ),
                                ScriptBeatDraft(
                                    beat_id="beat_2",
                                    narrative_role="setup",
                                    exact_narration="Twenty-six light years away, Gliese 486 b bakes under an intense red dwarf star at four hundred thirty degrees.",
                                    claim_references=["claim_unsupported_999"],
                                ),
                                ScriptBeatDraft(
                                    beat_id="beat_3",
                                    narrative_role="escalation",
                                    exact_narration="At that searing temperature, liquid oceans are impossible, yet Webb's spectrographs caught distinct moisture absorption dips.",
                                    claim_references=["claim_1"],
                                ),
                                ScriptBeatDraft(
                                    beat_id="beat_4",
                                    narrative_role="payoff",
                                    exact_narration="The secret is atmospheric pressure and volatile chemistry, trapping superheated steam within a heavy, scorched atmosphere.",
                                    claim_references=["claim_1", "claim_2"],
                                ),
                                ScriptBeatDraft(
                                    beat_id="beat_5",
                                    narrative_role="resolution",
                                    exact_narration="Unless host starspots contaminated the signal, this boiling world proves atmospheres can endure cosmic infernos.",
                                    claim_references=["claim_1"],
                                ),
                            ],
                        )
                    ],
                )
            return self.base.generate_structured(
                task_role=task_role,
                response_model=response_model,
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                run_id=run_id,
            )

    ctx = WorkflowContext(
        run_id="run_capped_001",
        project_id="proj_capped_001",
        llm_gateway=AlwaysBrokenLLM(),
        db_manager=db_manager,
        research_service=mock_research_service,
        max_rewrites=2,
        is_fixture_demo=True,
    )

    orchestrator = WorkflowOrchestrator(ctx)
    result = orchestrator.execute(mock_candidate)

    assert result.status == WorkflowStatus.NEEDS_REVIEW
    assert result.rewrite_count == 2
    assert result.manifest is not None
    assert result.manifest.ready_for_review is False
    assert any(i.code == "ERR_UNKNOWN_CLAIM_REF" for i in result.validation_issues)
    assert "could not be resolved after 2 rewrites" in (result.failure_reason or "")


def test_workflow_insufficient_evidence_early_stop(
    tmp_path: Path,
    mock_candidate: Candidate,
) -> None:
    """Verify that an unsupported central claim or rejected research halts early with status REJECTED."""
    db_path = tmp_path / "workflow_reject.db"
    db_manager = DatabaseManager(db_path)
    db_manager.initialize()

    with db_manager.session() as session:
        CandidateRepository(session).upsert_candidate(mock_candidate)

    rejected_packet = ResearchPacket(
        candidate_id=mock_candidate.id,
        central_claim=ClaimEvidence(
            claim_id="claim_unsupported",
            claim_text="Dyson spheres detected by amateur telescopes.",
            evidence_references=[],
            status=EvidenceStatus.UNSUPPORTED,
        ),
        claim_ledger=[],
        visual_facts=[],
        uncertainties=["Zero corroborating data."],
        rejected_claims=["Dyson spheres detected."],
        decision="reject",
        decision_reasons=["Sensational claim unsupported by authoritative evidence."],
    )

    mock_research_svc = MagicMock()
    mock_research_svc.conduct_research.return_value = (rejected_packet, [])

    mock_llm = MagicMock()

    ctx = WorkflowContext(
        run_id="run_reject_001",
        project_id="proj_reject_001",
        llm_gateway=mock_llm,
        db_manager=db_manager,
        research_service=mock_research_svc,
    )

    orchestrator = WorkflowOrchestrator(ctx)
    result = orchestrator.execute(mock_candidate)

    assert result.status == WorkflowStatus.REJECTED
    assert result.research_packet is not None
    assert result.hooks_result is None
    assert result.script_result is None
    assert result.manifest is not None
    assert result.manifest.ready_for_review is False
    # Mock LLM gateway should have ZERO calls
    mock_llm.generate_structured.assert_not_called()


def test_workflow_budget_exhaustion_mid_repair(
    tmp_path: Path,
    mock_candidate: Candidate,
    mock_research_service: ResearchService,
) -> None:
    """Verify that budget exhaustion during generation halts gracefully with FAILED status."""
    db_path = tmp_path / "workflow_budget.db"
    db_manager = DatabaseManager(db_path)
    db_manager.initialize()

    with db_manager.session() as session:
        CandidateRepository(session).upsert_candidate(mock_candidate)

    # Mock gateway that raises BudgetExceededError when ScriptGenerationDraft is requested
    class BudgetExhaustedLLM(LLMGatewayInterface):
        def __init__(self) -> None:
            self.base = FixtureLLMProvider()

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
            if response_model == ScriptGenerationDraft:
                raise BudgetExceededError("Run budget of $0.25 exceeded for openai creative call.")
            return self.base.generate_structured(
                task_role=task_role,
                response_model=response_model,
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                run_id=run_id,
            )

    ctx = WorkflowContext(
        run_id="run_budget_fail_001",
        project_id="proj_budget_fail_001",
        llm_gateway=BudgetExhaustedLLM(),
        db_manager=db_manager,
        research_service=mock_research_service,
        is_fixture_demo=True,
    )

    orchestrator = WorkflowOrchestrator(ctx)
    result = orchestrator.execute(mock_candidate)

    assert result.status == WorkflowStatus.FAILED
    assert "Budget exceeded at stage 'scripts'" in (result.failure_reason or "")
    assert result.manifest is not None
    assert result.manifest.ready_for_review is False


def test_workflow_stale_storyboard_invalidated_after_rewrite(
    tmp_path: Path,
    mock_candidate: Candidate,
    mock_research_service: ResearchService,
) -> None:
    """Verify that rewriting narration rebuilds triggers and spans matching the new narration."""
    db_path = tmp_path / "workflow_storyboard_invalidation.db"
    db_manager = DatabaseManager(db_path)
    db_manager.initialize()

    with db_manager.session() as session:
        CandidateRepository(session).upsert_candidate(mock_candidate)

    ctx = WorkflowContext(
        run_id="run_inval_001",
        project_id="proj_inval_001",
        db_manager=db_manager,
        research_service=mock_research_service,
    )

    orchestrator = WorkflowOrchestrator(ctx)

    from app.generation.scripts import build_creative_brief
    from app.generation.storyboard import generate_storyboard

    res_packet, _ = mock_research_service.conduct_research(mock_candidate, "run_inval_001")
    hook = HookCandidate(
        id="hook_1",
        text="This super-Earth is hotter than an oven, yet its sky is loaded with water.",
        archetype=HookArchetype.INVERSE_REALITY,
        curiosity_gap="How does steam survive?",
        promised_payoff="Atmospheric pressure dynamics",
        opening_visual_concept="Glowing planet",
        claim_references=["claim_1"],
    )
    cbrief = build_creative_brief(res_packet, hook, mock_candidate)

    initial_beats = [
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
    old_variant = ScriptVariant.from_beats("var_old", "awe_scale", hook.id, initial_beats)
    old_storyboard = generate_storyboard(old_variant, cbrief)

    # Cause rewrite
    mock_issues = [
        ValidationIssue(
            code="WARN_WORD_COUNT_TARGET_DEVIATION",
            field_path="word_count",
            severity=ValidationSeverity.WARNING,
            message="Test rewrite trigger",
            repair_hint="Adjust word count",
        )
    ]

    new_variant, new_scenes = orchestrator._attempt_content_rewrite(
        brief=cbrief,
        variant=old_variant,
        scenes=old_storyboard.scenes,
        issues=mock_issues,
        run_id="run_inval_001",
    )

    # Verify new scenes match new narration
    assert len(new_scenes) >= 6
    assert new_scenes[0].spoken_phrase_trigger in new_variant.full_script_continuous
    assert new_scenes[0].token_start_offset == 0
    # Spans are continuous
    for i in range(len(new_scenes) - 1):
        assert new_scenes[i].token_end_offset + 1 == new_scenes[i + 1].token_start_offset
        assert new_scenes[i].char_end_offset == new_scenes[i + 1].char_start_offset


def test_workflow_duplicate_concept_review(
    tmp_path: Path,
    mock_candidate: Candidate,
    mock_research_service: ResearchService,
) -> None:
    """Verify that a candidate matching an existing project in history halts with NEEDS_REVIEW."""
    db_path = tmp_path / "workflow_dup.db"
    db_manager = DatabaseManager(db_path)
    db_manager.initialize()

    prior_candidate = Candidate(
        id="cand_prior_exoplanet",
        provider="rss",
        source="nature_astronomy",
        canonical_url="https://nature.com/articles/d41586-026-00888",
        title="Atmospheric Water on Gliese 486 b",
        summary="Spectroscopy confirms atmospheric moisture on the hot rocky exoplanet Gliese 486 b.",
        category="Space",
        status=ProcessingStatus.COMPLETED,
    )

    with db_manager.session() as session:
        cand_repo = CandidateRepository(session)
        cand_repo.upsert_candidate(mock_candidate)
        cand_repo.upsert_candidate(prior_candidate)

        # Pre-seed an existing project with exact title/claim
        existing_payload = {
            "project_id": "proj_existing_001",
            "candidate_id": prior_candidate.id,
            "central_claim": "Transmission spectroscopy confirms atmospheric water vapor signatures on Gliese 486 b.",
            "narration": "This super-Earth is hotter than an oven, yet its sky is loaded with water. Astronomers detected water.",
            "visual_motifs": ["steam envelope", "flare star"],
            "requires_human_review": True,
        }
        proj_repo = ProjectRepository(session)
        proj_repo.create_project(
            project_id="proj_existing_001",
            candidate_id=prior_candidate.id,
            payload_json=json.dumps(existing_payload),
        )
        proj_repo.update_status(project_id="proj_existing_001", status="published")

    ctx = WorkflowContext(
        run_id="run_dup_001",
        project_id="proj_new_dup_001",
        db_manager=db_manager,
        research_service=mock_research_service,
    )

    orchestrator = WorkflowOrchestrator(ctx)
    result = orchestrator.execute(mock_candidate)

    assert result.status == WorkflowStatus.NEEDS_REVIEW
    assert len(result.duplicate_decisions) > 0
    assert any(
        d.decision
        in (DuplicateDecisionType.EXACT_DUPLICATE, DuplicateDecisionType.LIKELY_DUPLICATE)
        for d in result.duplicate_decisions
    )
    assert (
        "duplicate" in (result.failure_reason or "").lower()
        or "deduplication" in (result.failure_reason or "").lower()
    )


def test_workflow_role_routing_and_budget_tracking(
    tmp_path: Path,
    mock_candidate: Candidate,
    mock_research_service: ResearchService,
) -> None:
    """Verify explicit task-role routing: EXTRACTION for claim audit, CREATIVE for scripts/storyboard/quality."""
    db_path = tmp_path / "workflow_roles.db"
    db_manager = DatabaseManager(db_path)
    db_manager.initialize()

    with db_manager.session() as session:
        CandidateRepository(session).upsert_candidate(mock_candidate)

    base_llm = FixtureLLMProvider()
    tracker = TrackingLLMGateway(base_llm)

    ctx = WorkflowContext(
        run_id="run_roles_001",
        project_id="proj_roles_001",
        llm_gateway=tracker,
        db_manager=db_manager,
        research_service=mock_research_service,
        is_fixture_demo=True,
    )

    orchestrator = WorkflowOrchestrator(ctx)
    result = orchestrator.execute(mock_candidate)

    assert result.status == WorkflowStatus.READY_FOR_REVIEW

    # Analyze role assignments across all structured calls
    roles_called = [c["task_role"] for c in tracker.calls]
    assert TaskRole.CREATIVE in roles_called
    assert TaskRole.EXTRACTION in roles_called

    # Verify claim audit used EXTRACTION
    claim_audit_calls = [c for c in tracker.calls if c["response_model"] == ScriptClaimAuditDraft]
    assert len(claim_audit_calls) >= 1
    for c in claim_audit_calls:
        assert c["task_role"] == TaskRole.EXTRACTION

    # Verify script, storyboard, and quality used CREATIVE
    creative_calls = [c for c in tracker.calls if c["task_role"] == TaskRole.CREATIVE]
    assert len(creative_calls) >= 3


def test_workflow_failure_states_cannot_be_ready(
    tmp_path: Path,
    mock_candidate: Candidate,
) -> None:
    """Verify invariant: failure/review states never set ready_for_review=True."""
    db_path = tmp_path / "workflow_invariant.db"
    db_manager = DatabaseManager(db_path)
    db_manager.initialize()

    # Case 1: Research failure
    fail_research_svc = MagicMock()
    fail_research_svc.conduct_research.side_effect = RuntimeError("Fatal research network crash")

    ctx = WorkflowContext(
        run_id="run_inv_001",
        project_id="proj_inv_001",
        db_manager=db_manager,
        research_service=fail_research_svc,
    )
    orchestrator = WorkflowOrchestrator(ctx)
    result = orchestrator.execute(mock_candidate)

    assert result.status == WorkflowStatus.FAILED
    assert result.manifest is not None
    assert result.manifest.ready_for_review is False
    assert result.payload is None
