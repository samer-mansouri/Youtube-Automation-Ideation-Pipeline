**Deep audit of batch_20260924_180345_680936.zip**

**Verdict: the batch contains usable draft material, but its claim of verified scientific quality is not trustworthy.** All 13 packages are structurally coherent on the independent checks performed. All 13 also lack an exported evidence chain, despite reporting factual and source verification as passed. Repair that contradiction before treating additional generated packages as validated output.

This is an audit of the uploaded exports, not of the repository implementation. I unpacked the archive, parsed every JSON file, checked cross-file relationships, read all selected scripts and alternate scripts, inspected all 110 scene prompts, and compared scientific assertions against primary sources where retrieval succeeded. I did not execute the application's validator, run its tests, use your credentials, regenerate content, or modify the original archive. No generated images or audio are present, so visual results, speech timing, and audience performance cannot be measured here.

Archive SHA-256: `b9c42f5fd1f6ba56c1d4ed0a4a2d683c9ae4344fb1a6653bce204258f9b0b7c1`.

**What is actually in the archive.** There are 13 unique candidate/project packages and 143 files: ten core artifacts plus an `export_receipt.json` per package. Twelve packages have their own project directory. The NGC 3344 package is stored directly at the batch root. A script that only scans immediate project subdirectories would miss it. There is no batch summary, frozen-pool checkpoint, rejection ledger, application source, or database in the archive. Consequently, the archive does not establish whether an original target of 14 was met, why a fourteenth package is absent, how many candidates were attempted, or whether these exports represent the complete run.

| Check | Independent finding |
|---|---|
| Packages / distinct scripts | 13 / 13 |
| Required core artifacts present | 13 of 13 packages |
| JSON files parsed | 104, including receipts |
| Candidate and project IDs checked across applicable files | Consistent in all 13 |
| Selected script = joined beats = teleprompter | Consistent in all 13 |
| Hook export matches payload and opens narration | All 13 |
| Scene anchors aligned to narration | 110 of 110 after Unicode/token normalization |
| Character spans cover the narration without gaps | All 13 |
| Scene count | 6–12 per package; 110 total |
| Scenes marked as reusing an image | 0 |
| Declared word counts | 56–90 |
| Estimated duration | 21.68–34.84 seconds, using 155 WPM; no measured audio |
| Source documents in research packets | 0 across the batch |
| Evidence references in research claim ledgers | 0 across the batch |
| Placeholder central claims | 13 of 13 |
| Pipeline factual-audit result | PASS in all 13 |
| Independent evidence-completeness result | Not satisfied in any package |
| Pipeline editorial scores | 76.7–82.8; all completed and passed |
| Coordinator records / rejected proposals | 78 / 51, or 65.4% |
| Exported model usage | Zero calls and tokens in every package; actual usage unknown |
| Human review | Required in all 13; production validity is false |

“No evidence-complete packages” does not mean every narrated sentence is false. It means the claimed verification cannot be reproduced from the exports, and several actual content errors or overstatements have passed through.

**Finding 1 — Release blocker: the research packets contain placeholders instead of claim-level research.** Every `research.json` has the same structure:

```json
{
  "claim_text": "Research claim for <candidate title>",
  "evidence_references": [],
  "status": "supported"
}
```

Each package has exactly one ledger claim, `claim_1`. Each has `source_documents: []`, `uncertainties: []`, and `visual_facts: []`, while the decision is `proceed` and the primary-source status is `verified`. The corresponding payload evidence repeats the same empty support. These are direct observations, not an inference from missing prose.

This changes what the pipeline is actually handing to its writers. The creative briefs include useful RSS summaries, but their `supported_claims` consist of the placeholder and their uncertainty lists are empty. A detailed RSS abstract can help a writer produce plausible copy; it cannot explain which generated sentence was checked against which passage. It also cannot establish that the linked page was fetched during the run.

The exports are consistent with a placeholder research builder, an adapter that discards real research, or an export path that substitutes defaults. The archive cannot distinguish these causes. The first code investigation should search for the literal `Research claim for`, then follow the active `routing_mode="agent"` research node through the state adapter and exporter. Inspect the actual research object before and after each boundary.

**Required correction:** build explicit factual claims from retrieved source content and retain a resolvable reference for each claim used in narration or factual visuals. Preserve material qualifiers and the source's evidence type: observation, simulation, hypothesis, proposed mission, or established mechanism. A relevant abstract can be a legitimate retrieved document for claims it actually supports; this does not require downloading every full paper or adding an arbitrary number of sources.

