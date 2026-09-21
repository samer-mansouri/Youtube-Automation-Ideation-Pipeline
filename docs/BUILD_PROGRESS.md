# Build Progress Tracker — Future Science Shorts Engine

This tracker records the implementation status of all fifteen sequential build stages.

| Stage | Deliverable / Focus | Status | Tests Passed | Notes |
| :---: | :--- | :---: | :---: | :--- |
| **01** | **Repository foundation, packaging, offline test baseline** | **Complete** | Yes | pyproject.toml, app modules, zero-network CLI, conftest guard, secret protection |
| **02** | **Configuration, safe secret import, redacted diagnostics** | **Complete** | Yes | Pydantic settings, lazy loading, `setup_env_from_keys.py`, redactor, 55 tests passing |
| **03** | **Typed domain models and shared text utilities** | **Complete** | Yes | Pydantic v2 schemas, draft schemas, Unicode tokenizer, trigger offset matching, 78 tests passing |
| **04** | **SQLite storage, cache, persistent usage budgets** | **Complete** | Yes | SQLAlchemy 2, WAL pragmas, candidate upsert, shortlist snapshots, cache isolation, quota ledgers, 101 tests passing |
| **05** | **RSS ingestion and configurable feed registry** | **Complete** | Yes | 9 seed feeds, academic triage, bounded matching, conditional caching, offline fixtures, 121 tests passing |
| **06** | **NASA topic adapter** | **Complete** | Yes | APOD metadata adapter, bounded lookback, safe key handling, caching, offline fixtures, 141 tests passing |
| **07** | **SearXNG-only Docker setup and budgeted web search** | **Complete** | Yes | compose.yml (127.0.0.1:8080), setup_searxng.py, SearxngClient, TavilyClient, WebSearchService; live container verified, 158 tests passing |
| **08** | **YouTube public-metadata research with quota limits** | **Complete** | Yes | search.list & videos.list, quota segregation, lifetime rate metrics, 174 tests passing |
| **09** | **Candidate normalization, filtering, ranking** | **Complete** | Yes | URL canonicalizer 1.0, 3-pillar filter, explainable 0-100 scoring, top-5 frozen boundary, 189 tests passing |
| **10** | **Explainable exact and near-duplicate detection** | **Complete** | Yes | Lexical/shingle engine, exact hashes, rejection lookback window, multi-stage checks, 208 tests passing |
| **11** | **Safe source retrieval, research, claim grounding** | **Complete** | Yes | SSRF/DNS-rebinding defense, OpenAI gateway (`gpt-4o-mini`), factual claim verification, 238 tests passing |
| **12** | **Hook generation and selection** | **Complete** | Yes | 7 archetypes, CREATIVE routing (`gpt-4o`), deterministic checks, factual gates, 253 tests passing |
| **13** | **Script variants and adaptive image-prompt storyboard** | **Complete** | Yes | 2-3 variants, verbatim hook beat 1, 155 WPM metrics, adaptive 6-14 scenes (9:16), trigger re-anchoring, zero-gap adjacent spans, 272 tests passing |
| **14** | **Validation, quality checks, bounded generation workflow** | **Complete** | Yes | Structural rules, evidence audit, bounded retry loop, atomic JSON/MD export, 295 tests passing |
| **15** | **Final CLI wiring, exports, CI, documentation, acceptance** | **Complete** | Yes | Atomic exporter (`app/export/exporter.py`), failure diagnostics, CLI provider validation, GitHub Actions CI, full README rewrite, 347 tests passing (0 failures, 1 deprecation warning), ruff clean |

---

