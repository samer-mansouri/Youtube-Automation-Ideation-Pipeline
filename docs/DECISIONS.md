# Architectural & Engineering Decisions — Future Science Shorts Engine

## ADR 001: Standard Python 3.12 Packaging with `pyproject.toml` and Hatchling
- **Date**: 2026-09-18
- **Context**: The application requires a clean, GitHub-ready Python package structure supporting editable installation (`pip install -e ".[dev]"`), dependency management, and configuration for testing and linting tools.
- **Decision**: Adopt modern standard `pyproject.toml` with `hatchling` as the build backend. Define core dependencies according to the project brief (Pydantic v2, pydantic-settings, python-dotenv, httpx, feedparser, openai, sqlalchemy, pyyaml, tenacity) and dev dependencies (pytest, ruff, pytest-mock).
- **Consequences**: Standardized packaging compatible with `pip`, `uv`, and modern Python tooling without legacy `setup.py` overhead.

## ADR 002: Network-Blocking Test Fixture by Default
- **Date**: 2026-09-18
- **Context**: The brief strictly mandates that unit and integration tests run offline without consuming API credits, making live network calls, or depending on active external services.
- **Decision**: Implement an autouse fixture in `tests/conftest.py` that monkeypatches `socket.socket.connect` to raise a `NetworkBlockedError` whenever an unmocked test attempts outbound network communication. Provide `@pytest.mark.live` as the explicit opt-in marker for live tests, and configure pytest to exclude `live` tests by default (`-m 'not live'`).
- **Consequences**: Complete defense against accidental network calls or billing during CI and local test execution.

## ADR 003: Secret Isolation and Protection (.gitignore & .dockerignore)
- **Date**: 2026-09-18
- **Context**: The user's API credentials exist locally in `keys.txt` and `.env`. These must never be read into context, committed, or exposed.
- **Decision**: The very first repository action added `.gitignore` and `.dockerignore` ignoring `keys.txt`, `keys.*.txt`, `.env`, `.env.*`, with an explicit exception for tracked `.env.example`. Automated tests verify that secret files are ignored and untracked.
- **Consequences**: Prevents accidental commits or Docker build leaks while keeping repository templates clean.

## ADR 004: Local Python Host Execution vs. Docker Boundary
- **Date**: 2026-09-18
- **Context**: Many container-heavy patterns attempt to containerize the entire Python app, databases, queues, and workers.
- **Decision**: Strictly maintain that the Python engine runs locally on the host machine. Docker is reserved exclusively for a single SearXNG metasearch instance (`compose.yml`, Stage 07) bound to `127.0.0.1:8080`.
- **Consequences**: Eliminates Docker socket security risks, avoids virtualization overhead for file generation, and prevents container creep.

## ADR 005: Zero-Side-Effect CLI and Module Imports
- **Date**: 2026-09-18
- **Context**: Running `python -m app --help` or `--version` must execute quickly and reliably even when credentials, network access, or database files are missing.
- **Decision**: Implement CLI parsing using Python's standard `argparse` module. Ensure module imports perform zero initialization of network clients, configuration parsing, or database connections at import time.
- **Consequences**: Instant, reliable CLI help and diagnostics with zero side-effects.

## ADR 006: Pre-Audio Production Package Boundary
- **Date**: 2026-09-18
- **Context**: Defining the exact end-product of the engine to avoid runaway scope (e.g. video rendering, speech synthesis).
- **Decision**: The engine produces a complete, human-reviewable production package containing structured metadata, research claims, hook variants, script beats, and dynamic image prompts (formatted for manual external generation). It does not produce audio, video, or rendered media files.
- **Consequences**: Clean scope boundary focusing on high-quality ideation and rigorous scientific grounding.

## ADR 007: Fail-Closed Local Secret Importer (`scripts/setup_env_from_keys.py`)
- **Date**: 2026-09-18
- **Context**: The user's API credentials already exist in local `keys.txt`. This file must never be uploaded, printed, or sent to an LLM context.
- **Decision**: Provide a standalone Python utility that parses `keys.txt` using conservative lexical matching (`NAME=value` and `NAME: value`), rejects duplicate or unknown labels with line numbers and safe error codes, refuses to overwrite existing files or follow symlinks, and creates `.env` atomically with POSIX 0o600 permissions where supported.
- **Consequences**: Zero secret leakage risk during initial setup while ensuring clean, tracked `.env.example` remains untampered.

## ADR 008: Dual-Model Role Routing with Shared Run Ceilings
- **Date**: 2026-09-18
- **Context**: Different LLM tasks have vastly different cost and capability requirements. Evidence extraction needs concise adherence to facts; creative scripting needs rich cinematic prose.
- **Decision**: Route tasks explicitly to `EXTRACTION_MODEL` (`gpt-4o-mini`) or `CREATIVE_MODEL` (`gpt-4o`). Both share a single `OPENAI_API_KEY` and draw against shared per-run token/call ceilings (`OPENAI_MAX_CALLS_PER_RUN=12`, `OPENAI_MAX_INPUT_TOKENS_PER_RUN=40000`, `OPENAI_MAX_OUTPUT_TOKENS_PER_RUN=16000`). Legacy `OPENAI_MODEL` is supported only as a deprecated fallback for unset role fields. Pure Python operations (heuristics, regex, word counts, triage) make zero model calls.
- **Consequences**: Prevents unbudgeted cost runaway while optimizing model choice for each pipeline stage.

