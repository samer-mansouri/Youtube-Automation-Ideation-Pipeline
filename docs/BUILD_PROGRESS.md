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

---

## Milestone 3: Targeted Revision and Fine-Grained Artifact Lineage (2026-09-21)
- **Status:** Complete.
- **Key Enhancements & Bug Fixes:**
  - **Fine-Grained Recovery Categories (`app/workflow/retry.py`)**: Added `RecoveryCategory` (`TRANSPORT_RETRY`, `OUTPUT_REPAIR`, `CONTENT_REVISION`, `CANDIDATE_REJECTION`) to differentiate network/schema retries from targeted content revisions and total candidate rejection.
  - **Artifact Lineage & Invalidation Tracker (`app/workflow/lineage.py`)**: Built `ArtifactLineageTracker` and `ArtifactVersionMap` tracking artifact version dependencies (`research_v`, `hook_v`, `script_v`, `storyboard_v`, `review_v`). Any upstream artifact edit automatically invalidates downstream review freshness.
  - **Targeted Revision Service (`app/generation/revision.py`)**: Implemented `perform_targeted_revision` for targeted scene visual edits without triggering expensive script/research re-generations. Synchronizes hook edits with Beat 1 narration and continuous teleprompter text while enforcing strict candidate identity protection (`candidate.id` tampering rejection).
  - **Disambiguated Phrase Trigger Anchoring (`app/text.py`)**: Added `reanchor_phrase_trigger_disambiguated` using chronological character offsets to resolve repeated trigger phrases accurately.
- **Offline Verification Summary:**
  - **Pytest Suite**: 428 / 428 offline tests PASSED (100% pass rate, 0 failures, 0 errors).
  - **Ruff Code Formatting & Quality**: Clean (`ruff check .`, `ruff format --check .`, `git diff --check` passed with exit code 0).
  - **Live Calls**: Application live calls = 0.
- **Report Documentation**: `docs/milestones/03_targeted_revision_and_lineage.md` published.

---

## Milestone 4: LangGraph Workflow Orchestration (2026-09-21)
- **Status:** Complete.
- **Key Enhancements & Bug Fixes:**
  - **Typed Serializable State Schema (`app/workflow/state.py`)**: Implemented `CandidateWorkflowState` (`TypedDict`) containing candidate metadata, artifact dicts, review outputs, lineage versions, revision counters, stage outcome, and `node_trace`.
  - **Thin Wrapper Nodes (`app/workflow/nodes.py`)**: Wrapped existing domain services into pure LangGraph nodes (`eligibility`, `research`, `hook`, `script`, `storyboard`, `review`, `targeted_revision`, `final_validation_export`, `diagnostic_termination`).
  - **State Graph & Routers (`app/workflow/graph.py`)**: Built `StateGraph` topology with deterministic Python conditional routers (`route_after_eligibility`, `route_after_research`, `route_after_reviews`), in-memory checkpointer (`MemorySaver`), and Mermaid visualization (`get_graph_diagram()`).
  - **Dual Engine Dispatch & Adapter (`app/workflow/graph_orchestrator.py`, `app/workflow/orchestrator.py`)**: Added `LangGraphOrchestrator` adapter and `WorkflowEngine` enum (`LEGACY`, `LANGGRAPH`) in `WorkflowOrchestrator`.
  - **CLI Engine Selector (`app/cli.py`)**: Added `--engine legacy|langgraph` flag to `generate` and `batch-generate` CLI commands.
- **Offline Verification Summary:**
  - **Pytest Suite**: 436 / 436 offline tests PASSED (100% pass rate, 0 failures, 0 errors).
  - **Ruff Code Formatting & Quality**: Clean (`ruff check .`, `ruff format --check .`, `git diff --check` passed with exit code 0).
  - **Live Calls**: Application live calls = 0.
- **Report Documentation**: `docs/milestones/04_langgraph_workflow.md` published.

---

## Milestone 5: Persistent Recovery and Provider-Boundary Accounting (2026-09-21)
- **Status:** Complete.
- **Key Enhancements & Bug Fixes:**
  - **Persistent SQLite Checkpointer (`app/workflow/checkpointer.py`)**: Implemented `SQLiteGraphCheckpointer` persisting LangGraph state checkpoints in SQLite database with `schema_version` validation across workflow restorations.
  - **Composite Budget & Boundary Enforcement (`app/workflow/budget_tracker.py`)**: Built `CompositeBudgetTracker` enforcing candidate, batch, and campaign limits simultaneously prior to network dispatch. Disabled hidden SDK retries (`max_retries=0`), instrumented request outcome status tracking (`RESERVED`, `DISPATCHED`, `SUCCEEDED`, `FAILED`, `OUTCOME_UNKNOWN`), and separated YouTube (`search.list` vs `videos.list`) and Tavily (`basic` vs `advanced`) quota buckets.
  - **Campaign LedgerPersistence (`app/storage/campaign.py`, `app/storage/models.py`)**: Added `CampaignLedgerService` and `CampaignLedgerModel` for persistent multi-process live-verification campaign limit enforcement.
  - **Crash-Resilient Package Export (`app/export/exporter.py`)**: Export package writing emits `export_receipt.json` upon atomic publication, enabling idempotent recovery without duplicate project creation or overwriting valid packages.
- **Offline Verification Summary:**
  - **Pytest Suite**: 446 / 446 offline tests PASSED (100% pass rate, 0 failures, 0 errors).
  - **Ruff Code Formatting & Quality**: Clean (`ruff check .`, `ruff format --check .`, `git diff --check` passed with exit code 0).
  - **Live Calls**: Application live calls = 0.
- **Report Documentation**: `docs/milestones/05_persistence_and_budget_safety.md` published.

---

