# Architecture & System Design — Future Science Shorts Engine

## 1. System Overview

The **Future Science Shorts Ideation Engine** is a local Python application that automates the research, ideation, scriptwriting, and storyboard drafting for cinematic YouTube Shorts centered on:
> *“Future science, space and extreme engineering explained through cinematic Shorts.”*

The engine outputs structured, human-reviewable production packages (`output/{project_id}/`) containing:
- Selected topic and metadata
- Cited source documents and claim-to-evidence references
- Five tested hook candidates
- Script variants (2 by default) and selected narration
- Adaptive scene-by-scene image prompts (dynamic 6–14 scenes) with exact phrase triggers
- Structural validation and quality audit diagnostics

## 2. Core Operational Boundaries

### Local Python vs. SearXNG-in-Docker
- **Local Python Application**: The entire ideation engine runs directly on the host operating system in Python 3.12 within a virtual environment (`.venv`). It is never containerized.
- **SearXNG in Docker**: Docker is utilized **strictly and exclusively** for running a local SearXNG metasearch instance (`compose.yml` to be introduced in Stage 07). SearXNG binds exclusively to host loopback `127.0.0.1:8080`, accessed via `http://localhost:8080`. No Docker socket mounts, public ingress, or external ports are permitted.

### The Production-Package Boundary
- **Pre-Audio Artifacts Only**: The engine generates structured text, JSON data, and Markdown packages.
- **No Media Generation**: The system does NOT generate audio (TTS), video renders, or final images. Image prompts are produced for the user to execute manual generation in external tools (e.g., Midjourney).
- **Review Status**: Output packages are marked `ready_for_review`, never `published` or `verified_by_human`. Factual grounding and visual suitability require human editorial review.

## 3. Layered Architecture & Subpackages

```
app/
├── cli.py             # CLI commands (argparse): health, demo, discover, shortlist, generate, validate
├── config.py          # Pydantic settings, safe secret loading, env parsing
├── models/            # Pydantic v2 domain schemas (Candidate, ResearchPacket, Hook, Script, Scene, etc.)
├── providers/         # External service adapters (OpenAI, SearXNG, YouTube, NASA, Tavily)
├── discovery/         # RSS feed ingestion, NASA topic adapter, academic feed triage
├── research/          # Safe web retrieval, claim-evidence grounding, research packet builder
├── generation/        # Hook generation, script variant generation, dynamic visual prompt storyboard
├── validation/        # Deterministic Python structural checks, trigger matching, quality audits
└── storage/           # SQLite repositories, disk cache, persistent usage/budget ledgers
```

## 4. Model Routing & Execution Ceilings

Runtime LLM operations use the official OpenAI SDK behind a provider interface with strict role separation:
- **Extraction Role (`EXTRACTION_MODEL=gpt-4o-mini`)**: Evidence extraction, passage filtering, factual support audits, claim verification.
- **Creative Role (`CREATIVE_MODEL=gpt-4o`)**: Hook generation, narrative drafting, visual storyboard prompting, and editorial critique.
- **Deterministic Pure Python**: Candidate normalization, heuristic scoring, academic triage keyword matching, regex validation, word count, estimated duration, and token boundary phrase matching are executed entirely in Python with zero LLM calls.
- **Shared Budget Ceilings**: Both models draw against shared per-run limits (`OPENAI_MAX_CALLS_PER_RUN`, `OPENAI_MAX_INPUT_TOKENS_PER_RUN`, `OPENAI_MAX_OUTPUT_TOKENS_PER_RUN`).

## 5. Security & Isolation Model

- API keys reside locally in `keys.txt` and `.env`, protected by `.gitignore` and `.dockerignore`.
- Tests run completely offline by default; outbound network sockets are blocked at the test runner level unless decorated with `@pytest.mark.live`.
- External web content fetched during research is treated as untrusted data: SSRF protection prevents calls to private or loopback IP ranges (except the explicitly configured local SearXNG endpoint).