**Finding 2 — Release blocker: empty evidence is being reported as successful verification.** In all 13 `validation.json` files, evidence excerpts pass with the explanation that all citations were checked as `EXACT` or `NORMALIZED_EXACT`. The factual audit says source-grounded verification passed without losing uncertainty. Source integrity also passes. Yet there are no citations to verify and no recorded uncertainty to preserve.

Each `sources.md` adds a primary row named `src_primary` with HTTP status `OK` and content hash `N/A`; that document is absent from `research.source_documents`. Its claim ledger says `Source Doc(s): None` and `No direct quote`. A reachable discovery URL is not equivalent to verified support for the generated assertions.

An empty collection can accidentally satisfy an “all references are valid” check. That is one possible implementation explanation, not a confirmed code diagnosis. Regardless of the cause, the exported PASS is unsupported.

**Required correction:** require nonempty, traceable evidence coverage before declaring scientific verification passed. If the evidence packet is absent, mark semantic checks `BLOCKED` or `UNVERIFIED`; do not let an editorial score compensate for it. Keep file integrity and text consistency results available independently. Each semantic review should identify the artifact version/hash, evidence documents, assertions reviewed, findings, reviewer execution status, and resolution of blocking findings. Merely finding `claim_1` in a ledger is insufficient.

**Finding 3 — High priority: the coordinator repeatedly violates its version contract.** Every package follows the same six recorded selections: research, hook, script, storyboard, review, completion. Of 78 selections, 51 record an invalid LLM proposal and a fallback to the policy default:

| Rejected target version | Occurrences |
|---|---:|
| Research | 13 |
| Hook | 11 |
| Script | 13 |
| Storyboard | 13 |
| Review | 1 |

The recurring error is “expected 0, got 1.” This suggests the planner is proposing the version it wants to create while the validator expects the current version. Confirm the actual prompt and schema before fixing it. These are **coordinator proposal rejections**, not 51 failed candidates or 51 proven API retries.

The record named `proposed_action` often contains the valid fallback version even while the rejection message describes the invalid proposal. The original rejected action is therefore not reconstructible from that record. Every trace has identical pre- and post-action versions and records `ACTION_SELECTED`, which documents selection rather than completed execution. This does not prove the work never ran; it means these traces are inadequate execution evidence. `rewrite_history` is empty in all 13.

**Required correction:** bind current artifact versions in Python, or require the planner to echo an immutable version token supplied by the application. Keep separate fields for the raw proposal, validation result, executed fallback, and stage outcome. Record state transitions after execution. Test an initial version-zero state, a targeted revision, and a stale proposal. Increasing retry counts will not resolve a consistently misunderstood contract.

The archive shows no adaptive improvement beyond this fixed path. Agent routing may still be useful, but this batch does not demonstrate an advantage from autonomy or multi-model discussion.

**Finding 4 — High priority: usage and run provenance are not auditable.** Every manifest records zero input, output, cached tokens, total calls, and estimated cost, alongside empty provider and usage lists. It also labels the output as live and the editorial reviewer as `gpt-4o`. Each receipt has `run_id="run_default"` and an empty `exported_at`. Each manifest sets `created_at` equal to `completed_at`.

These defaults cannot establish zero actual spending, call provenance, stage durations, or batch-wide budget compliance. The 78 recorded coordinator budget units cannot safely be equated with 78 provider requests or priced tokens. Cached output is another possibility, but cache provenance is not recorded here either.

**Required correction:** preserve provider attempt IDs, success/failure state, returned model identity, token usage when available, cache provenance, and links to the shared batch budget ledger. Unknown usage must remain unknown rather than become zero. Distinguish run creation from export time. Include batch ID and candidate attempt ID in receipts. Verify accounting through a controlled integration test after fixing the export path; this archive does not prove that the underlying budget enforcer failed, only that its result is not demonstrated.

**Finding 5 — High priority: reviewer scores are too weakly supported to guide acceptance.** The nine-dimensional editorial averages are arithmetically correct, contain all nine dimensions, and have varied explanations. This is a positive change from a pure word-count fallback, but the exported scores do not establish that factual evidence was supplied to the reviewer.

