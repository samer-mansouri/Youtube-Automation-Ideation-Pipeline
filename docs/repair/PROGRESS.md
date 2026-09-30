# System Progress Ledger & Dual-Program Audit

This document maintains the independent progress ledgers for Program A (Integration Milestones) and Program B (Audit-Repair Pack), alongside audit finding statuses and verification evidence labels.

---

## Verification Status Legend
* **REPORTED_PREVIOUS_RESULT**: Test result gathered in a prior execution; unverified in current working tree or lacking supporting evidence.
* **OFFLINE_VERIFIED**: Tested and verified offline with hermetic unit/integration test suites (zero network access).
* **LIVE_VERIFIED**: Tested and verified with live API calls (`--live` flag with real credentials).
* **IMPLEMENTATION_NOT_CONFIRMED**: Code change made but pending runtime verification.
* **NOT_STARTED**: Milestone or repair task not yet commenced.
* **OPEN**: Audit finding identified; root cause analyzed; fix not yet implemented/verified.

---

## Program A: Integration & Infrastructure Milestones (Milestones 1–7)

| Milestone | Deliverable | Status | Evidence |
| :--- | :--- | :---: | :--- |
| **Milestone 1** | Trustworthy Evaluation & Baseline | `OFFLINE_VERIFIED` | 417 tests passed; `docs/milestones/01_trustworthy_baseline.md` |
| **Milestone 2** | Prompts v2.0 & Evidence Reviews | `OFFLINE_VERIFIED` | 422 tests passed; `docs/milestones/02_generation_and_evidence_reviews.md` |
| **Milestone 3** | Targeted Revision & Lineage | `OFFLINE_VERIFIED` | 428 tests passed; `docs/milestones/03_targeted_revision_and_lineage.md` |
| **Milestone 4** | LangGraph State Machine Graph | `OFFLINE_VERIFIED` | 436 tests passed; `docs/milestones/04_langgraph_workflow.md` |
| **Milestone 5** | Persistent Checkpoints & Budgets | `OFFLINE_VERIFIED` | 446 tests passed; `docs/milestones/05_persistence_and_budget_safety.md` |
| **Milestone 6** | One Bounded Coordinating Agent | `OFFLINE_VERIFIED` | 459 tests passed; `docs/milestones/06_coordinating_agent.md` |
| **Milestone 7** | Batch Generation Around Graph | `OFFLINE_VERIFIED` | 8/8 M7 tests passed; `docs/milestones/07_batch_integration.md` |

---

## Program B: 12-Milestone Audit-Repair Pack (`BATCH_DEEP_AUDIT.md`)

> **Boundary Rule:** Completion of Audit-Repair Milestone 1 establishes baseline reproduction and path diagnosis ONLY. It does **not** imply that later repairs (M2–M12) are complete or that the application is production-ready.