## ADR 009: Centralized Redaction of Credentials and Diagnostics
- **Date**: 2026-09-18
- **Context**: Runtime logs, exception tracebacks, and HTTP error bodies might inadvertently expose API keys, Bearer tokens, or credentials in URLs.
- **Decision**: Implement `app/redaction.py` containing a multi-pass regex and literal-token sanitizer. Automatically register configured API keys upon settings load. Provide `RedactingFormatter` for logging handlers and `safe_format_exception()` for crash reporting.
- **Consequences**: Defense in depth against inadvertent credential leakage across all application output channels.

## ADR 010: Strict Domain Models with `extra="forbid"` and Schema Versioning
- **Date**: 2026-09-18
- **Context**: Future science and extreme engineering pipeline packages must remain reliable, robust against accidental field hallucinations, and evolvable over time.
- **Decision**: Implement all core domain entities using Pydantic v2 subclassing `DomainBaseModel` with explicit `schema_version = "1.0"`, `extra="forbid"`, non-empty strings, bounded scores (0-100), and timezone-aware UTC timestamps. Unknown metrics remain `None` rather than fabricated zeroes.
- **Consequences**: Strict validation guarantees that invalid states and hallucinated attributes fail immediately before persistence.

## ADR 011: Separation of LLM Draft Schemas from Enriched Persisted Models
- **Date**: 2026-09-18
- **Context**: LLM structured outputs cannot reliably compute derived values (e.g., word counts, duration estimates, token offsets, char offsets, database IDs). Complex Pydantic validators can also conflict with OpenAI JSON schema subsets.
- **Decision**: Separate lightweight LLM draft schemas (`app/models/drafts.py`) from enriched domain models. Drafts contain only raw LLM-authored content. Python services subsequently derive word counts, duration estimates, and token/character offsets.
- **Consequences**: High LLM reliability, compliance with structured output specifications, and strictly deterministic derived metrics.

## ADR 012: Contiguous Token-Sequence Phrase Matching and Zero-LLM Trigger Re-Anchoring
- **Date**: 2026-09-18
- **Context**: Spoken phrase triggers generated by LLMs frequently introduce slight typographical discrepancies (straight vs. curly apostrophes, comma differences, hyphenated words). Substring matching causes false positives (e.g. `pressure` matching inside `depressurization`).
- **Decision**: Implement a shared Unicode-aware tokenizer in `app/text.py`. Treat inter-word hyphens, commas, and whitespace as boundaries. Match contiguous normalized token sequences while preserving raw character spans in original narration. Re-anchor unique matches to the exact raw narration slice without burning an LLM retry. Reject ambiguous (multi-match) or empty triggers.
- **Consequences**: Zero LLM retries for typographical variances, exact span alignment, and guaranteed prevention of substring false positives.

## ADR 013: Deterministic Candidate ID Generation via Normalized URL Hashes
- **Date**: 2026-09-18
- **Context**: Deduplicating topics discovered across RSS, NASA, and SearXNG requires deterministic identifiers that avoid duplicates caused by minor URL variations (casing, default ports, trailing slashes, tracking query parameters).
- **Decision**: Implement `normalize_canonical_url()` and `generate_candidate_id()`. Candidate IDs use the `cand_` prefix followed by the first 16 hex characters of the SHA-256 digest of the canonicalized URL (64 bits entropy).
- **Consequences**: Deterministic, idempotent candidate ingestion across discovery providers with negligible collision risk.

## ADR 014: SQLite Persistence with WAL Mode, Immediate Transactions, and Schema Versioning
- **Date**: 2026-09-18
- **Context**: The engine requires local persistence for candidates, sightings, source documents, research packets, hooks, script variants, shortlist snapshots, duplicate decisions, and execution runs. It must avoid heavyweight database engines (Postgres, Redis) and handle concurrent reader/writer access without deadlocks.
- **Decision**: Use SQLAlchemy 2 Declarative ORM backed by local SQLite. Enable `foreign_keys = ON`, `busy_timeout = 5000`, `journal_mode = WAL`, and `synchronous = NORMAL` via connection event listeners. Transactions emit `BEGIN IMMEDIATE` to prevent reader-to-writer upgrade lock contention. Schema migrations are tracked in `schema_migrations`; any incompatible version raises `DatabaseSchemaMismatchError` with backup instructions rather than dropping tables.
- **Consequences**: Fast, zero-config local storage with ACID guarantees, multi-process safety, and schema integrity protection.

## ADR 015: Provider Cache Isolation with Cryptographic Identity Keys and Clock Injection
- **Date**: 2026-09-18
- **Context**: External API responses (LLMs, search engines) must be cached locally to conserve quotas and speed up repeated runs. However, cache keys must never leak API secrets, and different task roles (`extraction` vs `creative`) or prompt versions must never collide even if given identical text.
- **Decision**: Implement `CacheService` in `app/storage/cache.py`. LLM cache identity requires `model`, `task_role`, `prompt_version`, `schema_version`, and redacted payload hash. Search cache keys sanitize auth tokens and query parameters. Clock injection (`Callable[[], datetime]`) is supported for deterministic TTL testing and purging.
- **Consequences**: Cryptographically isolated caching, zero credential exposure in cache keys, and predictable offline TTL validation.

