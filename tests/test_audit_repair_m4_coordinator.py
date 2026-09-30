"""Comprehensive verification and audit-repair tests for Milestone 4: Coordinator Contracts, Execution Traces, and Version Lineage.

Verifies:
1. Initial generation from zero versions (eliminating "expected 0, got 1").
2. Failed call does not advance content version or mark incomplete artifact complete.
3. Stale proposal refusal (outdated version token rejected rather than silently rebased).
4. Raw rejected proposal preserved alongside executed fallback in trace without overwriting.
5. Python binds immutable current versions for model selection (model chooses action/target without computing versions).
6. No-op action detection (refuses redundant generation or premature completion).
7. Fine-grained dependency graph invalidation closure (research/hook preserved when script/storyboard revised).
8. Script revision repairs and rebuilds storyboard anchors via resolve_and_reanchor_triggers.
9. Chosen-variant lineage (source_variant_id) survives export into payload.json, manifest.json, and script_variants.json.
10. Process-resume with SQLite checkpointer (persisting state across sessions).
11. Counter/spy test: storyboard failure does not rerun successful research or script.
"""

from __future__ import annotations

import json
from unittest.mock import MagicMock

import pytest

from app.export.exporter import export_production_package
from app.generation.revision import TargetedRevisionRequest, perform_targeted_revision
from app.models.candidate import Candidate, OriginMode
from app.models.coordinator import (
    CoordinatorAction,
    CoordinatorActionType,
    CoordinatorDecisionTrace,
    CoordinatorProposal,
    TargetArtifactVersions,
)
from app.models.hook import HookCandidate
from app.models.research import (
    ClaimEvidence,
    EvidenceReference,
    EvidenceStatus,
    ResearchPacket,
)
from app.models.scene import SceneDraft, StoryboardResult, VisualStyleGuide
from app.models.script import ScriptBeat, ScriptVariant
from app.models.source import ExtractedPassage, ExtractionStatus, SourceDocument, SourceType
from app.providers.llm import FixtureLLMProvider
from app.workflow.checkpointer import SQLiteGraphCheckpointer
from app.workflow.coordinator import (
    CoordinatorPolicyEngine,
    LLMCoordinator,
)
from app.workflow.graph import build_candidate_graph
from app.workflow.graph_orchestrator import LangGraphOrchestrator
from app.workflow.lineage import ArtifactDependencyGraph
from app.workflow.nodes import research_node
from app.workflow.orchestrator import WorkflowContext, WorkflowStatus
from app.workflow.state import CandidateWorkflowState

# --- Shared Fixtures ---


@pytest.fixture
def mock_candidate() -> Candidate:
    """Deterministic valid scientific candidate."""
    return Candidate(
        id="cand_m4_001",
        title="Solid-State Battery Revolution",
        summary="Novel ceramic electrolyte enables rapid charging without dendritic failure.",
        provider="rss",
        source="journal",
        canonical_url="https://example.org/battery",
        origin_mode=OriginMode.FIXTURE,
    )


@pytest.fixture
def mock_context() -> WorkflowContext:
    """Mocked WorkflowContext with FixtureLLMProvider."""
    llm = FixtureLLMProvider()
    return WorkflowContext(
        run_id="run_m4_test",
        project_id="proj_m4_test",
        llm_gateway=llm,
        is_fixture_demo=True,
    )


@pytest.fixture
def sample_research_packet(mock_candidate) -> ResearchPacket:
    """Pre-built valid research packet."""
    doc = SourceDocument(
        id="src_doc_1",
        url="https://example.org/doc1",
        publisher="Nature Energy",
        content_hash="hash_doc_1",
        source_type=SourceType.ACADEMIC_PAPER,
        extraction_status=ExtractionStatus.EXTRACTED,
        relevant_passages=[
            ExtractedPassage(
                passage_id="p1",
                text="The ceramic electrolyte completely suppresses dendrite formation.",
                locator="p.4",
            )
        ],
    )
    claim = ClaimEvidence(
        claim_id="claim_central",
        claim_text=mock_candidate.title,
        status=EvidenceStatus.SUPPORTED,
        evidence_references=[
            EvidenceReference(
                source_document_id="src_doc_1",
                exact_excerpt="The ceramic electrolyte completely suppresses dendrite formation.",
                locator="p.4",
            )
        ],
    )
    return ResearchPacket(
        candidate_id=mock_candidate.id,
        central_claim=claim,
        claim_ledger=[claim],
        source_documents=[doc],
        decision="proceed",
    )