## Post-v1 Comprehensive Engineering Audit & Hardening (2026-09-19)
- **Status:** Complete.
- **Key Enhancements & Bug Fixes:**
  - **Non-Boolean Validation Statuses & Contradiction Resolution (`app/export/exporter.py`, `app/cli.py`, `app/models/diagnostics.py`)**: Introduced `ValidationLayerStatus` (`PASS`, `FAIL`, `BLOCKED`, `INCONCLUSIVE`, `NOT_APPLICABLE`, `LEGACY_UNVERIFIED`, `REQUIRED`) and `PackageValidationStatus` (`VALID`, `INVALID`, `NEEDS_REVIEW / INVALID_FOR_PRODUCTION`, `STRUCTURALLY_VALID_REQUIRES_REAUDIT`, `BLOCKED / INCOMPLETE_PACKAGE`). Eliminated false passing of dependent layers on diagnostic directories and transparently categorized legacy packages without `SemanticAuditStatus` as `STRUCTURALLY_VALID_REQUIRES_REAUDIT`.
  - **Cross-File Consistency Verification (`app/export/exporter.py`)**: `validate_exported_package` validates `candidate_id` and `project_id` across all 7 JSON files, teleprompter narration matching `payload.narration`, scene counts matching `payload.scenes`, and lexical topical coherence between candidate title/claim and narration/hook.
  - **Demo Package Alignment (`app/cli.py`)**: `handle_demo` uses dedicated Gliese 486 b candidate fixture aligning with fixture research and script models.
  - **Atomic Exporter Pre-Move Validation**: `_validate_temp_files` enforces `validate_exported_package` before the atomic rename to final output.
  - **Multi-Passage Document Assembly (`app/research/service.py`)**: Assembles all passages from `relevant_passages` into the extraction prompt rather than truncating at passage 0.
  - **4-Tier Excerpt Match Classification (`app/research/service.py`)**: Multi-tier matching (`EXACT`, `NORMALIZED_EXACT`, `FUZZY_CANDIDATE`, `NOT_FOUND`), strictly rejecting fuzzy-only matches as grounded factual citations.
  - **Semantic Audit Status & 10 Deterministic Checks (`app/validation/claim_audit.py`)**: Added `SemanticAuditStatus` and checks for numerical distortions, dropped negations, possibility vs certainty, correlation vs causation, specialized domain overclaiming, stemmed citation attribution, dropped qualifications, fuzzy-only evidence exclusion, and contradicted research.
  - **Layered Validation Reporting (`app/export/exporter.py`, `app/cli.py`)**: 9-layer diagnostic reporting with explicit non-viewer disclaimer for editorial rubrics.
  - **Integration Failure Resiliency (`tests/test_integration_failures.py`)**: Verified RSS, NASA 404/429/timeout, SearXNG, Tavily 401/429, YouTube quota 403 degradation, OpenAI timeout, cache TTL, and atomic export cleanup.
- **Test Suite**: 363 offline tests passing across 29 test suites (100% pass rate, 0 failures, 0 errors).
- **Lint**: `ruff check .` clean across entire codebase.
- **Audit Documentation**: `AUDIT_REPORT.md` and `audit_verification_summary.txt` updated and published.

## Stage 15/Harden: Root-Cause Validation, Storyboard & Provenance Repair (2026-09-20)
- **Status:** Complete.
- **Key Enhancements & Bug Fixes:**
  - **10-Layer Validation & Source Integrity Layer (`app/export/exporter.py`)**: Added Layer 10 (Source Integrity) to verify primary candidate URL status, HTTP 404 fallback degradation, live package fixture contamination, and source document ID presence in `sources.md`.
  - **Storyboard Trigger Phrase & Beat Boundary Repair (`app/generation/storyboard.py`, `app/validation/storyboard_audit.py`)**: Automatic repair of missing trigger phrases in scene narration beats; post-generation storyboard factual audit checking for entity class contradictions, unqualified lab scenes, and speculative claims.
  - **Database Quarantine Tooling & Per-Mode DB Isolation (`app/storage/quarantine.py`, `app/storage/repository.py`, `app/cli.py`)**: Reversible CLI quarantine tool (`python -m app quarantine`) with SQLite database backup and `--dry-run` support. Dedicated per-mode database isolation (`demo_ideation.db` for offline/fixtures vs `ideation.db` for live generation).
  - **Immutable Sighting Origin & Provenance Deduplication (`app/models/candidate.py`, `app/storage/models.py`)**: Stored `origin_mode` on every candidate sighting and source document. Refined provenance deduplication to match `(provider_name, provider_item_id, retrieved_at)` to preserve legitimate repeated sightings.
  - **Script Variant Sync (`app/export/exporter.py`)**: Ensured `chosen_variant` in `script_variants.json` is updated to match final `payload.narration` post-rewrite.