## ADR 016: Two-Phase Budget Reservations, Retry Accounting, Uncertain Failures, and Pacific Time Quota Resets
- **Date**: 2026-09-18
- **Context**: API calls and token consumption must strictly respect run ceilings and daily provider quotas without leakages during retries or network failures.
- **Decision**: Implement `BudgetService` using a two-phase reservation protocol (`check_and_reserve` -> `commit_reservation` / `fail_reservation`). Both OpenAI roles share a single run ceiling. Retries create separate attempts preserving prior audit records. Ambiguous network failures (timeouts, mid-stream disconnects) are committed as `uncertain` to prevent upstream quota leaks. YouTube daily quota resets at midnight US Pacific Time (`America/Los_Angeles`) rather than UTC midnight. Pricing table follows dated 2024-08 rates with separate input, cached-input, and output token accounting. Total package estimates enforce a $0.01 floor when LLM calls are made.
- **Consequences**: Zero accidental quota overages, robust retry accounting, and accurate billing audit trails.

## ADR 017: RSS/Atom Ingestion, In-Memory Feed Parsing, and Conditional HTTP Caching
- **Date**: 2026-09-18
- **Context**: Ingesting RSS and Atom feeds across diverse scientific sources (NASA, ESA, arXiv, MIT News, NOAA, USGS) requires robust network safety, prevention of hidden network requests, and avoidance of redundant downloads.
- **Decision**: Fetch raw feed bytes strictly via `httpx.Client` with timeout ceilings (10s connect, 15s read), maximum 3 redirects, and a 5MB payload limit. Pass bytes directly to `feedparser.parse(content)` to prevent feedparser's internal network fetching logic from executing. Support conditional GET requests using `If-None-Match` (ETag) and `If-Modified-Since` cached headers. Handle HTTP 304 Not Modified without reprocessing entries. Isolate per-feed exceptions so that failure of an individual feed records a `ProviderResult` failure without aborting healthy feeds. Missing publication dates remain `None` rather than falling back to current retrieval time.
- **Consequences**: Zero accidental network leaks from feedparser, efficient bandwidth usage via conditional caching, and robust per-feed fault isolation.

## ADR 018: Academic Feed Triage with Bounded Regex Matching and Soft Mode Scoring
- **Date**: 2026-09-18
- **Context**: Pre-print academic feeds (e.g. arXiv) frequently contain highly theoretical, formulaic papers without empirical or engineering substance. Simple substring searches cause false positives (e.g., matching `pressure` inside `depressurization`, or `proof` inside `waterproof`), while overly aggressive negative vetoes discard valuable applied research.
- **Decision**: Implement `AcademicFilter` using bounded regex word boundary matching with constrained English inflection rules (e.g., `-y` to `-ies`, `-sis` to `-ses`, optional trailing `-s`). Strip HTML and LaTeX math prior to analysis. By default, operate in soft mode: no single negative term vetoes a candidate. Mixed signals (both positive and negative matches present) yield a `needs_review` decision (`passed=True`) to allow editorial inspection. Candidates with short or missing abstracts yield `low_information` (`passed=False`). Strict mode is opt-in and reversible via configuration or CLI flags.
- **Consequences**: High-precision filtering of academic candidates, zero false-positive substring collisions, and preservation of nuanced applied research.

## ADR 019: NASA APOD Metadata Discovery Adapter, Bounded Lookback, and Safe Key Handling
- **Date**: 2026-09-18
- **Context**: Discovering visually compelling space science and extreme engineering topics from NASA without treating a NASA API key as a universal search engine, without downloading media assets (images/videos), and without leaking credentials.
- **Decision**: Implement `NasaClient` targeting the official Astronomy Picture of the Day endpoint (`https://api.nasa.gov/planetary/apod`) with bounded lookback (1–30 days, default 7). Canonical URLs point to authoritative permanent explanation pages (`https://apod.nasa.gov/apod/apYYMMDD.html`), storing media asset links (`url`, `hdurl`), media type (`image` or `video`), and copyright strictly in provenance metadata. Zero media bytes are downloaded. APOD selection dates represent NASA curation/feature dates and are explicitly marked as distinct from underlying observation/event dates. `NASA_API_KEY` is sent strictly to `api.nasa.gov` and redacted from all exceptions, logs, and query diagnostics. Missing credentials cleanly disable the adapter by default; demo key mode (`DEMO_KEY`) requires explicit opt-in (`NASA_ALLOW_DEMO_KEY=True`). Query responses are cached locally via `CacheService` with a 24-hour TTL. Multi-provider sightings (RSS vs. APOD) merge idempotently through `CandidateRepository.upsert_candidate()` without losing source provenance.
- **Consequences**: Zero secret leakage, zero unbudgeted media downloads, robust rate limiting/error isolation, and seamless multi-provider deduplication.