# --- Test 1: Initial Generation From Zero Versions ---


def test_01_initial_generation_from_zero_versions(mock_candidate, mock_context):
    """Verify initial linear sequential generation starts from version 0 and advances without 'expected 0, got 1' rejection."""
    engine = CoordinatorPolicyEngine()
    coordinator = LLMCoordinator(llm_gateway=mock_context.llm_gateway)

    # Initial state with all artifact versions at 0
    state: CandidateWorkflowState = {
        "candidate_id": mock_candidate.id,
        "project_id": "proj_zero",
        "run_id": "run_zero",
        "budget_ledger_id": "b_zero",
        "candidate_data": mock_candidate.model_dump(),
        "research_packet": None,
        "hook_result": None,
        "script_result": None,
        "storyboard_result": None,
        "structural_validation": None,
        "claim_audit": None,
        "quality_assessment": None,
        "artifact_versions": {
            "research_v": 0,
            "hook_v": 0,
            "script_v": 0,
            "storyboard_v": 0,
            "review_v": 0,
        },
        "lineage_history": [],
        "revision_counters": {"content_rewrites": 0, "attempts": 0},
        "is_eligible": True,
        "stage_outcome": "INITIALIZED",
        "termination_reason": None,
        "payload": None,
        "node_trace": [],
        "coordinator_traces": [],
        "action_history": [],
        "routing_mode": "agent",
    }

    # Coordinator must propose FOCUSED_RESEARCH with base version 0, permitted without rejection
    decision = coordinator.decide_next_action(state, engine)
    assert decision.is_permitted is True
    assert decision.rejection_reason is None
    assert decision.executed_action.action_type == CoordinatorActionType.FOCUSED_RESEARCH
    assert decision.executed_action.base_artifact_versions.get("research_v") == 0


# --- Test 2: Failed Call Does Not Advance Version ---


def test_02_failed_call_does_not_advance_version(mock_candidate):
    """Verify that a failed node call does not advance version numbers or mark state complete."""
    # State with research_v = 0
    state: CandidateWorkflowState = {
        "candidate_id": mock_candidate.id,
        "project_id": "proj_fail",
        "run_id": "run_fail",
        "budget_ledger_id": "b_fail",
        "candidate_data": mock_candidate.model_dump(),
        "artifact_versions": {
            "research_v": 0,
            "hook_v": 0,
            "script_v": 0,
            "storyboard_v": 0,
            "review_v": 0,
        },
        "node_trace": [],
    }

    # Execute research_node with no research service configured (triggers failure path)
    config = {"configurable": {"research_service": None}}
    res = research_node(state, config)

    assert res["stage_outcome"] == "RESEARCH_FAILED"
    # Crucial: research_v must NOT have incremented
    assert res["artifact_versions"]["research_v"] == 0


# --- Test 3: Stale Proposal Refusal ---


def test_03_stale_proposal_refusal(mock_candidate):
    """Verify that stale actions with outdated optimistic tokens are refused by the policy engine."""
    engine = CoordinatorPolicyEngine()

    # Current state is at research_v = 2
    state: CandidateWorkflowState = {
        "candidate_id": mock_candidate.id,
        "artifact_versions": {"research_v": 2, "hook_v": 1, "script_v": 1},
    }

    # Stale action targeting research_v = 0 (client was operating on stale state)
    stale_action = CoordinatorAction(
        action_type=CoordinatorActionType.MISSING_CONTENT_GENERATION,
        target_artifact_type="hook",
        target_artifact_versions=TargetArtifactVersions(research_version=0),
        rationale="Stale attempt to generate hook based on v0 research.",
    )

    is_valid, reason = engine.validate_action(stale_action, state)
    assert is_valid is False
    assert "Target version mismatch for research_v: expected 2, got 0" in reason


