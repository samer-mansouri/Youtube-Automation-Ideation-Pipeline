# Agent Operational Guidelines & Repository Rules

These guidelines are mandatory for all AI agents and automated tools working on this codebase.

## 1. Absolute Secret Protection
- **`keys.txt` & `.env`**: Never read, print, output, commit, or push `keys.txt`, `.env`, or any other secret files.
- Never pass secret values into LLM prompts, tool arguments, terminal logs, or error messages.
- Always ensure `.gitignore` and `.dockerignore` protect secrets.
- Verify untracked status using filename-only git commands (`git ls-files`, `git check-ignore`).

## 2. Honor the Project Specification
- `docs/PROJECT_BRIEF.md` is the authoritative specification for all build prompts.
- If requirements conflict, stop and describe the conflict before replacing code.
- Do not make unrequested architectural shifts.

## 3. Strict Stage-by-Stage Discipline
- Implement ONLY the requested prompt/stage.
- Do not build ahead or import dependencies from future stages prematurely.
- Verify acceptance criteria for the current stage before stopping.
- Update `docs/BUILD_PROGRESS.md` upon completing a stage.

## 4. Preserve User Work
- Never delete or re-scaffold the workspace into duplicate nested repositories.
- Preserve existing user files, scripts, and tests.

## 5. Offline Testing & Zero Network Leakage
- All tests must pass completely offline without network access or active API keys.
- Socket access is blocked by default in test suites; live network tests require the `@pytest.mark.live` opt-in marker.
- Use temporary directories (`tmp_path`) for all filesystem test operations.

## 6. Scope Boundaries & No Forbidden Components
- **Docker is ONLY for SearXNG** (`http://localhost:8080`, binding to `127.0.0.1:8080`).
- Never containerize the Python application.
- Never add media generators, TTS engines, video renderers, or automatic uploaders (the engine produces JSON/Markdown packages for manual review and external generation).
- Never add agent frameworks (e.g. LangChain, LangGraph, CrewAI), brokers, Celery, Redis, or web dashboards.
- Never execute automatic `git push` or publish to GitHub without explicit user authorization.
- Never initiate paid API calls without explicit authorization.