## ADR 020: SearXNG-Only Docker Scope, Secret-Safe Settings Setup, and Budgeted Tavily Fallback
- **Date**: 2026-09-18
- **Context**: Project requirements mandate local metasearch via SearXNG in Docker without container creep, Docker socket mounts, or exposed credentials. When local search fails or yields insufficient leads, an optional fallback to Tavily must enforce two-phase budget reservation without recursive calls or speculative double querying. Search snippets must be explicitly treated as discovery leads rather than verified evidence.
- **Decision**:
  1. Define `compose.yml` with exactly one service (`searxng`) bound exclusively to `127.0.0.1:8080:8080`. Never inject `.env` into the container. No privileged flags or docker socket mounts.
  2. Implement `scripts/setup_searxng.py` generating untracked `searxng/settings.yml` from `searxng/settings.template.yml` with a 64-hex-char cryptographically random secret key, preserved idempotently across repeated runs without printing secrets.
  3. Define `SearchResult` domain model treating snippets strictly as preliminary discovery leads, not verified scientific evidence.
  4. Implement `WebSearchService` coordinating: Cache check → SearXNG query → Tavily fallback (only when explicitly enabled via `TAVILY_FALLBACK_ENABLED=True`, key configured, trigger met, and `BudgetService` reservation succeeds). Search queries are scrubbed of local file paths and credentials before dispatch.
  5. Cost policy follows dated 2024-08 rates (1 credit basic, 2 credits advanced).
- **Consequences**: Strict container isolation, zero credential leakage, robust local search with budgeted API fallback, and clear boundary between discovery leads and factual evidence.

## ADR 021: YouTube Public Comparison Signals, Quota Segregation, and Lifetime Metric Modeling
- **Date**: 2026-09-18
- **Context**: Investigating public audience interest and comparative topic landscape requires observing YouTube metadata via the YouTube Data API v3 (`search.list` and `videos.list`) without leaking secrets, assuming account-wide knowledge of quota consumption, or fabricating private analytics (retention, swipe-away rate, vertical aspect ratio). Quota rules mandate separating search call ceilings from detail request ceilings, enforcing midnight US Pacific Time resets, and caching public metadata in compliance with developer terms.
- **Decision**:
  1. Target official YouTube Data API v3 endpoints (`https://www.googleapis.com/youtube/v3/search` and `/videos`) checked on 2026-09-18.
  2. Implement `YouTubeClient` with strict read-only access. `YOUTUBE_API_KEY` is redacted from all error messages, URLs, and diagnostics. Missing keys gracefully degrade without halting pipeline execution.
  3. Enrich only the frozen shortlist (default top 5, `YOUTUBE_ENRICH_TOP_N=5`). Outside candidates are never contacted and never compared directly against enriched candidates.
  4. Quota management tracks separate per-run attempts and daily limits for `search` and `details`. Resets occur at midnight US Pacific Time (`America/Los_Angeles`). Cache hits spend 0 quota units. If a candidate enrichment fails, the candidate remains unenriched; no 6th candidate is contacted or refilled into the subset.
  5. Sampled comparison features calculate `median_views`, `log10_median_views`, `median_lifetime_views_per_day` (explicitly documented as lifetime-average, not current velocity), `channel_diversity`, and IQR outlier detection. Minimum age denominator (`min_age_days = 1.0`) prevents rate inflation on tiny-age videos.
  6. Duration <= 60s is preserved as an imperfect heuristic (`is_short_heuristic`); never claim guaranteed Shorts classification, vertical format, or private retention metrics.
  7. Implement local caching via `CacheService` with a 7-day TTL adhering to YouTube API Developer Terms of Service data refresh/purge guidelines.
- **Consequences**: Rigorous, transparent comparison metrics without data fabrication, robust quota isolation, and full compliance with YouTube Developer Terms.

