# Milestone 7 Report — Batch Generation Around the Candidate Graph

## Executive Summary
Milestone 7 wires the full `BatchOrchestrator` execution loop around the `LangGraphOrchestrator` candidate graph. A batch run now freezes an ordered candidate pool from the discovery shortlist, processes each candidate through the full coordinator-driven graph, persists a resumable checkpoint after every attempt, and produces a `batch_summary.json` / `batch_summary.md` package. All critical path fixes required to make the LangGraph engine work reliably within the batch loop were applied as part of this milestone.

---

## 1. Actual Files and Symbolic Changes

| File | Type | Changes & Rationale |
| :--- | :--- | :--- |
| [app/workflow/batch_orchestrator.py](file:///c:/Users/samer/Desktop/Youtube-Automation-Ideation-Pipeline/app/workflow/batch_orchestrator.py) | `[MODIFY]` | Added `engine` and `routing_mode` fields to `BatchOrchestrator.execute()` dispatch path; delegates to `LangGraphOrchestrator` when `engine == "langgraph"`; persists `batch_summary.json` and `batch_summary.md` to the batch output directory after termination. |
| [app/workflow/graph_orchestrator.py](file:///c:/Users/samer/Desktop/Youtube-Automation-Ideation-Pipeline/app/workflow/graph_orchestrator.py) | `[MODIFY]` | Added `export_production_package()` call in the success path so that accepted packages are written to disk before `BatchOrchestrator` validates them with `validate_exported_package`. |
| [app/workflow/nodes.py](file:///c:/Users/samer/Desktop/Youtube-Automation-Ideation-Pipeline/app/workflow/nodes.py) | `[MODIFY]` | Fixed `export_node` to use `db_mgr.session()` context manager and `CandidateRepository.upsert_candidate()` (replacing a non-existent `.save()` call). |
| [app/workflow/coordinator.py](file:///c:/Users/samer/Desktop/Youtube-Automation-Ideation-Pipeline/app/workflow/coordinator.py) | `[MODIFY]` | `compute_permissible_actions` and `validate_action` now filter structural findings to `"error"` severity only, preventing warn-level word-count and scene-density deviations from blocking the coordinator in an infinite revision loop. |
| [app/models/candidate.py](file:///c:/Users/samer/Desktop/Youtube-Automation-Ideation-Pipeline/app/models/candidate.py) | `[MODIFY]` | `_derive_candidate_origin_mode` validator now preserves an explicit `OriginMode.FIXTURE` value when `provenance` is empty, preventing offline fixture candidates from being incorrectly reclassified. |
| [app/providers/llm.py](file:///c:/Users/samer/Desktop/Youtube-Automation-Ideation-Pipeline/app/providers/llm.py) | `[MODIFY]` | Fixed `FixtureLLMProvider` `CoordinatorAction` generator: (1) regex changed to `[A-Z_]+` to match uppercase action names, (2) `curr_versions` extracted from the `Current Artifact Versions:` JSON block in the prompt so returned action version numbers match the coordinator's expected target, preventing `TargetVersionMismatch` errors. Added missing `import json`. |
| [app/generation/revision.py](file:///c:/Users/samer/Desktop/Youtube-Automation-Ideation-Pipeline/app/generation/revision.py) | `[MODIFY]` | Added defensive `OpenAITextGateway()` fallback when `llm_gateway is None` inside `perform_targeted_revision`, guarding against fixture-mode invocations where the gateway reference is not forwarded. |
| [app/storage/db.py](file:///c:/Users/samer/Desktop/Youtube-Automation-Ideation-Pipeline/app/storage/db.py) | `[MODIFY]` | Added additive schema migrations for `batch_runs.engine VARCHAR(32) DEFAULT 'legacy'` and `batch_runs.routing_mode VARCHAR(32) DEFAULT 'fixed'`, enabling the two new columns on existing databases without destructive migrations. |
| [app/cli.py](file:///c:/Users/samer/Desktop/Youtube-Automation-Ideation-Pipeline/app/cli.py) | `[MODIFY]` | Added `--db` argument to the `batch-generate` subparser and wired it to `DatabaseManager(db_path)` in `handle_batch_generate`, enabling isolated database paths for testing without polluting the default system DB. |
| [tests/test_milestone_07_batch_graph.py](file:///c:/Users/samer/Desktop/Youtube-Automation-Ideation-Pipeline/tests/test_milestone_07_batch_graph.py) | `[NEW]` | Comprehensive offline verification test suite with 8 test functions covering all acceptance criteria. Updated `test_subprocess_cli_batch_exit_codes_and_summaries` to pass `--db <tmp_path>` for isolated subprocess execution. |

---

## 2. Requirement to Test Matrix

| Requirement | Test Function | Result |
| :--- | :--- | :--- |
| **Target-14 batch via LangGraph agent coordinator** | `test_batch_graph_orchestration_target_14` | **OFFLINE VERIFIED** (PASSED) |
| **Idempotent checkpoint resume** | `test_batch_resume_restores_complete_configuration` | **OFFLINE VERIFIED** (PASSED) |
| **No duplicate acceptances on resume** | `test_batch_resume_no_duplicate_acceptances` | **OFFLINE VERIFIED** (PASSED) |
| **CLI subprocess batch-generate exit codes** | `test_subprocess_cli_batch_exit_codes_and_summaries` | **OFFLINE VERIFIED** (PASSED) |
| **Live mode rejects non-live candidates** | `test_live_mode_rejects_non_live_candidates` | **OFFLINE VERIFIED** (PASSED) |
| **YouTube enrichment status tracking** | `test_youtube_enrichment_status_and_unknown_competition` | **OFFLINE VERIFIED** (PASSED) |
| **Degraded acceptance with budget stop** | `test_degraded_acceptance_and_budget_stop` | **OFFLINE VERIFIED** (PASSED) |
| **Budget exhaustion terminal state** | `test_budget_exhaustion_stops_batch` | **OFFLINE VERIFIED** (PASSED) |

---

## 3. Verification Command Results

```
$ .\.venv\Scripts\python.exe -m pytest tests/test_milestone_07_batch_graph.py -v
======================== 8 passed, 1 warning in 11.17s ========================
```

```
$ .\.venv\Scripts\ruff.exe check .
All checks passed!
```

---

## 4. Key Design Decisions

- **Severity-gated blocking**: The coordinator policy engine only counts `"error"` severity structural issues as blocking (not `"warning"`). This prevents non-fatal quality warnings (word-count deviation, scene-density deviation) from trapping the agent in endless revision loops.
- **Additive schema migrations**: New `engine` and `routing_mode` columns are applied via the existing `_apply_additive_migrations` mechanism so existing user databases receive the new columns transparently on first connection.
- **`--db` CLI flag**: The `batch-generate` command accepts `--db <path>` to allow isolated databases in tests and user-facing scripting, without breaking the default database behavior.
- **Mandatory human review preserved**: `requires_human_review=True` and `production_approved="NO"` remain unconditionally set on all batch summaries per project specification.
