"""State definitions for LangGraph candidate execution workflow.

Provides typed, serializable per-candidate state tracking references,
artifact lineage versions, review states, revision counters, and observability traces.
"""

from __future__ import annotations

from typing import Any, TypedDict


class CandidateWorkflowState(TypedDict, total=False):
    """Serializable per-candidate state container for LangGraph state machine."""

    # Identifiers
    candidate_id: str
    project_id: str
    run_id: str
    budget_ledger_id: str
    graph_schema_version: str

    # Immutable snapshot references & state payloads
    candidate_data: dict[str, Any]
    research_packet: dict[str, Any] | None
    hook_result: dict[str, Any] | None
    script_result: dict[str, Any] | None
    storyboard_result: dict[str, Any] | None

    # Review states
    structural_validation: dict[str, Any] | None
    claim_audit: dict[str, Any] | None
    quality_assessment: dict[str, Any] | None

    # Lineage tracking & versions (Milestone 3)
    artifact_versions: dict[str, int]
    lineage_history: list[dict[str, Any]]

    # Revision & budget counters
    revision_counters: dict[str, int]
    rewrite_history: list[dict[str, Any]]
    best_eligible_snapshot: dict[str, Any] | None

    # Pipeline outcomes
    is_eligible: bool
    stage_outcome: str
    termination_reason: str | None
    payload: dict[str, Any] | None

    # Observability node trace & coordinator decision traces
    node_trace: list[dict[str, Any]]
    routing_mode: str
    coordinator_traces: list[dict[str, Any]]
    action_history: list[dict[str, Any]]
    usage_records: list[dict[str, Any]]
