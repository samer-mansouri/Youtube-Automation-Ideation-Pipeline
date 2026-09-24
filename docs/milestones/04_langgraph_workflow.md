# Milestone 04 — LangGraph Workflow Orchestration Report

Status: COMPLETE

## Outcome

Introduced LangGraph graph orchestration (`CandidateWorkflowState`, `StateGraph`, `MemorySaver`) for per-candidate state transitions and execution nodes, fully maintaining backward compatibility with the existing `WorkflowOrchestrator` legacy pipeline.

All existing domain services (`ResearchService`, `generate_hooks`, `generate_script_variants`, `generate_storyboard`, `audit_script_claims`, `assess_editorial_quality`, `perform_targeted_revision`, `IdeationPayload`) are reused through thin execution nodes. Predefined Python conditional edge routers determine flow based on candidate state and audit results without requiring an LLM router.

Observability node traces (`node_trace`) track execution history and prevent duplicate expensive steps (such as research) on transient downstream failures. The graph topology can be visualized dynamically in Mermaid syntax using `get_graph_diagram()`.

Both the `generate` and `batch-generate` CLI commands now support the `--engine legacy|langgraph` selector.

No application live API calls were performed (0 live calls).

## Repository-Grounded Plan

- **Relevant entry points and implementation files:**
  - `app/workflow/state.py`: Created `CandidateWorkflowState` (`TypedDict`) containing candidate metadata, artifact dicts, review outputs, lineage versions, revision counters, stage outcome, and `node_trace`.
  - `app/workflow/nodes.py`: Created thin node functions (`eligibility_node`, `research_node`, `hook_node`, `script_node`, `storyboard_node`, `review_node`, `targeted_revision_node`, `final_validation_export_node`, `diagnostic_termination_node`).
  - `app/workflow/graph.py`: Built state graph topology (`build_candidate_graph`), conditional edge routers (`route_after_eligibility`, `route_after_research`, `route_after_reviews`), `MemorySaver` checkpointer integration, and `get_graph_diagram()` for Mermaid output.
  - `app/workflow/graph_orchestrator.py`: Implemented `LangGraphOrchestrator` adapter wrapping the compiled LangGraph workflow.
  - `app/workflow/orchestrator.py`: Added `WorkflowEngine` enum (`LEGACY`, `LANGGRAPH`) and engine dispatch to `WorkflowOrchestrator`.
  - `app/cli.py`: Added `--engine legacy|langgraph` CLI flag to `generate` and `batch-generate` commands.
  - `tests/test_milestone_04_langgraph.py`: Created contract, routing, parity, and CLI test suite.
- **How existing behavior is preserved:**
  - Legacy workflow engine remains default (`WorkflowEngine.LEGACY`).
  - Validation rules, candidate quarantine semantics, evidence citations, and mandatory human review (`requires_human_review=True`) are strictly maintained.

## Changes Delivered

| File / Symbol | Change | Reason |
| --- | --- | --- |
| `pyproject.toml` | Added `langgraph>=0.2.0,<1.0.0` dependency | Enable LangGraph state graph orchestration |
| `app/workflow/state.py` | Added `CandidateWorkflowState` schema | Define serializable per-candidate workflow state |
| `app/workflow/nodes.py` | Created thin node wrappers for domain services | Adapt domain services into pure node functions |
| `app/workflow/graph.py` | Implemented `build_candidate_graph` and routers | Construct state graph topology and conditional routing |
| `app/workflow/graph_orchestrator.py` | Added `LangGraphOrchestrator` class | Adapt LangGraph output into standard `WorkflowResult` |
| `app/workflow/orchestrator.py` | Added `WorkflowEngine` enum and dispatch | Support dual engine execution (`LEGACY`, `LANGGRAPH`) |
| `app/cli.py` | Added `--engine` option to CLI commands | Allow selecting workflow engine from command line |
| `tests/test_milestone_04_langgraph.py` | Created Milestone 4 test suite | Verify graph structure, parity, and routing |

## Graph Topology & Routing Map

```mermaid
graph TD;
    eligibility["eligibility"] --> route_after_eligibility{Eligible?};
    route_after_eligibility -- "Yes" --> research["research"];
    route_after_eligibility -- "No / Quarantined" --> diagnostic_termination["diagnostic_termination"];
    research --> route_after_research{Passes Grounding?};
    route_after_research -- "Yes" --> hook["hook"];
    route_after_research -- "Insufficient Evidence" --> diagnostic_termination;
    hook --> script["script"];
    script --> storyboard["storyboard"];
    storyboard --> review["review"];
    review --> route_after_reviews{Review Outcome};
    route_after_reviews -- "Pass" --> final_validation_export["export"];
    route_after_reviews -- "Actionable Revision" --> targeted_revision["targeted_revision"];
    route_after_reviews -- "Unrecoverable / Max Rewrites" --> diagnostic_termination;
    targeted_revision --> review;
    final_validation_export --> __end__;
    diagnostic_termination --> __end__;
```

## Requirement-to-Evidence Mapping

| Requirement ID | Test function or command | Observed result | Classification |
| --- | --- | --- | --- |
| M4-01 | `tests/test_milestone_04_langgraph.py::test_01_graph_structure_and_mermaid_diagram` | PASS | OFFLINE VERIFIED |
| M4-02 | `tests/test_milestone_04_langgraph.py::test_02_happy_path_langgraph_execution` | PASS | OFFLINE VERIFIED |
| M4-03 | `tests/test_milestone_04_langgraph.py::test_03_ineligible_quarantined_candidate_rejection` | PASS | OFFLINE VERIFIED |
| M4-04 | `tests/test_milestone_04_langgraph.py::test_04_insufficient_evidence_diagnostic_termination` | PASS | OFFLINE VERIFIED |
| M4-05 | `tests/test_milestone_04_langgraph.py::test_05_targeted_revision_routing_loop` | PASS | OFFLINE VERIFIED |
| M4-06 | `tests/test_milestone_04_langgraph.py::test_06_observability_node_trace` | PASS | OFFLINE VERIFIED |
| M4-07 | `tests/test_milestone_04_langgraph.py::test_07_legacy_vs_graph_engine_parity` | PASS | OFFLINE VERIFIED |
| M4-08 | `tests/test_milestone_04_langgraph.py::test_08_cli_engine_flag_parsing` | PASS | OFFLINE VERIFIED |

## Commands and Results

- **Full Pytest Suite:**
  `python -m pytest -q` -> Exit Code 0 (436 passed, 0 failures).
- **Code Lint & Formatting:**
  `python -m ruff check .` -> Exit Code 0 (0 errors).
  `python -m ruff format --check .` -> Exit Code 0 (128 files formatted).
  `git diff --check` -> Exit Code 0 (No diff or whitespace errors).

## Runtime and Compatibility

- **Python Version:** 3.11+
- **Dependencies:** `langgraph>=0.2.0,<1.0.0`
- **Rollback Instructions:** Set default CLI engine to `--engine legacy` or remove `app/workflow/graph.py` and `app/workflow/graph_orchestrator.py`.

## Costs and Live Evidence

Application live API calls = 0. No network requests or paid tokens were consumed during Milestone 4 implementation or verification.

## Limitations and Next Steps

- Predefined Python routers handle conditional logic; autonomous LLM-driven graph routing can be added in future iterations if required.
- Mandatory human review remains enabled (`requires_human_review=True`).
- Completed Milestone 4. Ready for next prompt/stage when requested.

## Git Handoff

- **Unrelated User Changes Preserved:** None.
- **Secrets Excluded:** `keys.txt` and `.env` remain untracked and protected.