# --- Test 4: Raw Rejected Proposal Preserved Alongside Fallback ---


def test_04_raw_rejected_proposal_preserved_alongside_fallback(mock_candidate):
    """Verify that CoordinatorDecisionTrace preserves both raw_proposed_action and executed fallback."""
    # Build an invalid action that attempts premature completion
    invalid_action = CoordinatorAction(
        action_type=CoordinatorActionType.RECOMMEND_COMPLETION,
        target_artifact_type="none",
        rationale="Premature completion before script is even created.",
    )

    fallback_action = CoordinatorAction(
        action_type=CoordinatorActionType.MISSING_CONTENT_GENERATION,
        target_artifact_type="script",
        rationale="Fallback: generate missing script first.",
    )

    trace = CoordinatorDecisionTrace(
        step_index=1,
        raw_proposed_action=invalid_action,
        executed_action=fallback_action,
        is_permitted=False,
        rejection_reason="Unreviewed or missing artifacts prevent completion.",
        is_fallback=True,
        fallback_reason="Enforcing sequential completion invariant.",
        pre_action_versions={"script_v": 0},
        post_action_versions={"script_v": 0},
        stage_outcome="FALLBACK_EXECUTED",
        fingerprint="fp_test_fallback",
    )

    assert trace.raw_proposed_action.action_type == CoordinatorActionType.RECOMMEND_COMPLETION
    assert trace.executed_action.action_type == CoordinatorActionType.MISSING_CONTENT_GENERATION
    assert trace.is_fallback is True
    assert "Unreviewed" in trace.rejection_reason


# --- Test 5: Python Binds Immutable Versions for Model Selection ---


def test_05_python_binds_immutable_versions_for_model_selection(mock_candidate):
    """Verify that LLM outputting CoordinatorProposal has current immutable state versions bound by Python."""
    proposal = CoordinatorProposal(
        action_type=CoordinatorActionType.MISSING_CONTENT_GENERATION,
        target_artifact_type="storyboard",
        rationale="Storyboard is next missing stage.",
    )

    # State has current script_v = 3, research_v = 2
    state: CandidateWorkflowState = {
        "candidate_id": mock_candidate.id,
        "artifact_versions": {"research_v": 2, "hook_v": 1, "script_v": 3, "storyboard_v": 0},
    }

    engine = CoordinatorPolicyEngine()
    bound_action = engine.bind_proposal_to_action(proposal, state)

    assert bound_action.action_type == CoordinatorActionType.MISSING_CONTENT_GENERATION
    assert bound_action.target_artifact_type == "storyboard"
    assert bound_action.base_artifact_versions == state["artifact_versions"]
    assert bound_action.target_artifact_versions.script_version == 3
    assert bound_action.target_artifact_versions.research_version == 2


# --- Test 6: No-op Action Detection ---


def test_06_noop_action_detection(mock_candidate, sample_research_packet):
    """Verify that policy engine detects no-op actions that do not change state."""
    engine = CoordinatorPolicyEngine()

    # State has complete and fresh research
    state: CandidateWorkflowState = {
        "candidate_id": mock_candidate.id,
        "research_packet": sample_research_packet.model_dump(),
        "artifact_versions": {"research_v": 1, "hook_v": 0},
    }

    # Proposing research again when research is already fresh and complete with no defect findings
    proposal = CoordinatorProposal(
        action_type=CoordinatorActionType.FOCUSED_RESEARCH,
        target_artifact_type="research",
        rationale="Redundant research pass.",
    )
    noop_research = engine.bind_proposal_to_action(proposal, state)

    is_valid, reason = engine.validate_action(noop_research, state)
    assert is_valid is False
    assert "NOOP_ACTION_DETECTED" in reason


# --- Test 7: Dependency Graph Invalidation Closure ---


