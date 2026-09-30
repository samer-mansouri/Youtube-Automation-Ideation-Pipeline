**Prompt 11 — Integrate the repairs and prove honest batch behavior offline**

Read the shared contract, current progress, audit coverage map, and all outstanding requirements. Complete cross-cutting integration and offline verification. Do not run paid/live calls. Do not claim the scripts are live-quality verified from a fake-provider batch.

No paid/live provider calls are authorized in this milestone.

Preserve the ten established core package artifacts and any valid receipt/review additions. Resolve final narration, chosen variant, beats, hooks, source ledger, effective scene prompts, quality result, and version lineage into one canonical export view. Derive JSON and Markdown from that view; do not independently “patch up” disagreeing files. Validate a temporary package before publishing it to its final directory. Retain immutable parent lineage for regenerated historical projects.

Fix run/candidate/batch identity and time reporting. Receipts need real non-default run/batch/attempt identifiers and export time; manifests need actual run/stage times rather than duplicated export-time defaults. Mark unavailable historical times as unknown. Carry accounting, cache origin, source health, reviewer status, and revision stop reasons through every consumer. Missing legacy evidence must not become verified during migration.

Make batch output self-describing. Include summaries in JSON and readable Markdown, a frozen pool/checkpoint reference, attempted/accepted/degraded/rejected IDs and counts, structured rejection reasons, stop state, actual/restored limits and usage, retry/repair/revision counters, enrichment coverage, version/config/model identifiers, and package paths. Sensitive page content and credentials do not belong in summaries. New packaging should put every project under its own directory and reserve the batch root for batch metadata; read legacy root-level packages correctly.

Verify pool sizing and acceptance: automatic pool size at least `max(target * 2, max_attempts)`; no accidental five-candidate truncation; distinct candidate attempts separate from provider retries; accepted candidates/projects unique within the batch; degraded items count only under explicit policy; LIVE refuses FIXTURE/DEMO/MIXED provenance before paid requests; no candidate accepted solely because files exist. Freeze order across resume and reject conflicting configuration rather than rediscover/rerank.

Prove atomicity at the application level, not just isolated file renames. Use the database/checkpoint as a clear source of truth and deterministic reconciliation for the crash gap between committed export, acceptance row, and derived summaries. A crash must not cause duplicate counting, free-reset usage, or regeneration of an accepted package. Backups/migrations follow the shared contract.

Run an offline CLI batch with more than five frozen candidates, deliberate rejections and top-up, and 14 distinct accepted fixture packages. This demonstrates orchestration capacity, not 14 newly fact-checked live topics. Also exercise insufficient pool, attempt cap, budget cap, invalid configuration, interrupted/resumed execution, and unavailable evaluations. Use real subprocess CLI exit codes: zero only for a reached target, nonzero for unmet/invalid terminal states. Test interruption in a platform-appropriate way and disclose simulated versus actual signal coverage on Windows.

Run the complete repository suite and static checks using the actual tools configured by the repo. If applicable:

```text
python -m pytest -q
python -m ruff check .
python -m ruff format --check .
git diff --check
```

Use real test paths, not guessed commands. Include focused batch/export/repair tests and the full offline CLI output. Produce a requirement-to-test table with observed results, not a test-count boast. Revalidate all 13 historical packages independently and demonstrate that empty scientific support is not accepted under current rules; preserve originals.

**Completion evidence:** changed files, all gates/exit codes, target-14 offline batch IDs/paths/counts, cross-file comparison samples, current unresolved issues, and a blind before/after quality worksheet. Update `docs/repair/PROGRESS.md`. If critical integrity/accounting/origin tests fail, fix them before declaring readiness. Do not execute Prompt 12 automatically or request paid permission merely to finish this offline milestone.
