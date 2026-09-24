# Future Science Shorts Ideation Engine

A local Python ideation and production packaging engine designed for:
> **“Future science, space and extreme engineering explained through cinematic Shorts.”**

The engine produces thoroughly researched, claim-grounded, human-reviewable production packages containing structured metadata, alternative hooks, script variants, and scene-by-scene vertical (9:16) image prompts ready for external generation tools.

---

## Key Principles & Scope Boundaries

1. **Local Python Native with LangGraph Orchestration**: Runs locally on Python 3.12 with dual engine support: a lightweight Python orchestrator (`--engine legacy`) and a persistent state machine orchestrator (`--engine langgraph`) with deterministic policies and optional LLM-coordinated routing (`--routing-mode agent`).
2. **Docker Strictly for SearXNG**: Docker is used **exclusively** for a local SearXNG search engine instance bound to `127.0.0.1:8080`. The Python application and SQLite database are never containerized.
3. **Pre-Production Packages (Zero Media Generation)**: Produces structured text, JSON payloads, teleprompter scripts, and image prompts. Never calls TTS engines, image generation endpoints, video renderers, or automatic uploaders.
4. **Dual Model Role Routing**: Routes extraction and research tasks to `EXTRACTION_MODEL` (`gpt-4o-mini`) and creative writing/critique tasks to `CREATIVE_MODEL` (`gpt-4o`). Both share unified run budgets and persistent caches.
5. **Hermetic & Offline Testing**: Automated tests run 100% offline with zero network access and zero API keys. Network sockets are blocked in test suites by default (545 tests passing).
6. **Mandatory Human Editorial Review**: All generated packages require human editorial review (`requires_human_review=True`). Quality scores reflect rubric compliance, not viral guarantees.

---

## System Architecture & Visual Diagrams

### 1. High-Level Pipeline Architecture & Data Flow

```mermaid
flowchart TD
    subgraph Discovery ["1. Topic Discovery & Triage"]
        RSS["RSS Feeds\n(Seed Feeds)"] --> Normalizer
        NASA["NASA APOD API\n(Space Discoveries)"] --> Normalizer
        Normalizer["Candidate Normalizer\n(3-Pillar Academic Triage)"] --> Ranker["Heuristic & YouTube\nScore Enricher"]
        Ranker --> DB[("SQLite WAL Database\n(Candidates & Snapshots)")]
    end

    subgraph Orchestration ["2. Execution Engine (Legacy or LangGraph)"]
        DB --> Pool["Frozen Candidate Pool"]
        Pool --> Engine{"Engine Selection"}
        Engine -->|"legacy"| LegacyPipeline["WorkflowOrchestrator\n(Sequential Python Pipeline)"]
        Engine -->|"langgraph"| GraphEngine["LangGraphOrchestrator\n(StateGraph + SQLite Checkpoint)"]
    end

    subgraph Generation ["3. Grounded Generation & Evidence Review"]
        GraphEngine --> Research["Research Service\n(SearXNG / Tavily + SSRF Defense)"]
        Research --> Hooks["Hook Generation\n(5 Archetypes + Winner Selection)"]
        Hooks --> Scripts["Script Generation\n(2 Variants + Creative Brief)"]
        Scripts --> Storyboard["Storyboard Generator\n(6-14 Vertical 9:16 Prompts)"]
        Storyboard --> Review["Evidence & Quality Audit\n(Claim Verification + 9-Rubric Assessment)"]
    end

    subgraph Output ["4. Package Export & Validation"]
        Review --> Exporter["Atomic Exporter\n(10-Layer Contract Validation)"]
        Exporter --> Package["Production Package Folder\n(output/proj_id/ containing 10 Artifacts)"]
    end
```

---

### 2. LangGraph Execution Graph (`--engine langgraph`)

```mermaid
graph TD;
    __start__(["__start__"]):::first
    eligibility(eligibility)
    research(research)
    hook(hook)
    script(script)
    storyboard(storyboard)
    review(review)
    targeted_revision(targeted_revision)
    coordinator(coordinator)
    export(export)
    diagnostic_termination(diagnostic_termination)
    __end__(["__end__"]):::last

    __start__ --> eligibility;
    eligibility -.-> coordinator;
    eligibility -.-> diagnostic_termination;
    eligibility -.-> research;
    research -.-> coordinator;
    research -.-> diagnostic_termination;
    research -.-> hook;
    hook -.-> coordinator;
    hook -.-> script;
    script -.-> coordinator;
    script -.-> storyboard;
    storyboard -.-> coordinator;
    storyboard -.-> review;
    review -.-> coordinator;
    review -.-> diagnostic_termination;
    review -.-> export;
    review -.-> targeted_revision;
    targeted_revision -.-> coordinator;
    targeted_revision -.-> review;
    coordinator -.-> diagnostic_termination;
    coordinator -.-> export;
    coordinator -.-> hook;
    coordinator -.-> research;
    coordinator -.-> review;
    coordinator -.-> script;
    coordinator -.-> storyboard;
    coordinator -.-> targeted_revision;
    diagnostic_termination --> __end__;
    export --> __end__;

    classDef default fill:#f2f0ff,line-height:1.2
    classDef first fill-opacity:0
    classDef last fill:#bfb6fc
```