| Repair Milestone | Focus Area | Status | Target Defect / Finding |
| :--- | :--- | :---: | :--- |
| **Audit-Repair M1** | Baseline Reproduction & Evidence Path | **`OFFLINE_VERIFIED`** | Reproduced 10 defect patterns; 10-case regression corpus; full path traced; 486 tests passed |
| **Audit-Repair M2** | Research Retrieval & Source Extraction | **`OFFLINE_VERIFIED`** | Finding 1: Real source/passage extraction & wiring `research_service` into LangGraph; math/inequality preservation; truthful incomplete failure; 9/9 M2 tests passed |
| **Audit-Repair M3** | Validation Layer 7 Evidence Gating | **`OFFLINE_VERIFIED`** | Finding 2: Rejects empty research & ungrounded claims (`ERR_UNSUPPORTED_ASSERTION`, `ERR_UNKNOWN_SOURCE_DOCUMENT`); prerequisite gating (`BLOCKED` Layer 7 when Layer 6 fails); stale review invalidation (`script_v > review_v`); numerical/qualification checks; 11/11 M3 tests passed (`tests/test_audit_repair_m3_validation.py`) |
| **Audit-Repair M4** | Coordinator Version Contract & Prompts | **`OFFLINE_VERIFIED`** | Finding 3: 51/78 version contract rejections eliminated via Python-bound versions (`CoordinatorProposal`); non-overwriting decision traces; fine-grained dependency closure; storyboard re-anchoring; variant lineage export; 11/11 M4 tests passed (`tests/test_audit_repair_m4_coordinator.py`) |
| **Audit-Repair M5** | Token Usage & Provenance Accounting | **`OFFLINE_VERIFIED`** | Finding 4: Real gateway usage records wired to `RunManifest`, checkpoints, and `batch_summary.json`; nullable tokens and costs with explicit reasons; `RETRY_POLICY.md` enforcement (3 transport attempts, 1 schema repair, 0 retry on 429 quota exhaustion); durable reservations with uncertainty retention on ambiguous timeouts; YouTube search/metadata and Tavily basic/advanced bucket segregation; durable campaign ledger; crash/resume gap recovery; 11/11 M5 tests passed (`tests/test_audit_repair_m5_budgets_and_accounting.py`) |
| **Audit-Repair M6** | Discovery Briefs & Hooks | **`OFFLINE_VERIFIED`** | Finding 9: Editorial suitability & concrete mechanism outranking dense abstracts; pool > 5 with diversity shortlist; arXiv triage preserving LaTeX math & observational markers; typed CreativeBrief (central question, mechanism chain, caveats, forbidden implications, deferral logic); hook generation v2.1 with Python word count, qualifier survival, hype rejection, claim_caveat_mapping; 9/9 M6 tests passed (`tests/test_audit_repair_m6_discovery_briefs_and_hooks.py`) |
| **Audit-Repair M7** | Script Generation Quality & Fidelity | **`OFFLINE_VERIFIED`** | Finding 6: Substantive variant differences; approved alternative hook propagation into Beat 1; narration/teleprompter equality; evidentiary grounding & sentence-level traceability; rejected claims suppression (`ERR_REJECTED_CLAIM_RESURFACED`); Unicode/number normalization (`normalize_spoken_text`); hook/payoff & cliché resolution; no generic success fallback; scientific framing distinctions (gas vs stellar, simulation vs observation, proposed vs operational); 9/9 M7 tests passed (`tests/test_audit_repair_m7_scripts_and_fidelity.py`) |
| **Audit-Repair M8** | Storyboard & Visual Prompt Parity | **`OFFLINE_VERIFIED`** | Finding 7 & 8: Markdown vs JSON negative prompt mismatch & reversed physics; canonical export parity, specialized diagram negative prompts, visual physics audits (telescope photon collection, specimen integrity, light curve dips, stellar winds), dynamic scene and unique asset accounting, authored overlays separation; 12/12 M8 tests passed (`tests/test_audit_repair_m8_storyboard_prompts.py`) |
| **Audit-Repair M9** | Reviewers Calibration & Script Selection | **`OFFLINE_VERIFIED`** | Finding 5: Behaviorally anchored rubrics across 9 dimensions, Python arithmetic/pass derivation, evidence-aware critic inputs (`<untrusted_draft_content>`), blinded order permutation & tie-handling, actionable structured findings (R36), and human calibration fixtures; 12/12 M9 tests passed (`tests/test_audit_repair_m9_reviewers_and_calibration.py`) |
| **Audit-Repair M10** | Targeted Revision Loop Enforcement | **`OFFLINE_VERIFIED`** | Finding 5 & R12, R17, R22, R23, R36, R37: Bounded 3-revision ceiling across hook/script/storyboard; separate retry counters; smallest legitimate repair; dependency invalidation & re-anchoring; progress-based stopping (2 no-progress rounds); worsening draft rejection & snapshot rollback; immutable rewrite history; 9/9 M10 tests passed (`tests/test_audit_repair_m10_revision_loop.py`) |
| **Audit-Repair M12** | Controlled Live Verification Readiness & Preflight | **`OFFLINE_VERIFIED`** | Prompt 12 offline verification complete: Campaign limits enforcement (60 OpenAI, 15 Tavily, 3 YouTube search, 25 YouTube read units, 300 YouTube app cap); campaign ledger persistence across CLI processes; child run headroom allocation and over-allocation rejection; credential loader safety without secret leakage; gitignore protection; offline health check zero network leakage; live mode fixture origin rejection (`ERR_FIXTURE_IN_LIVE_MODE`); unknown-outcome reservation retention; DatabaseManager-backed CampaignLedgerService multi-transaction durability; blind A/B worksheet schema; 12/12 M12 tests passed (`tests/test_audit_repair_m12_live_readiness.py`). Live metered execution held offline pending explicit user authorization per operational instructions. |