The script selector chose `variant_1` in all 13 packages. Every first variant has narrative-flow score 85; twelve have factual-integration score 90. Nine share the identical score tuple `(85, 90, 80, 85)`. This pattern deserves investigation for prompt anchoring, order bias, canned evaluations, or fallback use. It is not enough to conclude the scores are hardcoded or that these runs used fixtures.

Both variants always share the selected hook. If that hook is wrong, such as the superbubble comparison or the stellar-chemistry framing, choosing a different body cannot remove the opening error. Both variants also retain the same five-beat template.

Useful reviewer recommendations are exported—explain the mechanism, simplify terminology, strengthen the payoff—but no subsequent revision is recorded. Some drafts have 56 or 57 words while the preferred range is 65–90; that is not automatically an error because the allowed duration range is 20–45 seconds. It does show that praise for “35-second pacing” is not calibrated to the actual estimate.

**Required correction:** separate factual eligibility from subjective editorial scoring. Make the reviewer identify the exact sentence, missing explanation, or unsupported visual. Test blinded variant order and a small set of deliberately weak/strong scripts, including a changed number and a removed scientific caveat. Use the findings for bounded targeted revision. Do not require every script to be padded to a fixed word count or treat model agreement as truth.

**Finding 6 — High priority: scientific uncertainty and mechanisms are being lost.** The main recurring failure is converting a proposed explanation into a settled explanation. The selected script on stellar clumps drops the simulation framing. The Little Red Dots script turns simulation-dependent phase lifetimes into apparently established properties. The NGC 3344 hook changes a result about gas-phase chemistry into a claim about stars defying chemical norms. These are semantic issues that valid JSON and lexical overlap cannot detect.

The individual reviews below distinguish externally checked sources from comparisons limited to the archive. Nine linked primary sources were retrieved independently. Four could not be fetched in this audit. Fetch failures here do not prove a source is nonexistent or that the pipeline encountered HTTP 404.

**Individual package review.** All rows still require evidence reconstruction; “salvage first” is an editorial priority, not production approval. Durations and scores are the pipeline's reported values.

| Topic / candidate suffix | Words / seconds / scenes | Pipeline quality | Editorial action |
|---|---|---:|---|
| NGC 3344 — `13d73c8011b03339` | 80 / 30.97 / 10 | 77.2 | Correct the scientific subject and causal framing |
| PRIMA telescope — `272df72ef6c2a546` | 56 / 21.68 / 6 | 81.7 | Salvage first; clarify mission status and redesign visuals |
| Euclid disc breaks — `51f9967852244214` | 82 / 31.74 / 9 | 81.7 | Major audience simplification and diagram correction |
| SoLiD26 — `5b9aa6d513fb0655` | 57 / 22.06 / 6 | 77.2 | Reframe around a concrete physical problem |
| N44 superbubble — `6b99d3ba0cb19611` | 90 / 34.84 / 9 | 82.8 | Salvage first; replace unsupported scale comparison |
| Materials databases — `8f4297cd0bc3901a` | 76 / 29.42 / 8 | 76.7 | Deprioritize until a concrete visual story exists |
| Early stellar clumps — `9462cdd075085687` | 64 / 24.77 / 6 | 78.9 | Restore simulation framing; repair source-text corruption |
| Spinning massive stars — `980bae91bc318846` | 88 / 34.06 / 9 | 81.7 | Rewrite mechanism and study-specific result |
| Electron microscopy — `aa7a398a9863adad` | 83 / 32.13 / 8 | 78.3 | Promising after technical verification and better diagrams |
| Simons Observatory — `bfaca51d13d8c841` | 75 / 29.03 / 12 | 81.7 | Replace specification list with a clear measurement story |
| Dark-matter map — `c32af2d126937c80` | 89 / 34.45 / 9 | 81.1 | Salvage first after source verification; retain inference caveats |
| Little Red Dots — `d7a1b50b1299774e` | 82 / 31.74 / 9 | 76.7 | Major factual qualification rewrite |
| Almost-dark galaxies — `f3a52ae49e0f8d66` | 71 / 27.48 / 9 | 80.0 | Salvage first after source verification; improve explanation |