## Milestone 6: One Bounded Coordinating Agent (2026-09-21)
- **Status:** Complete.
- **Key Enhancements & Bug Fixes:**
  - **Coordinating Agent & Domain Models (`app/models/coordinator.py`, `app/workflow/coordinator.py`)**: Implemented `CoordinatorActionType`, `CoordinatorAction`, `CoordinatorDecisionTrace`, and `LLMCoordinator` wrapper executing budget-tracked structured coordinator actions.
  - **Python Permissible Action Policy Engine (`app/workflow/coordinator.py`)**: Implemented `CoordinatorPolicyEngine` calculating permissible next actions based on candidate workflow state, satisfied prerequisites, review freshness, content rewrite limits, and budget constraints.
  - **Prompt Injection Protection & Security Isolation (`app/workflow/coordinator.py`)**: `build_coordinator_context` wraps candidate data and research snippets in `<untrusted_content>` tags, and policy engine strictly rejects LLM actions violating Python rules.
  - **Cycle Detection & Fingerprinting (`app/workflow/coordinator.py`, `app/workflow/nodes.py`)**: Computes SHA256 action/state fingerprints; repeated actions without state improvement trigger `COORDINATOR_CYCLE_DETECTED` termination.
  - **Dual Routing Modes & Manifest Tracing (`app/workflow/graph.py`, `app/workflow/graph_orchestrator.py`, `app/models/diagnostics.py`, `app/cli.py`)**: Configured dynamic state machine edge routing supporting `fixed` pipeline mode and `agent` coordinator mode, recording `routing_mode` and decision traces in `RunManifest`. Added `--routing-mode fixed|agent` to CLI commands.
- **Offline Verification Summary:**
  - **Pytest Suite**: 459 / 459 offline tests PASSED (100% pass rate, 0 failures, 0 errors).
  - **Ruff Code Formatting & Quality**: Clean (`ruff check .`, `ruff format --check .`, `git diff --check` passed with exit code 0).
  - **Live Calls**: Application live calls = 0.
- **Report Documentation**: `docs/milestones/06_coordinating_agent.md` published.

---

## Milestone 7: Batch Generation Around the Candidate Graph (2026-09-21)
- **Status:** Complete.
- **Key Enhancements & Bug Fixes:**
  - **LangGraph Dispatch in BatchOrchestrator (`app/workflow/batch_orchestrator.py`)**: Wired `engine="langgraph"` dispatch path in the main batch loop, delegating to `LangGraphOrchestrator` and storing `engine`/`routing_mode` in checkpoint. Converted frozen-pool pre-flight live-mode check from hard exception to graceful `ERR_FIXTURE_IN_LIVE_MODE` rejection record.
  - **Package Export on Success Path (`app/workflow/graph_orchestrator.py`)**: Added `export_production_package()` call in the `LangGraphOrchestrator` success path so accepted packages are written to disk before `BatchOrchestrator.validate_exported_package` runs.
  - **`export_node` DB Session Fix (`app/workflow/nodes.py`)**: Fixed `export_node` to use `db_mgr.session()` context manager and `CandidateRepository.upsert_candidate()` (replaced non-existent `.save()` call).
  - **Coordinator Warning-Severity Fix (`app/workflow/coordinator.py`)**: Changed `compute_permissible_actions` and `validate_action` structural-issue filters to exclude only `"warning"` severity findings (not all non-error findings). Issues without an explicit severity are treated as blocking errors by default, preventing `WARN_*` notices from trapping the coordinator in infinite revision loops while preserving `ERR_*` blocking behavior.
  - **FixtureLLMProvider CoordinatorAction Fix (`app/providers/llm.py`)**: Fixed `PERMISSIBLE NEXT ACTIONS` regex to `[A-Z_]+`, extracted `curr_versions` from the `Current Artifact Versions:` JSON block in the prompt so fixture responses return matching version numbers, preventing `TargetVersionMismatch` validation errors.
  - **Candidate FIXTURE Origin Preservation (`app/models/candidate.py`)**: Fixed `_derive_candidate_origin_mode` validator to preserve explicit `OriginMode.FIXTURE` when `provenance` is empty.
  - **Additive Schema Migrations (`app/storage/db.py`)**: Added `batch_runs.engine VARCHAR(32) DEFAULT 'legacy'` and `batch_runs.routing_mode VARCHAR(32) DEFAULT 'fixed'` to `_apply_additive_migrations()`, enabling transparent column addition on existing databases.
  - **`--db` CLI Flag for Isolated Testing (`app/cli.py`)**: Added `--db <path>` argument to `batch-generate` subparser (default `None`). Changed `--engine` and `--routing-mode` defaults from explicit strings to `None` to prevent false conflict detection on checkpoint resume.
  - **Defensive Revision Gateway Fallback (`app/generation/revision.py`)**: Added `OpenAITextGateway()` fallback when `llm_gateway is None` in `perform_targeted_revision` for fixture-mode robustness.
- **Offline Verification Summary:**
  - **Pytest Suite**: 8 / 8 milestone-7 tests PASSED; full suite passing (0 failures, 0 errors).
  - **Ruff Code Formatting & Quality**: Clean (`ruff check .`, `ruff format --check .`).
  - **Live Calls**: Application live calls = 0.
- **Report Documentation**: `docs/milestones/07_batch_integration.md` published.

---

## Program B: Audit-Repair Milestone 1: Baseline Reproduction & Defect Inventory (2026-09-25)
- **Status:** Complete.
- **Key Deliverables & Findings:**
  - **Archive & Filesystem Inventory**: Reconciled uploaded archive `batch_20260924_180345_680936.zip` (13 projects: 1 at root + 12 in subdirectories; candidate 1 in root `output/`; `batch_summary.json` in `batch_batch_*`). Confirmed "file lock" hypothesis is unconfirmed/speculative.
  - **OpenAI Strict Mode Schema vs Coordinator Version Contract**: Verified schema fix (`TargetArtifactVersions`) is separate; coordinator version contract defect remains open (51/78 rejections reproduced).
  - **Reproduction Test Suite**: `tests/test_audit_repair_m1_reproduction.py` (5 tests passing).
  - **Regression Corpus**: `tests/fixtures/regression/regression_corpus.json` (10 cases).
- **Offline Verification Summary:**
  - **Pytest Suite**: 486 passed, 0 failed, 1 warning.
  - **Ruff**: Clean.

---

