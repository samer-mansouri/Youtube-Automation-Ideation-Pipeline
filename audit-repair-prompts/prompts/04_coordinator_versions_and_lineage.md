**Prompt 04 — Repair coordinator contracts, execution traces, and version lineage**

Read the shared contract, prior progress, and audit finding 3. Inspect the installed orchestration version before using framework APIs. Keep the current stack. Repair the actual agent-mode path; no additional agents or parallel generation. No live provider calls.

Reproduce the recurring “expected 0, got 1” target-version rejection. Establish whether it originates in the planner prompt, action schema, binding code, validator, or serialization. Current artifact versions and hashes must come from application state. Prefer having the model choose from allowed action/target identifiers while Python binds immutable current versions; do not ask an LLM to calculate version numbers.

Version-zero missing content must be a valid initial generation state. Successful content creation produces the next version exactly once in the committed state. Stale actions must be rejected rather than silently rebased onto new evidence. A failed call must not advance the corresponding content version or mark an incomplete artifact as complete.

Record separate raw proposed action, proposal validation result, correction/fallback action actually executed, execution start/end, outcome, affected versions before/after, and links to provider/budget events. Keep lightweight selection events if useful, but do not label unchanged selection snapshots as execution proof. A rejected proposal and its fallback must not overwrite one another in the log.

Known missing-stage order may be selected in Python without an extra planning request. Use bounded agent decisions where alternatives actually exist, such as targeted research versus revision versus stopping. It is acceptable for easy cases to follow the same valid sequence. Do not fabricate branching or extra revisions simply to look autonomous. Expose rejection/fallback/no-op rates so their cost and benefit can be assessed.

Build a dependency graph for research, approved claims, hooks, scripts, storyboard, and reviews. Evidence changes invalidate dependent support; hook changes invalidate dependent scripts; script text changes invalidate span anchors and affected visuals; any relevant content change invalidates its review. Preserve unaffected completed artifacts. Store explicit parent/source-version links between variant IDs and final script versions, instead of an unexplained `variant_1` versus `v1` relabel.

Use existing durable storage/checkpoint facilities for committed versions and action outcomes. Do not introduce a second competing checkpoint database. Define recovery for an interruption between provider completion and state commit; do not claim provider-side exactly-once execution. Prompt 05 will attach accounting and detailed recovery limits to these events.

**Tests:** initial generation from zero versions; successful version increments; stale proposal refusal; raw rejected proposal preserved alongside fallback; no-op action detection; research revision invalidates only the dependency closure; script revision repairs/rebuilds storyboard anchors; chosen-variant lineage survives export; and process-resume tests using existing persistent storage. Counter/spy tests must show a storyboard failure does not rerun successful research or scripts.

Do not fix the contract by disabling version checks, accepting every proposed action, or increasing planner retry counts. For corrupt state or deterministic contract bugs, stop with an explicit diagnostic. Completion is permitted only after the fresh required gates from Prompt 03 pass.

**Completion evidence:** give before/after traces for one normal generation, one corrected invalid proposal, and one targeted revision. Show actual state deltas and the currently active call sites. Update the requirement map and report remaining observability/accounting work for Prompt 05.
