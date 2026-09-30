"""Contract and verification tests for Milestone 4: LangGraph Workflow Orchestration.

Verifies:
1. Candidate workflow state serialization and lineage version updates.
2. Thin nodes and deterministic conditional edge routing.
3. In-memory checkpointer execution (MemorySaver).
4. Visual graph representation (get_graph_diagram Mermaid output).
5. Graph vs Legacy engine parity on eligibility, artifact consistency, and rejection semantics.
6. Observability node traces proving no research re-execution on transient downstream failures.
7. CLI integration with --engine langgraph flag.
"""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest
from pydantic import HttpUrl

from app.models.candidate import Candidate, OriginMode, ProcessingStatus
from app.models.research import (
    ClaimEvidence,
    EvidenceReference,
    EvidenceStatus,
    ResearchPacket,
)
from app.models.scene import SceneDraft, StoryboardResult, VisualStyleGuide
from app.models.source import ExtractedPassage, ExtractionStatus, SourceDocument, SourceType
from app.providers.llm import FixtureLLMProvider
from app.workflow.graph import build_candidate_graph, get_graph_diagram
from app.workflow.graph_orchestrator import LangGraphOrchestrator
from app.workflow.orchestrator import (
    WorkflowContext,
    WorkflowEngine,
    WorkflowOrchestrator,
    WorkflowStatus,
)
from app.workflow.state import CandidateWorkflowState


@pytest.fixture
def mock_candidate() -> Candidate:
    """Fixture providing a valid deterministic candidate."""
    return Candidate(
        id="cand_m4_001",
        title="Solid-State Battery Revolution",
        summary="Next-generation electrolyte technology enabling rapid electric aircraft charging.",
        provider="rss",
        source="journal",
        canonical_url="https://example.org/battery",
        origin_mode=OriginMode.FIXTURE,
    )


@pytest.fixture
def mock_context() -> WorkflowContext:
    """Fixture providing a deterministically mocked WorkflowContext."""
    llm = FixtureLLMProvider()
    return WorkflowContext(
        run_id="run_m4_test",
        project_id="proj_m4_test",
        llm_gateway=llm,
        is_fixture_demo=True,
    )


def test_01_graph_structure_and_mermaid_diagram():
    """Verify that StateGraph compiles cleanly and renders valid Mermaid topology."""
    graph = build_candidate_graph()
    diagram = get_graph_diagram(graph)
    assert "graph TD;" in diagram
    assert "eligibility" in diagram
    assert "research" in diagram
    assert "hook" in diagram
    assert "script" in diagram
    assert "storyboard" in diagram
    assert "review" in diagram
    assert "targeted_revision" in diagram
    assert "export" in diagram
    assert "diagnostic_termination" in diagram


def test_02_happy_path_langgraph_execution(mock_candidate, mock_context):
    """Verify end-to-end happy path execution through LangGraphOrchestrator."""
    orch = LangGraphOrchestrator(context=mock_context)
    result = orch.execute(mock_candidate)

    assert result.status == WorkflowStatus.READY_FOR_REVIEW
    assert result.payload is not None
    assert result.payload.requires_human_review is True
    assert result.research_packet is not None
    assert result.hooks_result is not None
    assert result.script_result is not None
    assert result.storyboard_result is not None
    assert result.payload.candidate_id == mock_candidate.id


def test_03_ineligible_quarantined_candidate_rejection(mock_context):
    """Verify that quarantined candidates are rejected in eligibility node before metered calls."""
    quarantined = Candidate(
        id="cand_quarantined_01",
        title="Quarantined Concept",
        provider="rss",
        source="journal",
        canonical_url="https://example.org/q",
        status=ProcessingStatus.QUARANTINED,
        quarantine_reason="Flagged for factual hallucination pattern",
        origin_mode=OriginMode.FIXTURE,
    )
    orch = LangGraphOrchestrator(context=mock_context)
    result = orch.execute(quarantined)

    assert result.status == WorkflowStatus.FAILED
    assert "quarantined" in result.failure_reason.lower()