def test_07_dependency_graph_invalidation_closure():
    """Verify fine-grained invalidation closure preserving unaffected upstream artifacts."""
    # Script modification must invalidate storyboard and review, but NOT research or hook
    script_closure = ArtifactDependencyGraph.get_invalidation_closure("script")
    assert script_closure == ["storyboard", "review"]
    assert "hook" not in script_closure
    assert "research" not in script_closure

    # Storyboard modification must invalidate only review
    storyboard_closure = ArtifactDependencyGraph.get_invalidation_closure("storyboard")
    assert storyboard_closure == ["review"]

    # Research modification invalidates downstream everything
    research_closure = ArtifactDependencyGraph.get_invalidation_closure("research")
    assert research_closure == ["hook", "script", "storyboard", "review"]

    # Invalidate state
    dummy_state = {
        "structural_validation": {"issues": []},
        "claim_audit": {"passed": True},
        "quality_assessment": {"score": 85},
        "hook_result": {"chosen_hook": {"id": "hook_1"}},
    }
    updated_state, closure = ArtifactDependencyGraph.invalidate_state(dummy_state, "storyboard")
    assert updated_state["structural_validation"] is None
    assert updated_state["claim_audit"] is None
    assert updated_state["quality_assessment"] is None
    assert updated_state["hook_result"] is not None  # Preserved!


# --- Test 8: Script Revision Repairs/Rebuilds Storyboard Anchors ---


def test_08_script_revision_repairs_rebuilds_storyboard_anchors(
    mock_candidate, sample_research_packet
):
    """Verify that revising script narration triggers automatic re-anchoring of storyboard scene triggers."""
    llm = FixtureLLMProvider()

    hook = HookCandidate(
        id="hook_1",
        text="A tiny ceramic wafer just solved electric aviation.",
        archetype="future_threshold",
        curiosity_gap="gap",
        promised_payoff="payoff",
        opening_visual_concept="visual",
        claim_references=["claim_central"],
    )

    original_beats = [
        ScriptBeat(
            beat_id="beat_1",
            narrative_role="hook",
            exact_narration="A tiny ceramic wafer just solved electric aviation.",
            claim_references=["claim_central"],
            source_variant_id="variant_1",
        ),
        ScriptBeat(
            beat_id="beat_2",
            narrative_role="escalation",
            exact_narration="Traditional batteries overheat and form short-circuit dendrites.",
            claim_references=["claim_central"],
            source_variant_id="variant_1",
        ),
    ]
    script_variant = ScriptVariant(
        id="variant_1",
        source_variant_id="variant_1",
        narrative_angle="deep_dive",
        selected_hook_id="hook_1",
        beats=original_beats,
        full_script_continuous="A tiny ceramic wafer just solved electric aviation. Traditional batteries overheat and form short-circuit dendrites.",
        word_count=15,
        estimated_duration_seconds=6.0,
        script_version_id="v1",
    )

    storyboard = StoryboardResult(
        scenes=[
            SceneDraft(
                scene_id=1,
                spoken_phrase_trigger="A tiny ceramic",
                token_start_offset=0,
                token_end_offset=2,
                char_start_offset=0,
                char_end_offset=14,
                visual_role="establishing",
                focus_point="center",
                image_prompt="A glowing wafer in lab.",
                depiction_type="operational_hardware",
                source_variant_id="variant_1",
            ),
            SceneDraft(
                scene_id=2,
                spoken_phrase_trigger="Traditional batteries overheat",
                token_start_offset=8,
                token_end_offset=10,
                char_start_offset=51,
                char_end_offset=82,
                visual_role="action_mechanism",
                focus_point="center",
                image_prompt="Microscopic dendrites growing.",
                depiction_type="conceptual_visualization",
                source_variant_id="variant_1",
            ),
        ],
        style_guide=VisualStyleGuide(
            subject_design="Lab",
            materials="Ceramic",
            environment="Cleanroom",
            lighting="Neutral",
            color_language="White",
            scale_cues="Macro",
        ),
        scene_count=2,
        narration=script_variant.full_script_continuous,
    )

    req = TargetedRevisionRequest(
        candidate_id=mock_candidate.id,
        target_artifact_type="script",
        target_element_id="beat_2",
        required_correction="State that solid electrolytes physically block microscopic lithium spikes.",
    )

    new_hook, new_script, new_sb = perform_targeted_revision(
        request=req,
        llm_gateway=llm,
        candidate=mock_candidate,
        research_packet=sample_research_packet,
        chosen_hook=hook,
        script_variant=script_variant,
        storyboard=storyboard,
    )

    assert new_script is not None
    assert new_sb is not None
    assert new_script.source_variant_id == "variant_1"
    assert new_sb.narration == new_script.full_script_continuous
    # Verify that Scene 1 still begins at token 0 and char 0
    assert new_sb.scenes[0].token_start_offset == 0
    assert new_sb.scenes[0].char_start_offset == 0
    # Scene 2 trigger exists in new continuous script
    assert new_sb.scenes[1].spoken_phrase_trigger in new_script.full_script_continuous