**NGC 3344.** The [paper abstract](https://arxiv.org/abs/2609.26884) describes measurements of gas chemistry in star-forming regions and modeled inward gas motions. The script instead opens with stars “defying” chemical norms and adds mysterious “unseen forces.” Keep the subject as the gas, explain dilution as mixing in gas containing fewer heavy elements, and preserve the tentative causal connection. The inward speed is supported, but the narration should not make it sound like direct video of a flowing ribbon. Scene 9's faint stellar glow does not establish low metallicity. External source check succeeded. The listing also says accepted for publication: an arXiv URL alone should not force a blanket “unreviewed” label.

**PRIMA.** The [NASA release](https://www.nasa.gov/news-release/nasa-selects-far-infrared-telescope-as-first-in-new-mission-class/) describes a mission advancing through development, with a launch target in 2033 subject to subsequent confirmation. Present-tense wording and operating-telescope imagery can mislead viewers into thinking it already observes. Explain its planned role rather than announcing unspecified cosmic secrets. Scene 5 explicitly sends infrared beams outward from the telescope toward nebulae; reverse that conceptual direction to show received light. Scenes 1–4 invent detailed hardware and a “more advanced” comparison without reference geometry. External source check succeeded.

**Euclid disc breaks.** The [paper](https://arxiv.org/abs/2609.26877) concerns changes in radial brightness profiles. Naming Types II, III, and II+III without demonstrating those profiles makes the narration difficult for a general audience. Scene 3 incorrectly includes Type I among types of breaks; Type I is the unbroken exponential case. The interpretation about changing drivers of evolution should remain a supported scenario, not a conclusively established history. A simple brightness curve is more useful here than another majestic galaxy. External source check succeeded.

**SoLiD26.** The [dataset description](https://arxiv.org/abs/2609.28013) supports the 15.4-million-structure and 15-element figures. Those figures alone do not explain why a viewer should care. Start with what happens where a solid contacts a liquid, then explain the modeling bottleneck. Scene 4's generic comparison with smaller, simpler “traditional” datasets is not substantiated by the supplied evidence. Overlay placeholders “A, B, C” need replacement with actual verified identifiers or nonchemical neutral labels. Avoid presenting possible downstream applications as achieved inventions. External source check succeeded.

**N44 superbubble.** This is a strong visual subject with a direct physical sequence: stars remove gas, compress a shell, and new stars form there. The [ESA source](https://www.esa.int/ESA_Multimedia/Images/2026/09/Hubble_s_superbubble_scene) supplies dimensions of roughly 210 by 140 light-years. The hook's “a million times larger than our sun” has no defined comparison metric and is not supported by this source; replace it with the direct scale. Scene 6 is a distance diagram while its narration span also explains winds and explosions, so the main mechanism lacks a dedicated visual. External source check succeeded.

**Materials databases.** The supplied abstract argues that computation cost and reliability constrain database coverage. The selected script removes much of that explanatory tension and finishes with generic technological promise. Its imagery—holograms, data towers, and a puzzle—illustrates information in general rather than a specific material property. The final scene spans roughly eleven seconds under the exported token/WPM estimate. Prefer a concrete example or defer this topic. The [linked primary page](https://arxiv.org/abs/2609.19833) could not be independently retrieved; this review uses `candidate.summary`, not an independently verified paper.

**Early stellar clumps.** The [paper](https://arxiv.org/abs/2609.26993) tests a possible formation route with simulations and acknowledges uncertain origins. The narration presents a settled account of early galaxies and never says simulation. Scene 6 adds a broad galaxy-building story from merging clumps that needs separate support. The candidate summary is also damaged: the text around the Toomre instability condition jumps to `6 clumps`, omitting part of a passage present in the source. Inspect RSS/HTML/math handling; the exact responsible parser is not available in this archive. External source check succeeded.

**Spinning massive stars.** The [paper](https://arxiv.org/abs/2609.26998) models how winds and rotation may explain unusual nitrogen-to-oxygen ratios. The script broadens this into a generic claim about stars shaping chemistry and loses the discriminating result. “Optically-thick” and “Wolf-Rayet” are not explained. Scene 1 depicts rotation flinging material outward, which can confuse modeled stellar winds with simple centrifugal shedding. The alternative script goes further by introducing near-breakup rotation; that should not be adopted without explicit support. External source content was retrieved through search after the initial open failed.

**Electron microscopy.** The supplied abstract supports an improvement in diffraction-contrast defect imaging from 5 to 0.5 nanometers. Avoid suggesting that all electron microscopy had a universal five-nanometer limit. The script gives no intuitive meaning for an angstrom and spends its ending on broad technological impact. Scene 6 depicts a material “before and after the discovery,” which can imply the microscope changed the material; show the same structure viewed with different methods instead. Scene 5 invents a newly discovered phase's geometry. The [linked paper](https://arxiv.org/abs/2609.28096) could not be retrieved; the numerical claim still needs independent verification before publication.

**Simons Observatory.** The [source](https://arxiv.org/abs/2609.26938) reports observations in bands centered at 90 and 150 GHz, not a continuous 90-to-150-GHz sweep. It gives approximately 9,400 operating sensors per mid-frequency telescope, whereas the script leaves the denominator unclear. “Searching for evidence” is appropriately cautious and should remain. Explain what a measurement could reveal instead of listing equipment numbers. Twelve scenes are not inherently too many, but three location/setup views and repeated observatory imagery dilute the measurement story. External source check succeeded.

**Dark-matter mapping.** The strongest angle is how something invisible can be inferred from visible galaxies. The supplied abstract describes a projected reconstruction with model and validation limitations. The narration should say inferred map, retain projection where material, and avoid treating colored filaments as a photograph. “100 million parsecs” is consistent with 100 Mpc; the issue is interpretation, not that conversion. Scene 9 invents observatories on a distant planet, unrelated to this result. The [source page](https://arxiv.org/abs/2609.19295) was not independently retrievable; comparisons are limited to the included abstract.

**Little Red Dots.** The [paper](https://arxiv.org/abs/2609.26999) describes simulated systems undergoing a selected LRD phase. It explicitly limits what can be concluded about duration. The script says the dots “are actually” particular systems and assigns them lifetimes as if these were established physical lifespans. Retain “in this simulation,” describe the visible phase, and preserve uncertainty about unresolved environments. Scene 8 invents a direct brightness/stability cue for longer lifetime; scene 6 labels an early-universe interpretation as `speculative_future`. External source check succeeded.

**Almost-dark galaxies.** This has a clear visual puzzle and a memorable count. Explain faint surface brightness, rather than letting “almost entirely in darkness” sound like galaxies without stars. The current payoff repeats that the discovery matters without adding a satisfying explanation. Scene 4 shows the Local Group while the spoken span concerns objects beyond the neighborhood; scene 6 would benefit from a real locator map. Existing or reported objects are repeatedly labeled `speculative_future`. The [source page](https://arxiv.org/abs/2609.19246) could not be independently retrieved; the seven-object claim is supported only by the abstract supplied in this archive during this audit.

**Finding 7 — High priority: valid scene anchors do not establish visual truth.** All 110 anchors match, which is useful engineering progress. However, depiction metadata and generic caution text do not resolve the scientific problems described above.

The batch contains 74 conceptual visualizations, 19 `speculative_future` scenes, 11 `operational_hardware` scenes, five technical diagrams, and one simulation reconstruction. Some “operational hardware” scenes are fictional holographic control rooms, while some “future” scenes represent past or present astronomical subjects. Ninety-six scenes share the same generic caution, “Illustrative narrative framing, not observational data.” A disclaimer cannot make a reversed telescope mechanism or incorrect classification accurate.

The prompts are generally concrete enough to generate attractive pictures, but repeated stars, swirling gas, holograms, and glowing interfaces risk producing visually interchangeable episodes. Reference geometry for actual instruments is absent. Several prompts ask for exact diagrams or comparisons that should be authored as controlled graphics, not left entirely to image synthesis.

There is also a delivery inconsistency: all scene `negative_prompt` values in `payload.json` are null, while the Markdown export supplies a default negative prompt that excludes `2D illustration`, even for technical diagrams. A generator consuming JSON and a person copying Markdown would receive different instructions. Resolve final generation instructions once and export the same effective values to both formats. Make exclusions depend on depiction type.

Every scene is marked as a new image. Thus the exported plan requests 110 new assets; it does not merely describe 110 cuts. Reuse may be appropriate for repeated views of the same subject, but should not be forced to meet a fixed image count. Split scenes when the explanation changes; reuse or crop an asset when the depicted physical state remains compatible.

**Finding 8 — Medium priority: scene timing needs editorial review after audio exists.** Total image count is already variable, which matches your requirement. It does not guarantee balanced pacing. Under a simple estimate from the exported inclusive token spans at 155 WPM, scenes range from about 1.16 to 10.84 seconds. The microscopy hardware scene covers approximately ten seconds, and the materials-database ending about eleven.

Those are estimates, not measured cuts. Some long holds may work with purposeful motion or overlays; some short scenes may feel rushed. The appropriate gate is coverage of the spoken explanation plus measured TTS timing later, not a universal requirement to change images every two seconds. Keep pre-audio phrase anchors and derive final timing from actual audio alignment.

**Finding 9 — Medium priority: topic selection is producing a narrow research-news feed.** All candidates are RSS discoveries: eight arXiv astrophysics, three arXiv materials, one NASA, and one ESA. Ten are classified as space and three as future science; none is classified as extreme engineering. Source concentration is not automatically a defect, but it explains the repeated vocabulary and galaxy imagery.

All enriched scores are null, feasibility is unscored, and eleven public-curiosity scores are the baseline 50. The exported heuristic scores do not establish YouTube demand, production feasibility, or diverse audience appeal. Academic filters flag low-information or review-worthy entries, but no explicit resolution of those flags is exported.

More sources will not repair the missing research stage. First connect and verify the current evidence path. Then rank by a concrete visual question, a demonstrable mechanism, a specific payoff, source support, and editorial variety. This batch has plenty of scientific nouns; it needs better selection of explainable stories. There is no exact duplicate narration here, but that alone does not validate semantic deduplication or originality against previously published videos.

**Repair order and evidence required.** These are acceptance criteria for the next implementation pass, not claims about tests already executed.

| Priority | Change | Proof required before trusting it |
|---|---|---|
| 1 | Remove placeholder research from the live path | A real source document, supported claim, excerpt, and qualifier survive from research node to exported payload |
| 1 | Block unsupported scientific PASS | This exact empty-evidence pattern produces `UNVERIFIED`/`BLOCKED`, while structural checks can still pass |
| 2 | Correct coordinator version handling | Version-zero generation, stale-action rejection, and one valid targeted revision work without recurring fallback |
| 2 | Restore accounting and batch provenance | Provider attempts reconcile with package records and batch usage; unknown usage is explicit; receipts carry real IDs/times |
| 3 | Make semantic reviews inspect evidence and final visuals | A changed scientific number, lost simulation qualifier, and reversed telescope beam are each detected |
| 3 | Make script selection discriminating | Blinded order tests and known weak/strong examples; identical scorecards trigger investigation rather than confidence |
| 4 | Unify Markdown and JSON production instructions | Effective prompts and depiction-specific constraints match in both exports |
| 4 | Restore complete batch reporting | Summary, attempts, rejections, accepted IDs, frozen pool, terminal state, and resumed usage reconcile |
| 5 | Improve editorial selection and targeted revisions | Human comparison of several corrected packages against these originals, before scaling the run |

Do not just reject the literal placeholder string and leave the empty evidence schema acceptable. Add a regression case with a plausible-sounding claim and no supporting references as well. Conversely, a short but actually supported claim should not fail simply because it has only one adequate source.

A useful next controlled generation would use three contrasting topics: an agency mission update, a model-based astronomy paper, and a materials-method paper. Demonstrate that proposed, simulated, and measured findings retain their distinctions. Re-audit existing drafts rather than silently changing their exported PASS flags. Then attempt a larger batch with reliable usage tracking. This audit does not call for another framework migration or additional debating agents.

**Example of the editorial change to aim for.** For the N44 topic, a more concrete hook is: “This cavity in space is about 210 light-years across.” Build the explanation around stars expelling gas, the compressed surrounding shell, and new star formation. The payoff should reveal that connection. The original ending about “unlocking secrets” adds little. For PRIMA, foreground that it is a planned telescope, show incoming light, and explain one reason a different wavelength reveals a different aspect of a target. These are revision directions, not approved replacement packages; their final claims still need the repaired ledger and review process.

**What this batch proves, and what it does not.** It proves that your system can assemble coherent, distinct short-form drafts and detailed scene instructions in consistent exports. It preserves the human-review gate and already handles useful narration-to-scene anchoring. It does not prove scientific verification, live call provenance, spending limits, a completed 14-package batch, real audience retention, or monetization readiness. The largest current obstacle is a missing or lost evidence path combined with success statuses that do not reflect that absence. The scripts and visuals then need a more demanding, evidence-aware editorial pass.

The companion `audit_findings.json` contains package-level measurements and scene-span checks. `package_inventory.csv` maps every candidate to its directory, source URL, reported score, and audit metrics. None of these files changes or approves the original packages.
