**Prompt 03 — Make validation honest and evidence-dependent**

Read the shared contract, current progress, and audit findings 1–2 and 6–7. Implement truthful machine-acceptance semantics around the research path repaired in Prompt 02. No paid/live requests.

Separate file/schema consistency, evidence completeness, excerpt integrity, semantic support, source lineage, editorial evaluation, and human review. Preserve checks that already work. An artifact may pass structural checks and fail or block factual checks. A failed/missing upstream prerequisite must not cause a downstream vacuous PASS.

Require a resolvable evidence chain for every factual assertion the system approves. Merely rejecting the literal placeholder string is insufficient: a plausible natural-language claim with no references must also remain unverified. Do not impose a fixed number of sources/claims; require adequate coverage. An individual well-supported fact may need only one source. Do not force citations onto purely rhetorical transitions.

Bind semantic audits to the exact candidate, evidence packet hash/version, hook/script/storyboard versions, and reviewed content hash. Record evaluation execution state, reviewer identity when known, finding IDs, exact artifact locations, relevant claim/source IDs, issue type, severity, explanation, and requested correction. Claim-reference existence and lexical overlap are preliminary checks; semantic entailment must compare the actual assertion and evidence. Inspect the live reviewer prompt to confirm it receives the relevant passages and caveats.

Cover unsupported assertions, misattribution, subject/entity drift, unit/quantity changes, missing uncertainty, proposed-versus-operational status, simulation-versus-observation, causal overstatement, and visual contradiction. Preserve the difference between “not supported by this evidence” and “scientifically false.” Do not declare a scientific consensus from a single source or model score.

Required evaluation failure, provider/budget interruption, empty rubric data, missing reviewed versions, or invalid reviewer output must return UNVERIFIED/BLOCKED/NOT_EVALUATED semantics. Never synthesize a passing scientific or editorial score. A completed review may legitimately find no issues, but it needs evidence and execution provenance. Source integrity must not invent `src_primary`/HTTP OK from a candidate URL, and a missing legacy Doc ID column cannot become a verified source result.

Derive `sources.md` from the canonical source/claim records. Primary-source degradation should remain explicit while allowing genuine corroboration according to policy. Do not treat every 404 as a factual falsehood or every fetched page as claim support. Revalidating historical outputs must write a separate report with missing-evidence/legacy status; do not change historical packages in place.

**Tests:** reject the exact audited empty-research pattern and a different plausible empty-supported claim; reject unknown/misattached sources; block semantic review when evidence is absent; fail a changed number and removed material qualifier in controlled fake-review fixtures; invalidate a review after content/evidence changes; preserve an honestly supported one-source example; preserve degraded-source policy; enforce the human-review gate. Include round-trip serialization and the real validation CLI. Mocked semantic tests must be labeled as contract tests, not proof of model reasoning quality.

Keep global acceptance derived from independent gates. A high editorial average cannot offset failed scientific support. If current ready-for-review semantics distinguish machine-valid from a diagnostic draft requiring review, preserve that distinction in CLI output and batch counting.

**Completion evidence:** show old audited packages receiving an honest independent revalidation outcome, a new offline evidence-complete example, audit input/output schemas, prompt versions, and named tests. Report exactly which semantic behavior still needs a live/human assessment under Prompt 12.