## ADR 022: Discovery Orchestration, Canonical URL Versioning, and Available-Weight Renormalization
- **Date**: 2026-09-18
- **Context**: Uniting diverse discovery sources (RSS/Atom, NASA APOD, and optional search leads) into a cohesive local workflow requires deterministic URL canonicalization to avoid silent candidate ID drift, transparent relevance filtering against core editorial pillars, and explainable 0–100 component scoring. Preliminary local ranking must operate purely offline without contacting YouTube or LLMs. When YouTube metrics are unobserved, scores must not invent neutral or zero values. A frozen top-5 shortlist boundary must ensure outside candidates are never contacted.
- **Decision**:
  1. Implement `canonicalize_url` with version constant `CANONICALIZATION_VERSION = "1.0"`. Strips marketing/tracking query parameters (`utm_*`, `fbclid`, `gclid`, `ref`, `source`, `campaign`, `trk`) and URL fragments while strictly preserving meaningful content parameters (`?v=...`, `?id=...`, `?article=...`). Text normalization applies NFC Unicode normalization, HTML stripping, unescaping, and whitespace collapsing. Raw source titles and URLs are permanently retained in `CandidateProvenance` for auditability.
  2. Implement `RelevanceFilter` enforcing the three core pillars (*future science*, *space*, *extreme engineering*, and scientifically grounded *extreme nature*), while rejecting politics, celebrity gossip, generic marketing, and sensational clickbait. Consumes Stage 05 academic triage metadata once without duplicate penalties. Supports manual inclusion overrides (`force_include=True` or explicit candidate ID set).
  3. Implement explainable 0–100 component scoring via `CandidateScorer`:
     $$\text{Score} = 0.25 \times \text{demand} + 0.20 \times \text{visual} + 0.15 \times \text{freshness} + 0.15 \times \text{novelty} + 0.15 \times \text{source\_priority} + 0.10 \times \text{curiosity} - 0.20 \times \text{competition}$$
     - Preliminary local ranking uses available-weight renormalization: divides local weighted sum ($0.20 \times \text{visual} + 0.15 \times \text{freshness} + 0.15 \times \text{novelty} + 0.15 \times \text{source\_priority} + 0.10 \times \text{curiosity}$) by available weight sum ($0.75$).
     - Missing competition penalty is 0, not a deduction. Evergreen science topics receive an evergreen freshness floor, preserving viability despite publication age.
     - Stable tie-breaking resolves deterministically across `(score, novelty, visual, publication date/freshness, candidate ID)`.
  4. Implement `DiscoveryOrchestrator` enforcing the frozen shortlist boundary (`YOUTUBE_ENRICH_TOP_N = 5`). Only the top 5 candidates are enriched; outside candidates remain untouched. Persists ranked snapshots in `ShortlistRepository`. Includes a clean interface seam for Stage 10 near-duplicate semantic clustering.
  5. Provide offline CLI commands: `python -m app discover` (defaults to offline fixture discovery) and `python -m app shortlist` (100% offline snapshot inspection with zero network calls).
- **Consequences**: Deterministic, drift-resistant candidate identities, strict failure isolation across providers, transparent explainable ranking, zero unbudgeted API calls, and full offline testability.

## ADR 023: Explainable Deduplication Engine, Exact Title Hashes, Lexical Shingles, and Rejection Lookback Windows
- **Date**: 2026-09-18
- **Context**: Preventing redundant research, content fatigue, and topic exhaustion requires detecting duplicates across both candidate discovery and downstream concept generation. Simple keyword overlap causes severe false-positive collisions on broad scientific topics (e.g. treating two completely different physics papers about Venus or black holes as duplicates), while permanently blacklisting previously rejected concepts permanently kills viable scientific domains. Vector databases or paid embedding APIs would violate the zero-cost offline CLI requirement.
- **Decision**:
  1. Implement `DuplicateDetector` running 100% offline via `LexicalDuplicateDetector` without vector databases or embedding APIs, exposing a typed `SemanticDuplicateDetectorInterface` protocol for future drop-in backends.
  2. Formally distinguish three distinct deduplication cases:
     - *Case 1 (Same item/URL observed again)*: Exact canonical URL match (`CANONICAL_URL`) yielding `EXACT_DUPLICATE`; upserts sighting and merges provenance without creating duplicate candidate records.
     - *Case 2 (Different sources reporting same event or claim)*: Exact normalized title hash (`NORMALIZED_TITLE`) or high lexical similarity (`LEXICAL_SHINGLE` $\ge 0.75$) across different URLs/publishers yielding `LIKELY_DUPLICATE` (syndicated press releases / multi-source coverage), grouping evidence while preserving distinct sources.
     - *Case 3 (New video concept too similar to past project history)*: Historical comparison against `ProjectModel` capturing lifecycle state (`draft`, `published`, `rejected`).
  3. Implement Rejection Lookback Windows: Past rejected drafts are governed by `DEDUPLICATION_REJECTION_LOOKBACK_DAYS` (default 30 days). Inside the window, duplicates reference the active rejection; outside the window, topics are reclassified to `NEEDS_REVIEW` with an explicit reconsideration note, preventing permanent topic blacklisting.
  4. Explanatory Angle & Payoff Differentiation: Candidates sharing broad scientific keywords (`BROAD_SUBJECT_KEYWORDS`) but possessing distinct physical mechanisms or explanatory payoffs are classified as `RELATED_NEW_ANGLE` (similarity $< 0.50$).
  5. Two-Stage Deduplication Evaluation:
     - Candidate-stage (`evaluate_candidate_pair`): Compares normalized title and summary using composite token Jaccard (45%), containment (35%), and 2-gram shingles (20%) with light stemming and reporting verb filtering.
     - Concept-stage (`evaluate_concept_pair`): Compares `topic`, `central_claim` (45%), `angle` (25%), and `payoff` (15%) with auxiliary visual motif analysis. Hook or visual prompt variations alone never disguise an identical central claim.
  6. Persistence & Auditability: Full decision records with structured JSON metadata are stored in `duplicate_decisions` via `DuplicateDecisionRepository`. Supports manual inclusion overrides (`is_override=True`).
- **Consequences**: Deterministic, fully explainable deduplication, zero vector database dependencies, safe recovery of rejected concepts, and robust multi-source evidence grouping.