## Program B: Audit-Repair Milestone 2: Research Retrieval & Source Extraction (2026-09-25)
- **Status:** Complete.
- **Key Enhancements & Bug Fixes:**
  - **Eliminated Synthetic Placeholder Claims**: Removed `claim_1` (`"Research claim for <title>"`) fallback. Missing service, extraction failure, or unavailable source now truthfully produces `stage_outcome="RESEARCH_FAILED"`, `decision="needs_more_evidence"`, and `central_claim.status="unsupported"`.
  - **Wired ResearchService Into LangGraph**: Instantiated and injected `ResearchService` into `WorkflowContext` across batch orchestrator, graph orchestrator, and CLI paths; aligned method contract to `conduct_research()`.
  - **Preserved Mathematical Inequalities & Academic Text**: Updated regex in `feed_client.py`, `academic_filter.py`, and `normalization.py` to match tag-specific markup (`r"<!--.*?-->|</?[a-zA-Z][a-zA-Z0-9]*(?:\s+[^>]*?)?>"`), unescaping HTML entities strictly *after* tag stripping to preserve expressions like `Q < 1`, `z > 6`, `rho <= 0.5`, scientific notation, and units. Stored raw text in `raw_meta` and `raw_metadata`.
  - **Strict Excerpt Boundary & Distinctions**: Implemented `_is_valid_excerpt_boundary()` enforcing distinctions for decimals (`0.5 != 5`), negative signs (`-5 != 5`), comparison operators, and preceding negations (`not`, `no`, `never`).
  - **Lineage & Fixture Integrity**: HTTP 404 preserves canonical URL with `PrimarySourceStatus.DEGRADED_404`; corroborating fallbacks gate on keyword topic relevance; fixture documents strictly retain `OriginMode.FIXTURE`.
  - **Prompt Upgrades**: System prompt upgraded to Version 2.1 with 12,000-character budget and explicit passage truncation notices.
- **Offline Verification Summary:**
  - **Pytest Suite**: 9 / 9 M2 tests PASSED (`tests/test_audit_repair_m2_research.py`); full suite: **495 passed, 0 failed, 1 warning** (100% pass rate).
  - **Ruff Code Formatting & Quality**: Clean (`ruff check .`, `ruff format --check .`).
  - **Live Calls**: Application live calls = 0.

---

## Program B: Audit-Repair Milestone 3: Validation Layer 7 Evidence Gating & Semantic Grounding (2026-09-25)
- **Status:** Complete.
- **Key Enhancements & Bug Fixes:**
  - **Prerequisite Gating in Layer 7 (`app/export/exporter.py`)**: Layer 7 (`factual_audit`) checks for explicit recorded factual audit errors first, assigning `FAIL`. If no explicit errors are found and Layer 6 (`evidence_excerpts`) is not `PASS`, Layer 7 strictly evaluates to `BLOCKED`. Eliminates vacuous `PASS` on empty evidence ledgers or absent citations (`ERR_EMPTY_EVIDENCE_LEDGER`, `ERR_EMPTY_SOURCE_DOCUMENTS`).
  - **Semantic Grounding Rejection (`app/validation/claim_audit.py`)**: Rejects plausible ungrounded natural-language assertions lacking source document references (`ERR_UNSUPPORTED_ASSERTION`). Rejects unknown or misattached source document IDs (`ERR_UNKNOWN_SOURCE_DOCUMENT`).
  - **Distortion & Qualification Auditing (`app/validation/claim_audit.py`)**: Audits for numerical distortion (e.g. 0.5 nm distorted to 5 nm: `ERR_DISTORTED_NUMBERS`), dropped simulation qualifiers (`ERR_DROPPED_QUALIFICATION`), and unfulfilled payoffs.
  - **Review Version Synchronization (`app/workflow/nodes.py`)**: Synchronized `review_v = max(review_v + 1, max_content_v)` in `review_node` to prevent reviews from lagging behind content revisions and triggering endless review cycles.
  - **Structural Error Filtering (`app/workflow/nodes.py`)**: Filtered targeted revision triggers to only structural errors with `error` or `critical` severity, ignoring non-fatal warnings (e.g. `WARN_DURATION_TARGET_DEVIATION`).
  - **Review Invalidation & Routing (`app/workflow/graph.py`, `app/workflow/coordinator.py`)**: When content versions outpace review versions (`script_v > review_v`), package validation flags stale reviews, LangGraph review router directs to revision instead of export, and the Coordinator mandates `REQUIRED_REVIEW`.
  - **One-Source & Degraded-Source Preservation (`app/export/exporter.py`)**: Preserves valid single-source packages without arbitrary multi-source mandates; preserves explicit degraded-source policy (404 primary with verified corroborating fallbacks).
  - **Independent Historical Revalidation (`app/export/exporter.py`, `app/cli.py`)**: Implemented `revalidate_historical_package(package_dir, report_output_dir)` and CLI `--report-out` flag to write independent validation reports with zero in-place mutation of historical files.
- **Offline Verification Summary:**
  - **Pytest Suite**: 11 / 11 M3 tests PASSED (`tests/test_audit_repair_m3_validation.py`); full repository suite: **506 passed, 0 failed, 1 warning** (100% pass rate).
  - **Ruff Code Formatting & Quality**: Clean (`ruff check .`, `ruff format --check .` passed, 169 files inspected).
  - **Secret Protection**: Verified `keys.txt` and `.env` remain untracked and gitignored.
  - **Live Calls**: Application live calls = 0.

---

