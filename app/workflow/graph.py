"""LangGraph state machine builder for candidate workflow execution.

Defines the complete graph topology, thin node bindings, deterministic conditional edge routers,
in-memory checkpointer options, and visual graph representation generation.
"""

from __future__ import annotations

import logging
from typing import Literal

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, StateGraph
from langgraph.graph.state import CompiledStateGraph

from app.workflow.nodes import (
    coordinator_node,
    diagnostic_termination_node,
    eligibility_node,
    final_validation_export_node,
    hook_node,
    research_node,
    review_node,
    script_node,
    storyboard_node,
    targeted_revision_node,
)
from app.workflow.state import CandidateWorkflowState

logger = logging.getLogger(__name__)

# Max content rewrite attempts per candidate
MAX_CONTENT_REWRITES = 2


# --- Conditional Edge Routers ---


def route_after_eligibility(
    state: CandidateWorkflowState,
) -> Literal["research", "coordinator", "diagnostic_termination"]:
    """Route after candidate eligibility assessment."""
    if not state.get("is_eligible", False):
        return "diagnostic_termination"
    if state.get("routing_mode") == "agent":
        return "coordinator"
    return "research"


def route_after_research(
    state: CandidateWorkflowState,
) -> Literal["hook", "coordinator", "diagnostic_termination"]:
    """Route after research retrieval and synthesis."""
    if state.get("stage_outcome") != "RESEARCHED" or not state.get("research_packet"):
        return "diagnostic_termination"
    if state.get("routing_mode") == "agent":
        return "coordinator"
    return "hook"


def route_after_hook(
    state: CandidateWorkflowState,
) -> Literal["script", "coordinator"]:
    """Route after hook generation."""
    if state.get("routing_mode") == "agent":
        return "coordinator"
    return "script"


def route_after_script(
    state: CandidateWorkflowState,
) -> Literal["storyboard", "coordinator"]:
    """Route after script generation."""
    if state.get("routing_mode") == "agent":
        return "coordinator"
    return "storyboard"


def route_after_storyboard(
    state: CandidateWorkflowState,
) -> Literal["review", "coordinator"]:
    """Route after storyboard generation."""
    if state.get("routing_mode") == "agent":
        return "coordinator"
    return "review"


def route_after_reviews(
    state: CandidateWorkflowState,
) -> Literal["export", "targeted_revision", "coordinator", "diagnostic_termination"]:
    """Route after multi-stage structural, factual, and editorial quality reviews."""
    if state.get("routing_mode") == "agent":
        return "coordinator"

    claim_audit = state.get("claim_audit", {})
    struct_val = state.get("structural_validation", {})
    counters = state.get("revision_counters", {})
    content_rewrites = counters.get("content_rewrites", 0)

    unsupported_claims = claim_audit.get("unsupported_claims", [])
    struct_issues = struct_val.get("issues", [])

    has_actionable_findings = bool(unsupported_claims or struct_issues)

    if not has_actionable_findings:
        return "export"

    if content_rewrites < MAX_CONTENT_REWRITES:
        return "targeted_revision"

    return "diagnostic_termination"


def route_after_targeted_revision(
    state: CandidateWorkflowState,
) -> Literal["review", "coordinator"]:
    """Route after targeted revision."""
    if state.get("routing_mode") == "agent":
        return "coordinator"
    return "review"


