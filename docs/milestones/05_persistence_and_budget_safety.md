# Milestone 05 — Persistent Recovery & Provider-Boundary Accounting Report

Status: COMPLETE

## Outcome

Established persistent workflow state recovery across process restarts, strict pre-dispatch budget enforcement across composite boundaries (Candidate, Batch, Campaign), explicit outcome tracking (`RESERVED`, `DISPATCHED`, `SUCCEEDED`, `FAILED`, `OUTCOME_UNKNOWN`), detailed YouTube/Tavily quota bucket accounting, SQLite campaign ledger persistence, and crash-resilient package exports.

The LangGraph candidate execution workflow can now be persisted to SQLite via `SQLiteGraphCheckpointer`, restoring candidate execution state across process crashes and enforcing state schema compatibility checks (`graph_schema_version = "1.0.0"`).

Every external dispatch is instrumented with pre-call boundary reservation. Hidden OpenAI SDK retries are disabled (`max_retries=0`), and each individual attempt reserves budget before sending. Dispatch timeouts and network interruptions are conservatively tracked as `OUTCOME_UNKNOWN` and retained as consumed usage.

The campaign ledger (`CampaignLedgerService`) provides multi-process persistence for live-verification campaign limits and usage in SQLite. Package exports write an `export_receipt.json` upon atomic publication, enabling idempotent recovery without duplicate project creation or overwriting valid packages with partial files.

No application live API calls were performed (0 live calls).

## Repository-Grounded Plan

- **Relevant entry points and implementation files:**
  - `app/workflow/checkpointer.py`: Created `SQLiteGraphCheckpointer` persisting state checkpoints to SQLite database with `schema_version` validation.
  - `app/workflow/state.py`: Added `graph_schema_version: str = "1.0.0"` to `CandidateWorkflowState`.
  - `app/workflow/budget_tracker.py`: Upgraded `BatchBudgetTracker` and added `CompositeBudgetTracker` supporting multi-level budget boundaries (Candidate, Batch, Campaign), request outcome tracking (`RequestStatus`), Tavily credit tracking (`basic` vs `advanced`), and YouTube bucket tracking (`search_requests` vs `metadata_requests` vs `quota_units`).
  - `app/storage/campaign.py`: Created `CampaignLedgerService` managing persistent live-verification campaign limits and usage across CLI processes.
  - `app/storage/models.py`: Added `CampaignLedgerModel` declarative schema.
  - `app/providers/llm.py`: Configured `max_retries=0` on OpenAI client, instrumented pre-dispatch budget reservation per attempt, and updated `FixtureLLMProvider`.
  - `app/providers/youtube.py`: Updated YouTube search and video detail methods to record specific quota buckets (`search.list` vs `videos.list`).
  - `app/providers/search_clients.py`: Updated Tavily client to record search depth (`basic` vs `advanced`).
  - `app/export/exporter.py`: Added `export_receipt.json` writing and `allow_existing` parameter for idempotent package export recovery on resume.
  - `tests/test_milestone_05_persistence_budget.py`: Created Milestone 5 verification test suite.
- **How existing behavior is preserved:**
  - Standard single-candidate and batch generation CLI workflows remain fully compatible.
  - Mandatory human review (`requires_human_review=True`) and secret protection (`keys.txt` and `.env` gitignored) are strictly maintained.

## Changes Delivered

| File / Symbol | Change | Reason |
| --- | --- | --- |
| `app/workflow/state.py` | Added `graph_schema_version` field | Track state schema version for compatibility validation |
| `app/workflow/checkpointer.py` | Implemented `SQLiteGraphCheckpointer` | Provide persistent SQLite checkpointer for LangGraph state machine |
| `app/workflow/budget_tracker.py` | Enhanced `BatchBudgetTracker` & added `CompositeBudgetTracker` | Multi-level budget enforcement, Tavily/YouTube bucket semantics, and outcome tracking |
| `app/storage/campaign.py` | Created `CampaignLedgerService` | Persist live-verification campaign usage and limits across CLI processes |
| `app/storage/models.py` | Added `CampaignLedgerModel` | Declarative SQLite schema for campaign persistence |
| `app/providers/youtube.py` | Updated quota unit consumption | Record `search.list` (100 units) vs `videos.list` (1 unit) buckets separately |
| `app/providers/search_clients.py` | Updated Tavily credit consumption | Record `basic` (1 credit) vs `advanced` (2 credits) search depth |
| `app/export/exporter.py` | Added `export_receipt.json` & `allow_existing` parameter | Guarantee crash-resilient package export and idempotent resume |
| `tests/test_milestone_05_persistence_budget.py` | Created Milestone 5 test suite | Verify budget limits, checkpointer persistence, campaign ledger, and export recovery |