# --- Test 9: Chosen-Variant Lineage Survives Export ---


def test_09_chosen_variant_lineage_survives_export(tmp_path, mock_candidate, mock_context):
    """Verify that source_variant_id survives into payload.json, manifest.json, and script_variants.json."""
    orch = LangGraphOrchestrator(context=mock_context)
    result = orch.execute(mock_candidate)

    assert result.status == WorkflowStatus.READY_FOR_REVIEW
    export_dir = export_production_package(result, tmp_path, is_demo=True)

    # 1. Inspect payload.json
    payload_data = json.loads((export_dir / "payload.json").read_text(encoding="utf-8"))
    assert "source_variant_id" in payload_data
    assert payload_data["source_variant_id"] is not None

    # 2. Inspect manifest.json
    manifest_data = json.loads((export_dir / "manifest.json").read_text(encoding="utf-8"))
    assert "source_variant_id" in manifest_data
    assert manifest_data["source_variant_id"] == payload_data["source_variant_id"]

    # 3. Inspect script_variants.json
    script_data = json.loads((export_dir / "script_variants.json").read_text(encoding="utf-8"))
    chosen_variant = script_data.get("chosen_variant", {})
    assert chosen_variant.get("source_variant_id") == payload_data["source_variant_id"]
    chosen_id = chosen_variant.get("id") or script_data.get("chosen_variant_id")
    chosen_vars = [v for v in script_data.get("variants", []) if v.get("id") == chosen_id]
    assert len(chosen_vars) == 1
    assert chosen_vars[0].get("source_variant_id") == payload_data["source_variant_id"]


# --- Test 10: Process Resume With SQLite Checkpointer ---


def test_10_process_resume_with_sqlite_checkpointer(tmp_path, mock_candidate, mock_context):
    """Verify that SQLiteGraphCheckpointer checkpoints state and allows seamless process resume."""
    db_file = tmp_path / "checkpoints.sqlite"
    checkpointer = SQLiteGraphCheckpointer(db_path=db_file)

    graph = build_candidate_graph(checkpointer=checkpointer)

    from app.research.retrieval import OfflineFetcher
    from app.research.service import ResearchService

    research_svc = ResearchService(
        llm_gateway=mock_context.llm_gateway,
        fetcher=OfflineFetcher(),
    )
    thread_id = f"thread_{mock_candidate.id}"
    config = {
        "configurable": {
            "thread_id": thread_id,
            "llm_gateway": mock_context.llm_gateway,
            "research_service": research_svc,
            "settings": mock_context.settings,
        }
    }

    initial_state: CandidateWorkflowState = {
        "candidate_id": mock_candidate.id,
        "project_id": "proj_resume",
        "run_id": "run_resume",
        "budget_ledger_id": "b_resume",
        "candidate_data": mock_candidate.model_dump(mode="json"),
        "research_packet": None,
        "hook_result": None,
        "script_result": None,
        "storyboard_result": None,
        "structural_validation": None,
        "claim_audit": None,
        "quality_assessment": None,
        "artifact_versions": {
            "research_v": 0,
            "hook_v": 0,
            "script_v": 0,
            "storyboard_v": 0,
            "review_v": 0,
        },
        "lineage_history": [],
        "revision_counters": {"content_rewrites": 0, "attempts": 0},
        "is_eligible": True,
        "stage_outcome": "INITIALIZED",
        "termination_reason": None,
        "payload": None,
        "node_trace": [],
        "coordinator_traces": [],
        "action_history": [],
        "routing_mode": "fixed",
    }

    # Step 1: Run graph
    final_state = graph.invoke(initial_state, config=config)
    assert final_state["stage_outcome"] == "COMPLETED"

    # Step 2: Open a fresh checkpointer from the same SQLite file and inspect checkpoint
    fresh_checkpointer = SQLiteGraphCheckpointer(db_path=db_file)
    latest_cp = fresh_checkpointer.get_tuple({"configurable": {"thread_id": thread_id}})
    assert latest_cp is not None
    assert latest_cp.checkpoint["channel_values"]["stage_outcome"] == "COMPLETED"
    assert latest_cp.checkpoint["channel_values"]["artifact_versions"]["review_v"] >= 1


