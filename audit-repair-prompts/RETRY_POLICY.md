**Bounded recovery policy — proposed starting configuration, not measured optimum**

An attempt includes the first dispatch. A retry repeats a failed operation. A repair changes malformed structured output. A revision changes content in response to evidence or editorial findings. A new candidate is a separate batch attempt. Keep these counters separate and persist them across resume.

| Situation | Proposed limit | Action |
|---|---:|---|
| Temporary network/rate/service failure | 3 total attempts per logical request | Initial attempt plus 2 retries; retry only that operation |
| Malformed JSON/schema response | 1 model repair per logical output | Use exact schema errors and original evidence; stop if still malformed |
| Scientific/editorial/visual content problems | 3 revision rounds total per candidate | Target the smallest valid set of affected artifacts; re-review |
| Missing specific evidence that may be obtainable | 2 focused research rounds per candidate | Each round: at most 1 search request and 3 targeted page fetches |
| Malformed planner action | At most 1 correction | Only when correctable; current artifact versions come from Python |
| Same URL returns permanent 404/410 | 0 retries of that URL | Record failure; bounded search for a legitimate alternative if appropriate |
| Authentication/configuration/quota exhaustion | 0 automatic retries | Stop or defer with explicit reason |
| Deterministic code error / known version-contract defect | 0 model retry loop | Surface for code repair |
| Unresolved claims with no supporting evidence | 0 unchanged re-drafts | Remove/qualify the claim, research specifically, or reject the candidate |

Suggested central configuration names are `transport_max_attempts=3`, `structured_repair_max=1`, `content_revision_max=3`, `focused_research_max=2`, `no_progress_limit=2`. Map to existing settings where possible instead of creating duplicate controls. These replace proven current values explicitly; never silently increase a stricter run-level or user budget. If the current content limit is two, increasing it to three is useful only after evidence-aware revisions and accurate accounting exist.

**Budget precedence.** All physical provider attempts—including SDK retries, parsing repairs, coordinator calls, critics, and revisions—must obtain durable pre-dispatch authorization from the same run/campaign budget. Failed or ambiguous requests retain their attempted-call reservation. Known cache hits do not reserve a new physical request, but retain origin and usage provenance. Record a crash after reservation as reserved/unknown, not as a definitely sent request or free request. Track estimated/reserved usage separately from provider-reported billed usage. Unknown token usage is null/unknown, never zero.

Transport retries can also apply to a repair request, so naive nested loops can multiply spending. Count actual dispatches centrally and set a total candidate cap in addition to per-operation limits. No retry setting can override global, campaign, run, candidate, token, or cost ceilings. Estimate tokens conservatively and bound output tokens where supported; stop before paid testing if reliable cost/usage enforcement is unavailable. Check the installed SDK: disable hidden automatic retries if they cannot be individually counted. Do not stack independent graph and SDK retry policies around the same operation.

**Backoff and failure type.** Honor Retry-After and use bounded exponential backoff with jitter for retryable failures. If the required wait exceeds the allowed run deadline, persist a deferred/interrupted state; do not ignore the server's instruction and retry immediately. Distinguish temporary rate limits from exhausted funds/project quota. Do not label every HTTP 429 recoverable. Identify genuinely ambiguous server outcomes; provider-side exactly-once execution cannot be promised merely because a checkpoint exists.

**Useful revisions.** Each revision states the finding IDs, target artifacts, evidence allowed, changes requested, and preservation constraints. Three is a ceiling across hook, script, and storyboard revisions combined, not three loops per stage. Structured repairs do not improve scientific validity and cannot clear findings by changing status fields. Re-review depends on actual changed content. Preserve completed, still-valid work. A changed script invalidates its storyboard anchors; changed evidence invalidates dependent claims, scripts, and reviews.

Stop when required findings are resolved and the current draft satisfies the rubric. Also stop on budget/deadline exhaustion, unavailable required evidence, repeated action fingerprints, or two consecutive rounds without substantive progress. Progress means a verified blocking finding resolved, a missing explanatory link supplied, or a materially better brief-compliant alternative without new factual defects; an increased self-score alone is insufficient. Never publish a worse or factually invalid revision because it is newer. Preserve the best eligible version and the reason for stopping.

**Recovery proofs.** Tests must show a transient storyboard request does not repeat research/hooks/script; the request after budget exhaustion never dispatches; repeated semantic failures terminate; the third permitted revision can fix a repairable problem but a fourth cannot run; resume restores remaining attempt counts and budgets; and SDK/graph layers cannot secretly multiply requests.