---

## Detailed Audit Finding Ledger (`batch_20260924_180345_680936`)

*Preserving the original 9 Audit Finding IDs from `BATCH_DEEP_AUDIT.md`. Additional packaging/reporting defects are tracked separately.*

| Finding ID | Description & Observed Symptom | Confirmed Root Cause | Status |
| :--- | :--- | :--- | :---: |
| **Finding 1** | Every `research.json` has placeholder claim `claim_1` = `"Research claim for <title>"` and empty `source_documents`. | `BatchOrchestrator` omitted `research_service` in `WorkflowContext`; `nodes.research_node` branched to fallback mock packet. Also, `gather_research` method did not exist on `ResearchService`. Real evidence was never retrieved. | **`RESOLVED_OFFLINE_VERIFIED`** (`tests/test_audit_repair_m2_research.py`) |
| **Finding 2** | `validation.json` Layer 6/7 returns `PASS` with `EXACT` matching despite zero citations. | Validation logic looped over `evidence_references`; empty array executed 0 iterations and recorded 0 errors, evaluating vacuously to `PASS`. Layer 7 failed to verify evidence prerequisites. | **`RESOLVED_OFFLINE_VERIFIED`** (`tests/test_audit_repair_m3_validation.py`) |
| **Finding 3** | 51 of 78 coordinator actions rejected with `"expected 0, got 1"`. | LLM proposes next target version (1) while `policy_engine.validate_action` checks against current version (0). Resolved via `CoordinatorProposal` allowing model to pick action/target while Python binds immutable current versions from application state. Explicit version checks, non-overwriting traces, and fallback tracking. | **`RESOLVED_OFFLINE_VERIFIED`** (`tests/test_audit_repair_m4_coordinator.py`) |
| **Finding 4** | Manifest `usage_summary` records 0 input/output tokens and empty provider records. | `LangGraphOrchestrator.execute` hardcoded `usage_summary=[]` when instantiating `RunManifest`, dropping recorded gateway usage. Resolved: wired actual gateway telemetry and model identity into `RunManifest`, checkpoints, and `batch_summary.json`; nullable tokens and costs with explicit reasons; durable reservations, campaign persistence, and retry policy limits. | **`RESOLVED_OFFLINE_VERIFIED`** (`tests/test_audit_repair_m5_budgets_and_accounting.py`) |
| **Finding 5** | 12 of 13 script variants scored identically `(85, 90, 80, 85)`; `variant_1` chosen in 13/13. | gpt-4o prompt anchoring, title-only ungrounded critic input, and first-position selection bias. Resolved: Delimited `<untrusted_draft_content>`, full research evidence & brief inputs, behavioral anchors for 9 dimensions, Python derivation of arithmetic and pass flags, blinded order permutation (`Option A` vs `Option B`), tie detection, and dynamic fallback evaluation. | **`RESOLVED_OFFLINE_VERIFIED`** (`tests/test_audit_repair_m9_reviewers_and_calibration.py`) |
| **Finding 6** | Scientific uncertainty & simulation framing dropped (e.g. AMBRA simulation framing dropped; stars defying norms). | System prompts lacked strict preservation rules; semantic validation lacked negation/distortion checks. Resolved: Writer Prompt v2.1, evidentiary grounding mapping, rejected claims suppression, scientific framing distinction checks (gas vs stellar, simulation vs observation, proposed vs operational), and deterministic script validation. | **`RESOLVED_OFFLINE_VERIFIED`** (`tests/test_audit_repair_m7_scripts_and_fidelity.py`) |
| **Finding 7** | `negative_prompt` is null in `payload.json` but defaults to text string in `image_prompts.md`. Also reversed physics (telescope beams). | Exporter rendered Markdown with default fallback while JSON serialization kept null. Storyboard generator depicted active emission for telescopes. Resolved: canonical `negative_prompt` populated in domain model `SceneDraft` ensuring 100% JSON/Markdown parity; Layer 6/7 cross-export parity validation; semantic visual physics validation (`ERR_PHYSICS_DIRECTION_REVERSED`) detecting active emission; disclaimers cannot excuse wrong mechanisms. | **`RESOLVED_OFFLINE_VERIFIED`** (`tests/test_audit_repair_m8_storyboard_prompts.py`) |
| **Finding 8** | Scene timing needs editorial review after audio exists (token/word estimates range 1.16s to 10.84s). | Token-based WPM estimates are pre-audio approximations. Requires actual TTS audio alignment in downstream production. Resolved: pre-audio timing boundary and pre-render review limitations explicitly declared in export disclaimers and validation notices. | **`RESOLVED_OFFLINE_VERIFIED`** (`tests/test_audit_repair_m8_storyboard_prompts.py`) |
| **Finding 9** | Topic selection produces narrow feed (10 space, 3 materials; 0 extreme engineering). | Discovery pipeline lacked multi-topic quota balancing and public curiosity scoring calibration; ungrounded abstract data and dense summaries were not filtered or penalized. Resolved: mechanism-clarity scoring boost, dense abstract penalty, diversity shortlist quota control, arXiv observational math triage, typed CreativeBrief with deferral logic, and hook qualification validation. | **`RESOLVED_OFFLINE_VERIFIED`** (`tests/test_audit_repair_m6_discovery_briefs_and_hooks.py`) |
| **Packaging Defect** | `batch_summary.json` omitted from ZIP archive; double folder naming (`batch_batch_*`). | Exporter used `f"batch_{checkpoint.batch_id}"` on an ID already starting with `batch_`. Code fixed in `70b8abe`; archive re-export pending. | **`FIX_IMPLEMENTED_NOT_VERIFIED`** |

