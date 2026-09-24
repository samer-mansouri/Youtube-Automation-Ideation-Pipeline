"""LangGraph Studio entry point for the candidate workflow graph.

Exposes pre-compiled graph instances for LangGraph Studio visualization and
interactive debugging. Services are injected via RunnableConfig at invocation
time, so no API keys or live connections are required at import time.

Usage (LangGraph Studio):
    langgraph dev                   # starts Studio dev server (reads langgraph.json)

Usage (Python):
    from app.workflow.studio_graph import candidate_graph_fixed, candidate_graph_agent

    # Invoke with fixture services (offline, no API keys needed)
    from app.workflow.studio_graph import make_studio_config
    result = candidate_graph_fixed.invoke(initial_state, config=make_studio_config())
"""

from __future__ import annotations

import logging

from app.workflow.graph import build_candidate_graph

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Pre-compiled graph instances exposed to LangGraph Studio
# ---------------------------------------------------------------------------

#: Fixed sequential pipeline (eligibility → research → hook → script → storyboard → review → export)
candidate_graph_fixed = build_candidate_graph()

#: Agent-coordinated pipeline (coordinator LLM routes between nodes dynamically)
candidate_graph_agent = build_candidate_graph()


# ---------------------------------------------------------------------------
# Studio-compatible config factory (offline fixture services)
# ---------------------------------------------------------------------------


def make_studio_config(
    *,
    live: bool = False,
    routing_mode: str = "fixed",
    output_dir: str | None = None,
) -> dict:
    """Build a RunnableConfig pre-loaded with fixture or live services.

    Parameters
    ----------
    live:
        If True, wires real OpenAI / research services (requires API keys in .env).
        If False (default), uses FixtureLLMProvider — fully offline, no keys needed.
    routing_mode:
        "fixed" (sequential pipeline) or "agent" (coordinator-driven routing).
    output_dir:
        Optional directory to export production packages after successful generation.

    Returns
    -------
    dict
        A LangGraph-compatible RunnableConfig with all services in ``configurable``.
    """
    from pathlib import Path

    from app.config import Settings
    from app.storage.db import DatabaseManager
    from app.workflow.orchestrator import WorkflowContext

    settings = Settings()
    db_manager = DatabaseManager()
    db_manager.initialize()

    if live:
        from app.providers.llm import OpenAITextGateway

        llm_gateway = OpenAITextGateway(settings=settings)
    else:
        from app.providers.llm import FixtureLLMProvider

        llm_gateway = FixtureLLMProvider(settings=settings)

    ctx = WorkflowContext(
        run_id="studio_run",
        project_id="studio_proj",
        llm_gateway=llm_gateway,
        db_manager=db_manager,
        output_directory=Path(output_dir) if output_dir else None,
        is_fixture_demo=not live,
    )

    return {
        "configurable": {
            "llm_gateway": ctx.llm_gateway,
            "research_service": ctx.research_service,
            "db_manager": ctx.db_manager,
            "budget_service": ctx.budget_service,
            "settings": settings,
        }
    }


# ---------------------------------------------------------------------------
# Initial state factory (for Studio "Run" panel)
# ---------------------------------------------------------------------------


def make_initial_state(
    candidate_id: str = "cand_gliese486b_01",
    routing_mode: str = "fixed",
) -> dict:
    """Build a minimal initial CandidateWorkflowState for Studio interactive runs.

    The candidate_id must exist in the database (run ``python -m app demo`` first
    to seed fixture candidates, or use any ID from ``python -m app shortlist``).

    Parameters
    ----------
    candidate_id:
        ID of the candidate to process.
    routing_mode:
        "fixed" or "agent".
    """
    import uuid

    run_id = f"studio_{uuid.uuid4().hex[:8]}"
    project_id = f"proj_studio_{candidate_id[:16]}"

    return {
        "candidate_id": candidate_id,
        "project_id": project_id,
        "run_id": run_id,
        "budget_ledger_id": run_id,
        "candidate_data": {},  # nodes load from DB via candidate_id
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
        "routing_mode": routing_mode,
        "coordinator_traces": [],
        "action_history": [],
    }