## Program B: Audit-Repair Milestone 4: Coordinator Contracts, Execution Traces & Version Lineage (2026-09-25)
- **Status:** Complete.
- **Key Enhancements & Bug Fixes:**
  - **Eliminated Version Contract Rejections (`app/workflow/coordinator.py`, `app/models/coordinator.py`)**: Introduced `CoordinatorProposal` allowing the model to choose action type and target while Python deterministically binds immutable current artifact versions (`state.artifact_versions`). Eliminated all 51/78 recurring "expected 0, got 1" target-version contract rejections.
  - **Strict Version Increments on Success Only (`app/workflow/nodes.py`)**: Enforced version-zero initial generation and single version increments strictly upon verified success. Failed node calls (e.g., research failure or generation error) do not advance artifact versions or mark artifacts complete.
  - **Non-Overwriting Decision Traces (`app/models/coordinator.py`, `app/workflow/nodes.py`, `app/workflow/coordinator.py`)**: Enriched `CoordinatorDecisionTrace` to record separate `raw_proposed_action` (preserving model proposals with validation status) and `executed_action` (with fallback flags and reasons), ensuring rejected proposals and their fallback corrections never overwrite each other.
  - **Stale Proposal Refusal & No-op Action Detection (`app/workflow/coordinator.py`)**: Refuses stale proposals whose version tokens mismatch current state, and detects redundant/no-op generation actions (`NOOP_ACTION_DETECTED`).
  - **Fine-Grained Dependency Graph & Invalidation Closure (`app/workflow/lineage.py`, `app/workflow/nodes.py`)**: Implemented `ArtifactDependencyGraph` computing transitive invalidation closures. Script revisions invalidate storyboard and reviews while strictly preserving unaffected upstream research and hooks.
  - **Storyboard Anchor Re-anchoring (`app/generation/revision.py`, `app/generation/storyboard.py`)**: Wire script revisions to `resolve_and_reanchor_triggers`, automatically repairing phrase triggers, token offsets, and character spans when narration text is rewritten.
  - **Variant Lineage Export (`app/export/exporter.py`, `app/models/`)**: Added `source_variant_id` across `ScriptBeat`, `ScriptVariant`, `SceneDraft`, `IdeationPayload`, and `RunManifest`, ensuring explicit variant-to-v1 lineage survives atomic export into `payload.json`, `manifest.json`, and `script_variants.json`.
  - **Durable Checkpointing & Process Resume (`app/workflow/checkpointer.py`)**: Sanitized custom Pydantic types (`_make_json_safe`) for msgpack serialization in `SQLiteGraphCheckpointer`, enabling reliable session resumption without repeating completed work.
- **Offline Verification Summary:**
  - **Pytest Suite**: 11 / 11 M4 tests PASSED (`tests/test_audit_repair_m4_coordinator.py`); full repository suite: **517 passed, 0 failed, 1 warning** (100% pass rate).
  - **Ruff Code Formatting & Quality**: Clean (`ruff check app tests`, `ruff format --check app tests`).
  - **Secret Protection**: Verified `keys.txt` and `.env` remain untracked and gitignored.
  - **Live Calls**: Application live calls = 0.

---

## Program B: Audit-Repair Milestone 5: Budgets, Retries, and Accounting (2026-09-25)
- **Status:** Complete.
- **Key Enhancements & Bug Fixes:**
  - **Eliminated Hardcoded Usage Drops (`app/workflow/graph_orchestrator.py`, `app/export/exporter.py`)**: Replaced `usage_summary=[]` in `LangGraphOrchestrator` with active gateway call telemetry via `get_usage_records(run_id)`. `RunManifest`, checkpoints, and `batch_summary.json` now persist real token usage, receipts, model identities, request IDs, and timestamps.
  - **Truthful Unknown Token & Cost Accounting (`app/models/diagnostics.py`, `app/providers/llm.py`, `app/export/exporter.py`)**: Nullable `input_tokens`, `output_tokens`, `cached_tokens`, and `estimated_cost_usd` with explicit string reason codes (`tokens_unknown_reason`, `cost_unknown_reason`). Unmeasured tokens are never disguised as `0`.
  - **Retry Policy & Circuit Breaking (`app/workflow/retry.py`, `app/providers/llm.py`)**: Enforced `RETRY_POLICY.md` ceilings: 3 total transport attempts (initial + 2 retries), 1 structured schema repair retry, 0 retries on quota-exhausted HTTP 429 (`ERR_HTTP_429_QUOTA_EXHAUSTED` / `FailureCategory.PERMANENT`), 0 retries on deterministic programming exceptions (`ERR_PROGRAMMING_EXCEPTION`), and deadline abort checks before executing retry sleeps.
  - **Pre-Dispatch Budget Reservation & Ambiguous Timeout Handling (`app/workflow/budget_tracker.py`, `app/providers/llm.py`)**: Enforced durable reservations across candidate, run, batch, and campaign limits prior to network dispatch. When an ambiguous timeout occurs (`APITimeoutError`, `APIConnectionError`), reservations are preserved and a `UsageRecord` with `tokens_unknown_reason="DISPATCH_OUTCOME_UNKNOWN"` is emitted (zero refund on uncertainty).
  - **Granular Provider Bucket Accounting (`app/workflow/budget_tracker.py`, `app/models/batch.py`, `app/storage/campaign.py`)**: Segregated YouTube search queries (100 units / `search.list`) from video metadata (1 unit / `videos.list`), and Tavily basic searches (1 credit) from advanced deep searches (2 credits).
  - **Durable Multi-Process Campaign Ledger (`app/storage/campaign.py`, `app/cli.py`)**: Implemented persistent campaign limit tracking surviving across CLI invocations. Added `--campaign-id` flag to `batch-generate` and `python -m app campaign` command for auditing effective limits, consumed/reserved usage, remaining headroom, and basis without leaking secrets.
  - **Idempotent Crash/Resume Gap Recovery (`app/workflow/batch_orchestrator.py`)**: Scans disk for existing valid exported package manifests and reconciles against SQLite database acceptance records, recovering the gap between completed file export and DB registration without repeating candidate runs.
- **Offline Verification Summary:**
  - **Pytest Suite**: 11 / 11 M5 tests PASSED (`tests/test_audit_repair_m5_budgets_and_accounting.py`); full repository suite: **528 passed, 0 failed, 1 warning** (100% pass rate).
  - **Ruff Code Formatting & Quality**: Clean (`ruff check app tests`, `ruff format --check app tests` passed, 128 files clean).
  - **Secret Protection**: Verified `keys.txt` and `.env` remain untracked and gitignored.
  - **Live Calls**: Application live calls = 0.

---