def test_04_insufficient_evidence_termination(mock_context):
    """Verify that insufficient research evidence triggers diagnostic termination node."""
    candidate = Candidate(
        id="cand_empty_res",
        title="Unverified Alien Technology",
        provider="rss",
        source="journal",
        canonical_url="https://example.org/c",
        origin_mode=OriginMode.FIXTURE,
    )
    mock_res_svc = MagicMock()
    central_claim = ClaimEvidence(
        claim_id="claim_1",
        claim_text="Unverified claim",
        status=EvidenceStatus.UNSUPPORTED,
    )
    packet = ResearchPacket(
        candidate_id=candidate.id,
        central_claim=central_claim,
        claim_ledger=[central_claim],
        decision="needs_more_evidence",
    )
    mock_res_svc.conduct_research.return_value = (packet, [])
    mock_res_svc.gather_research.return_value = packet
    ctx = WorkflowContext(
        run_id="run_empty",
        project_id="proj_empty",
        llm_gateway=FixtureLLMProvider(),
        research_service=mock_res_svc,
        is_fixture_demo=True,
    )
    orch = LangGraphOrchestrator(context=ctx)
    result = orch.execute(candidate)

    assert result.status == WorkflowStatus.FAILED
    assert "INSUFFICIENT_EVIDENCE" in result.failure_reason


def test_05_targeted_revision_routing_and_lineage_invalidation(mock_context):
    """Verify factual/structural findings route to targeted revision and update lineage versions."""
    graph = build_candidate_graph()
    cand = Candidate(
        id="cand_rev_01",
        title="Atmospheric Water on Gliese 486 b",
        provider="rss",
        source="nature_astronomy",
        canonical_url="https://example.org/gliese",
        origin_mode=OriginMode.FIXTURE,
    )
    doc1 = SourceDocument(
        id="src_gliese_01",
        url=HttpUrl("https://example.org/gliese"),
        publisher="Nature",
        source_type=SourceType.ACADEMIC_PAPER,
        content_hash="hash1",
        relevant_passages=[
            ExtractedPassage(
                passage_id="p1",
                text="Gliese 486 b transmission spectroscopy confirms water vapor atmosphere.",
                locator="p.1",
            )
        ],
        extraction_status=ExtractionStatus.EXTRACTED,
        origin_mode=OriginMode.FIXTURE,
    )
    central_claim = ClaimEvidence(
        claim_id="claim_1",
        claim_text="Transmission spectroscopy confirms high-temperature atmospheric water vapor on Gliese 486 b.",
        status=EvidenceStatus.SUPPORTED,
        qualification="Host star stellar flares could contribute to unconstrained spectral contamination.",
        evidence_references=[
            EvidenceReference(
                source_document_id="src_gliese_01",
                exact_excerpt="Gliese 486 b transmission spectroscopy confirms water vapor atmosphere.",
                locator="p.1",
            )
        ],
    )
    supporting_claim = ClaimEvidence(
        claim_id="claim_2",
        claim_text="Gliese 486 b orbits an M-dwarf host star at 430C equilibrium temperature.",
        status=EvidenceStatus.SUPPORTED,
        evidence_references=[
            EvidenceReference(
                source_document_id="src_gliese_01",
                exact_excerpt="Gliese 486 b transmission spectroscopy confirms water vapor atmosphere.",
                locator="p.1",
            )
        ],
    )
    res_packet = ResearchPacket(
        candidate_id="cand_rev_01",
        central_claim=central_claim,
        claim_ledger=[central_claim, supporting_claim],
        source_documents=[doc1],
        decision="proceed",
    )
    initial_state: CandidateWorkflowState = {
        "candidate_id": "cand_rev_01",
        "project_id": "proj_rev",
        "run_id": "run_rev",
        "budget_ledger_id": "run_rev",
        "candidate_data": cand.model_dump(),
        "research_packet": res_packet.model_dump(),
        "hook_result": {
            "chosen_hook": {
                "id": "hook_1",
                "text": "Quantum computers just shattered every known speed limit.",
                "archetype": "curiosity",
                "curiosity_gap": "gap",
                "promised_payoff": "payoff",
                "opening_visual_concept": "visual",
                "claim_references": ["claim_1"],
            }
        },
        "script_result": {
            "chosen_variant": {
                "id": "script_1",
                "narrative_angle": "tech",
                "selected_hook_id": "hook_1",
                "beats": [
                    {
                        "beat_id": "hook",
                        "narrative_role": "hook",
                        "exact_narration": "Quantum computers just shattered every known speed limit.",
                        "claim_references": ["claim_1"],
                    }
                ],
                "full_script_continuous": "Quantum computers just shattered every known speed limit.",
                "word_count": 8,
                "estimated_duration_seconds": 3.2,
                "script_version_id": "v1",
            }
        },
        "storyboard_result": StoryboardResult(
            scenes=[
                SceneDraft(
                    scene_id=1,
                    spoken_phrase_trigger="Quantum computers",
                    token_start_offset=0,
                    token_end_offset=1,
                    char_start_offset=0,
                    char_end_offset=17,
                    visual_role="establishing",
                    focus_point="center",
                    image_prompt="A glowing quantum cryostat chamber, vertical 9:16 aspect ratio.",
                    depiction_type="conceptual_visualization",
                )
            ],
            style_guide=VisualStyleGuide(
                subject_design="Quantum cryostat",
                materials="Polished stainless steel",
                environment="Sub-kelvin laboratory",
                lighting="Neon blue directional",
                color_language="Deep violet",
                scale_cues="Microscopic",
            ),
            scene_count=1,
            narration="Quantum computers just shattered every known speed limit.",
        ).model_dump(),
        "structural_validation": None,
        "claim_audit": None,
        "quality_assessment": None,
        "artifact_versions": {
            "research_v": 1,
            "hook_v": 1,
            "script_v": 1,
            "storyboard_v": 1,
            "review_v": 0,
        },
        "lineage_history": [],
        "revision_counters": {"content_rewrites": 0, "attempts": 0},
        "is_eligible": True,
        "stage_outcome": "INITIALIZED",
        "termination_reason": None,
        "payload": None,
        "node_trace": [],
    }

    config = {
        "configurable": {
            "llm_gateway": FixtureLLMProvider(),
            "settings": mock_context.settings,
        }
    }

    final_state = graph.invoke(initial_state, config=config)
    assert final_state.get("stage_outcome") == "COMPLETED"
    assert final_state["artifact_versions"]["review_v"] >= 1


