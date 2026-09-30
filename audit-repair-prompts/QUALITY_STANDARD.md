**Editorial and visual quality standard**

The desired experience is understandable scientific curiosity and wonder for a global English audience. The useful unit is one visual question, one explanation, and one payoff. A script need not always have exactly five beats, use a forced loop, or end with a slogan. Keep the existing supported duration range unless deliberately changing configuration; estimated duration is not measured speech.

**The creative brief must answer these questions before drafting.** What is the physical subject? What specific observation/result is supported? Why might that surprise a viewer? Which relationship can be shown? What makes the mechanism understandable? What is still unknown? What precise answer can the ending deliver? Which claims, quantities, and visual facts are permitted? What must not be implied? What source/hardware references exist? If an honest short explanation cannot be built, deprioritize the topic rather than invent implications.

**Writing anchors.** Use these as editorial anchors, not templates to copy verbatim across videos:

| Dimension | Weak output | Strong output |
|---|---|---|
| Hook | Names an academic result before giving a reason to care | Opens a clear, supported question or surprising relationship |
| Curiosity | “Hidden secrets” with no defined question | Viewer can name the missing piece they want explained |
| Mechanism | Lists instruments, numbers, and jargon | Gives a correct cause/observation-to-inference link in plain English |
| Progression | Repeats significance in every beat | Each beat adds a necessary new step |
| Payoff | “A new era” or “could revolutionize everything” | Resolves the hook with a particular result or consequence |
| Readability | Undefined classifications and acronyms | Defines indispensable terms and omits unnecessary terminology |
| Visual feasibility | Abstract grandeur, many unrelated assets | Shots can be produced and jointly explain the narration |
| Originality | Stock phrasing and identical angle each time | A specific angle distinct from the known channel catalog |
| Scientific fidelity | Converts possibility to certainty | Preserves evidence type, scope, quantities, and material caveats |

Keep compatibility with the nine existing rubric dimensions if they are still in use. Factual eligibility is a separate gate; high style scores cannot offset unsupported science. Scores are opinions, not predicted retention. Calibrate against examples and require explanations tied to exact text/scene IDs. Do not invent decimal confidence for scientific truth or treat every script needing improvement as a software error.

**Examples drawn from the audited outputs.** These are diagnostic editing examples, not replacement verified research:

- NGC 3344: the distinction between gas-phase metallicity and measured stellar chemistry must survive. Explain dilution instead of inventing mysterious forces or visually dim stars as proof of composition.
- PRIMA: preserve planned/development status. Depict incoming observed radiation, not a telescope illuminating nebulae with outbound beams. Specific hardware needs a verified reference; a generic artist's concept must say it is generic.
- N44: replace the unsupported “million times larger” comparison with a supported, clearly defined scale. Show the cleared cavity, compressed shell, and new star formation as distinct parts of the explanation.
- Euclid: profile types are brightness relationships; Type I is the unbroken reference case. Prefer accurate curves with authored labels to visual cracks in a galaxy.
- SoLiD26: explain a solid–liquid interface before praising a dataset. Do not invent superiority over all previous datasets or already-achieved battery breakthroughs.
- Materials databases: make computation cost/reliability concrete. Towers of glowing data and generic “future opportunities” are not an explanation.
- Stellar clumps: preserve simulation/possible-mechanism framing and intact mathematical source text.
- Stellar winds: do not equate modeled wind physics with simple centrifugal material ejection. Explain only the supported role of rotation.
- Microscopy: compare viewing methods for the same structure. Do not show the material transforming because it is observed or generalize a diffraction-contrast limit to all microscopy.
- Simons Observatory: retain per-telescope sensor counts and the two frequency bands; searching for evidence is not detection.
- Dark matter: describe an inferred/projected reconstruction, not a direct photograph. Do not add unrelated off-world observatories.
- Little Red Dots: a simulated LRD phase is not the demonstrated lifespan of every black hole/galaxy. A larger brighter dot does not automatically illustrate longer lifetime.
- Almost-dark galaxies: explain faint surface brightness and distinguish it from being starless or made only of dark matter.

**Visual direction.** Each scene must have a specific explanatory purpose. Specify the corresponding narration span; physical subject and state; visible relationship/action; composition and focus; continuity requirements; depiction type and evidence constraints; reference assets if any; overlays authored separately; camera/motion suggestion; and asset-reuse decision. These fields may live in existing models rather than new duplicate schemas.

Scene count and unique-image count are separate and variable. A new scene may crop an existing compatible asset; a changed state may require a new asset. Do not generate 20 images by default or force every short to six scenes. Preserve existing configurable caps as safety limits, not artistic targets. A long estimated hold is a review signal, not an automatic failure or a mandate for constant cuts.

Use a coherent visual guide for recurring entities, geometry, scale, palette, and framing. Resolve that guide into the effective per-scene prompt used by both JSON and Markdown consumers. Do not rely on a header that a downstream generator never receives. Technical diagrams may require 2D graphics; their negative prompts must not forbid them. Avoid imaginary data plots, unreadable generated labels, and invented measured geometry. Separate still-image instructions from optional post-production motion; do not demand an animated transformation from a single image.

A generic disclaimer does not cure a wrong mechanism. A visual semantic review must inspect the prompt, narration, evidence, and intended on-screen labeling together. Scientific comparisons and diagram labels should be generated from verified values through controlled graphics later; the current engine only describes those requirements.