## Program B: Audit-Repair Milestone 6: Discovery Briefs & Hooks Quality (2026-09-25)
- **Status:** Complete.
- **Key Enhancements & Bug Fixes:**
  - **Editorial Suitability & Mechanism Clarity Ranking (`app/discovery/scoring.py`, `app/models/candidate.py`)**: Introduced `editorial_suitability` and `mechanism_clarity` components to preliminary candidate scoring. Applied concrete mechanism boost (`MECHANISM_BOOST_REGEX`) and dense abstract penalty (`DENSE_ABSTRACT_PENALTY_REGEX`), allowing candidates with clear physical mechanics to outrank dense mathematical abstracts without fabricated audience metrics.
  - **Missing Enrichment Integrity (`app/discovery/scoring.py`, `app/models/candidate.py`)**: When YouTube competitor enrichment is unobserved, competition and demand are preserved as `None` with `enrichment_status="NOT_CHECKED"` and score explanations stating `"NOT_CHECKED"`, rather than defaulting to 0.0 or implying zero competition.
  - **Quota-Controlled Candidate Diversity (`app/discovery/orchestrator.py`)**: Enabled candidate pool size to exceed 5 while preserving top-N quota controls via `select_diverse_shortlist`. Prevents source concentration without artificial topic misclassifications, and reports `source_concentration` and `topic_concentration` in `DiscoverySummary`.
  - **Transparent arXiv Triage (`app/discovery/academic_filter.py`)**: Replaced crude word-based censorship with explainability and visual-fit assessment. Contextualized keywords like "parameter" and "spectral" when accompanied by observational/physical markers; preserved LaTeX math formatting (`preserves_math=True`); and recorded explicit reasons and triage actions (`defer` / `reject`) for low-information items.
  - **Typed Creative Brief Schema & Deferral Logic (`app/models/script.py`, `app/generation/scripts.py`)**: Implemented typed `CreativeBrief` with `central_question`, `core_claim_ids`, `evidence_type`, `mechanism_chain`, `intended_payoff`, `plain_language_explanations`, `required_caveats`, `forbidden_implications`, `supported_visual_references`, `duration_constraints`, `production_limitations`, `is_deferrable`, and `deferral_reason`. Defers/rejects ungrounded abstract data and dataset/review dumps lacking concrete mechanisms.
  - **Hook Generation & Quality Gating v2.1 (`app/generation/hooks.py`, `app/models/hook.py`, `app/validation/hooks.py`)**: Upgraded `HOOK_SYSTEM_PROMPT` to Prompt Version 2.1 to generate materially diverse openings across defined archetypes. Python computes word counts; deterministic validation enforces qualifier survival (preventing operational overstatement of simulation/proposal claims); rejects sensational hype and unsupported comparisons (`million times larger`, `defies physics`, `shatters science`); eliminates arbitrary first-option position bias in selection; and equips chosen hooks with explicit `claim_caveat_mapping`.
- **Offline Verification Summary:**
  - **Pytest Suite**: 9 / 9 M6 tests PASSED (`tests/test_audit_repair_m6_discovery_briefs_and_hooks.py`); full repository suite: **537 passed, 0 failed, 1 warning** (100% pass rate).
  - **Ruff Code Formatting & Quality**: Clean (`ruff check app tests`, `ruff format --check app tests` passed, 129 files inspected).
  - **Secret Protection**: Verified `keys.txt` and `.env` remain untracked and gitignored.
  - **Live Calls**: Application live calls = 0.

---

## Program B: Audit-Repair Milestone 7: Script Generation Quality & Fidelity (2026-09-25)
- **Status:** Complete.
- **Key Enhancements & Bug Fixes:**
  - **Substantive Script Variant Diversity (`app/generation/scripts.py`, `app/models/script.py`)**: Upgraded `SCRIPT_SYSTEM_PROMPT` to Version 2.1. Generation constructs two materially different narrative angles (e.g., physical mechanism inquiry vs comparative scale and engineering limits) rather than synonym swaps.
  - **Alternative Approved Hook Propagation (`app/generation/scripts.py`, `app/workflow/nodes.py`)**: Enabled script variants to adopt distinct approved alternative hooks from the creative brief into Beat 1 verbatim, preventing both variants from being bottlenecked on a single hook.
  - **Narration & Teleprompter Equality (`app/models/script.py`, `app/export/exporter.py`)**: Enforced exact continuous equality between joined beat narrations, domain models, and exported `script.md` teleprompter markdown, eliminating drifting narration text across representations.
  - **Evidentiary Grounding & Sentence-Level Traceability (`app/generation/scripts.py`, `app/validation/claim_audit.py`)**: Every factual beat asserts claims supported by verified research packet entries. Added sentence-level attribution checks and stem topical overlap verification.
  - **Rejected Claims Suppression (`app/generation/scripts.py`, `app/validation/claim_audit.py`)**: Script prompts and validation explicitly forbid citing or re-introducing claims marked as contradicted or explicitly rejected (`ERR_REJECTED_CLAIM_RESURFACED`).
  - **Unicode & Number Normalization (`app/text.py`)**: Built `normalize_spoken_text` providing deterministic expansion of numbers, dates, physical units (AU, M☉, nm, km/s, GHz), and typographic characters to guarantee identical tokenization across script validation, storyboards, and export teleprompters.
  - **Hook/Payoff Delivery & Cliché Resolution (`app/generation/scripts.py`, `app/validation/claim_audit.py`)**: Beat 4 explicitly resolves the curiosity gap promised by Beat 1's hook, and Beat 5 replaces generic filler ("a new era of discovery") with grounded scientific resolution and naturally integrated caveats. Incompatible payoffs produce structured validation findings.
  - **No Generic Success Fallback (`app/generation/scripts.py`, `app/workflow/nodes.py`)**: When all generated script variants fail validation, the system emits `stage_outcome="SCRIPT_FAILED"` with explicit findings rather than defaulting to an ungrounded or failed variant.
  - **Scientific Framing Distinctions (`app/validation/claim_audit.py`, `app/generation/scripts.py`)**: Deterministically enforces critical scientific boundaries: gas vs stellar metallicity, simulation vs observation, proposed missions vs operational hardware, and phase lifetimes vs object lifespans.
- **Offline Verification Summary:**
  - **Pytest Suite**: 9 / 9 M7 tests PASSED (`tests/test_audit_repair_m7_scripts_and_fidelity.py`); full repository suite: **546 passed, 0 failed, 1 warning** (100% pass rate).
  - **Ruff Code Formatting & Quality**: Clean (`ruff check app tests`, `ruff format --check app tests` passed, 130 files inspected).
  - **Secret Protection**: Verified `keys.txt` and `.env` remain untracked and gitignored.
  - **Live Calls**: Application live calls = 0.