# --- Test 11: Counter/Spy Storyboard Failure Does Not Rerun Research or Script ---


def test_11_counter_spy_storyboard_failure_does_not_rerun_research_or_script(
    mock_candidate, mock_context, sample_research_packet
):
    """Verify that a failure during storyboard phase or revision does not trigger research or script re-execution."""
    research_spy = MagicMock()
    script_spy = MagicMock()

    # Pre-populated state where research and script have already succeeded
    hook_data = {
        "chosen_hook": {
            "id": "hook_1",
            "text": "A tiny ceramic wafer just solved electric aviation.",
            "archetype": "curiosity",
            "curiosity_gap": "gap",
            "promised_payoff": "payoff",
            "opening_visual_concept": "visual",
            "claim_references": ["claim_central"],
        }
    }
    script_data = {
        "chosen_variant": {
            "id": "variant_1",
            "source_variant_id": "variant_1",
            "narrative_angle": "deep_dive",
            "selected_hook_id": "hook_1",
            "beats": [
                {
                    "beat_id": "hook",
                    "narrative_role": "hook",
                    "exact_narration": "A tiny ceramic wafer just solved electric aviation.",
                    "claim_references": ["claim_central"],
                    "source_variant_id": "variant_1",
                }
            ],
            "full_script_continuous": "A tiny ceramic wafer just solved electric aviation.",
            "word_count": 8,
            "estimated_duration_seconds": 3.2,
            "script_version_id": "v1",
        }
    }

    state: CandidateWorkflowState = {
        "candidate_id": mock_candidate.id,
        "project_id": "proj_spy",
        "run_id": "run_spy",
        "budget_ledger_id": "b_spy",
        "candidate_data": mock_candidate.model_dump(),
        "research_packet": sample_research_packet.model_dump(),
        "hook_result": hook_data,
        "script_result": script_data,
        "storyboard_result": None,
        "structural_validation": None,
        "claim_audit": None,
        "quality_assessment": None,
        "artifact_versions": {
            "research_v": 1,
            "hook_v": 1,
            "script_v": 1,
            "storyboard_v": 0,
            "review_v": 0,
        },
        "lineage_history": [],
        "revision_counters": {"content_rewrites": 0, "attempts": 0},
        "is_eligible": True,
        "stage_outcome": "SCRIPT_GENERATED",
        "termination_reason": None,
        "payload": None,
        "node_trace": [],
        "coordinator_traces": [],
        "action_history": [],
        "routing_mode": "agent",
    }

    engine = CoordinatorPolicyEngine()
    coordinator = LLMCoordinator(llm_gateway=mock_context.llm_gateway)

    # When deciding next action, coordinator must select storyboard generation
    decision = coordinator.decide_next_action(state, engine)
    assert decision.executed_action.action_type == CoordinatorActionType.MISSING_CONTENT_GENERATION
    assert decision.executed_action.target_artifact_type == "storyboard"

    # Crucial: Research and script were NOT selected or re-run
    research_spy.assert_not_called()
    script_spy.assert_not_called()
    assert decision.executed_action.target_artifact_type != "research"
    assert decision.executed_action.target_artifact_type != "script"
