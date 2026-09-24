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