---

## Program B: Audit-Repair Milestone 8: Storyboard & Visual Prompt Parity (2026-09-27)
- **Status:** Complete.
- **Key Enhancements & Bug Fixes:**
  - **Canonical JSON/Markdown Prompt Parity (`app/models/scene.py`, `app/export/exporter.py`)**: Resolved Finding 7 where `negative_prompt` was `null` in `payload.json` / `storyboard.json` but defaulted to a text string in `image_prompts.md`. Introduced `resolve_canonical_negative_prompt(depiction_type, custom_negative_prompt)` and populated `negative_prompt` directly at `SceneDraft` domain model instantiation. Added export validation verifying 100% string parity between exported JSON and Markdown.
  - **Technical Diagram Negative Prompt Specialization (`app/models/scene.py`)**: `DepictionType.TECHNICAL_DIAGRAM` negative prompts no longer blanket-ban 2D illustration. They explicitly forbid photorealistic render, fake 3D clutter, text, watermarks, and labels, while allowing clean schematic 2D line art and infographics.
  - **Visual Physics & Mechanism Audits (`app/validation/storyboard_audit.py`)**: Semantic validation detects and rejects physically impossible or misleading visual prompts:
    - `ERR_PHYSICS_DIRECTION_REVERSED`: Telescopes/observatories depicted emitting lasers/searchlights into space rather than gathering incoming photons.
    - `ERR_ALTERED_SPECIMEN_FRAMING`: Microscopy depicted as mutating or physically altering living specimens.
    - `ERR_MISLEADING_LIGHT_CURVE_CRACKS`: Stellar light curve transit dips depicted as physical cracks/fractures on star surfaces.
    - `ERR_CONFLATED_GAS_STAR_BRIGHTNESS`: Nebula gas excitation conflated with individual star luminosity.
    - `ERR_UNSUPPORTED_EXPULSION_MECHANISM`: Superbubble gas clearance attributed to centrifugal force rather than stellar winds and radiation pressure.
    - **Disclaimer Enforcement**: Disclaimers and scientific cautions cannot excuse or approve wrong physical mechanisms.
  - **Authored Overlays vs. Generative Prompts (`app/validation/storyboard_audit.py`, `app/generation/storyboard.py`)**: Enforced separation of generative image prompts from exact numbers, axes, formulas, and labels (`ERR_AUTHORED_OVERLAY_IN_PROMPT`), routing verified data to `manual_overlay_notes`.
  - **Dynamic Scene and Unique Asset Count Accounting (`app/models/scene.py`, `app/generation/storyboard.py`, `app/export/exporter.py`)**: `StoryboardResult` reports both `scene_count` and `unique_asset_count`. Asset reuse is tracked via `is_reused: bool` and `reused_from_scene_id: Optional[int]`, strictly enforcing backward references, compatible depiction types, and subject matching (`ERR_INVALID_ASSET_REUSE`).
  - **Script Version Invalidation & Contiguous Spans (`app/generation/storyboard.py`)**: Narration triggers and token spans are strictly bound to `script_version_id`. `is_storyboard_valid_for_narration` invalidates storyboards upon script rewrites or version mismatches. Storyboard spans must achieve 100% contiguous coverage without gaps or overlaps.
  - **Pre-Audio Timing and Pre-Render Disclaimers (`app/export/exporter.py`, `app/validation/storyboard_audit.py`)**: Recorded explicit export disclaimers and validation notices acknowledging that WPM durations are pre-audio approximations and semantic prompt review cannot guarantee generative model compliance.
- **Offline Verification Summary:**
  - **Pytest Suite**: 12 / 12 M8 tests PASSED (`tests/test_audit_repair_m8_storyboard_prompts.py`); full repository suite: **558 passed, 0 failed, 1 warning** (100% pass rate).
  - **Ruff Code Formatting & Quality**: Clean (`ruff check app tests`, `ruff format --check app tests` passed, 131 files clean).
  - **Secret Protection**: Verified `keys.txt` and `.env` remain untracked and gitignored.
  - **Live Calls**: Application live calls = 0.

---

## Program B: Audit-Repair Milestone 9: Reviewers Calibration & Script Selection (2026-09-27)
- **Status:** Complete.
- **Key Enhancements & Bug Fixes:**
  - **Behaviorally Anchored Quality Rubrics (`app/validation/quality.py`)**: Upgraded `QUALITY_ASSESSMENT_SYSTEM_PROMPT` to Version 2.1. Grounded all 9 dimensions (`hook_clarity`, `retention_structure`, `scientific_fidelity`, `payoff`, `flow`, `density`, `mechanisms_grounding`, `visual_feasibility`, `style_adherence`) in behavioral criteria from the quality standard.
  - **Python Derived Arithmetic & Policy Enforcement (`app/validation/quality.py`)**: Python strictly derives composite scores, averages, and pass/fail thresholds (`composite >= 75.0` with no dimension `< 60.0`). Rejects missing, duplicate, or out-of-range dimensions, and prevents vacuous `all([])` passes.
  - **Evidence-Aware Critic Inputs (`app/validation/quality.py`, `app/generation/scripts.py`)**: Critic requests include verified approved research claims, scientific caveats, central question, and promised payoffs. Untrusted script drafts are explicitly isolated within `<untrusted_draft_content>` tags.
  - **Blinded Order Permutation & Selection (`app/generation/scripts.py`, `app/models/script.py`)**: Script variants are presented as anonymous options (`Option A`, `Option B`) under random order permutation. Internal ID mapping (`anonymous_mapping`), `order_permutation`, SHA-256 `input_hash`, `critic_model`, and `critic_prompt_version` are recorded. Dynamic fallback evaluates beat variance and grounding rather than static repeated scores.
  - **Objective Tie-Breaking & Neither Acceptable Handling (`app/generation/scripts.py`)**: Supported detection of score ties (`is_tie: bool`) and "neither acceptable" critique responses, with objective fallback tie-breaking preferring target duration accuracy and factual grounding count. Flagged repeated identical scorecards (`has_identical_scorecards: bool`).
  - **Separate Factual Approval Gating (`app/validation/quality.py`, `app/export/exporter.py`)**: Editorial quality can be evaluated as `COMPLETED` while factual review remains `UNVERIFIED` or `FAILED`; production package approval strictly requires factual verification regardless of high editorial scores.
  - **Actionable Structured Findings (`app/models/drafts.py`, `app/validation/evidence_review.py`)**: Extended findings with `preservation_constraints` and `is_blocking` flags. Reject vague advice lacking specific questions, explanations, or payoffs (`WARN_VAGUE_REVIEW_FINDING`).
  - **Human-Reference Calibration Benchmark (`tests/fixtures/reviewer_calibration/calibration_cases.json`)**: Built versioned reference fixture dataset with 7 labeled test cases (jargon vs explained, generic vs concrete payoff, unsupported numeric hook vs supported scale, caveated simulation vs overclaim, valid vs misleading scene, weaker-first vs stronger-second, and holdout set).