## ADR 024: Shared OpenAI Text Gateway, Task-Role Model Routing, SSRF/DNS-Rebinding Socket Pinning, and Evidence-Backed Research Claim Verification
- **Date**: 2026-09-18
- **Context**: Grounding scientific video ideation in verifiable facts requires fetching candidate source materials, optional bounded web corroboration, and LLM-assisted claim extraction while strictly preventing SSRF attacks, DNS rebinding exploits, token/cost budget overruns, and LLM hallucinations.
- **Decision**:
  1. Implement `OpenAITextGateway` with explicit task-role model routing (`TaskRole.EXTRACTION` -> `EXTRACTION_MODEL` / `gpt-4o-mini`, `TaskRole.CREATIVE` -> `CREATIVE_MODEL` / `gpt-4o`). Reject unknown task roles; external inputs can never influence model selection.
  2. Implement zero model escalation: `EXTRACTION_MODEL` is never escalated to `CREATIVE_MODEL` under any failure.
  3. Pre-dispatch budget checks via `BudgetService.reserve_budget` and `commit_spend`, tracking normalized token counts and pricing (`calculate_openai_cost`), with caching via `CacheService` to prevent duplicate API spends.
  4. Tenacity-based single retry (`max_retries=1`) on transient errors (rate limits, network connection errors, 5xx server errors), with SDK retries disabled (`max_retries=0`).
  5. Deterministic `FixtureLLMProvider` for offline test suites, satisfying zero-network test requirements.
  6. Implement `SafeSourceFetcher` with strict SSRF defense:
     - URL validation rejects non-HTTP/HTTPS schemes, user credentials (`user:pass@`), non-standard ports (strictly allowing only 80 and 443, explicitly blocking port 8080 used by SearXNG), and cloud metadata endpoints (`169.254.169.254`, `metadata.google.internal`).
     - Low-level DNS rebinding defense via `SSRFSafeBackend(httpcore.SyncBackend)` which resolves DNS hostnames upfront, validates all resolved IP addresses against private, loopback, link-local, reserved, multicast, and carrier-grade NAT ranges (`is_safe_public_ip`), and connects directly to the validated IP address at the socket level to eliminate time-of-check to time-of-use (TOCTOU) DNS rebinding.
     - Bounded decompression and streaming reading capped at `RETRIEVAL_MAX_BYTES` (2 MB) to prevent zip bombs/decompression exhaustion.
     - Individual redirect tracking capped at `RETRIEVAL_MAX_REDIRECTS` (3), validating target URLs at each redirect hop before following.
     - Clean HTML parsing via `ContentHTMLParser` stripping scripts, styles, navigation, headers, footers, and tracking elements, falling back to readable text extraction.
  7. Authoritative source registry (`config/authoritative_sources.yml`) classifying institutions (NASA, ESA, NOAA, USGS, CERN, ESO, arXiv, Nature, Science, etc.) into tiers and qualification flags (`is_peer_reviewed`, `is_preprint`, `requires_corroboration`).
  8. Implement `ResearchService` and Python factual claim verification (`verify_excerpt_in_source`):
     - Delimits untrusted source documents inside `<source_document id="...">` blocks in LLM prompts to prevent prompt injection.
     - Verifies every cited evidence reference contains a valid document ID and that cited verbatim excerpts exist in the retrieved document text under whitespace normalization.
     - Automatically demotes hallucinated excerpts or unverified claims to `grounding_status="unverified"`.
     - Automatically flags arXiv preprints as `is_peer_reviewed=False`, requiring downstream caution.
     - Evaluates central claim grounding: if the central claim is unverified, editorial status is gated to `needs_more_evidence` or `rejected`.
- **Consequences**: Provably safe source retrieval immune to SSRF and DNS rebinding, zero unexpected API billing, deterministic offline testability, and strict factual grounding that eliminates unverified claims from proceeding to script generation.

