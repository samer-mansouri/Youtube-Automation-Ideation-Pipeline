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