- **Offline Verification Summary:**
  - **Pytest Suite**: 12 / 12 M9 tests PASSED (`tests/test_audit_repair_m9_reviewers_and_calibration.py`); full repository suite: **570 passed, 0 failed, 1 warning** (100% pass rate across 132 test files).
  - **Ruff Code Formatting & Quality**: Clean (`ruff check app tests`, `ruff format --check app tests` passed, 132 files clean).
  - **Secret Protection**: Verified `keys.txt` and `.env` remain untracked and gitignored.
  - **Live Calls**: Application live calls = 0.
---

## Program B: Audit-Repair Milestone 10: Targeted Revision Loop Enforcement (2026-09-27)
- **Status:** Complete.
- **Key Enhancements & Bug Fixes:**
  - **Bounded 3-Revision Ceiling across Workflows (app/workflow/coordinator.py, app/workflow/nodes.py)**: Raised and enforced the content revision ceiling at exactly 3 content rounds across hook, script, and storyboard repairs. Separated operational retry counters (content_rewrites: 3, structured_repairs: 1, transport_attempts: 3, ocused_research_rounds: 2, 
o_progress_rounds: 2).
  - **Prompt Blueprints v2.1 Isolation (app/generation/revision.py)**: Implemented REVISION_SYSTEM_PROMPT v2.1 with <untrusted_draft_content> isolation, exact finding IDs, locations, permitted claim IDs/passages, preservation instructions, and remaining limits.
  - **Smallest Legitimate Repair (app/generation/revision.py, app/workflow/nodes.py)**: Repairs target specific elements (e.g. hook phrase, specific beat narration, scene prompt) while leaving unaffected narration 100% byte-for-byte identical.
  - **Dependency Invalidation & Re-anchoring Closure (app/workflow/lineage.py, app/generation/revision.py)**: Hook repairs synchronize Beat 1 narration, update continuous script text, and re-anchor storyboard phrase triggers. An unchanged valid research stage is strictly preserved and never re-extracted.
  - **Progress-Based Stopping & Cycle Detection (app/workflow/nodes.py, app/workflow/coordinator.py, app/workflow/graph.py)**: Halts on success (0 blocking findings), exhausted shared budget (BUDGET_EXHAUSTED), 3 content revisions ceiling, or 2 consecutive rounds without substantive progress (
o_progress_rounds >= 2).
  - **Worsening Revision Rejection & Snapshot Rollback (app/workflow/nodes.py)**: Revisions increasing blocking findings (curr_blocking_count > prev_blocking_count) are rejected (is_adopted=False) and the active workflow state rolls back to est_eligible_snapshot.
  - **Immutable Rewrite History (app/workflow/nodes.py)**: Maintained rewrite records tracking round index, target artifact/element, parent/current SHA-256 hashes, before/after review outcomes, substantive progress, remaining limits, and rejection reasons.
- **Offline Verification Summary:**
  - **Pytest Suite**: 9 / 9 M10 tests PASSED (tests/test_audit_repair_m10_revision_loop.py); full repository suite: **579 passed, 0 failed, 1 warning** (100% pass rate across 133 test files).
  - **Ruff Code Formatting & Quality**: Clean (ruff check app tests, ruff format --check app tests passed, 133 files clean).
  - **Secret Protection**: Verified keys.txt and .env remain untracked and gitignored.
  - **Live Calls**: Application live calls = 0.

---

## Program B: Audit-Repair Milestone 11: Batch Exports & Offline Acceptance (2026-09-27)
- **Status:** Complete.
- **Key Enhancements & Bug Fixes:**
  - **Crash-Gap Recovery Fix (app/workflow/batch_orchestrator.py)**: Fixed two bugs in the crash-gap candidate recovery path: (1) old package_manifest.json sentinel replaced with correct manifest.json filename; (2) alidate_exported_package call changed to 
eturn_layers=True to avoid ValueError when unpacking a 2-tuple as 3-tuple.
  - **BatchSummary Self-Describing Fields (app/models/batch.py)**: Added rozen_pool_size, attempted_candidate_ids, 
ejected_candidate_ids, accepted_package_paths, and stop_state_reason fields to BatchSummary. These allow consumers to understand the complete batch outcome from atch_summary.json alone without querying the database.
  - **Export Summaries Enrichment (app/workflow/batch_orchestrator.py)**: _export_summaries populates all new BatchSummary fields: derives rejected candidate ID list from rejection records (dict.fromkeys for dedup), builds accepted package path list, and maps terminal states to human-readable stop reasons.
  - **Double-Prefix Bug Verified Absent**: atch_id already starts with 'batch_' and the conditional prefix guard in atch_orchestrator.py prevents double-prefix. Verified by test_06_batch_summary_inside_batch_folder_no_double_prefix.
  - **Packaging Defect RESOLVED**: All three aspects of the original Packaging Defect (missing atch_summary.json, double-prefix folder, root-level stray packages) confirmed resolved offline.
- **Offline Verification Summary:**
  - **Pytest Suite**: 16 / 16 M11 tests PASSED (tests/test_audit_repair_m11_batch_exports.py); full repository suite: **595 passed, 0 failed, 1 warning** (100% pass rate across 134 test files).
  - **Ruff Code Formatting & Quality**: Clean (ruff check app tests, ruff format --check app tests passed, 134 files clean).
  - **Secret Protection**: Verified keys.txt and .env remain untracked and gitignored.
  - **Live Calls**: Application live calls = 0.