## ADR 025: Grounded Hook Generation, Seven Narrative Archetypes, Deterministic Python Filtering, and Creative Rubric Critique
- **Date**: 2026-09-18
- **Context**: Opening hooks in short-form science video ideation are a central creative entryway, not decorative sentences appended after narration is written. Hooks must evoke intellectual curiosity and awe while honoring verified research facts. Purely heuristic or keyword-based scoring fails to evaluate narrative tension, while unconstrained LLM generation risks sensational misinformation, unsupported superlatives, banned openings (`Did you know`), and invented deadlines.
- **Decision**:
  1. Implement `generate_hooks(research_packet, context)` in `app/generation/hooks.py` with explicit task-role model routing:
     - Hook generation uses `TaskRole.CREATIVE` (`CREATIVE_MODEL` / `gpt-4o`).
     - Editorial creative critique uses `TaskRole.CREATIVE` (`CREATIVE_MODEL` / `gpt-4o`).
     - Optional semantic claim support audits use `TaskRole.EXTRACTION` (`EXTRACTION_MODEL` / `gpt-4o-mini`).
     - Deterministic checks (banned openings, word count bounds, duplicate detection, claim integrity) use **neither** model.
  2. Implement 7 editorial narrative archetypes:
     - *Hostile Environment*: a machine or organism against extreme conditions.
     - *Inverse Reality*: a supported fact that reverses a familiar expectation.
     - *Scale Shock*: an intelligible, source-supported scale comparison.
     - *Engineering Against Nature*: a specific physical obstacle and attempted solution.
     - *Hidden Threat*: a real, proportionate hazard, not invented panic.
     - *Future Threshold*: a clearly qualified prototype/proposal and what it could enable.
     - *Calm-to-Tension Contrast*: a truthful contrast that leads into explanation.
     Preserved legacy aliases (`CONTRADICTION`, `FORBIDDEN_TECH`, `EXISTENTIAL_WONDER`, `EXTREME_CHALLENGE`) to ensure complete backward compatibility.
  3. Strict Python deterministic checks:
     - Banned openings (`Did you know`, `Imagine`, `Have you ever wondered`, `In this video`, `Today we will`, `Scientists have discovered something amazing`) stripped of leading ASCII/Unicode quotes (`"`, `'`, `“`, `”`, `‘`, `’`, `«`, `»`), punctuation, and whitespace, without rejecting later sentence occurrences.
     - Spoken dialogue bounds: 6–16 words style preference, enforced hard bounds (4–25 words).
     - Reference integrity: all cited claim IDs must exist in the research packet.
     - Qualification mismatch: speculative proposals/prototypes described as operational reality without required qualification are rejected.
  4. Explicit 6-dimension creative rubric:
     $$\text{Composite} = 0.25 \times \text{faithfulness} + 0.20 \times \text{curiosity} + 0.15 \times \text{clarity} + 0.15 \times \text{visual} + 0.15 \times \text{payoff} + 0.10 \times \text{originality}$$
     - Factual hard gate: any hook with ungrounded claims or factual faithfulness $< 50.0$ is excluded from selection regardless of creative score.
     - Deterministic fallback scoring when critic is disabled or fallback triggered.
  5. Reproducible multi-criteria tie-breaking across `(-composite_score, -factual_faithfulness, -curiosity_gap, -visual_strength, -immediate_clarity, id)`.
  6. Explicit failure/review states (`needs_review` / `failed`) with zero unhandled crashing on exhausted budgets or total candidate rejection.
- **Consequences**: Rigorous creative generation grounded in verified science, elimination of clickbait tropes and banned openings, deterministic offline testability, and explainable audit trails for every retained hook option.

## ADR 026: Script Variant Generation, Verbatim Hook Contract, and Adaptive 9:16 Storyboard Trigger Re-Anchoring
- **Date**: 2026-09-18
- **Context**: In Stage 13, the primary content-generation subsystem transforms an accepted research packet and winning hook into structured creative briefs, narrative script variants, and dynamic visual storyboards. The system must produce production text materials only (never calling image/video/audio APIs), strictly preserve the chosen hook in beat 1, derive continuous narration metrics in Python, generate adaptive 9:16 vertical scene prompts (6-14 scenes), and re-anchor phrase triggers locally to guarantee zero gaps and zero overlaps across adjacent scenes.
- **Decision**:
  1. Primary Content-Generation Subsystem:
     - Pure text-generation only: produces narration beats, continuous voiceover, visual prompts, negative prompts, camera motions, and manual overlay notes. Never calls image/video/audio generation APIs.
     - Routes narration variants, visual prompts, style guide, and editorial critiques through `TaskRole.CREATIVE` (`CREATIVE_MODEL` -> `gpt-4o`).
     - Preserves all scientific uncertainties and caveats from research packet without converting tentative findings into certainties.
  2. Structured Creative Brief & 5-Beat Progression:
     - `build_creative_brief`: encapsulates topic, supported claims, uncertainties, visual facts, chosen hook, promised payoff, audience (`"global English"`), target duration (35s), target WPM (155), and bounds (20-45s).
     - 5 ordered narrative beats: `hook` -> `setup` -> `escalation` -> `payoff` -> `resolution`.
     - Verbatim Hook Contract: Beat 1 strictly contains the chosen hook verbatim; Python overwrites any LLM drift to guarantee the contract.
     - Generates 2 variants by default with distinct storytelling angles (e.g. awe/scale, engineering limit, mechanism); supports configured third variant.
     - Derives continuous narration, word count (`count_words`), and duration (`calculate_estimated_duration` at 155 WPM) strictly in Python.
  3. Editorial Critique & Selection:
     - Multi-criteria rubric evaluating narrative flow, factual integration, pacing, and payoff delivery.
     - Deterministic fallback scoring if critic is disabled or run budget is exhausted.
  4. Adaptive Dynamic Storyboarding (9:16 Vertical Framing):
     - Duration-scaled density bounds: 20-25s -> 6-8 scenes, 25-35s -> 8-12 scenes, 35-45s -> 10-14 scenes (clamped 6-14).
     - Composed specifically for vertical 9:16 framing with explicit focal points (`top`, `center`, `bottom`) and camera motions.
     - Text, equations, and technical diagrams strictly relegated to `manual_overlay_notes` rather than prompted inside image generators.
     - Intentional image reuse (crop/zoom) explicitly supported and tracked via `is_reused: bool` and `reused_from_scene_id: int`.
     - Compact `VisualStyleGuide` covering subject design, materials, environment, lighting, color language, and scale cues.
  5. Phrase Trigger Re-anchoring & Adjacent Spans:
     - Spoken phrase triggers (3-6 tokens) matched and re-anchored locally in Python using `app.text` canonical utilities without consuming LLM retries.
     - Scene 1 strictly starts at token 0 and character 0.
     - Adjacent spans partition the continuous narration from token 0 to end with zero gaps and zero overlaps.
     - Detects and rejects ambiguous (repeated) triggers, out-of-order triggers, and triggers skipping leading words.
     - Invalidation check: `is_storyboard_valid_for_narration` flags existing storyboards as invalidated if narration is rewritten.
  6. SQLite Persistence:
     - Persists script variants, evaluations, style guide, and storyboard scenes in `ScriptVariantModel` (`scenes_json`, `style_guide_json`, `evaluation_json`).