---

## Batch Reconciliation (`batch_20260924_180345_680936`)

* **Uploaded Archive (`batch_20260924_180345_680936.zip`):**
  * SHA-256: `b9c42f5fd1f6ba56c1d4ed0a4a2d683c9ae4344fb1a6653bce204258f9b0b7c1` (Immutable reference).
  * Contains **13 candidate packages** total:
    * 1 package at batch root: `proj_cand_13d73c8011b03339_20260924_180553` (NGC 3344).
    * 12 packages in subdirectories (`proj_cand_*`).
  * Lacks `batch_summary.json`, `batch_summary.md`, checkpoint database, or candidate `proj_cand_40b4510149ac6d30_20260924_180501`.
* **Local Filesystem Evidence:**
  * Directory `output/batch_20260924_180345_680936/`: Contains exactly the identical 13 candidate packages (1 at root + 12 subdirectories).
  * Directory `output/batch_batch_20260924_180345_680936/`: Contains `batch_summary.json` and `batch_summary.md` (written here due to double prefix bug).
  * Root Output Directory `output/`: Contains 1 project directory: `proj_cand_40b4510149ac6d30_20260924_180501`.
* **Database Ledger (`data/ideation.db`):**
  * Table `batch_candidate_acceptances` has **14 accepted records** for `batch_20260924_180345_680936`.
  * Candidate 1: `cand_40b4510149ac6d30` -> `proj_cand_40b4510149ac6d30_20260924_180501` (exported to `output/`).
  * Candidate 2: `cand_13d73c8011b03339` -> `proj_cand_13d73c8011b03339_20260924_180553` (exported to `output/batch_20260924_180345_680936/` root).
  * Candidates 3–14: Exported to subdirectories in `output/batch_20260924_180345_680936/`.
* **Resolution of File-Lock Uncertainty:**
  * Prior handoffs claimed `proj_cand_40b4510149ac6d30_20260924_180501` remained in `output/` because it was "locked during file movement".
  * **Finding:** There is **NO file-movement logic** in `batch_orchestrator.py`, and no Windows file-lock exception or OS error exists in any logs or database records.
  * Prior to commit `70b8abe`, `BatchOrchestrator` passed `output_directory=self.output_dir` (`output/`), so candidate 1 was written to `output/`. Subsequent candidates were written to `batch_folder`.
  * Therefore, the "file-lock during movement" hypothesis is **unconfirmed / speculative**.

