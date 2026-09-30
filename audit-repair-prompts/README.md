**Antigravity repair prompt pack — Future Science Shorts Engine**

Prepared from the uploaded September 24 batch audit and the subsequent script/image-prompt quality review. This is a repair sequence for the existing repository, not a request to rebuild the application. The prompts require implementation and evidence, not another plan-only response. Their success is not yet verified: the repository was not available when this pack was authored.

**How to run it.** Extract this ZIP at your project root so the folder is named `audit-repair-prompts`. Open the existing project in Antigravity. Read the table below, then send the contents of `prompts/01_baseline_and_reproductions.md`. Run one prompt at a time, in order. Each prompt reads the shared contract and the recorded progress from earlier milestones. Start a new chat if context becomes unwieldy; the files provide continuity. Do not paste all 12 prompts at once.

Alternatively, with file access enabled, send:

> Read `audit-repair-prompts/SHARED_CONTRACT.md`, then execute `audit-repair-prompts/prompts/01_baseline_and_reproductions.md`. Implement and verify this milestone; do not stop after writing a plan. Read the referenced audit files. Do not run paid calls.

Replace the prompt filename for later milestones. Continue when its acceptance checks pass. A pre-existing unrelated test failure may be documented, but failures relevant to evidence integrity, budgets, origin isolation, or this milestone block advancement. Do not accept a response that merely says “all tests passed”: require the named tests, actual commands, and inspected artifacts requested by the prompt.

| Order | Prompt | Concrete outcome |
|---|---|---|
| 01 | Baseline and reproductions | Actual code paths, preserved historical evidence, regression cases |
| 02 | Real research and extraction | Source documents, atomic claims, qualifiers, intact math/text |
| 03 | Honest validation | Unsupported evidence cannot pass; reviews bind to artifacts |
| 04 | Coordinator and lineage | Correct versions, truthful traces, dependency invalidation |
| 05 | Budgets, retries, accounting | Bounded attempts, reliable counters, recoverable runs |
| 06 | Discovery, briefs, hooks | Concrete visual questions and evidence-supported openings |
| 07 | Script generation | Clear mechanisms, distinct alternatives, meaningful payoffs |
| 08 | Visual direction | Accurate, coherent scene prompts with purposeful imagery |
| 09 | Reviewer calibration | Discriminating evidence-aware review, no invented fallback scores |
| 10 | Targeted revisions | Up to three useful revisions with progress checks |
| 11 | Batch/export verification | Honest summaries, consistent exports, offline target-14 proof |
| 12 | Controlled live verification | Optional, explicitly bounded paid checks and real quality comparison |

Prompts 01–11 are offline by default: local files, fixtures, static checks, and mocked provider responses only. Reading official public documentation is allowed; it must not invoke the application's discovery/generation providers. Prompt 12 is optional and clearly authorizes a small paid verification campaign **only when you choose to send/execute that prompt**. It cannot be activated merely because the file is present or referenced. Its authorization does not extend to unlimited reruns or generating 14 live packages.

**What to provide.** The pack includes the original audited ZIP, the complete audit, measurements, and inventory under `reference/`. Antigravity must also have access to your real application repository. Keep `keys.txt` and `.env` in their current protected locations; the prompts use the existing configuration loader and prohibit printing secret values. You do not need to copy any keys into this pack.

**Keep the prompt pack local if desired.** Without changing `.gitignore`, add `/audit-repair-prompts/` to the repository's local exclude file. Locate that file using `git rev-parse --git-path info/exclude`; append the entry without replacing existing contents. This works for untracked files. Already tracked files require a deliberate separate index change; do not assume exclusion removes them from Git history. The agent must not commit or push unless separately requested.

**Retry changes.** The proposed defaults are three total attempts per transient transport operation, one structured-output repair, and three targeted content revision rounds per candidate. These are separate counters; all resulting provider requests share the same budgets. Research gaps get bounded new research, not repeated unsupported drafts. See `RETRY_POLICY.md` for precise counting, stops, and exceptions.

**Scope.** Keep the current LangGraph/LangChain integration if present, the existing Python/Pydantic/storage design, and Docker's current SearXNG role. This pass outputs scripts and image prompts only. It does not add image generation, TTS, rendering, upload, a web dashboard, extra debating agents, or parallel generation.

`ALL_PROMPTS.md` is supplied separately as a convenient combined reading copy. The ZIP contains the individually runnable prompts, shared guidance, and complete audit references. The final report should distinguish code verified offline, behavior observed live, and editorial opinions requiring human review. No automated score constitutes production approval or a monetization guarantee.

`RUNTIME_PROMPT_BLUEPRINTS.md` supplies concrete starting instructions for the application's research, script-writing, storyboard, critic, and revision model calls. Antigravity must adapt and wire them into the real interfaces; they are not additional milestones for you to run.