def route_after_coordinator(
    state: CandidateWorkflowState,
) -> Literal[
    "research",
    "hook",
    "script",
    "storyboard",
    "review",
    "targeted_revision",
    "export",
    "diagnostic_termination",
]:
    """Route according to the coordinator's authorized action recommendation."""
    stage_outcome = str(state.get("stage_outcome", ""))
    if stage_outcome == "TERMINATED" or "TERMINATED" in stage_outcome:
        return "diagnostic_termination"

    coord_traces = state.get("coordinator_traces", [])
    if not coord_traces:
        return "diagnostic_termination"

    last_trace = coord_traces[-1]
    proposed = last_trace.get("proposed_action", {})
    act_type = proposed.get("action_type")
    target = proposed.get("target_artifact_type")

    if act_type == "FOCUSED_RESEARCH":
        return "research"
    if act_type == "MISSING_CONTENT_GENERATION":
        if target in ("hook", "script", "storyboard"):
            return target
        return "research"
    if act_type == "REQUIRED_REVIEW":
        return "review"
    if act_type == "TARGETED_REVISION":
        return "targeted_revision"
    if act_type == "RECOMMEND_COMPLETION":
        return "export"
    if act_type == "RECOMMEND_REJECTION":
        return "diagnostic_termination"

    return "diagnostic_termination"


# --- Graph Construction ---


def build_candidate_graph(
    checkpointer: BaseCheckpointSaver | MemorySaver | None = None,
) -> CompiledStateGraph:
    """Build and compile the LangGraph candidate execution workflow graph."""
    workflow = StateGraph(CandidateWorkflowState)

    # 1. Add thin nodes
    workflow.add_node("eligibility", eligibility_node)
    workflow.add_node("research", research_node)
    workflow.add_node("hook", hook_node)
    workflow.add_node("script", script_node)
    workflow.add_node("storyboard", storyboard_node)
    workflow.add_node("review", review_node)
    workflow.add_node("targeted_revision", targeted_revision_node)
    workflow.add_node("coordinator", coordinator_node)
    workflow.add_node("export", final_validation_export_node)
    workflow.add_node("diagnostic_termination", diagnostic_termination_node)

    # 2. Set Entry Point
    workflow.set_entry_point("eligibility")

    # 3. Add Edges & Conditional Transitions
    workflow.add_conditional_edges(
        "eligibility",
        route_after_eligibility,
        {
            "research": "research",
            "coordinator": "coordinator",
            "diagnostic_termination": "diagnostic_termination",
        },
    )

    workflow.add_conditional_edges(
        "research",
        route_after_research,
        {
            "hook": "hook",
            "coordinator": "coordinator",
            "diagnostic_termination": "diagnostic_termination",
        },
    )

    workflow.add_conditional_edges(
        "hook",
        route_after_hook,
        {
            "script": "script",
            "coordinator": "coordinator",
        },
    )

    workflow.add_conditional_edges(
        "script",
        route_after_script,
        {
            "storyboard": "storyboard",
            "coordinator": "coordinator",
        },
    )

    workflow.add_conditional_edges(
        "storyboard",
        route_after_storyboard,
        {
            "review": "review",
            "coordinator": "coordinator",
        },
    )

    workflow.add_conditional_edges(
        "review",
        route_after_reviews,
        {
            "export": "export",
            "targeted_revision": "targeted_revision",
            "coordinator": "coordinator",
            "diagnostic_termination": "diagnostic_termination",
        },
    )

    workflow.add_conditional_edges(
        "targeted_revision",
        route_after_targeted_revision,
        {
            "review": "review",
            "coordinator": "coordinator",
        },
    )

    workflow.add_conditional_edges(
        "coordinator",
        route_after_coordinator,
        {
            "research": "research",
            "hook": "hook",
            "script": "script",
            "storyboard": "storyboard",
            "review": "review",
            "targeted_revision": "targeted_revision",
            "export": "export",
            "diagnostic_termination": "diagnostic_termination",
        },
    )

    # Terminal nodes
    workflow.add_edge("export", END)
    workflow.add_edge("diagnostic_termination", END)

    # Compile graph
    compiled = workflow.compile(checkpointer=checkpointer)
    return compiled


def get_graph_diagram(compiled_graph: CompiledStateGraph | None = None) -> str:
    """Generate Mermaid text diagram of the compiled candidate execution graph."""
    if compiled_graph is None:
        compiled_graph = build_candidate_graph()
    return compiled_graph.get_graph().draw_mermaid()
