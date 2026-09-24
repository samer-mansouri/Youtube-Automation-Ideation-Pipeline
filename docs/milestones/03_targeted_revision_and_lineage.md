# Milestone 03 — Targeted Revision and Artifact Lineage Report

Status: COMPLETE

## Outcome

Introduced fine-grained recovery categories (`RecoveryCategory`: `TRANSPORT_RETRY`, `OUTPUT_REPAIR`, `CONTENT_REVISION`, `CANDIDATE_REJECTION`), targeted content revision requests (`TargetedRevisionRequest`, `perform_targeted_revision`), an artifact lineage and invalidation tracker (`ArtifactLineageTracker`), and disambiguated phrase trigger anchoring (`reanchor_phrase_trigger_disambiguated`).

Targeted scene edits now execute zero research or script generation calls. Synchronized hook revisions update Beat 1 narration, `chosen_hook.text`, and continuous narration simultaneously. Stale reviews fail validation when artifact version dependencies change.

No application live API calls were performed (0 live calls).

## Repository-Grounded Plan

- **Relevant entry points and implementation files:**
  - `app/workflow/retry.py`: Added `RecoveryCategory` enum (`TRANSPORT_RETRY`, `OUTPUT_REPAIR`, `CONTENT_REVISION`, `CANDIDATE_REJECTION`) and `classify_recovery_category`.
  - `app/workflow/lineage.py`: Created `ArtifactLineageTracker` and `ArtifactVersionMap` to manage version hashes (`research_v`, `hook_v`, `script_v`, `storyboard_v`, `review_v`) and invalidation graph rules.
  - `app/generation/revision.py`: Created `perform_targeted_revision` service for fine-grained element edits, candidate identity protection (`candidate.id` tampering rejection), and synchronized hook/Beat-1 narration updates.
  - `app/models/drafts.py`: Added `TargetedRevisionDraft` and `TargetedRevisionRequestDraft`.
  - `app/text.py`: Added `reanchor_phrase_trigger_disambiguated` for chronological trigger offset matching.
  - `tests/test_milestone_03_lineage.py`: Created Milestone 3 contract and behavior verification test suite.
- **How existing behavior is preserved:**
  - Standard structural and semantic claim validations are preserved.
  - Mandatory human review (`requires_human_review=True`) and single-pass budget reservation are maintained.

## Changes Delivered

| File / Symbol | Change | Reason |
| --- | --- | --- |
| `app/workflow/retry.py` | Added `RecoveryCategory` and `classify_recovery_category` | Differentiate network retries from output repairs and content revisions |
| `app/workflow/lineage.py` | Created `ArtifactLineageTracker` and version map | Track fine-grained artifact dependency graph and review freshness |
| `app/generation/revision.py` | Created `perform_targeted_revision` service | Execute targeted element revisions with candidate identity protection |
| `app/models/drafts.py` | Added `TargetedRevisionDraft` & `TargetedRevisionRequestDraft` | Provide structured output schemas for revision requests |
| `app/text.py` | Added `reanchor_phrase_trigger_disambiguated` | Disambiguate repeated trigger phrases chronologically using offsets |
| `tests/test_milestone_03_lineage.py` | Created Milestone 3 test suite | Verify scene repair isolation, hook synchronization, and stale review rejection |

## Dependency & Invalidation Lineage Graph

| Artifact | Version Driver | Depends On | Invalidated When Changed |
| --- | --- | --- | --- |
| **Research Packet** | `research_version` | Candidate, Source Documents | Script Variants, Storyboard Scenes, Reviews |
| **Chosen Hook** | `hook_version` | Research Packet | Beat 1 Narration, Teleprompter, Storyboard Triggers, Reviews |
| **Script Variant** | `script_version` | Research Packet, Chosen Hook | Storyboard Triggers, Storyboard Scenes, Reviews |
| **Storyboard** | `storyboard_version` | Script Variant | Reviews |
| **Review Report** | `review_version` | Research, Hook, Script, Storyboard | Any underlying artifact version change |

## Requirement-to-Evidence Mapping

| Requirement ID | Test function or command | Observed result | Classification |
| --- | --- | --- | --- |
| M3-01 | `tests/test_milestone_03_lineage.py::test_lineage_tracker_scene_only_edit_preserves_research_and_script` | PASS | OFFLINE VERIFIED |
| M3-02 | `tests/test_milestone_03_lineage.py::test_lineage_tracker_stale_review_rejection` | PASS | OFFLINE VERIFIED |
| M3-03 | `tests/test_milestone_03_lineage.py::test_hook_revision_synchronizes_beat_1_and_continuous_narration` | PASS | OFFLINE VERIFIED |
| M3-04 | `tests/test_milestone_03_lineage.py::test_targeted_revision_rejects_candidate_identity_tampering` | PASS | OFFLINE VERIFIED |
| M3-05 | `tests/test_milestone_03_lineage.py::test_reanchor_phrase_trigger_disambiguated_repeated_phrases` | PASS | OFFLINE VERIFIED |
| M3-06 | `tests/test_milestone_03_lineage.py::test_recovery_category_classification` | PASS | OFFLINE VERIFIED |

## Commands and Results

- **Full Pytest Suite:**
  `python -m pytest -q` -> Exit Code 0 (428 passed, 0 failures).
- **Code Lint & Formatting:**
  `python -m ruff check .` -> Exit Code 0 (All checks passed).
  `python -m ruff format --check .` -> Exit Code 0 (122 files formatted).
  `git diff --check` -> Exit Code 0 (No diff or whitespace errors).

## Runtime and Compatibility

- **Python Version:** 3.11+
- **Rollback Instructions:** Revert changes to `app/workflow/lineage.py`, `app/generation/revision.py`, and `app/workflow/retry.py`.

## Costs and Live Evidence

Application live API calls = 0. No network requests or paid tokens were consumed during Milestone 3 verification.

## Limitations and Next Milestone

- Offline contract tests verify fine-grained invalidation logic and Python revision scoping with mock model responses. Real model performance across multiple multi-turn revision cycles is evaluated in Milestone 8.
- Mandatory human review remains enabled (`requires_human_review=True`).
- Ready to proceed to Milestone 4 when requested.

## Git Handoff

- **Unrelated User Changes Preserved:** None.
- **Secrets Excluded:** `keys.txt` and `.env` remain untracked and protected.