- **Test Suite**: 387 offline tests passing across all active test suites (100% pass rate, 0 failures)

## Stage 16: Batch Generation V1 Implementation & Live Verification (2026-09-20)
- **Status:** Complete.
- **Key Enhancements & Bug Fixes:**
  - **Batch Orchestrator & Pool Expansion (`app/workflow/batch_orchestrator.py`, `app/cli.py`)**: Implemented `BatchOrchestrator` wrapping the single-candidate pipeline without duplicating logic. Added `--pool-size` parameter (`pool_size >= max(target * 2, max_attempts)`), removing the 5-candidate bottleneck.
  - **Immutable Candidate Pool & Persistence (`app/models/batch.py`, `app/storage/models.py`)**: Persisted immutable ordered frozen candidate pools and atomic execution checkpoints in SQLite `batch_runs` and `batch_candidate_acceptances`.
  - **Atomic CLI & Checkpoint Resume (`app/cli.py`, `app/workflow/batch_orchestrator.py`)**: Added `python -m app batch-generate` with `--resume`, `--target`, `--max-attempts`, `--pool-size`, and `--live`. Supports atomic SIGINT/SIGTERM recovery.
  - **Budget Tracker Integration (`app/workflow/budget_tracker.py`, `app/providers/llm.py`)**: Integrated `BatchBudgetTracker` for hard ceilings (`--max-openai-calls`, `--max-tavily-calls`, `--max-youtube-units`), enforcing pre-call checks and raising `BUDGET_EXHAUSTED`.
  - **Prompt & Validation Hardening (`app/generation/scripts.py`, `app/generation/storyboard.py`, `app/research/service.py`)**: Reinforced verbatim claim excerpt extraction, qualified scientific caveat preservation, and mandatory scientific cautions for non-observational lab scenes and speculative features.
  - **Batch Summary & Artifact Export (`app/workflow/batch_orchestrator.py`)**: Atomic export of `batch_summary.json` and `batch_summary.md` in output batch directory detailing target progress, attempted candidates, usage summary, terminal states (`TARGET_REACHED`, `MAX_ATTEMPTS_REACHED`, `BUDGET_EXHAUSTED`, `DEGRADED_HALT`), and rejected records.
- **Offline & Live Verification Summary:**
  - **Pytest Suite**: 402 / 402 offline tests PASSED (100% pass rate, 0 failures, 0 errors).
  - **Offline Batch Generation (`--target 14 --max-attempts 30 --pool-size 35`)**: Exited code `0`, `TARGET_REACHED` (14/14 machine-valid packages exported, 14/14 passing all 10 validation layers).
  - **Controlled Live Smoke Test (`--target 1 --live`)**: Exited code `0`, `TARGET_REACHED` (`batch_20260920_192725_371842`), exported project `proj_cand_a7121263bf60a3eb_20260920_193550` independently verified as `STATUS: MACHINE_VALID_READY_FOR_REVIEW` across all 10 validation layers.
  - **Secret Protection**: Verified `keys.txt` and `.env` remain untracked and gitignored.
- **Lint**: `ruff check app tests` clean (0 errors).

---