> **Routing Modes**:
> - **Fixed Mode (`--routing-mode fixed`)**: Executes straight-through `eligibility → research → hook → script → storyboard → review → export`.
> - **Agent Mode (`--routing-mode agent`)**: Interposes the `coordinator` LLM node after each step. Deterministic Python policies validate proposed actions, enabling dynamic retries, targeted revisions, or early termination.

---

### 3. Batch Orchestration Architecture (`batch-generate`)

```mermaid
flowchart LR
    CLI["CLI Command\n(python -m app batch-generate)"] --> Tracker["BatchBudgetTracker\n(OpenAI / Tavily / YouTube Ceilings)"]
    Tracker --> Freeze["Candidate Pool Freeze\n(pool_size >= max(target*2, max_attempts))"]
    Freeze --> Checkpoint["Atomic Checkpointer\n(SQLite batch_runs Table)"]
    Checkpoint --> Loop["Candidate Execution Loop"]
    
    subgraph CandidateLoop ["Sequential Processing Loop"]
        Loop --> CheckLive["Live Mode Gate\n(Origin & Secret Audit)"]
        CheckLive --> Dispatch["LangGraph / Legacy Engine"]
        Dispatch --> AuditPass{"10-Layer Contract Passed?"}
        AuditPass -->|"Yes"| Accepted["Accepted Project\n(output/batch_id/proj_id)"]
        AuditPass -->|"No"| Rejection["Rejection Record\n(batch_summary.json)"]
    end
    
    Accepted --> CheckTarget{"Target Reached?"}
    Rejection --> CheckAttempts{"Max Attempts?"}
    CheckTarget -->|"Yes"| FinalSummary["Export batch_summary.json & batch_summary.md"]
    CheckAttempts -->|"Yes"| FinalSummary
```

---

## Repository Structure

```text
├── app/
│   ├── __init__.py           # Application version (0.1.0)
│   ├── __main__.py           # python -m app entry point
│   ├── cli.py                # Unified CLI interface
│   ├── config.py             # Settings loader, precedence, and secret redaction
│   ├── discovery/            # RSS & NASA APOD discovery, normalization, ranking
│   ├── export/               # Atomic package exporter, crash consistency, validator
│   ├── generation/           # Hook writing, script brief variants, storyboard prompts
│   ├── models/               # Domain data models (Pydantic v2)
│   ├── providers/            # Service adapters (OpenAI, SearXNG, YouTube, Tavily)
│   ├── ranking/              # Explainable heuristic and enriched scoring
│   ├── research/             # Retrieval, scraping, claim extraction, and evidence
│   ├── storage/              # SQLite persistence (WAL mode), budgets, and caching
│   └── validation/           # Structural validation, trigger re-anchoring, quality audit
├── config/
│   ├── academic_filters.yml  # Configurable positive/negative phrase lists for feeds
│   └── feeds.yml             # Curated RSS feed definitions and categories
├── docs/
│   ├── ARCHITECTURE.md       # Architecture layers and data flow diagrams
│   ├── BUILD_PROGRESS.md     # 15-stage implementation tracker & verification logs
│   ├── DECISIONS.md          # Architectural Decision Records (ADRs)
│   └── PROJECT_BRIEF.md      # Authoritative project specification
├── scripts/
│   └── setup_env_from_keys.py# Safe environment importer from local keys.txt to .env
├── tests/                    # 300+ hermetic offline unit and integration tests
├── AGENTS.md                 # Operating guidelines for AI agents & contributors
├── pyproject.toml            # Package configuration and dependencies
├── .env.example              # Example environment template
├── .gitignore                # Absolute secret protection and cache rules
└── .dockerignore             # Docker build defense-in-depth ignore rules
```

---

## Setup Instructions

### Prerequisites
- **Python 3.12** (64-bit)
- **Git**
- **Docker Desktop** (only required if running live SearXNG searches)

### 1. Clone & Setup Environment

#### Windows (PowerShell)
```powershell
# Create virtual environment
python -m venv .venv

# Activate virtual environment
.\.venv\Scripts\Activate.ps1

# Install package in editable mode with development dependencies
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
```

#### macOS / Linux (Bash / Zsh)
```bash
# Create virtual environment
python3.12 -m venv .venv

# Activate virtual environment
source .venv/bin/activate

# Install package in editable mode with development dependencies
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
```

