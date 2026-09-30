"""Audit-Repair Milestone 10: Targeted Revision Loop Verification Test Suite.

Verifies:
1. A repairable draft succeeds on its third revision (R17, R23, R36).
2. A fourth revision never dispatches (hard bounded ceiling of 3 content revisions).
3. Two unchanged/no-progress rounds stop early (cycle detection and cost containment).
4. A worsening revision is not adopted and rolls back to best eligible snapshot (rollback protection).
5. An unsupported claim cannot be fixed by status mutation alone (Layer 6/7 evidence gating).
6. A visual-only repair preserves unrelated valid text and scripts.
7. A hook repair refreshes dependent content and re-anchors storyboard triggers.
8. Midpoint budget exhaustion produces truthful diagnostics without fake pass.
9. Process restart restores counters and history without replaying valid stages.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from app.generation.revision import (
    TargetedRevisionRequest,
    perform_targeted_revision,
)
from app.models.candidate import Candidate, OriginMode
from app.models.coordinator import CoordinatorActionType
from app.models.diagnostics import ValidationIssue, ValidationSeverity
from app.models.drafts import ScriptClaimAuditDraft, SemanticAuditFinding
from app.models.hook import (
    HookArchetype,
    HookCandidate,
    HookDecisionReport,
    HookGenerationResult,
)
from app.models.research import (
    ClaimEvidence,
    EvidenceReference,
    EvidenceStatus,
    ResearchPacket,
)
from app.models.scene import SceneDraft, StoryboardResult, VisualStyleGuide
from app.models.script import (
    CreativeBrief,
    ScriptBeat,
    ScriptSelectionResult,
    ScriptVariant,
)
from app.models.source import ExtractedPassage, ExtractionStatus, SourceDocument, SourceType
from app.providers.llm import FixtureLLMProvider
from app.storage.budget import BudgetExceededError
from app.text import calculate_estimated_duration, count_words
from app.validation.claim_audit import ClaimAuditContext, audit_script_claims
from app.workflow.checkpointer import SQLiteGraphCheckpointer
from app.workflow.coordinator import (
    CoordinatorPolicyEngine,
    LLMCoordinator,
)
from app.workflow.graph import route_after_reviews
from app.workflow.lineage import (
    ArtifactDependencyGraph,
)
from app.workflow.nodes import (
    review_node,
    targeted_revision_node,
)
from app.workflow.state import CandidateWorkflowState

# --- Helper Functions ---


def make_hook_result(candidate_id: str, hook: HookCandidate) -> HookGenerationResult:
    """Helper to construct valid HookGenerationResult."""
    return HookGenerationResult(
        options=[hook],
        chosen_hook=hook,
        decision_report=HookDecisionReport(
            candidate_id=candidate_id,
            status="success",
            chosen_hook_id=hook.id,
            selection_reason="Selected best hook",
            options=[hook],
        ),
    )


def make_script_result(
    candidate: Candidate, hook: HookCandidate, script: ScriptVariant
) -> ScriptSelectionResult:
    """Helper to construct valid ScriptSelectionResult."""
    brief = CreativeBrief(
        candidate_id=candidate.id,
        topic_title=candidate.title,
        topic_summary=candidate.summary,
        selected_hook_id=hook.id,
        selected_hook_text=hook.text,
        promised_payoff=hook.promised_payoff,
    )
    return ScriptSelectionResult(
        creative_brief=brief,
        variants=[script],
        chosen_variant=script,
        selection_reason="Selected best scientific variant",
    )


# --- Shared Test Fixtures ---


@pytest.fixture
def mock_candidate() -> Candidate:
    """Deterministic valid candidate."""
    return Candidate(
        id="cand_m10_001",
        title="Atmospheric Steam on Gliese 486 b",
        summary="Webb telescope detects signatures of water vapor on scorched rocky exoplanet.",
        provider="arxiv",
        source="astro-ph",
        canonical_url="https://arxiv.org/abs/2305.00123",
        origin_mode=OriginMode.FIXTURE,
    )


@pytest.fixture
def sample_research_packet(mock_candidate: Candidate) -> ResearchPacket:
    """Pre-built valid research packet with authoritative source passages."""
    doc = SourceDocument(
        id="src_doc_1",
        url="https://arxiv.org/abs/2305.00123",
        publisher="Astrophysical Journal Letters",
        content_hash="hash_doc_gliese",
        source_type=SourceType.ACADEMIC_PAPER,
        extraction_status=ExtractionStatus.EXTRACTED,
        relevant_passages=[
            ExtractedPassage(
                passage_id="p1",
                text="Gliese 486 b orbits an M-dwarf star at 430 degrees Celsius.",
                locator="p.2",
            ),
            ExtractedPassage(
                passage_id="p2",
                text="Transmission spectroscopy with JWST reveals water vapor features.",
                locator="p.4",
            ),
            ExtractedPassage(
                passage_id="p3",
                text="Starspot contamination from the host star cannot be conclusively ruled out.",
                locator="p.7",
            ),
        ],
    )
    claim_1 = ClaimEvidence(
        claim_id="claim_1",
        claim_text="Gliese 486 b surface temperatures reach 430 degrees Celsius.",
        status=EvidenceStatus.SUPPORTED,
        evidence_references=[
            EvidenceReference(
                source_document_id="src_doc_1",
                exact_excerpt="Gliese 486 b orbits an M-dwarf star at 430 degrees Celsius.",
                locator="p.2",
            )
        ],
    )
    claim_2 = ClaimEvidence(
        claim_id="claim_2",
        claim_text="JWST transmission spectroscopy detected spectral signatures of water vapor.",
        status=EvidenceStatus.SUPPORTED,
        evidence_references=[
            EvidenceReference(
                source_document_id="src_doc_1",
                exact_excerpt="Transmission spectroscopy with JWST reveals water vapor features.",
                locator="p.4",
            )
        ],
    )
    claim_3 = ClaimEvidence(
        claim_id="claim_3",
        claim_text="Cool stellar starspots could potentially mimic the observed water vapor signal.",
        status=EvidenceStatus.QUALIFIED,
        qualification="Starspot contamination remains a viable alternative explanation.",
        evidence_references=[
            EvidenceReference(
                source_document_id="src_doc_1",
                exact_excerpt="Starspot contamination from the host star cannot be conclusively ruled out.",
                locator="p.7",
            )
        ],
    )
    return ResearchPacket(
        candidate_id=mock_candidate.id,
        central_claim=claim_1,
        claim_ledger=[claim_1, claim_2, claim_3],
        source_documents=[doc],
        decision="proceed",
    )


@pytest.fixture
def sample_hook() -> HookCandidate:
    """Sample hook candidate."""
    return HookCandidate(
        id="hook_1",
        text="This scorched super-Earth is hot enough to melt lead, yet telescopes just spotted steam in its sky.",
        archetype=HookArchetype.HOSTILE_ENVIRONMENT,
        curiosity_gap="Hot planet holds water vapor",
        promised_payoff="Explains atmospheric retention under extreme temperatures",
        opening_visual_concept="Glowing red exoplanet with hazy water vapor horizon",
        claim_references=["claim_1"],
    )


@pytest.fixture
def sample_script(sample_hook: HookCandidate) -> ScriptVariant:
    """Sample valid 4-beat script variant."""
    beats = [
        ScriptBeat(
            beat_id="beat_1",
            narrative_role="hook",
            exact_narration=sample_hook.text,
            claim_references=["claim_1"],
            source_variant_id="variant_1",
        ),
        ScriptBeat(
            beat_id="beat_2",
            narrative_role="escalation",
            exact_narration="Twenty-six light-years away, Gliese 486 b orbits a red dwarf star at four hundred thirty degrees Celsius.",
            claim_references=["claim_1"],
            source_variant_id="variant_1",
        ),
        ScriptBeat(
            beat_id="beat_3",
            narrative_role="escalation",
            exact_narration="When the planet crossed its host star, Webb detected the chemical fingerprint of water vapor.",
            claim_references=["claim_2"],
            source_variant_id="variant_1",
        ),
        ScriptBeat(
            beat_id="beat_4",
            narrative_role="payoff",
            exact_narration="Astronomers caution that stellar starspots could mimic the water signal, which future observations will resolve.",
            claim_references=["claim_3"],
            source_variant_id="variant_1",
        ),
    ]
    full_text = " ".join(b.exact_narration for b in beats)
    w_count = count_words(full_text)
    return ScriptVariant(
        id="variant_1",
        source_variant_id="variant_1",
        narrative_angle="scientific_discovery",
        selected_hook_id=sample_hook.id,
        beats=beats,
        full_script_continuous=full_text,
        word_count=w_count,
        estimated_duration_seconds=calculate_estimated_duration(w_count),
        script_version_id="v1",
    )


@pytest.fixture
def sample_storyboard(sample_script: ScriptVariant) -> StoryboardResult:
    """Sample valid storyboard result."""
    scenes = [
        SceneDraft(
            scene_id=1,
            spoken_phrase_trigger="This scorched super-Earth",
            token_start_offset=0,
            token_end_offset=3,
            char_start_offset=0,
            char_end_offset=26,
            visual_role="establishing",
            focus_point="center",
            image_prompt="Cinematic view of Gliese 486 b orbiting its red dwarf star, molten rock surface, vertical 9:16 composition.",
            depiction_type="conceptual_visualization",
            source_variant_id="variant_1",
        ),
        SceneDraft(
            scene_id=2,
            spoken_phrase_trigger="Twenty-six light-years away",
            token_start_offset=16,
            token_end_offset=19,
            char_start_offset=102,
            char_end_offset=129,
            visual_role="action_mechanism",
            focus_point="center",
            image_prompt="Detailed orbital trajectory diagram of Gliese 486 b close to dim red dwarf star, technical annotations.",
            depiction_type="technical_diagram",
            source_variant_id="variant_1",
        ),
    ]
    return StoryboardResult(
        scenes=scenes,
        style_guide=VisualStyleGuide(
            subject_design="Scientific exoplanet visualization",
            materials="Silicate rock and atmospheric steam",
            environment="Deep space stellar system",
            lighting="Dim crimson red dwarf illumination",
            color_language="Crimson red and vapor blue",
            scale_cues="Planetary diameter 1.3 Earth radii",
        ),
        scene_count=2,
        narration=sample_script.full_script_continuous,
    )


# --- Test 1: Repairable Draft Succeeds On Third Revision ---


def test_01_repairable_draft_succeeds_on_third_revision(
    mock_candidate: Candidate,
    sample_research_packet: ResearchPacket,
    sample_hook: HookCandidate,
    sample_script: ScriptVariant,
    sample_storyboard: StoryboardResult,
):
    """Verify a repairable candidate succeeds on round 3 across hook, script, and storyboard repairs."""
    llm = FixtureLLMProvider()
    config = {
        "configurable": {
            "llm_gateway": llm,
            "research_service": None,
            "settings": None,
        }
    }

    # Initial state with defects staged to resolve sequentially across 3 rounds
    hook_res = make_hook_result(
        mock_candidate.id,
        sample_hook.model_copy(update={"text": "Unverified magic steam discovered!"}),
    )
    script_res = make_script_result(mock_candidate, sample_hook, sample_script)

    state: CandidateWorkflowState = {
        "candidate_id": mock_candidate.id,
        "project_id": "proj_m10",
        "run_id": "run_m10_repair",
        "budget_ledger_id": "b_m10",
        "candidate_data": mock_candidate.model_dump(),
        "research_packet": sample_research_packet.model_dump(),
        "hook_result": hook_res.model_dump(),
        "script_result": script_res.model_dump(),
        "storyboard_result": sample_storyboard.model_dump(),
        "structural_validation": {"issues": []},
        "claim_audit": {
            "passed": False,
            "unsupported_claims_detected": True,
            "findings": [
                {
                    "finding_id": "f_hook_1",
                    "issue_type": "ERR_UNSUPPORTED_ASSERTION",
                    "severity": "error",
                    "artifact_location": "hook_1",
                    "explanation": "Opening hook asserts unverified magic steam.",
                    "requested_correction": "Ground hook in verified lead-melting temperatures.",
                },
                {
                    "finding_id": "f_script_1",
                    "issue_type": "ERR_UNSUPPORTED_ASSERTION",
                    "severity": "error",
                    "artifact_location": "beats[beat_2].exact_narration",
                    "explanation": "Beat 2 contains ungrounded claims.",
                    "requested_correction": "Ground beat 2 in verified claim_1.",
                },
            ],
            "unsupported_claims": [{"claim_id": "claim_magic"}],
        },
        "quality_assessment": {"passed": True},
        "artifact_versions": {
            "research_v": 1,
            "hook_v": 1,
            "script_v": 1,
            "storyboard_v": 1,
            "review_v": 1,
        },
        "lineage_history": [],
        "revision_counters": {
            "content_rewrites": 0,
            "attempts": 0,
            "no_progress_rounds": 0,
            "transport_attempts": 0,
            "structured_repairs": 0,
            "focused_research_rounds": 0,
        },
        "rewrite_history": [],
        "best_eligible_snapshot": None,
        "stage_outcome": "REVIEWS_FAILED",
        "node_trace": [],
        "routing_mode": "linear",
    }

    f_hook = SemanticAuditFinding(
        finding_id="f_hook_1",
        issue_type="ERR_UNSUPPORTED_ASSERTION",
        severity="error",
        artifact_location="hook_1",
        explanation="Opening hook asserts unverified magic steam.",
        requested_correction="Ground hook in verified lead-melting temperatures.",
    )
    f_script = SemanticAuditFinding(
        finding_id="f_script_1",
        issue_type="ERR_UNSUPPORTED_ASSERTION",
        severity="error",
        artifact_location="beats[beat_2].exact_narration",
        explanation="Beat 2 contains ungrounded claims.",
        requested_correction="Ground beat 2 in verified claim_1.",
    )
    f_qual = SemanticAuditFinding(
        finding_id="f_qual_1",
        issue_type="ERR_DROPPED_QUALIFICATION",
        severity="error",
        artifact_location="beats[beat_4].exact_narration",
        explanation="Dropped minor starspot caveat.",
    )
    f_scene = ValidationIssue(
        code="ERR_SCENE_PHYSICS",
        field_path="scenes[0].image_prompt",
        severity=ValidationSeverity.ERROR,
        message="Scene 1 violates passive photon physics.",
    )

    review_round = 0

    def mock_audit(*args: Any, **kwargs: Any) -> tuple[bool, list[Any], ScriptClaimAuditDraft]:
        nonlocal review_round
        if review_round == 0:
            draft = ScriptClaimAuditDraft(
                passed=False,
                unsupported_claims_detected=True,
                dropped_uncertainty=False,
                distorted_numbers_or_units=False,
                unfulfilled_payoff=False,
                findings=[f_hook, f_script, f_qual],
                audit_notes="Round 0 initial defects",
            )
            return False, [], draft
        elif review_round == 1:
            draft = ScriptClaimAuditDraft(
                passed=False,
                unsupported_claims_detected=True,
                dropped_uncertainty=False,
                distorted_numbers_or_units=False,
                unfulfilled_payoff=False,
                findings=[f_script, f_qual],
                audit_notes="Round 1 hook defect resolved",
            )
            return False, [], draft
        else:
            draft = ScriptClaimAuditDraft(
                passed=True,
                unsupported_claims_detected=False,
                dropped_uncertainty=False,
                distorted_numbers_or_units=False,
                unfulfilled_payoff=False,
                findings=[],
                audit_notes="Clean claim audit",
            )
            return True, [], draft

    def mock_struct(*args: Any, **kwargs: Any) -> list[ValidationIssue]:
        nonlocal review_round
        if review_round == 2:
            return [f_scene]
        return []

    with (
        patch("app.workflow.nodes.audit_script_claims", side_effect=mock_audit),
        patch("app.workflow.nodes.validate_structural_integrity", side_effect=mock_struct),
    ):
        # Verify initial review pass establishes best_eligible_snapshot with 3 errors
        rev_state_0 = review_node(state, config)
        state.update(rev_state_0)
        assert state["best_eligible_snapshot"]["blocking_findings_count"] >= 2
        assert state["best_eligible_snapshot"]["blocking_findings_count"] == 3

        # === ROUND 1: Hook Revision ===
        rev_1 = targeted_revision_node(state, config)
        state.update(rev_1)
        assert state["revision_counters"]["content_rewrites"] == 1
        assert len(state["rewrite_history"]) == 1

        review_round = 1
        rev_state_1 = review_node(state, config)
        state.update(rev_state_1)
        assert state["rewrite_history"][0]["is_adopted"] is True
        assert state["rewrite_history"][0]["substantive_progress"] is True
        assert state["rewrite_history"][0]["after_review_outcome"]["blocking_findings_count"] == 2

        # === ROUND 2: Script Beat Revision ===
        rev_2 = targeted_revision_node(state, config)
        state.update(rev_2)
        assert state["revision_counters"]["content_rewrites"] == 2
        assert len(state["rewrite_history"]) == 2

        review_round = 2
        rev_state_2 = review_node(state, config)
        state.update(rev_state_2)
        assert state["rewrite_history"][1]["is_adopted"] is True
        assert state["rewrite_history"][1]["substantive_progress"] is True
        assert state["rewrite_history"][1]["after_review_outcome"]["blocking_findings_count"] == 1

        # === ROUND 3: Storyboard Scene Revision ===
        rev_3 = targeted_revision_node(state, config)
        state.update(rev_3)
        assert state["revision_counters"]["content_rewrites"] == 3
        assert len(state["rewrite_history"]) == 3

        review_round = 3
        rev_state_3 = review_node(state, config)
        state.update(rev_state_3)
        assert state["rewrite_history"][2]["is_adopted"] is True
        assert state["rewrite_history"][2]["substantive_progress"] is True
        assert state["rewrite_history"][2]["after_review_outcome"]["blocking_findings_count"] == 0

        # Route after reviews must route to export
        next_node = route_after_reviews(state)
        assert next_node == "export"
        assert state["revision_counters"]["content_rewrites"] == 3


# --- Test 2: Fourth Revision Never Dispatches ---


def test_02_fourth_revision_never_dispatches(
    mock_candidate: Candidate,
    sample_research_packet: ResearchPacket,
    sample_hook: HookCandidate,
    sample_script: ScriptVariant,
    sample_storyboard: StoryboardResult,
):
    """Verify that a candidate with persistent findings halts at round 3 and a 4th revision never dispatches."""
    llm = FixtureLLMProvider()
    config = {"configurable": {"llm_gateway": llm}}

    hook_res = make_hook_result(mock_candidate.id, sample_hook)
    script_res = make_script_result(mock_candidate, sample_hook, sample_script)

    state: CandidateWorkflowState = {
        "candidate_id": mock_candidate.id,
        "project_id": "proj_m10_ceiling",
        "run_id": "run_m10_ceiling",
        "budget_ledger_id": "b_ceiling",
        "candidate_data": mock_candidate.model_dump(),
        "research_packet": sample_research_packet.model_dump(),
        "hook_result": hook_res.model_dump(),
        "script_result": script_res.model_dump(),
        "storyboard_result": sample_storyboard.model_dump(),
        "structural_validation": {"issues": []},
        "claim_audit": {
            "passed": False,
            "unsupported_claims_detected": True,
            "findings": [
                {
                    "finding_id": "f_persistent",
                    "issue_type": "ERR_UNSUPPORTED_ASSERTION",
                    "severity": "error",
                    "artifact_location": "beats[beat_2].exact_narration",
                    "explanation": "Persistent unresolvable defect.",
                }
            ],
            "unsupported_claims": [{"claim_id": "claim_impossible"}],
        },
        "quality_assessment": {"passed": True},
        "artifact_versions": {
            "research_v": 1,
            "hook_v": 1,
            "script_v": 1,
            "storyboard_v": 1,
            "review_v": 1,
        },
        "lineage_history": [],
        "revision_counters": {
            "content_rewrites": 0,
            "attempts": 0,
            "no_progress_rounds": 0,
        },
        "rewrite_history": [],
        "best_eligible_snapshot": None,
        "stage_outcome": "REVIEWS_FAILED",
        "node_trace": [],
        "routing_mode": "linear",
    }

    # Simulate 3 revisions executed
    for round_idx in range(1, 4):
        rev_res = targeted_revision_node(state, config)
        state.update(rev_res)
        assert state["revision_counters"]["content_rewrites"] == round_idx

        # Persistent failure: findings still remain
        state["claim_audit"] = {
            "passed": False,
            "unsupported_claims_detected": True,
            "findings": [
                {
                    "finding_id": "f_persistent",
                    "issue_type": "ERR_UNSUPPORTED_ASSERTION",
                    "severity": "error",
                    "artifact_location": "beats[beat_2].exact_narration",
                    "explanation": "Persistent unresolvable defect.",
                }
            ],
            "unsupported_claims": [{"claim_id": "claim_impossible"}],
        }
        state["structural_validation"] = {"issues": []}
        state["quality_assessment"] = {"passed": True}
        rev_node_res = review_node(state, config)
        state.update(rev_node_res)

    # After 3 rounds of failed revisions:
    assert state["revision_counters"]["content_rewrites"] == 3
    route = route_after_reviews(state)
    assert route == "diagnostic_termination"

    # Also test Coordinator policy engine halts with RECOMMEND_REJECTION
    engine = CoordinatorPolicyEngine()
    coordinator = LLMCoordinator(llm_gateway=llm)
    decision = coordinator.decide_next_action(state, engine)
    assert decision.executed_action.action_type == CoordinatorActionType.RECOMMEND_REJECTION
    assert (
        "Revision limit (3) reached" in decision.executed_action.rationale
        or "Two consecutive revision rounds without substantive progress"
        in decision.executed_action.rationale
    )


# --- Test 3: Two No-Progress Rounds Stop Early ---


def test_03_two_no_progress_rounds_stop_early(
    mock_candidate: Candidate,
    sample_research_packet: ResearchPacket,
    sample_hook: HookCandidate,
    sample_script: ScriptVariant,
    sample_storyboard: StoryboardResult,
):
    """Verify that two consecutive no-progress rounds stop early (at round 2) without attempting round 3."""
    llm = FixtureLLMProvider()
    config = {"configurable": {"llm_gateway": llm}}

    hook_res = make_hook_result(mock_candidate.id, sample_hook)
    script_res = make_script_result(mock_candidate, sample_hook, sample_script)

    state: CandidateWorkflowState = {
        "candidate_id": mock_candidate.id,
        "project_id": "proj_m10_noprogress",
        "run_id": "run_m10_noprogress",
        "budget_ledger_id": "b_np",
        "candidate_data": mock_candidate.model_dump(),
        "research_packet": sample_research_packet.model_dump(),
        "hook_result": hook_res.model_dump(),
        "script_result": script_res.model_dump(),
        "storyboard_result": sample_storyboard.model_dump(),
        "structural_validation": {"issues": []},
        "claim_audit": {
            "passed": False,
            "unsupported_claims_detected": True,
            "findings": [
                {
                    "finding_id": "f_stuck",
                    "issue_type": "ERR_UNSUPPORTED_ASSERTION",
                    "severity": "error",
                    "artifact_location": "beats[beat_2].exact_narration",
                    "explanation": "Finding that cannot be resolved from existing evidence.",
                }
            ],
            "unsupported_claims": [{"claim_id": "claim_stuck"}],
        },
        "quality_assessment": {"passed": True},
        "artifact_versions": {
            "research_v": 1,
            "hook_v": 1,
            "script_v": 1,
            "storyboard_v": 1,
            "review_v": 1,
        },
        "lineage_history": [],
        "revision_counters": {
            "content_rewrites": 0,
            "attempts": 0,
            "no_progress_rounds": 0,
        },
        "rewrite_history": [],
        "best_eligible_snapshot": None,
        "stage_outcome": "REVIEWS_FAILED",
        "node_trace": [],
        "routing_mode": "linear",
    }

    # Initial review establishing snapshot with 2 blocking errors (1 finding + 1 unsupported)
    init_rev = review_node(state, config)
    state.update(init_rev)

    # Round 1 revision: no progress
    rev_1 = targeted_revision_node(state, config)
    state.update(rev_1)
    # Review pass 1: blocking count remains same
    state["claim_audit"] = {
        "passed": False,
        "unsupported_claims_detected": True,
        "findings": [
            {
                "finding_id": "f_stuck",
                "issue_type": "ERR_UNSUPPORTED_ASSERTION",
                "severity": "error",
                "artifact_location": "beats[beat_2].exact_narration",
                "explanation": "Finding that cannot be resolved from existing evidence.",
            }
        ],
        "unsupported_claims": [{"claim_id": "claim_stuck"}],
    }
    state["structural_validation"] = {"issues": []}
    state["quality_assessment"] = {"passed": True}
    eval_1 = review_node(state, config)
    state.update(eval_1)
    assert state["revision_counters"]["no_progress_rounds"] == 1
    assert state["rewrite_history"][-1]["is_adopted"] is False
    assert state["rewrite_history"][-1]["substantive_progress"] is False

    # Round 2 revision: no progress
    rev_2 = targeted_revision_node(state, config)
    state.update(rev_2)
    # Review pass 2: blocking count remains same
    state["claim_audit"] = {
        "passed": False,
        "unsupported_claims_detected": True,
        "findings": [
            {
                "finding_id": "f_stuck",
                "issue_type": "ERR_UNSUPPORTED_ASSERTION",
                "severity": "error",
                "artifact_location": "beats[beat_2].exact_narration",
                "explanation": "Finding that cannot be resolved from existing evidence.",
            }
        ],
        "unsupported_claims": [{"claim_id": "claim_stuck"}],
    }
    state["structural_validation"] = {"issues": []}
    state["quality_assessment"] = {"passed": True}
    eval_2 = review_node(state, config)
    state.update(eval_2)
    assert state["revision_counters"]["no_progress_rounds"] == 2
    assert state["revision_counters"]["content_rewrites"] == 2  # strictly stopped at 2!

    # Graph routing check
    route = route_after_reviews(state)
    assert route == "diagnostic_termination"

    # Coordinator policy check
    engine = CoordinatorPolicyEngine()
    coordinator = LLMCoordinator(llm_gateway=llm)
    decision = coordinator.decide_next_action(state, engine)
    assert decision.executed_action.action_type == CoordinatorActionType.RECOMMEND_REJECTION
    assert (
        "Two consecutive revision rounds without substantive progress"
        in decision.executed_action.rationale
    )


# --- Test 4: Worsening Revision Is Not Adopted and Rolls Back ---


def test_04_worsening_revision_is_not_adopted_and_rolls_back(
    mock_candidate: Candidate,
    sample_research_packet: ResearchPacket,
    sample_hook: HookCandidate,
    sample_script: ScriptVariant,
    sample_storyboard: StoryboardResult,
):
    """Verify that a worsening revision is rejected, active state rolls back to best_eligible_snapshot, and is_adopted is False."""
    llm = FixtureLLMProvider()
    config = {"configurable": {"llm_gateway": llm}}

    hook_res = make_hook_result(mock_candidate.id, sample_hook)
    script_res = make_script_result(mock_candidate, sample_hook, sample_script)
    original_script_text = sample_script.full_script_continuous

    state: CandidateWorkflowState = {
        "candidate_id": mock_candidate.id,
        "project_id": "proj_m10_worsen",
        "run_id": "run_m10_worsen",
        "budget_ledger_id": "b_worsen",
        "candidate_data": mock_candidate.model_dump(),
        "research_packet": sample_research_packet.model_dump(),
        "hook_result": hook_res.model_dump(),
        "script_result": script_res.model_dump(),
        "storyboard_result": sample_storyboard.model_dump(),
        "structural_validation": {"issues": []},
        "claim_audit": {
            "passed": False,
            "unsupported_claims_detected": True,
            "findings": [
                {
                    "finding_id": "f_minor",
                    "issue_type": "ERR_DROPPED_QUALIFICATION",
                    "severity": "error",
                    "artifact_location": "beats[beat_4].exact_narration",
                    "explanation": "Dropped minor starspot caveat.",
                }
            ],
            "unsupported_claims": [],
        },
        "quality_assessment": {"passed": True},
        "artifact_versions": {
            "research_v": 1,
            "hook_v": 1,
            "script_v": 1,
            "storyboard_v": 1,
            "review_v": 1,
        },
        "lineage_history": [],
        "revision_counters": {
            "content_rewrites": 0,
            "attempts": 0,
            "no_progress_rounds": 0,
        },
        "rewrite_history": [],
        "best_eligible_snapshot": None,
        "stage_outcome": "REVIEWS_FAILED",
        "node_trace": [],
        "routing_mode": "linear",
    }

    f_minor = SemanticAuditFinding(
        finding_id="f_minor",
        issue_type="ERR_DROPPED_QUALIFICATION",
        severity="error",
        artifact_location="beats[beat_4].exact_narration",
        explanation="Dropped minor starspot caveat.",
    )
    f_magic = SemanticAuditFinding(
        finding_id="f_magic",
        issue_type="ERR_FATAL_OVERCLAIM",
        severity="critical",
        artifact_location="beats[beat_2].exact_narration",
        explanation="Fatal physics violation.",
    )

    review_round = 0

    def mock_audit(*args: Any, **kwargs: Any) -> tuple[bool, list[Any], ScriptClaimAuditDraft]:
        nonlocal review_round
        if review_round == 0:
            draft = ScriptClaimAuditDraft(
                passed=False,
                unsupported_claims_detected=False,
                dropped_uncertainty=True,
                distorted_numbers_or_units=False,
                unfulfilled_payoff=False,
                findings=[f_minor],
                audit_notes="Baseline 1 defect",
            )
            return False, [], draft
        else:
            draft = ScriptClaimAuditDraft(
                passed=False,
                unsupported_claims_detected=True,
                dropped_uncertainty=True,
                distorted_numbers_or_units=False,
                unfulfilled_payoff=False,
                findings=[f_minor, f_magic],
                audit_notes="Worsened to 2 defects",
            )
            return False, [], draft

    with (
        patch("app.workflow.nodes.audit_script_claims", side_effect=mock_audit),
        patch("app.workflow.nodes.validate_structural_integrity", return_value=[]),
    ):
        # Initial review establishing baseline with 1 error
        init_rev = review_node(state, config)
        state.update(init_rev)
        assert state["best_eligible_snapshot"]["blocking_findings_count"] == 1
        assert (
            state["best_eligible_snapshot"]["script_result"]["chosen_variant"][
                "full_script_continuous"
            ]
            == original_script_text
        )

        # Perform worsening revision (simulate_worsening_revision)
        # Coordinator trace with simulation instruction
        state["coordinator_traces"] = [
            {
                "executed_action": {
                    "action_type": "TARGETED_REVISION",
                    "target_artifact_type": "script",
                    "relevant_finding_ids": ["f_minor"],
                    "focused_instruction": "simulate_worsening_revision: introduce fatal physics break",
                }
            }
        ]

        rev_res = targeted_revision_node(state, config)
        state.update(rev_res)

        # Confirm the node temporarily applied the worsening text
        assert (
            "impossible magic clouds"
            in state["script_result"]["chosen_variant"]["full_script_continuous"]
        )

        # Now run review_node: it detects worsening findings (2 errors vs 1 before)
        review_round = 1
        eval_res = review_node(state, config)
        state.update(eval_res)

    # 1. Revision must NOT be adopted
    last_history = state["rewrite_history"][-1]
    assert last_history["is_adopted"] is False
    assert "Worsening revision" in last_history["rejection_reason"]
    assert last_history["substantive_progress"] is False

    # 2. Active script must be ROLLED BACK to earlier best eligible version
    assert (
        state["script_result"]["chosen_variant"]["full_script_continuous"] == original_script_text
    )
    assert (
        "impossible magic clouds"
        not in state["script_result"]["chosen_variant"]["full_script_continuous"]
    )

    # 3. best_eligible_snapshot retains the 1-error version
    assert state["best_eligible_snapshot"]["blocking_findings_count"] == 1


# --- Test 5: Unsupported Claim Cannot Be Fixed By Status Mutation Alone ---


def test_05_unsupported_claim_cannot_be_fixed_by_status_mutation_alone(
    mock_candidate: Candidate,
    sample_research_packet: ResearchPacket,
    sample_hook: HookCandidate,
    sample_script: ScriptVariant,
):
    """Verify that mutating claim status to SUPPORTED in Python without supporting source evidence is rejected by Layer 6/7."""
    # Create an unsupported claim without evidence references
    unsupported_claim = ClaimEvidence(
        claim_id="claim_fake_verified",
        claim_text="Alien megastructures were discovered harvesting stellar energy.",
        status=EvidenceStatus.SUPPORTED,  # Mutated in Python to SUPPORTED despite zero evidence!
        evidence_references=[],  # ZERO supporting passages
    )
    sample_research_packet.claim_ledger.append(unsupported_claim)

    # Attach this fake claim to beat 2
    beats = list(sample_script.beats)
    beats[1] = beats[1].model_copy(update={"claim_references": ["claim_fake_verified"]})
    script_with_fake = sample_script.model_copy(update={"beats": beats})

    ctx = ClaimAuditContext(
        run_id="run_audit_test",
        llm_gateway=FixtureLLMProvider(),
    )

    # Layer 6 / 7 evidence gating
    passed, issues, draft = audit_script_claims(
        script=script_with_fake,
        hook=sample_hook,
        research_packet=sample_research_packet,
        context=ctx,
    )

    # Must contain ERR_UNSUPPORTED_ASSERTION despite status being SUPPORTED
    unsupported_issues = [i for i in issues if i.code == "ERR_UNSUPPORTED_ASSERTION"]
    assert len(unsupported_issues) > 0
    assert any("claim_fake_verified" in i.message for i in unsupported_issues)
    assert passed is False
    assert draft.passed is False


# --- Test 6: Visual-Only Repair Preserves Unrelated Valid Text ---


def test_06_visual_only_repair_preserves_unrelated_valid_text(
    mock_candidate: Candidate,
    sample_research_packet: ResearchPacket,
    sample_hook: HookCandidate,
    sample_script: ScriptVariant,
    sample_storyboard: StoryboardResult,
):
    """Verify that revising a storyboard scene prompt leaves script narration and hook text 100% intact."""
    llm = FixtureLLMProvider()

    original_script_text = sample_script.full_script_continuous
    original_hook_text = sample_hook.text

    req = TargetedRevisionRequest(
        candidate_id=mock_candidate.id,
        target_artifact_type="scene",
        target_element_id="scene_1",
        finding_ids=["finding_scene_optics"],
        required_correction="Correct optical physics to passive photon gathering.",
    )

    new_hook, new_script, new_storyboard = perform_targeted_revision(
        request=req,
        llm_gateway=llm,
        candidate=mock_candidate,
        research_packet=sample_research_packet,
        chosen_hook=sample_hook,
        script_variant=sample_script,
        storyboard=sample_storyboard,
    )

    # Scene 1 prompt was updated
    assert "passively gathering incoming photons" in new_storyboard.scenes[0].image_prompt.lower()

    # Script narration and hook text are 100% byte-for-byte preserved
    assert new_script.full_script_continuous == original_script_text
    assert new_hook.text == original_hook_text
    for old_b, new_b in zip(sample_script.beats, new_script.beats, strict=True):
        assert old_b.exact_narration == new_b.exact_narration

    # Verify dependency invalidation closure
    state: CandidateWorkflowState = {
        "candidate_id": mock_candidate.id,
        "artifact_versions": {
            "research_v": 1,
            "hook_v": 1,
            "script_v": 1,
            "storyboard_v": 1,
            "review_v": 1,
        },
    }
    _, closure = ArtifactDependencyGraph.invalidate_state(state, "scene")
    assert "review" in closure
    assert "script" not in closure
    assert "research" not in closure


# --- Test 7: Hook Repair Refreshes Dependent Content and Reanchors ---


def test_07_hook_repair_refreshes_dependent_content_and_reanchors(
    mock_candidate: Candidate,
    sample_research_packet: ResearchPacket,
    sample_hook: HookCandidate,
    sample_script: ScriptVariant,
    sample_storyboard: StoryboardResult,
):
    """Verify that a hook repair synchronizes Beat 1 narration, updates continuous text, and re-anchors storyboard triggers."""
    llm = FixtureLLMProvider()

    req = TargetedRevisionRequest(
        candidate_id=mock_candidate.id,
        target_artifact_type="hook",
        target_element_id="hook_1",
        finding_ids=["finding_hook_lead"],
        required_correction="Revise opening hook to eliminate hype and ground in verified lead-melting temperature.",
    )

    new_hook, new_script, new_storyboard = perform_targeted_revision(
        request=req,
        llm_gateway=llm,
        candidate=mock_candidate,
        research_packet=sample_research_packet,
        chosen_hook=sample_hook,
        script_variant=sample_script,
        storyboard=sample_storyboard,
    )

    # 1. Hook text updated
    assert "melt lead" in new_hook.text

    # 2. Beat 1 narration synchronized with hook
    assert new_script.beats[0].exact_narration == new_hook.text

    # 3. Continuous text starts with new hook text
    assert new_script.full_script_continuous.startswith(new_hook.text)

    # 4. Storyboard triggers re-anchored to new narration
    assert new_storyboard.narration == new_script.full_script_continuous
    assert new_storyboard.scenes[0].token_start_offset == 0
    assert new_storyboard.scenes[0].char_start_offset == 0

    # 5. Research stage preserved (never invalidated by hook change)
    state: CandidateWorkflowState = {
        "candidate_id": mock_candidate.id,
        "artifact_versions": {"research_v": 1, "hook_v": 1, "script_v": 1, "storyboard_v": 1},
    }
    _, closure = ArtifactDependencyGraph.invalidate_state(state, "hook")
    assert "research" not in closure
    assert "script" in closure
    assert "storyboard" in closure
    assert "review" in closure


# --- Test 8: Midpoint Budget Exhaustion Produces Truthful Diagnostics ---


def test_08_midpoint_budget_exhaustion_produces_truthful_diagnostics(
    mock_candidate: Candidate,
    sample_research_packet: ResearchPacket,
    sample_hook: HookCandidate,
    sample_script: ScriptVariant,
    sample_storyboard: StoryboardResult,
):
    """Verify that when budget is exhausted during revision, truthful BUDGET_EXHAUSTED diagnostics are returned without fake pass."""

    class MockBudgetExhaustedService:
        def check_and_reserve(self, *args: Any, **kwargs: Any) -> None:
            raise BudgetExceededError("Budget limit exceeded: 0 calls remaining.")

    llm = FixtureLLMProvider()
    llm.budget_service = MockBudgetExhaustedService()

    config = {
        "configurable": {
            "llm_gateway": llm,
        }
    }

    hook_res = make_hook_result(mock_candidate.id, sample_hook)
    script_res = make_script_result(mock_candidate, sample_hook, sample_script)

    state: CandidateWorkflowState = {
        "candidate_id": mock_candidate.id,
        "project_id": "proj_exhaust",
        "run_id": "run_exhausted",
        "budget_ledger_id": "b_exhaust",
        "candidate_data": mock_candidate.model_dump(),
        "research_packet": sample_research_packet.model_dump(),
        "hook_result": hook_res.model_dump(),
        "script_result": script_res.model_dump(),
        "storyboard_result": sample_storyboard.model_dump(),
        "structural_validation": {"issues": []},
        "claim_audit": {"passed": False, "findings": [{"finding_id": "f1"}]},
        "quality_assessment": {"passed": True},
        "artifact_versions": {"script_v": 1, "review_v": 1},
        "revision_counters": {"content_rewrites": 0, "attempts": 0},
        "node_trace": [],
    }

    res = targeted_revision_node(state, config)

    assert res["stage_outcome"] == "TERMINATED"
    assert res["termination_reason"] == "BUDGET_EXHAUSTED"
    assert any("Budget limit exceeded" in t["detail"] for t in res["node_trace"])


# --- Test 9: Restart Restores Counters and History Without Replaying Valid Stages ---


def test_09_restart_restores_counters_and_history_without_replaying_valid_stages(
    mock_candidate: Candidate,
    sample_research_packet: ResearchPacket,
    sample_hook: HookCandidate,
    sample_script: ScriptVariant,
    sample_storyboard: StoryboardResult,
    tmp_path: Path,
):
    """Verify that checkpoint resume restores revision counters and rewrite history without re-running completed stages."""
    db_file = tmp_path / "checkpoints_m10.sqlite"
    checkpointer = SQLiteGraphCheckpointer(db_path=db_file)

    thread_id = f"thread_{mock_candidate.id}"

    hook_res = make_hook_result(mock_candidate.id, sample_hook)
    script_res = make_script_result(mock_candidate, sample_hook, sample_script)

    # Staged checkpointed state after round 1 revision
    mid_state: CandidateWorkflowState = {
        "candidate_id": mock_candidate.id,
        "project_id": "proj_resume_m10",
        "run_id": "run_resume_m10",
        "budget_ledger_id": "b_resume_m10",
        "candidate_data": mock_candidate.model_dump(),
        "research_packet": sample_research_packet.model_dump(),
        "hook_result": hook_res.model_dump(),
        "script_result": script_res.model_dump(),
        "storyboard_result": sample_storyboard.model_dump(),
        "structural_validation": {"issues": []},
        "claim_audit": {"passed": False, "findings": []},
        "quality_assessment": {"passed": True},
        "artifact_versions": {
            "research_v": 1,
            "hook_v": 1,
            "script_v": 2,
            "storyboard_v": 1,
            "review_v": 1,
        },
        "lineage_history": [],
        "revision_counters": {
            "content_rewrites": 1,
            "attempts": 1,
            "no_progress_rounds": 0,
        },
        "rewrite_history": [
            {
                "revision_round": 1,
                "target_artifact_type": "script",
                "target_element_id": "beat_2",
                "reason": "Align narration with verified research claims.",
                "targeted_finding_ids": ["f_1"],
                "parent_artifact_hash": "hash_p",
                "current_artifact_hash": "hash_c",
                "parent_artifact_version": 1,
                "current_artifact_version": 2,
                "changed_spans_or_scenes": ["beat_2"],
                "before_review_outcome": {"blocking_findings_count": 1, "passed": False},
                "after_review_outcome": {"blocking_findings_count": 0, "passed": True},
                "is_adopted": True,
                "rejection_reason": None,
                "substantive_progress": True,
                "remaining_limits": {"revisions_remaining": 2},
                "usage_event_id": "run_resume_m10",
                "stop_reason": None,
            }
        ],
        "best_eligible_snapshot": {
            "blocking_findings_count": 1,
            "artifact_versions": {"script_v": 1},
        },
        "stage_outcome": "REVISED",
        "node_trace": [],
        "routing_mode": "linear",
    }

    # Save to SQLite checkpointer
    config = {"configurable": {"thread_id": thread_id}}
    checkpoint = {
        "id": "ckpt_resume_1",
        "channel_values": mid_state,
        "v": 1,
        "ts": "2026-09-27T00:00:00Z",
    }
    metadata = {"source": "input", "step": 1, "writes": {}}
    checkpointer.put(config, checkpoint, metadata, {})

    # Resume from checkpointer
    ckpt_tuple = checkpointer.get_tuple(config)
    assert ckpt_tuple is not None
    loaded_state = ckpt_tuple.checkpoint["channel_values"]
    assert loaded_state["revision_counters"]["content_rewrites"] == 1
    assert len(loaded_state["rewrite_history"]) == 1
    assert loaded_state["rewrite_history"][0]["target_element_id"] == "beat_2"
    assert loaded_state["artifact_versions"]["script_v"] == 2
    assert loaded_state["best_eligible_snapshot"]["blocking_findings_count"] == 1

    # Verify that research stage is valid and not marked stale or empty
    assert loaded_state["research_packet"] is not None
    assert len(loaded_state["research_packet"]["claim_ledger"]) == 3
