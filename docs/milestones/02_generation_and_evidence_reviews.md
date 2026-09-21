# Milestone 02 — Strong Generation Prompts and Evidence-Backed LLM Reviews Report

Status: COMPLETE

## Outcome

Upgraded system prompts across generation modules (`hooks.py`, `scripts.py`, `storyboard.py`, `service.py`, `quality.py`, `claim_audit.py`) to Prompt Version 2.0 with explicit global English guidelines, concrete active verbs/nouns, specific hook promise requirements, dynamic visual composition rules (9:16 vertical focus points and depiction types), optional seamless loop semantics, and context-budget aware passage extraction.

Implemented structured evidence-backed review (`app/validation/evidence_review.py`, `StructuredReviewFindingDraft`, `StructuredReviewReportDraft`) with prompt injection defense (`<untrusted_source_content>` and `<untrusted_draft_content>` blocks), Python span and stable ID verification, and review coverage completeness checks (rejection of omitted beats/scenes or reviewer failures).

No application live API calls were performed (0 live calls).

## Repository-Grounded Plan

- **Relevant entry points and implementation files:**
  - `app/models/drafts.py`: Added `StructuredReviewFindingDraft` and `StructuredReviewReportDraft`.
  - `app/generation/hooks.py`: Upgraded `HOOK_SYSTEM_PROMPT` to Version 2.0 with global English creative principles, visceral imagery, and hook promise requirements.
  - `app/generation/scripts.py`: Upgraded `SCRIPT_SYSTEM_PROMPT` to Version 2.0 with concrete verbs, understandable cause/mechanism, advancing beats, optional seamless loop, and 155 WPM word count guidance.
  - `app/generation/storyboard.py`: Upgraded `STORYBOARD_SYSTEM_PROMPT` to Version 2.0 with vertical 9:16 composition specifications (subject, action/relationship, setting, scale cues, focal point, depiction type) and metadata scientific cautions.
  - `app/research/service.py`: Upgraded `RESEARCH_SYSTEM_PROMPT` to Version 2.0 and ensured full passage list extraction with source document XML wrapping.
  - `app/validation/evidence_review.py`: Created structured evidence review module with untrusted content wrapping, Python finding span/ID validation, and coverage completeness checks.
  - `app/validation/__init__.py`: Exported evidence review context and functions.
  - `tests/test_milestone_02_reviews.py`: Created Milestone 2 contract and behavior verification test suite.
- **How existing behavior is preserved:**
  - Configurable `EXTRACTION_MODEL` (`gpt-4o-mini`) and `CREATIVE_MODEL` (`gpt-4o`) roles remain intact.
  - Mandatory human review (`requires_human_review=True`) and structural validation rules are fully preserved.
  - Single-pass budget reservation and response caching (with `prompt_version="2.0"`) are enforced.

## Changes Delivered

| File / Symbol | Change | Reason |
| --- | --- | --- |
| `app/models/drafts.py` | Added `StructuredReviewFindingDraft` and `StructuredReviewReportDraft` | Enable structured LLM review output parsing |
| `app/generation/hooks.py` | Upgraded `HOOK_SYSTEM_PROMPT` to Version 2.0 | Enforce global English, clear hook promise, and concrete imagery |
| `app/generation/scripts.py` | Upgraded `SCRIPT_SYSTEM_PROMPT` to Version 2.0 | Enforce clear mechanism, advancing beats, substantive payoff, and optional seamless loop |
| `app/generation/storyboard.py` | Upgraded `STORYBOARD_SYSTEM_PROMPT` to Version 2.0 | Enforce 9:16 vertical framing, depiction types, scale cues, and metadata cautions |
| `app/research/service.py` | Upgraded `RESEARCH_SYSTEM_PROMPT` to Version 2.0 | Enforce prompt injection defense tags and full passage synthesis |
| `app/validation/evidence_review.py` | Created evidence-backed review service | Implement structured reviews with Python ID/span validation and coverage checks |
| `app/validation/__init__.py` | Exported evidence review utilities | Expose review functions to workflow orchestrator |
| `tests/test_milestone_02_reviews.py` | Created Milestone 2 test suite | Verify prompt versioning, input wrapping, finding validation, and coverage checks |

## Requirement-to-Evidence Mapping

| Requirement ID | Test function or command | Observed result | Classification |
| --- | --- | --- | --- |
| M2-01 | `tests/test_milestone_02_reviews.py::test_build_evidence_review_user_prompt_structure` | PASS | OFFLINE VERIFIED |
| M2-02 | `tests/test_milestone_02_reviews.py::test_validate_review_findings_valid_report` | PASS | OFFLINE VERIFIED |
| M2-03 | `tests/test_milestone_02_reviews.py::test_validate_review_findings_rejects_madeup_id_and_incomplete_coverage` | PASS | OFFLINE VERIFIED |
| M2-04 | `tests/test_milestone_02_reviews.py::test_perform_evidence_backed_review_mock_llm` | PASS | OFFLINE VERIFIED |
| M2-05 | `tests/test_milestone_02_reviews.py::test_perform_evidence_backed_review_missing_gateway_fails` | PASS | OFFLINE VERIFIED |

## Commands and Results

- **Full Pytest Suite:**
  `python -m pytest -q` -> Exit Code 0 (422 passed, 0 failures).
- **Code Lint & Formatting:**
  `python -m ruff check .` -> Exit Code 0 (All checks passed).
  `python -m ruff format --check .` -> Exit Code 0 (118 files formatted).
  `git diff --check` -> Exit Code 0 (No diff or whitespace errors).

## Runtime and Compatibility

- **Python Version:** 3.11+
- **Prompt & Cache Identity:** Prompt version `2.0` drives cache identity partitioning in `CacheService.generate_llm_cache_key`.
- **Rollback Instructions:** Revert changes to `app/generation/` prompt constants and `app/validation/evidence_review.py`.

## Costs and Live Evidence

Application live API calls = 0. No network requests or paid tokens were consumed during Milestone 2 verification.

## Limitations and Next Milestone

- Contract and behavior verification tests run through real application parsing/routing using fake/mock model responses. They verify structural input assembly, prompt injection defense wrapping, and Python span/ID validation, but do not evaluate live LLM semantic accuracy (which is evaluated in Milestone 8).
- Mandatory human review remains enabled (`requires_human_review=True`).
- Ready to proceed to Milestone 3 when requested.

## Git Handoff

- **Unrelated User Changes Preserved:** None.
- **Secrets Excluded:** `keys.txt` and `.env` remain untracked and protected.