## Milestone 1: Trustworthy Evaluation and Reproducible Baseline (2026-09-21)
- **Status:** Complete.
- **Key Enhancements & Bug Fixes:**
  - **Eliminated Fabricated Fallback Scores (`app/validation/quality.py`)**: Removed `_deterministic_fallback_quality`, ensuring LLM/evaluator failures result in `EvaluationStatus.FAILED` or `BLOCKED` instead of disguising errors as an editorial PASS score (~85.0).
  - **Strict 9-Dimension Rubric Schema Boundary (`app/validation/quality.py`)**: Implemented `validate_rubric_scores`, verifying finite float scores in [0.0, 100.0], presence of all 9 required criteria (`hook_clarity`, `curiosity`, `mechanism_clarity`, `narrative_progression`, `payoff`, `global_english_readability`, `visual_feasibility`, `originality`, `scientific_fidelity`), and Python aggregate score recomputation.
  - **Explicit Evaluator & Provider Selection (`app/workflow/orchestrator.py`)**: Disallowed silent fallback to `FixtureLLMProvider` in live mode (`is_fixture_demo=False`), raising an explicit `ValueError` when `llm_gateway` is unconfigured. Defaulted `WorkflowContext.is_fixture_demo` to `True` for offline fixture runs.
  - **Truthful Status Propagation Across Layers (`app/export/exporter.py`)**: Updated Layer 8 (`editorial_assessment`) validation logic. Missing evaluation yields `BLOCKED` or `NOT_APPLICABLE` (for diagnostic runs); missing 9-dimension rubric evidence or version yields `LEGACY_UNVERIFIED`; failed evaluation yields `FAIL`.
  - **Reproducible Baseline Evaluation Dataset (`tests/fixtures/baseline_eval/12_baseline_cases.json`, `tests/test_evaluation_baseline.py`)**: Established a 12-case labeled evaluation fixture dataset covering positive cases and specific defect types (unsupported certainty, wrong entity, irrelevant citation, weak hook, absent payoff, scene mismatch, ambiguous trigger, valid paraphrase, out-of-range rubric, missing dimension, duplicate dimension, budget exhaustion). Explicitly labeled with `is_test_fixture=True` and `held_out_subset=True`.
- **Offline & Live Verification Summary:**
  - **Pytest Suite**: 417 / 417 offline tests PASSED (100% pass rate, 0 failures, 0 errors).
  - **Ruff Code Formatting & Quality**: Clean (`ruff check .`, `ruff format --check .`, `git diff --check` passed with exit code 0).
  - **Live Calls**: Application live calls = 0.
- **Report Documentation**: `docs/milestones/01_trustworthy_baseline.md` published.

---

## Milestone 2: Strong Generation Prompts and Evidence-Backed LLM Reviews (2026-09-21)
- **Status:** Complete.
- **Key Enhancements & Bug Fixes:**
  - **Versioned Prompts & Creative Principles (`app/generation/`)**: Upgraded system prompts to Version 2.0 across hooks (`HOOK_SYSTEM_PROMPT`), scripts (`SCRIPT_SYSTEM_PROMPT`), storyboard (`STORYBOARD_SYSTEM_PROMPT`), research (`RESEARCH_SYSTEM_PROMPT`), and review modules. Enforced global English, concrete verbs/nouns, clear hook promises, understandable cause/mechanism, advancing beats, substantive payoff, optional seamless loop semantics, and 9:16 vertical visual prompts.
  - **Structured Evidence-Backed Review (`app/validation/evidence_review.py`, `app/models/drafts.py`)**: Added `StructuredReviewFindingDraft` and `StructuredReviewReportDraft` schemas. Built structured evidence review service inspecting hooks, script, scenes, and research ledger together.
  - **Prompt Injection Defense (`app/validation/evidence_review.py`, `app/research/service.py`)**: Wrapped retrieved source document passages and generated draft artifacts in `<untrusted_source_content>` and `<untrusted_draft_content>` blocks to prevent indirect prompt injection.
  - **Python Finding Span, ID & Coverage Validation (`app/validation/evidence_review.py`)**: Validates in Python that returned finding `stable_id` values and `exact_span` text exist in target artifacts, and checks review completeness across all script beats and storyboard scenes. Reviewer failure or incomplete coverage fails machine acceptance.
- **Offline Verification Summary:**
  - **Pytest Suite**: 422 / 422 offline tests PASSED (100% pass rate, 0 failures, 0 errors).
  - **Ruff Code Formatting & Quality**: Clean (`ruff check .`, `ruff format --check .`, `git diff --check` passed with exit code 0).
  - **Live Calls**: Application live calls = 0.
- **Report Documentation**: `docs/milestones/02_generation_and_evidence_reviews.md` published.