## Requirement-to-Evidence Mapping

| Requirement ID | Test function or command | Observed result | Classification |
| --- | --- | --- | --- |
| M5-01 | `tests/test_milestone_05_persistence_budget.py::test_01_budget_expires_between_model_requests` | PASS | OFFLINE VERIFIED |
| M5-02 | `tests/test_milestone_05_persistence_budget.py::test_02_provider_retries_and_pagination_reserve_budget` | PASS | OFFLINE VERIFIED |
| M5-03 | `tests/test_milestone_05_persistence_budget.py::test_03_composite_budget_reservation_without_double_charging` | PASS | OFFLINE VERIFIED |
| M5-04 | `tests/test_milestone_05_persistence_budget.py::test_04_process_restart_restores_usage_and_prevents_lowering_totals` | PASS | OFFLINE VERIFIED |
| M5-05 | `tests/test_milestone_05_persistence_budget.py::test_05_durable_sqlite_checkpointer_and_schema_validation` | PASS | OFFLINE VERIFIED |
| M5-06 | `tests/test_milestone_05_persistence_budget.py::test_06_conservative_outcome_unknown_accounting` | PASS | OFFLINE VERIFIED |
| M5-07 | `tests/test_milestone_05_persistence_budget.py::test_07_stage_specific_retry_preserves_earlier_stage_artifacts` | PASS | OFFLINE VERIFIED |
| M5-08 | `tests/test_milestone_05_persistence_budget.py::test_08_export_crash_recovery_and_receipt` | PASS | OFFLINE VERIFIED |
| M5-09 | `tests/test_milestone_05_persistence_budget.py::test_09_stale_prompt_and_schema_version_invalidates_cache` | PASS | OFFLINE VERIFIED |
| M5-10 | `tests/test_milestone_05_persistence_budget.py::test_10_live_and_demo_db_isolation` | PASS | OFFLINE VERIFIED |

## Commands and Results

- **Milestone 5 Pytest Suite:**
  `python -m pytest tests/test_milestone_05_persistence_budget.py -v` -> Exit Code 0 (10 passed, 0 failures).
- **Full Pytest Suite:**
  `python -m pytest -q` -> Exit Code 0 (446 passed, 0 failures).
- **Code Lint & Formatting:**
  `python -m ruff check .` -> Exit Code 0 (0 errors).
  `python -m ruff format --check .` -> Exit Code 0 (131 files formatted).
  `git diff --check` -> Exit Code 0 (No diff or whitespace errors).

## Runtime and Compatibility

- **Python Version:** 3.11+
- **Database Migrations:** Added `campaign_ledger` table to `app/storage/models.py`. Standard SQLite migration applies cleanly via `Base.metadata.create_all(engine)`.
- **Rollback Instructions:** Revert changes to `app/workflow/checkpointer.py`, `app/workflow/budget_tracker.py`, `app/storage/campaign.py`, and `app/export/exporter.py`.

## Costs and Live Evidence

Application live API calls = 0. No network requests or paid tokens were consumed during Milestone 5 verification.

## Limitations and Next Steps

- All verification was conducted offline using isolated mocks and fixtures. Live network endpoints are tested in Milestone 8.
- Mandatory human review remains enabled (`requires_human_review=True`).
- Completed Milestone 5. Ready for next prompt/stage when requested.

## Git Handoff

- **Unrelated User Changes Preserved:** None.
- **Secrets Excluded:** `keys.txt` and `.env` remain untracked and protected.