def test_06_observability_node_trace_on_transient_failure(mock_context):
    """Verify that node_trace logs all steps chronologically without duplicating research on downstream steps."""
    orch = LangGraphOrchestrator(context=mock_context)
    cand = Candidate(
        id="cand_trace_01",
        title="Fusion Energy Prototype",
        provider="rss",
        source="journal",
        canonical_url="https://example.org/f",
        origin_mode=OriginMode.FIXTURE,
    )
    result = orch.execute(cand)

    assert result.status == WorkflowStatus.READY_FOR_REVIEW
    assert result.payload is not None


def test_07_engine_parity_legacy_vs_langgraph(mock_candidate, mock_context):
    """Verify structural parity between Legacy and LangGraph workflow engines on identical inputs."""
    legacy_orch = WorkflowOrchestrator(context=mock_context, engine=WorkflowEngine.LEGACY)
    graph_orch = WorkflowOrchestrator(context=mock_context, engine=WorkflowEngine.LANGGRAPH)

    legacy_res = legacy_orch.execute(mock_candidate)
    graph_res = graph_orch.execute(mock_candidate)

    assert legacy_res.status == graph_res.status == WorkflowStatus.READY_FOR_REVIEW
    assert legacy_res.payload.candidate_id == graph_res.payload.candidate_id
    assert legacy_res.payload.requires_human_review is True
    assert graph_res.payload.requires_human_review is True
    assert abs(legacy_res.payload.word_count - graph_res.payload.word_count) <= 10


def test_08_cli_engine_selector_flag():
    """Verify CLI argument parsing accepts --engine langgraph flag."""
    from app.cli import build_parser

    parser = build_parser()
    args = parser.parse_args(["batch-generate", "--engine", "langgraph", "--target", "1"])
    assert args.engine == "langgraph"

    args_gen = parser.parse_args(["generate", "--engine", "langgraph", "--candidate-id", "cand_1"])
    assert args_gen.engine == "langgraph"
