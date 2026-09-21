# Milestone 01 — Trustworthy Evaluation and Reproducible Baseline Report

Status: COMPLETE

## Outcome

Eliminated fabricated fallback quality scores (`_deterministic_fallback_quality`), enforced a strict 9-dimension rubric schema boundary check (`validate_rubric_scores`), made evaluator provider instantiation explicit in live mode (disallowing silent fallback to `FixtureLLMProvider`), enabled truthful evaluation status propagation across export layers (`COMPLETED`, `NOT_EVALUATED`, `FAILED`, `BLOCKED`, `LEGACY_UNVERIFIED`), and established a 12-case baseline dataset (`12_baseline_cases.json`) with an offline verification suite (`test_evaluation_baseline.py`).

No application live API calls were performed (0 live calls).

## Repository-Grounded Plan

- **Relevant entry points and implementation files:**
  - `app/models/diagnostics.py`: `EvaluationStatus` enum and `QualityAssessment` fields (`status`, `reviewer_model`, `eval_version`, `eval_error_reason`).
  - `app/validation/quality.py`: Deleted `_deterministic_fallback_quality`. Implemented `validate_rubric_scores` for strict 9-dimension boundary validation.
  - `app/workflow/orchestrator.py`: Updated `WorkflowContext.is_fixture_demo` default to `True` for offline runs, and explicitly raised `ValueError` when live mode (`is_fixture_demo=False`) is executed without `llm_gateway`.
  - `app/export/exporter.py`: Updated Layer 8 (`editorial_assessment`) validation logic to check for missing/failed evaluation (`BLOCKED`, `FAIL`) and legacy/missing 9-dimension rubric evidence (`LEGACY_UNVERIFIED`).
  - `tests/fixtures/baseline_eval/12_baseline_cases.json`: 12-case labeled dataset fixture.
  - `tests/test_evaluation_baseline.py`: Milestone 1 contract test suite covering M1-01 through M1-05.
- **Current behavior and reproducible issue:**
  Previously, when LLM evaluation failed or was absent, `_deterministic_fallback_quality` silently fabricated ~85.0 scores across all dimensions, disguising LLM/gateway errors as editorial PASS. Legacy packages without rubric scores were incorrectly treated as valid.
- **Intended behavior:**
  LLM/gateway failures during evaluation result in `EvaluationStatus.FAILED` or `BLOCKED` and fail machine acceptance. Rubric scores must explicitly contain all 9 standard dimensions with valid range [0.0, 100.0]. Missing rubrics yield `LEGACY_UNVERIFIED`.
- **How existing behavior is preserved:**
  `WorkflowContext` defaults `is_fixture_demo=True` for offline test suites, preserving fixture behavior during tests while enforcing explicit gateway requirement when `is_fixture_demo=False`. Mandatory human review (`requires_human_review=True`) is preserved.

## Changes Delivered

| File / Symbol | Change | Reason |
| --- | --- | --- |
| `app/models/diagnostics.py` | Added `EvaluationStatus` enum, extended `QualityAssessment` model with `status`, `reviewer_model`, `eval_version`, `eval_error_reason` | Support explicit evaluation states and provenance |
| `app/validation/quality.py` | Removed `_deterministic_fallback_quality`, added `validate_rubric_scores` | Prevent fabricated fallback scores and enforce 9-dimension rubric rules |
| `app/workflow/orchestrator.py` | Updated `WorkflowContext.is_fixture_demo` default to `True`; enforce explicit `llm_gateway` check in live mode | Eliminate silent fallback to mock providers in live mode |
| `app/export/exporter.py` | Updated `_validate_editorial_layer`, `_build_validation_json`, and layer status reporting | Propagate `BLOCKED`, `FAIL`, and `LEGACY_UNVERIFIED` layer statuses truthful to package contents |
| `tests/fixtures/baseline_eval/12_baseline_cases.json` | Created 12 compact baseline evaluation cases with held-out flags and defects | Establish reproducible baseline dataset for evaluation tests |
| `tests/test_evaluation_baseline.py` | Created Milestone 1 test suite covering M1-01 through M1-05 | Verify trustworthy evaluation requirements offline |
| `tests/test_exporter.py` | Updated test fixture `QualityAssessment` to supply all 9 standard dimensions | Align existing tests with updated 9-dimension rubric requirement |

## Requirement-to-Evidence Mapping

| Requirement ID | Test function or command | Observed result | Classification |
| --- | --- | --- | --- |
| M1-01 | `tests/test_evaluation_baseline.py::test_honest_evaluator_failure_modes` | PASS | OFFLINE VERIFIED |
| M1-02 | `tests/test_evaluation_baseline.py::test_validate_rubric_scores_invalid_inputs` | PASS | OFFLINE VERIFIED |
| M1-02 | `tests/test_evaluation_baseline.py::test_rubric_minimum_dimension_rule` | PASS | OFFLINE VERIFIED |
| M1-03 | `tests/test_evaluation_baseline.py::test_explicit_provider_selection_live_mode_rejects_missing_gateway` | PASS | OFFLINE VERIFIED |
| M1-04 | `tests/test_evaluation_baseline.py::test_truthful_status_propagation_across_exporter_layers` | PASS | OFFLINE VERIFIED |
| M1-05 | `tests/test_evaluation_baseline.py::test_baseline_dataset_12_cases_integrity` | PASS | OFFLINE VERIFIED |
| M1-05 | `tests/test_evaluation_baseline.py::test_baseline_evaluator_on_12_cases` | PASS | OFFLINE VERIFIED |

## Commands and Results

- **Full Pytest Suite:**
  `python -m pytest -q` -> Exit Code 0 (All tests passed, 0 failures).
- **Code Lint & Formatting:**
  `python -m ruff check .` -> Exit Code 0 (All checks passed).
  `python -m ruff format --check .` -> Exit Code 0 (115 files formatted).
  `git diff --check` -> Exit Code 0 (No whitespace / formatting errors).

## Runtime and Compatibility

- **Python Version:** 3.11+
- **Model / Gateway Routing:** Explicit `llm_gateway` required for live mode (`is_fixture_demo=False`); offline fixture runs use `is_fixture_demo=True`.
- **Legacy Behavior & Backward Compatibility:** Legacy packages lacking 9-dimension rubric scores receive `LEGACY_UNVERIFIED` layer status and result in `STRUCTURALLY_VALID_REQUIRES_REAUDIT`.

## Costs and Live Evidence

Application live API calls = 0. No network requests or paid tokens were consumed during Milestone 1 verification.

## Limitations and Next Milestone

- Machine-assigned rubric scores reflect structural evaluation contract checks, not human editorial quality judgments.
- Mandatory human review remains enabled (`requires_human_review=True`).
- Ready to proceed to Milestone 2 (Dynamic Hook Architecture & Multi-Variant Strategy) when requested.

## Git Handoff

- **Unrelated User Changes Preserved:** None.
- **Secrets Excluded:** `keys.txt` and `.env` remain untracked and protected.