- **Consequences**: Deterministic, testable content-generation workflow that respects budgets, produces production-ready video scripts and visual prompt packages, guarantees zero narration drift or gap in scene timing, and strictly stays within pipeline scope boundaries.

## ADR 027: Deterministic Validation, Semantic Quality Gates, Bounded Content Repair, and Pre-Audio Review Packaging
- **Date**: 2026-09-18
- **Context**: Stage 14 connects candidate discovery, deduplication, evidence synthesis, hook selection, script drafting, and storyboarding into a cohesive local service workflow. Content must undergo rigorous deterministic validation and source-grounded quality gates before human editorial packaging. Unbounded LLM retry loops, unverified scientific claims, invalid phrase trigger spans, or silent model escalation must be prevented without introducing heavyweight orchestration frameworks (e.g. LangGraph, Celery, Redis). Output readiness must never be confused with human publication approval.
- **Decision**:
  1. Deterministic Structural & Timing Validation:
     - Implemented `validate_structural_integrity` in `app/validation/structural.py` returning structured `ValidationIssue` entries with codes, severity, field paths, and repair hints without calling an LLM.
     - Enforces canonical script agreement (continuous narration equals concatenation of exact beat narrations).
     - Derives word count and timing strictly in Python at configured WPM (155). Supported duration bounds (20–45s) trigger hard errors; preferred targets (30–40s, 65–90 words) trigger soft warnings.
     - Banned openings check strips leading ASCII/Unicode quotes, punctuation, and whitespace before evaluating against `HOOK_BANNED_OPENINGS`.
     - Scene count bounds enforce 6–14 scenes with duration-scaled density warnings.
     - Phrase triggers must start at token 0 and character 0 for scene 1, be 3–6 tokens in length, appear in chronological order, and partition narration into adjacent spans with zero gaps and zero overlaps.
     - Spoken triggers and narration must not introduce signed number or unit distortions.
     - Power words validation requires 3–5 high-impact sensory/scientific power words from candidate list (`extract_candidate_power_words`).
     - Claim reference integrity verifies that all cited claims exist in the research packet and are not `UNSUPPORTED` or `CONTRADICTED`.
     - Prohibits forbidden media assets (generated video/audio binaries) and hardcoded audio timing.
  2. Dual-Role Model Routing:
     - Factual claim audit (`audit_script_claims`) routes to `TaskRole.EXTRACTION` (`EXTRACTION_MODEL` -> `gpt-4o-mini`) using `ScriptClaimAuditDraft`.
     - Subjective editorial critique (`assess_editorial_quality`) and content rewrites route to `TaskRole.CREATIVE` (`CREATIVE_MODEL` -> `gpt-4o`) using `QualityAuditDraft`.
     - Both roles share the unified run budget in `BudgetService`.
  3. Bounded Workflow & Content Repair Loop:
     - Implemented `WorkflowOrchestrator` in `app/workflow/orchestrator.py` using pure Python service coordination.
     - Bounded repair loop allows at most 2 content rewrite attempts after the initial draft (maximum 3 generation passes total).
     - Punctuation-only and formatting discrepancies between draft triggers and narration are repaired locally in Python via `repair_formatting_only_triggers` without consuming a content rewrite attempt.
     - Stale storyboards are invalidated and regenerated/re-anchored upon script rewrites.
     - Persistent validation failures halt at the 2-rewrite cap with `WorkflowStatus.NEEDS_REVIEW`.
  4. Early Stopping & Failure Isolation:
     - Insufficient evidence (research packet decision `reject` or central claim `UNSUPPORTED`) immediately stops execution with `WorkflowStatus.REJECTED` (zero hook or script calls dispatched).
     - Early or final concept duplicate matches halt execution with `WorkflowStatus.NEEDS_REVIEW`.
     - Budget exhaustion mid-pipeline halts gracefully with `WorkflowStatus.FAILED` and records stage diagnostics.
  5. Pre-Audio Review Packaging & Persistence:
     - `IdeationPayload` enforces `requires_human_review=True` as a strict invariant. Output readiness represents technical review readiness, not publication authorization.
     - Projects in review or failure states (`needs_review`, `rejected`, `failed`) never expose an approved package.
     - Execution diagnostics, validation issues, settings snapshots, and review readiness flags are persisted in `RunManifest` (`RunModel`) and `ProjectModel`.
- **Consequences**: Provably bounded execution with zero infinite loops, strict separation of extraction and creative roles, mathematically verified storyboard timing spans, zero unverified claims reaching editorial review, and complete compliance with project boundaries and budget policies.