---

## Verification Evidence Table

| Check Name | Command | Date / Context | Observed Result | Status |
| :--- | :--- | :--- | :--- | :---: |
| Pytest Full Suite | `python -m pytest -q` | 2026-09-28 (Milestone 12 Run) | **607 passed, 0 failed, 1 warning (1 deselected)** | **`OFFLINE_VERIFIED`** |
| Pytest M1 Reproductions | `pytest tests/test_audit_repair_m1_reproduction.py -v` | 2026-09-25 | **5 passed, 0 failed** | **`OFFLINE_VERIFIED`** |
| Pytest M2 Research | `pytest tests/test_audit_repair_m2_research.py -v` | 2026-09-25 | **9 passed, 0 failed** | **`OFFLINE_VERIFIED`** |
| Pytest M3 Validation | `pytest tests/test_audit_repair_m3_validation.py -v` | 2026-09-25 | **11 passed, 0 failed** | **`OFFLINE_VERIFIED`** |
| Pytest M4 Coordinator | `pytest tests/test_audit_repair_m4_coordinator.py -v` | 2026-09-25 | **11 passed, 0 failed** | **`OFFLINE_VERIFIED`** |
| Pytest M5 Budgets & Accounting | `pytest tests/test_audit_repair_m5_budgets_and_accounting.py -v` | 2026-09-25 | **11 passed, 0 failed** | **`OFFLINE_VERIFIED`** |
| Pytest M6 Discovery Briefs & Hooks | `pytest tests/test_audit_repair_m6_discovery_briefs_and_hooks.py -v` | 2026-09-25 | **9 passed, 0 failed** | **`OFFLINE_VERIFIED`** |
| Pytest M7 Scripts & Fidelity | `pytest tests/test_audit_repair_m7_scripts_and_fidelity.py -v` | 2026-09-25 | **9 passed, 0 failed** | **`OFFLINE_VERIFIED`** |
| Pytest M8 Storyboard Prompts | `pytest tests/test_audit_repair_m8_storyboard_prompts.py -v` | 2026-09-27 | **12 passed, 0 failed** | **`OFFLINE_VERIFIED`** |
| Pytest M9 Reviewers & Calibration | `pytest tests/test_audit_repair_m9_reviewers_and_calibration.py -v` | 2026-09-27 | **12 passed, 0 failed** | **`OFFLINE_VERIFIED`** |
| Pytest M10 Targeted Revision Loop | `pytest tests/test_audit_repair_m10_revision_loop.py -v` | 2026-09-27 | **9 passed, 0 failed** | **`OFFLINE_VERIFIED`** |
| Pytest M11 Batch Exports | `pytest tests/test_audit_repair_m11_batch_exports.py -v` | 2026-09-27 | **16 passed, 0 failed** | **`OFFLINE_VERIFIED`** |
| Pytest M12 Live Readiness | `pytest tests/test_audit_repair_m12_live_readiness.py -v` | 2026-09-28 (Current) | **12 passed, 0 failed** | **`OFFLINE_VERIFIED`** |
| Ruff Code Lint | `ruff check app tests` | 2026-09-28 (Current) | All checks passed (0 errors) | **`OFFLINE_VERIFIED`** |
| Ruff Formatter | `ruff format --check app tests` | 2026-09-28 (Current) | 135 files inspected; clean | **`OFFLINE_VERIFIED`** |
| Safe Extraction & Inventory | `python scratch/safe_extract_audit_zip.py` | 2026-09-25 | SHA-256 verified; 13/13 packages discovered | **`OFFLINE_VERIFIED`** |
| Historical Test Claim | `python -m pytest -q` | 2026-09-24 (Prior Session) | 545 passed reported | `REPORTED_PREVIOUS_RESULT` |
| Live Batch Run | `python -m app batch-generate ... --live` | 2026-09-24 | 14/14 accepted; 13 in archive | `LIVE_VERIFIED` (Infra) / `OPEN` (Evidence) |