---

## Safe Credential Import

If you have a local `keys.txt` containing API keys, import it safely into `.env` using the fail-closed importer. It validates labels, checks formatting, enforces secret redaction, and refuses to leak secret values in error messages:

```bash
# Preview parsing without writing
python scripts/setup_env_from_keys.py --input keys.txt --dry-run

# Import into .env (refuses to overwrite existing .env without --force)
python scripts/setup_env_from_keys.py --input keys.txt --output .env
```

Supported credential labels in `keys.txt`:
```text
OPENAI_API_KEY=sk-proj-...
YOUTUBE_API_KEY=AIzaSy...
NASA_API_KEY=DEMO_KEY_or_actual...
TAVILY_API_KEY=tvly-...
```

---

## SearXNG Container Setup (Local Search)

SearXNG provides privacy-respecting, zero-paid-quota search aggregation for scientific research:

```bash
# Start SearXNG bound to 127.0.0.1:8080
docker compose up -d searxng

# Verify health
curl -s "http://127.0.0.1:8080/healthz"
```

*Note: The `docker-compose.yml` strictly binds to `127.0.0.1:8080` (loopback only) with zero containerization of the application itself.*

---

## CLI Command Reference

The command-line interface provides complete control over discovery, ranking, generation, and validation:

### 1. Health Diagnostics
```bash
# Offline health check (validates configuration, database WAL mode, filesystem readiness)
python -m app health

# Machine-readable JSON output
python -m app health --json

# Explicit live provider check (reports endpoint reachability and quota warnings)
python -m app health --live --provider searxng
python -m app health --live --provider youtube
```

### 2. Deterministic Offline Demo
```bash
# Generates a complete 10-artifact package from built-in fixtures into output/demo_proj_*
python -m app demo

# Specify custom output directory
python -m app demo --output-dir custom_output/
```

### 3. Topic Discovery & Explainable Ranking
```bash
# Discover candidates from RSS & NASA feeds with offline fixtures
python -m app discover --fixtures --no-enrich

# Live discovery with YouTube comparison enrichment (requires network & API keys)
python -m app discover --live --enrich

# Live NASA APOD discovery only
python -m app discover --live --nasa
```

### 4. Shortlist Inspection
```bash
# Display the frozen top-5 shortlist from the latest discovery run
python -m app shortlist

# Output shortlist in JSON format
python -m app shortlist --json

# Inspect a specific snapshot ID
python -m app shortlist --snapshot-id snap_20260918_120000
```

### 5. Production Package Generation
```bash
# Generate for the #1 ranked candidate from the active shortlist (offline fixture mode)
python -m app generate --rank 1

# Generate with LangGraph state machine engine and agent-coordinator routing
python -m app generate --rank 1 --engine langgraph --routing-mode agent

# Generate for a specific candidate ID with live LLM routing
python -m app generate --candidate-id cand_webb_exoplanet_01 --live

# Specify custom output directory
python -m app generate --rank 1 --output-dir my_production_packages/
```

### 6. Automated Batch Generation
```bash
# Unattended batch run targeting 14 machine-valid packages from a frozen pool of 35
python -m app batch-generate --target 14 --max-attempts 30 --pool-size 35 --live

# Batch generation with LangGraph engine & coordinator routing
python -m app batch-generate --target 14 --engine langgraph --routing-mode agent --live

# Enforce strict API budget ceilings
python -m app batch-generate --target 14 --live --max-openai-calls 200 --max-youtube-units 500

# Resume an interrupted batch atomically from SQLite checkpoint
python -m app batch-generate --resume batch_20260920_192725_371842
```

### 7. Package Contract Validation
```bash
# Validate that an exported directory conforms to the 10-file specification
python -m app validate output/proj_20260918_123456/

# Output validation report in JSON format
python -m app validate output/proj_20260918_123456/ --json
```

### 8. LangGraph Studio Interactive Debugging
Visualize and step through the state graph interactively using **LangGraph Studio**:

```bash
# 1. Start the LangGraph Studio dev server (reads langgraph.json automatically)
langgraph dev
```

Studio opens at `https://smith.langchain.com/studio`. Select either:
- **`candidate_pipeline_fixed`**: Fixed sequential state machine.
- **`candidate_pipeline_agent`**: Agent-coordinated state machine with LLM routing.

---

## Output Package Specification

Every approved production run exports an atomically written, crash-consistent directory containing exactly **10 artifacts**:

| Artifact | Format | Description |
| :--- | :--- | :--- |
| `candidate.json` | JSON | Discovery topic metadata, provenance history, and explainable preliminary/enriched scores. |
| `research.json` | JSON | Research packet with grounded claims, direct excerpts, source locators, and uncertainties. |
| `hooks.json` | JSON | Five diverse hook candidates (archetype, curiosity gap, promised payoff, claim references) and winning choice report. |
| `script_variants.json` | JSON | Two distinct script variants (e.g. Awe/Scale vs Direct Paradox), beat-by-beat breakdowns, and critique scores. |
| `payload.json` | JSON | Unified runtime payload combining winning script, scenes, evidence ledger, and quality audit. |
| `script.md` | Markdown | Clean teleprompter voiceover text formatted for human recording (zero spoken citations or markdown tags). |
| `image_prompts.md` | Markdown | Scene-by-scene 9:16 vertical image generation prompts, camera motion cues, on-screen text overlays, and scientific cautions. |
| `sources.md` | Markdown | Complete bibliography linking claims to retrieved URLs, publishers, and evidence quotes. |
| `validation.json` | JSON | Structural validation results, timing/WPM bounds, and qualitative rubric assessments. |
| `manifest.json` | JSON | Run provenance, effective models (`gpt-4o-mini` / `gpt-4o`), token usage, dated cost estimates, and mandatory human review status. |

### Failure & Diagnostic Separation
If a topic fails validation, has unsupported claims, or encounters duplicate overlap, the engine **never** marks the package as ready for review. Diagnostics are exported to a separate `failed_{id}/` or `needs_review_{id}/` directory containing `diagnostics.txt` and `validation.json` for editorial inspection.

---

## Mandatory Human Review & Ethics

1. **Human Editorial Oversight**: All production packages enforce `requires_human_review=True`. AI generates production drafts; human editors verify final scientific nuance, pronunciation, and visual presentation.
2. **Honest Scientific Depiction**: Every scene in `image_prompts.md` is classified by scientific depiction type (`conceptual_visualization`, `technical_diagram`, `simulation_reconstruction`, `speculative_future`, or `operational_hardware`). Speculative hypotheses are never portrayed as proven facts.
3. **Zero Media Binaries**: The engine never generates image or audio binaries. This eliminates copyright infringement risks and allows creators to select appropriate external visual/TTS tools.

---

## Quota, Cost & Rate Limits

- **Shared Run Ceilings**: Extraction and creative calls share a unified per-run budget (`OPENAI_MAX_CALLS_PER_RUN=15`, `OPENAI_MAX_INPUT_TOKENS_PER_RUN=40000`, `OPENAI_MAX_OUTPUT_TOKENS_PER_RUN=8000`).
- **YouTube Quota Protection**: Only the top 5 candidates can receive YouTube enrichment. At most 5 search calls are made per run, with a daily cap. YouTube quotas reset daily at **midnight US Pacific Time**.
- **Dated Pricing**: Run manifests calculate estimated API costs based on dated standard rate cards (e.g. August 2024 pricing table).

---

## Troubleshooting Guide

### 1. SearXNG 403 Forbidden or Empty Results
- **Cause**: Some public upstream search engines block automated queries from data center IPs.
- **Fix**: Verify your local SearXNG container has `format=json` enabled in `config/searxng/settings.yml` and check reachability via `python -m app health --live --provider searxng`.

### 2. YouTube API Quota Exhaustion (`quotaExceeded`)
- **Cause**: YouTube Data API v3 daily search quota exceeded for your project.
- **Behavior**: The engine flags YouTube as degraded and preserves the candidate with preliminary scores intact; it does **not** crash or continuously refill items.
- **Fix**: Quotas reset at midnight Pacific Time. To run discovery without YouTube enrichment, pass `--no-enrich`.

### 3. Keys Importer Errors (`ERR_*`)
- **Cause**: Malformed formatting or duplicate labels in `keys.txt`.
- **Behavior**: The importer fails closed with line numbers without leaking secrets.
- **Fix**: Review the line indicated in the error message and ensure syntax matches `KEY_NAME=value`.

---

## Verification & Automated Testing

Run the full offline test suite and code quality checks:

```bash
# Run 545 offline tests (network sockets blocked by default, 100% pass rate)
pytest -q

# Run Ruff linter
ruff check .

# Run Ruff formatter check
ruff format --check .
```

---

## Publishing to a Private GitHub Repository

To safely publish this codebase to a private GitHub repository:

### Step 1: Verify Secrets Are Untracked
Ensure `.env` and `keys.txt` are completely ignored and untracked:
```bash
# Verify ignore status
git check-ignore -v .env keys.txt data/ output/

# Verify working tree status (ensure no secret files listed)
git status --short
```

### Step 2: Push to Private Remote
```bash
# Add your private GitHub repository remote
git remote add origin https://github.com/<your-username>/<your-private-repo>.git

# Set main branch
git branch -M main

# Push code (requires operator authorization)
git push -u origin main
```
*Never make the repository public if it contains proprietary editorial prompts, custom feed lists, or unpublished production assets.*
