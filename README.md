# Future Science Shorts Ideation Engine

A local Python ideation engine designed for:
> **“Future science, space and extreme engineering explained through cinematic Shorts.”**

The engine produces thoroughly researched, claim-grounded, human-reviewable production packages containing structured metadata, alternative hooks, script variants, and scene-by-scene image prompts ready for manual generation in external tools.

---

## Key Principles & Scope Boundaries

1. **Local Python Execution**: The entire ideation pipeline runs natively on your machine under Python 3.12.
2. **Docker Strictly for SearXNG**: Docker is used **exclusively** to run a local SearXNG search instance on `127.0.0.1:8080` (`http://localhost:8080`). No Python application container, database container, or public ingress is used.
3. **Pre-Audio Production Packages**: The engine outputs structured text and data (JSON/Markdown). It does **not** generate audio (TTS), render video, or automatically create images.
4. **Offline by Default**: Automated tests run completely hermetic and offline. Network sockets are blocked in tests by default unless explicitly decorated with `@pytest.mark.live`.
5. **Rigorous Evidence Grounding**: Distinguishes hypotheses, simulations, lab prototypes, and deployed technology. Banned formulaic hook cliches are filtered out deterministically.

---

## Repository Structure

```text
├── app/
│   ├── __init__.py           # Application version and metadata
│   ├── __main__.py           # python -m app entry point
│   ├── cli.py                # Command-line interface (argparse)
│   ├── config.py             # Configuration and settings loader
│   ├── discovery/            # RSS & NASA topic discovery
│   ├── generation/           # Hook, script, and storyboard generation
│   ├── models/               # Domain data models (Pydantic v2)
│   ├── providers/            # Service adapters (OpenAI, SearXNG, YouTube)
│   ├── research/             # Retrieval, scraping, and claim extraction
│   ├── storage/              # SQLite persistence and budget ledgers
│   └── validation/           # Structural validation and quality audits
├── config/                   # Configuration files (academic filters, feeds)
├── docs/                     # Documentation & specifications
│   ├── ARCHITECTURE.md       # Architectural layers and design
│   ├── BUILD_PROGRESS.md     # 15-stage implementation tracker
│   ├── DECISIONS.md          # Architectural Decision Records (ADRs)
│   └── PROJECT_BRIEF.md      # Persistent project specification contract
├── scripts/                  # Setup and maintenance utility scripts
├── tests/                    # Unit and integration test suite
│   ├── conftest.py           # Pytest fixtures and network blocker
│   └── fixtures/             # Deterministic test fixtures
├── AGENTS.md                 # Operating guidelines for AI agents
├── pyproject.toml            # Package configuration and dependencies
├── .env.example              # Template environment variables
├── .gitignore                # Secret and cache ignore rules
└── .dockerignore             # Docker build defense-in-depth ignore rules
```

---

## Setup Instructions

### Prerequisites
- **Python 3.12** (64-bit)
- **Git**
- **Docker Desktop** (only required starting in Stage 07 for SearXNG)

### 1. Clone & Setup Environment

#### Windows (PowerShell)
```powershell
# Create virtual environment using Python 3.12
python -m venv .venv

# Activate virtual environment
.\.venv\Scripts\Activate.ps1

# Install package in editable mode with development dependencies
python -m pip install -e ".[dev]"
```

#### macOS / Linux (Bash / Zsh)
```bash
# Create virtual environment using Python 3.12
python3.12 -m venv .venv

# Activate virtual environment
source .venv/bin/activate

# Install package in editable mode with development dependencies
python -m pip install -e ".[dev]"
```

---

## Verification & Testing

All default tests run hermetically offline without API keys or internet access:

```powershell
# Run the test suite
pytest

# Run Ruff linter
ruff check .

# Check CLI offline help (requires zero environment variables or credentials)
python -m app --help

# Check CLI version
python -m app --version
```

---

## Security & Credentials

- Never commit `keys.txt` or `.env`. Both are strictly ignored by `.gitignore`.
- In Stage 02, a safe key importer script (`scripts/setup_env_from_keys.py`) will safely translate local `keys.txt` to `.env` without printing or leaking secrets.
- Review `AGENTS.md` for contributor and agent operating rules.