---

## Program B: Audit-Repair Milestone 12: Controlled Live Verification Readiness & Preflight (2026-09-28)
- **Status:** Complete (Offline Readiness & Preflight Verified; Live Metered Execution Held Offline per Directive).
- **Key Enhancements & Bug Fixes:**
  - **Cumulative Campaign Limit Ceilings (app/storage/campaign.py, app/workflow/budget_tracker.py)**: Enforced strict ceilings matching Prompt 12 specifications: max 60 OpenAI requests, max 15 Tavily requests & credits, max 3 YouTube search requests, max 25 YouTube read units, and 300 YouTube app cap. Exceeding any ceiling raises CampaignLimitExceededError.
  - **DatabaseManager-Backed Campaign Ledger Service (app/storage/campaign.py, app/workflow/batch_orchestrator.py)**: Upgraded CampaignLedgerService to support both Session and DatabaseManager instances. Operates with fresh, atomic sessions across long-running multi-candidate batches, eliminating closed-session lifetime hazards.
  - **Subprocess Ledger Persistence & Headroom (app/cli.py, app/storage/campaign.py)**: Verified that campaign limits, consumed usage, and remaining headroom persist accurately across independent CLI invocations. Child runs attempting to exceed remaining headroom are rejected before physical dispatch.
  - **Preflight Security & Credential Protection (app/config.py, app/cli.py)**: Verified secret shielding through SecretStr wrappers and redactor utilities. Raw API keys are never leaked in logs, exception traces, or CLI outputs. Confirmed .env and keys.txt are gitignored and untracked.
  - **Preflight Zero-Network Health Verification (app/cli.py)**: Verified offline default health checks operate with blocked socket access, reporting OFFLINE_DEFAULT policy and redacted key statuses.
  - **Live Provenance Gate (app/workflow/batch_orchestrator.py)**: Verified preflight filtering rejecting fixture/demo origins (ERR_FIXTURE_IN_LIVE_MODE) before metered dispatch.
  - **Unknown-Outcome Retention Accounting (app/storage/campaign.py, app/workflow/budget_tracker.py)**: Ambiguous network/timeout errors retain reservations as consumed (mark_outcome_unknown) to prevent provider quota overspend.
  - **Content Evaluation Rubric & Blind A/B Comparison**: Validated structured schema for blind human editorial comparison across 5 core dimensions (hook curiosity, mechanism clarity, beat payoff, accessible language, visual physics).
- **Offline Verification Summary:**
  - **Pytest Suite**: 12 / 12 M12 tests PASSED (tests/test_audit_repair_m12_live_readiness.py); full repository suite: **607 passed, 0 failed, 1 warning (1 deselected)** (100% pass rate across 135 test files).
  - **Ruff Code Formatting & Quality**: Clean (ruff check app tests, ruff format --check app tests passed, 135 files clean).
  - **Secret Protection**: Verified keys.txt and .env remain untracked and gitignored.
  - **Live Calls**: Application live calls = 0 (held offline per user instruction).

---

## Live Batch Generation & Structured Outputs Hardening (2026-09-28)
- **Status:** Complete (Schema and pipeline defects repaired; live packages validated; live batch paused due to OpenAI API balance exhaustion).
- **Key Enhancements & Bug Fixes:**
  - **OpenAI Structured Outputs Schema Fix (`app/models/drafts.py`, `app/models/__init__.py`)**: Resolved HTTP 400 Bad Request error (`Invalid schema for response_format 'ScriptClaimAuditDraft': Extra required key 'artifact_versions' supplied`). Removed dynamic dictionary field `artifact_versions: dict[str, int]` which violated OpenAI's strict `additionalProperties: false` rules, adding a backward-compatible model validator and property. Fixed `TargetedRevisionDraft` by replacing `change_to_finding_map: dict[str, str]` with typed `RevisionFindingResolution` list and backward-compatible property.
  - **Offline Structured Output Compliance Suite (`tests/test_audit_provenance_regressions.py`)**: Added `test_draft_models_openai_structured_outputs_compliance` asserting that all 11 structured output draft models strictly conform to OpenAI Structured Outputs rules offline (exact properties == required match, no dynamic object `additionalProperties`).
  - **Non-Observational Lab Scene Auto-Repair (`app/generation/storyboard.py`)**: In `resolve_and_reanchor_triggers`, added automatic attachment of mandatory `scientific_cautions` ("Illustrative narrative framing; not literal observational data.") for scenes matching `NON_OBSERVATIONAL_LAB_PATTERNS` when `auto_repair=True`, resolving `ERR_STORYBOARD_UNQUALIFIED_LAB_SCENE`.
  - **Qualified Claim Prompt Guidance (`app/generation/scripts.py`, `app/workflow/orchestrator.py`)**: Explicitly instructed the model in both initial generation and rewrite prompts to only cite qualified claims when the required caveats are articulated in that beat's narration, dramatically reducing `ERR_MISSING_QUALIFIER` failures.
  - **Provenance Sighting Deduplication (`app/storage/repository.py`)**: Deduplicated candidate provenance sightings by `(provider_name, provider_item_id, discovery_run_id or retrieved_at)` before slicing `bounded_provenance`, preventing export packaging rejection on duplicate sightings.
  - **End-to-End Live Pipeline Verification**: Executed live candidate runs producing 12 fully exported packages containing all required production artifacts (`candidate.json`, `export_receipt.json`, `hooks.json`, `image_prompts.md`, `manifest.json`, `payload.json`, `research.json`, `script.md`, `script_variants.json`, `sources.md`, `validation.json`).
  - **Live Metered Execution Ceased on Provider Quota**: The full 15-package live batch run was halted after provider credit exhaustion: OpenAI API returned HTTP 429 (`insufficient_quota`, `code: credit_balance_exhausted`).
- **Offline Verification Summary:**
  - **Pytest Suite**: **608 passed, 0 failed, 1 warning (1 deselected)** (100% pass rate).
  - **Ruff Code Formatting & Quality**: Clean.
  - **Secret Protection**: Verified `keys.txt` and `.env` remain untracked and gitignored.
