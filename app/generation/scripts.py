"""Script generation, creative brief assembly, and editorial variant selection service.

Orchestrates:
1. Building structured creative briefs from research packets and winning hooks.
2. Generating distinct script variants via CREATIVE_MODEL (gpt-4o) with strict 5-beat structure.
3. Deriving continuous narration, word count, and duration strictly in Python (155 WPM).
4. Verbatim enforcement of chosen hook in Beat 1.
5. Editorial critique and selection via CREATIVE_MODEL (gpt-4o) or deterministic fallback.
6. Persistence of variants and evaluations to SQLite.
"""

from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass, field
from typing import Any

from app.config import Settings, get_settings
from app.models.drafts import (
    ScriptGenerationDraft,
    ScriptSelectionDraft,
)
from app.models.hook import HookCandidate
from app.models.research import ResearchPacket
from app.models.script import (
    CreativeBrief,
    NarrativeRole,
    ScriptBeat,
    ScriptSelectionResult,
    ScriptVariant,
    ScriptVariantEvaluation,
)
from app.providers.llm import (
    FixtureLLMProvider,
    LLMGatewayInterface,
    TaskRole,
)
from app.storage.budget import BudgetExceededError, BudgetService
from app.storage.cache import CacheService
from app.storage.db import DatabaseManager
from app.storage.repository import ContentRepository

logger = logging.getLogger(__name__)

SCRIPT_SYSTEM_PROMPT = """You are an elite science documentary writer specializing in cinematic YouTube Shorts on future science, space, and extreme engineering. (Prompt Version 2.1)

Write an understandable science Short for a global English audience.
Build one clear question, explain the physical mechanism or observation-to-inference link, then deliver a specific answer. Curiosity comes from the supported relationship, not invented mystery or exaggerated significance.
Use the provided creative brief and evidence; do not invent numbers, applications, comparisons, hardware capabilities, or certainty.
Keep required qualifiers in the spoken text where their omission would mislead.
Explain indispensable technical terms through their role and omit unnecessary terminology.
Each beat must contribute new information:
- beat_1 (narrative_role="hook"): an engaging opening question or observation. MUST use an approved hook verbatim.
- beat_2 (narrative_role="setup"): essential background context.
- beat_3 (narrative_role="escalation"): the physical cause, mechanism, or measurement inference.
- beat_4 (narrative_role="payoff"): the answer or consequence promised by the opening hook.
- beat_5 (narrative_role="resolution"): natural wrap-up and synthesis. Do NOT use cliché endings like "a new era of discovery" or "shatters science". A loop is optional and must sound natural.

STRICT CRAFT & BUDGET CONSTRAINTS:
1. Exactly 5 ordered beats per variant: hook -> setup -> escalation -> payoff -> resolution.
2. Beat 1 MUST use an approved hook verbatim (either primary or an approved alternative).
3. Keep duration between 20 and 45 seconds (~50 to 110 words spoken at 155 WPM). Do not pad explanations with filler to hit arbitrary limits.
4. Attach valid claim IDs to factual assertions. Avoid ungrounded speculation.
5. Provide the requested number of materially distinct explanatory approaches (e.g. physical mechanism inquiry vs comparative scale/engineering).
6. If the promised payoff cannot be supported by verified evidence, report the gap rather than manufacturing a false answer.
"""

SCRIPT_SELECTION_SYSTEM_PROMPT = """You are an expert editorial science reviewer for cinematic YouTube Shorts. (Prompt Version 2.1)

Evaluate the anonymized candidate script options against the provided creative brief and factual research evidence.
Ignore the order of presentation; position (first vs second) is NOT evidence of quality.
Do not assume earlier options are superior. Allow a tie or neither acceptable ('none') if neither meets minimum standards.

EVALUATION CRITERIA & BEHAVIORAL ANCHORS (0.0 to 100.0):
1. narrative_flow_score:
   - High (85-100): Seamless progression through 5 beats with escalating momentum and natural spoken transitions in global English.
   - Mid (65-84): Adequate flow but with slightly awkward phrasing or minor repetition between beats.
   - Low (<65): Disjointed sentences, missing escalation, or abrupt transitions.
2. factual_integration_score:
   - High (85-100): Supported claims and required caveats incorporated naturally as spoken explanations without ungrounded extrapolation.
   - Mid (65-84): Factual but slightly clunky or drops minor qualifying nuances.
   - Low (<65): Unsupported assertions, dropped caveats, or distorted numbers/mechanisms.
3. pacing_score:
   - High (85-100): Word count and rhythm well-matched to 20-45s duration (~65-90 words spoken at 155 WPM), zero filler.
   - Mid (65-84): Slightly too short (<60 words) or slightly long (>95 words) but still within bounds.
   - Low (<65): Rushed or bloated, violates duration constraints, or relies on padding to hit word targets.
4. payoff_delivery_score:
   - High (85-100): Completely delivers on the tension, curiosity, or question promised by Beat 1's hook using verified evidence.
   - Mid (65-84): Partial payoff answering an adjacent question while dodging the main hook premise.
   - Low (<65): Empty ending, cliffhanger, generic cliché ('a new era of discovery'), or unfulfilled promise.

INSTRUCTIONS:
- Evaluate each anonymous option independently across all 4 criteria.
- Provide a concrete, option-specific critique explaining strengths and weaknesses.
- Set chosen_variant_id to the winning option label (e.g. 'Option A', 'Option B') or 'none' if neither option is acceptable.
- If options evaluate as equally strong, set is_tie = true.
"""


@dataclass
class ScriptGenerationContext:
    """Execution context and dependency container for script generation."""

    run_id: str = "default_run"
    llm_gateway: LLMGatewayInterface | None = None
    db_manager: DatabaseManager | None = None
    budget_service: BudgetService | None = None
    cache_service: CacheService | None = None
    settings: Settings = field(default_factory=get_settings)
    variant_count: int | None = None
    critic_enabled: bool | None = None
    permute_variants: bool | None = None
    critic_prompt_version: str = "2.1"


def build_creative_brief(
    research_packet: ResearchPacket,
    chosen_hook: HookCandidate | Any,
    candidate: Any = None,
    candidate_id: str | None = None,
    topic_title: str | None = None,
    topic_summary: str | None = None,
    promised_payoff: str | None = None,
    alternative_hooks: list[HookCandidate | Any] | None = None,
    audience: str = "global English",
    target_duration_seconds: int = 35,
    target_wpm: int = 155,
    preferred_word_bounds: tuple[int, int] = (65, 90),
    allowed_duration_bounds: tuple[int, int] = (20, 45),
    settings: Settings | None = None,
) -> CreativeBrief:
    """Construct a structured CreativeBrief anchoring script and storyboard generation."""
    app_settings = settings or get_settings()

    # Resolve candidate ID
    resolved_id = (
        candidate_id
        or getattr(candidate, "id", None)
        or getattr(candidate, "candidate_id", None)
        or research_packet.candidate_id
    )

    # Resolve topic title and summary
    resolved_title = (
        topic_title
        or getattr(candidate, "title", None)
        or getattr(candidate, "topic_title", None)
        or resolved_id
    )
    resolved_summary = (
        topic_summary
        or getattr(candidate, "summary", None)
        or getattr(candidate, "topic_summary", None)
        or (
            research_packet.central_claim.claim_text
            if research_packet.central_claim
            else resolved_title
        )
    )

    # Resolve hook text and payoff
    if isinstance(chosen_hook, str):
        hook_id = "hook_chosen"
        hook_text = chosen_hook
        payoff = promised_payoff or "Revealing the hidden scientific mechanism."
    else:
        hook_id = getattr(chosen_hook, "id", "hook_1")
        hook_text = getattr(chosen_hook, "text", str(chosen_hook))
        payoff = (
            promised_payoff
            or getattr(chosen_hook, "promised_payoff", None)
            or "Revealing the hidden scientific mechanism."
        )

    # Extract verified/supported claims from research packet (abstract-only unsupported data excluded)
    supported_claims: list[dict[str, Any]] = []
    for c in research_packet.claim_ledger:
        st = getattr(c, "status", None)
        status_val = st.value if hasattr(st, "value") else str(st)
        if status_val.lower() in ("supported", "qualified"):
            supported_claims.append(
                {
                    "claim_id": c.claim_id,
                    "claim_text": c.claim_text,
                    "status": status_val,
                    "qualification": getattr(c, "qualification", None),
                }
            )

    core_claim_ids = [c["claim_id"] for c in supported_claims]

    # Deferral / rejection check for topics that cannot support a coherent short
    is_deferrable = False
    deferral_reason: str | None = None
    topic_text = f"{resolved_title} {resolved_summary}".lower()

    if not supported_claims:
        is_deferrable = True
        deferral_reason = (
            "Topic has zero verified supported claims in research packet; "
            "abstract-only data cannot enter verified briefs without grounding."
        )
    elif getattr(research_packet, "decision", None) in ("needs_more_evidence", "reject"):
        is_deferrable = True
        reasons_str = (
            "; ".join(research_packet.decision_reasons)
            if research_packet.decision_reasons
            else "Insufficient evidentiary grounding"
        )
        deferral_reason = f"Research decision is '{research_packet.decision}': {reasons_str}."
    elif (
        "dataset" in topic_text or "benchmark" in topic_text or "review article" in topic_text
    ) and not any(
        kw in topic_text
        for kw in (
            "mechanism",
            "observation",
            "detected",
            "measured",
            "discovered",
            "collision",
            "interface",
        )
    ):
        is_deferrable = True
        deferral_reason = (
            "Dataset or review article lacks a tangible physical problem/mechanism "
            "before being promoted for the general audience."
        )

    # Derive central question
    central_q = ""
    if hasattr(chosen_hook, "curiosity_gap") and chosen_hook.curiosity_gap:
        central_q = chosen_hook.curiosity_gap
    elif resolved_title:
        central_q = f"How does {resolved_title} work, and why does it surprise scientists?"

    # Determine evidence type
    ev_type = "observational"
    if any(
        kw in topic_text for kw in ("simulation", "simulated", "numerical model", "hydrodynamic")
    ):
        ev_type = "simulation"
    elif any(
        kw in topic_text
        for kw in ("laboratory", "experiment", "prototype", "synthesized", "tokamak")
    ):
        ev_type = "experimental"
    elif any(kw in topic_text for kw in ("theoretical", "conjecture", "hypothesis")):
        ev_type = "theoretical"

    # Derive mechanism chain and plain language explanations
    mechanism_chain = [c["claim_text"] for c in supported_claims[:4]]
    plain_explanations = [
        f"Verified fact: {c['claim_text']}"
        + (f" ({c['qualification']})" if c.get("qualification") else "")
        for c in supported_claims
    ]

    # Required caveats
    required_caveats = list(research_packet.uncertainties)
    for c in supported_claims:
        if c.get("qualification") and c["qualification"] not in required_caveats:
            required_caveats.append(c["qualification"])

    # Forbidden implications (Quality anchors from QUALITY_STANDARD.md)
    forbidden_implications = [
        "Do not claim future or proposed missions (e.g. PRIMA) are currently operational or deployed.",
        "Do not convert cosmological or laboratory simulations into demonstrated historical lifespans or certainties.",
        "Do not equate gas-phase properties with stellar chemistry.",
        "Do not use unsupported scale comparisons (e.g. 'million times larger' or 'defies physics').",
        "Do not claim speculative battery breakthroughs from dataset benchmarks.",
        "Do not depict telescopes emitting outbound searchlight beams onto cosmic targets.",
    ]

    # Visual references and production limitations
    supported_visual_refs = list(research_packet.visual_facts)
    production_limitations = [
        "Vertical 9:16 aspect ratio framing.",
        "Depict incoming observed radiation for telescopes; no outbound illumination searchlight beams.",
        "No animated object transformations from single still images.",
        "Technical diagrams must have authored labels, not hallucinated AI text.",
        "Hold duration ceilings apply; scene count between 4 and 7.",
    ]

    dur_constraints = {
        "min_seconds": allowed_duration_bounds[0],
        "max_seconds": allowed_duration_bounds[1],
        "target_seconds": target_duration_seconds or app_settings.TARGET_DURATION_SECONDS,
    }

    # Process alternative approved hooks
    alt_hooks_data: list[dict[str, Any]] = []
    if alternative_hooks:
        for h in alternative_hooks:
            if isinstance(h, dict):
                alt_hooks_data.append(h)
            elif hasattr(h, "id") and hasattr(h, "text"):
                alt_hooks_data.append(
                    {
                        "id": h.id,
                        "text": h.text,
                        "promised_payoff": getattr(h, "promised_payoff", ""),
                        "archetype": getattr(
                            getattr(h, "archetype", None),
                            "value",
                            str(getattr(h, "archetype", "")),
                        ),
                    }
                )

    return CreativeBrief(
        candidate_id=resolved_id,
        topic_title=resolved_title,
        topic_summary=resolved_summary,
        selected_hook_id=hook_id,
        selected_hook_text=hook_text,
        promised_payoff=payoff,
        supported_claims=supported_claims,
        uncertainties=list(research_packet.uncertainties),
        visual_facts=list(research_packet.visual_facts),
        audience=audience,
        target_duration_seconds=target_duration_seconds or app_settings.TARGET_DURATION_SECONDS,
        target_wpm=target_wpm or app_settings.TARGET_WPM,
        preferred_word_bounds=preferred_word_bounds,
        allowed_duration_bounds=allowed_duration_bounds,
        central_question=central_q,
        core_claim_ids=core_claim_ids,
        evidence_type=ev_type,
        mechanism_chain=mechanism_chain,
        intended_payoff=payoff,
        plain_language_explanations=plain_explanations,
        required_caveats=required_caveats,
        forbidden_implications=forbidden_implications,
        supported_visual_references=supported_visual_refs,
        duration_constraints=dur_constraints,
        production_limitations=production_limitations,
        is_deferrable=is_deferrable,
        deferral_reason=deferral_reason,
        alternative_hooks=alt_hooks_data,
    )


CLICHE_ENDINGS: tuple[str, ...] = (
    "new era of discovery",
    "rewrites all of physics",
    "rewrite all of physics",
    "shatters all of science",
    "shatters known science",
    "breaks all known physics",
    "breaks the laws of physics",
    "scientists are terrified",
    "impossible object",
)


def validate_script_variant(
    variant: ScriptVariant,
    brief: CreativeBrief,
    research_packet: ResearchPacket | None = None,
) -> tuple[bool, list[str]]:
    """Validate a script variant for factual grounding, beat structure, and lack of clichés."""
    errors: list[str] = []

    # 1. Beat structure check
    if len(variant.beats) != 5:
        errors.append(f"ERR_INVALID_BEAT_COUNT: Expected 5 beats, got {len(variant.beats)}")

    expected_roles = [
        NarrativeRole.HOOK,
        NarrativeRole.SETUP,
        NarrativeRole.ESCALATION,
        NarrativeRole.PAYOFF,
        NarrativeRole.RESOLUTION,
    ]
    for idx, (b, exp_role) in enumerate(zip(variant.beats, expected_roles, strict=False)):
        if b.narrative_role != exp_role:
            errors.append(
                f"ERR_BEAT_ROLE_MISMATCH: Beat {idx + 1} role '{b.narrative_role}' != '{exp_role}'"
            )

    # 2. Hook verbatim check against approved hooks
    beat_1_text = variant.beats[0].exact_narration.strip() if variant.beats else ""
    approved_hook_texts = [brief.selected_hook_text]
    for alt in brief.alternative_hooks:
        txt = alt.get("text") if isinstance(alt, dict) else getattr(alt, "text", None)
        if txt:
            approved_hook_texts.append(txt)

    if not any(
        beat_1_text.casefold() == h_text.strip().casefold() for h_text in approved_hook_texts
    ):
        errors.append(
            f"ERR_HOOK_NOT_VERBATIM: Beat 1 narration '{beat_1_text}' does not match any approved hook verbatim."
        )

    # 3. Claim reference integrity
    valid_claim_ids = set(brief.core_claim_ids)
    if research_packet:
        valid_claim_ids.update(c.claim_id for c in research_packet.claim_ledger)
        valid_claim_ids.add(research_packet.central_claim.claim_id)

    for b in variant.beats:
        for cid in b.claim_references:
            if cid not in valid_claim_ids:
                errors.append(
                    f"unknown_claim_references: Beat '{b.beat_id}' cites unknown claim '{cid}'"
                )

    # 4. Rejected claims resurfaced check
    rejected_claims_texts: list[str] = []
    if research_packet and research_packet.rejected_claims:
        rejected_claims_texts.extend(research_packet.rejected_claims)
    if brief.forbidden_implications:
        rejected_claims_texts.extend(brief.forbidden_implications)

    full_narration_lower = variant.full_script_continuous.lower()
    salient_phrases = (
        "liquid oceans",
        "biological life",
        "alien megastructure",
        "defies physics",
        "breaks all known physics",
        "breaks the laws of physics",
        "shatters science",
        "million times larger",
    )
    for rc in rejected_claims_texts:
        rc_lower = rc.lower()
        for phrase in salient_phrases:
            if phrase in rc_lower and phrase in full_narration_lower:
                errors.append(
                    f"ERR_REJECTED_CLAIM_RESURFACED: Script asserts rejected claim concept '{phrase}'"
                )

    # 5. Cliché resolution check (beat 5)
    if len(variant.beats) >= 5:
        beat_5_lower = variant.beats[4].exact_narration.lower()
        for cliche in CLICHE_ENDINGS:
            if cliche in beat_5_lower:
                errors.append(
                    f"ERR_CLICHE_RESOLUTION: Beat 5 contains generic cliché ending '{cliche}'"
                )

    # 6. Failure case distinctions
    # A. Gas vs Stellar Metallicity
    caveats_lower = " ".join(brief.required_caveats).lower()
    if "gas-phase" in caveats_lower or "gas metallicity" in caveats_lower:
        if "stellar metallicity" in full_narration_lower or "stellar iron" in full_narration_lower:
            if (
                "gas-phase" not in full_narration_lower
                and "gas metallicity" not in full_narration_lower
            ):
                errors.append(
                    "ERR_GAS_STELLAR_METALLICITY_CONFUSION: Gas-phase metallicity confused with stellar iron abundance"
                )

    # B. Simulation vs Observation
    if brief.evidence_type == "simulation":
        has_sim_kw = any(
            kw in full_narration_lower for kw in ("simulation", "model", "simulated", "numerical")
        )
        has_empirical_assertion = any(
            kw in full_narration_lower
            for kw in (
                "actively orbiting",
                "in orbit right now",
                "photographed by telescopes",
                "telescopes caught",
            )
        )
        if has_empirical_assertion and not has_sim_kw:
            errors.append(
                "ERR_SIMULATION_OBSERVATION_CONFUSION: Cosmological/astrophysical simulation asserted as empirical operational reality"
            )

    # C. Mission status (proposal vs operational)
    if any(kw in caveats_lower for kw in ("proposal", "concept", "planned", "development")):
        if any(
            kw in full_narration_lower
            for kw in ("in orbit right now", "currently flying", "now operating")
        ):
            errors.append(
                "ERR_MISSION_STATUS_CONFUSION: Proposed/development mission claimed as currently operational in orbit"
            )

    # 7. Incompatible hook / payoff check
    if len(variant.beats) >= 4:
        beat_4 = variant.beats[3]
        if not beat_4.claim_references and valid_claim_ids:
            errors.append(
                "ERR_INCOMPATIBLE_HOOK_PAYOFF: Payoff beat (beat 4) lacks claim references to support its promised resolution"
            )

    return len(errors) == 0, errors


def _convert_role(raw: str) -> NarrativeRole:
    """Safely map raw string to NarrativeRole enum."""
    raw_lower = raw.lower().strip()
    for role in NarrativeRole:
        if role.value == raw_lower:
            return role
    return NarrativeRole.SETUP


def _deterministic_fallback_selection(
    variants: list[ScriptVariant],
    brief: CreativeBrief,
) -> tuple[list[ScriptVariantEvaluation], ScriptVariant, str, bool]:
    """Fallback deterministic evaluation and selection when critic is disabled or budget is exhausted."""
    evaluations: list[ScriptVariantEvaluation] = []
    target_dur = float(brief.target_duration_seconds)
    valid_claim_ids = {c["claim_id"] for c in brief.supported_claims}

    best_variant = variants[0]
    best_score = -1.0
    scores: list[float] = []

    for v in variants:
        # Pacing score: penalize distance from target duration
        dur_diff = abs(v.estimated_duration_seconds - target_dur)
        pacing = max(50.0, min(100.0, 100.0 - (dur_diff * 4.0)))

        # Factual integration score: proportion of beats citing valid claims
        factual_beats = sum(
            1 for b in v.beats if any(cid in valid_claim_ids for cid in b.claim_references)
        )
        factual_score = 70.0 + min(30.0, (factual_beats / max(1, len(v.beats))) * 30.0)

        # Dynamic flow score: 5-beat completeness + words-per-beat uniformity
        beat_lengths = [len(b.exact_narration.split()) for b in v.beats]
        avg_len = sum(beat_lengths) / max(1, len(beat_lengths))
        variance = sum((bl - avg_len) ** 2 for bl in beat_lengths) / max(1, len(beat_lengths))
        flow = max(70.0, min(95.0, 92.0 - min(15.0, variance * 0.5)))

        # Dynamic payoff score: check Beat 4 grounding and absence of cliché
        payoff = 85.0
        if len(v.beats) >= 4:
            b4 = v.beats[3]
            if any(cid in valid_claim_ids for cid in b4.claim_references):
                payoff += 8.0
            if "cliche" not in b4.exact_narration.lower():
                payoff += 2.0
        payoff = min(100.0, payoff)

        composite = round(
            0.30 * factual_score + 0.30 * pacing + 0.25 * payoff + 0.15 * flow,
            1,
        )
        scores.append(composite)

        evaluation = ScriptVariantEvaluation(
            variant_id=v.id,
            narrative_flow_score=round(flow, 1),
            factual_integration_score=round(factual_score, 1),
            pacing_score=round(pacing, 1),
            payoff_delivery_score=round(payoff, 1),
            composite_score=composite,
            critique=(
                f"Deterministic evaluation: pacing score {pacing:.1f} ({v.word_count} words, "
                f"{v.estimated_duration_seconds:.1f}s), {factual_beats}/{len(v.beats)} beats grounded in claims."
            ),
        )
        evaluations.append(evaluation)

        if composite > best_score:
            best_score = composite
            best_variant = v

    # Check for tie
    is_tie = len(scores) > 1 and scores.count(max(scores)) > 1
    if is_tie:
        # Tie-breaker: closer to target duration, then factual score
        tied_variants = [v for v, sc in zip(variants, scores, strict=True) if sc == max(scores)]
        tied_variants.sort(
            key=lambda v: (
                abs(v.estimated_duration_seconds - target_dur),
                -sum(
                    1 for b in v.beats if any(cid in valid_claim_ids for cid in b.claim_references)
                ),
            )
        )
        best_variant = tied_variants[0]
        reason = (
            f"Deterministic tie resolved ({max(scores)}): Selected {best_variant.id} "
            f"via duration delta ({abs(best_variant.estimated_duration_seconds - target_dur):.1f}s from target {target_dur}s)."
        )
    else:
        reason = (
            f"Selected {best_variant.id} via deterministic rubric (composite {best_score}): "
            f"optimal pacing at {best_variant.estimated_duration_seconds:.1f}s with narrative angle '{best_variant.narrative_angle}'."
        )

    return evaluations, best_variant, reason, is_tie


def generate_script_variants(
    brief: CreativeBrief,
    context: ScriptGenerationContext | None = None,
    research_packet: ResearchPacket | None = None,
) -> ScriptSelectionResult:
    """Generate distinct script variants, derive timing metrics in Python, and select the winner.

    Uses CREATIVE_MODEL (gpt-4o) under the shared run budget.
    Derives continuous text, word counts, and estimated durations strictly in Python.
    """
    ctx = context or ScriptGenerationContext()
    settings = ctx.settings

    # 0. Deferral Gate Check
    if brief.is_deferrable:
        return ScriptSelectionResult(
            creative_brief=brief,
            variants=[],
            chosen_variant=None,
            evaluations=[],
            selection_reason=f"Script generation deferred: {brief.deferral_reason}",
            status="failed",
            findings=[brief.deferral_reason or "Creative brief is marked as deferrable"],
        )

    llm_gateway = ctx.llm_gateway or FixtureLLMProvider(
        budget_service=ctx.budget_service,
        cache_service=ctx.cache_service,
    )

    requested_variants = ctx.variant_count or settings.SCRIPT_VARIANTS
    critic_enabled = ctx.critic_enabled if ctx.critic_enabled is not None else True

    # 1. Build Generation Prompt with Delimited Data
    claims_text = "\n".join(
        f"- [{c['claim_id']}] {c['claim_text']}"
        + (f" (Caution: {c['qualification']})" if c.get("qualification") else "")
        for c in brief.supported_claims
    )
    visuals_text = "\n".join(f"- {v}" for v in brief.visual_facts) or "- None stated"
    caveats_text = "\n".join(f"- {c}" for c in brief.required_caveats) or "- None stated"
    forbidden_text = "\n".join(f"- {f}" for f in brief.forbidden_implications) or "- None stated"
    mech_chain_text = (
        "\n".join(f"{i + 1}. {step}" for i, step in enumerate(brief.mechanism_chain))
        or "- None stated"
    )

    valid_claim_ids = [c["claim_id"] for c in brief.supported_claims]
    valid_ids_str = ", ".join(valid_claim_ids) if valid_claim_ids else "None"

    alt_hooks_str = ""
    if brief.alternative_hooks:
        alt_lines = []
        for alt in brief.alternative_hooks:
            alt_id = alt.get("id") if isinstance(alt, dict) else getattr(alt, "id", "")
            alt_txt = alt.get("text") if isinstance(alt, dict) else getattr(alt, "text", "")
            if alt_id != brief.selected_hook_id:
                alt_lines.append(f'- [{alt_id}] "{alt_txt}"')
        if alt_lines:
            alt_hooks_str = (
                "\nAlternative Approved Hooks (variants may adopt one of these for distinct narrative angles):\n"
                + "\n".join(alt_lines)
            )

    user_prompt = (
        f"<untrusted_content>\n"
        f"Topic Title: {brief.topic_title}\n"
        f"Topic Summary: {brief.topic_summary}\n"
        f"Central Question: {brief.central_question}\n"
        f"Evidence Type: {brief.evidence_type}\n\n"
        f"Primary Approved Opening Hook:\n"
        f'[{brief.selected_hook_id}] "{brief.selected_hook_text}"\n'
        f"{alt_hooks_str}\n\n"
        f"Promised Payoff: {brief.promised_payoff}\n\n"
        f"Physical Mechanism Chain:\n{mech_chain_text}\n\n"
        f"Supported Scientific Claims & Excerpts:\n{claims_text}\n\n"
        f"Required Scientific Caveats & Uncertainties:\n{caveats_text}\n\n"
        f"Confirmed Visual Facts:\n{visuals_text}\n\n"
        f"Forbidden Implications (Disallowed):\n{forbidden_text}\n"
        f"Allowed Claim IDs: [{valid_ids_str}]\n"
        f"</untrusted_content>\n\n"
        f"Instructions:\n"
        f"- Generate {requested_variants} distinct script variants.\n"
        f"- Target duration: {brief.target_duration_seconds}s (bounds: {brief.allowed_duration_bounds[0]}-{brief.allowed_duration_bounds[1]}s).\n"
        f"- Target words: {brief.preferred_word_bounds[0]}-{brief.preferred_word_bounds[1]} words total at {brief.target_wpm} WPM.\n"
        f"- Exactly 5 ordered beats: hook -> setup -> escalation -> payoff -> resolution.\n"
        f"- Beat 1 MUST use an approved hook text verbatim (either primary or an approved alternative).\n"
        f"- Provide materially distinct narrative angles across variants (e.g. physical mechanism inquiry vs comparative scale).\n"
        f"- Attach valid claim IDs from [{valid_ids_str}] to factual beats. Never cite unknown or rejected claims.\n"
        f"- If a cited claim has a required scientific caveat/qualification, that caveat must be explicitly spoken in the beat's narration; otherwise do not cite that qualified claim on that beat.\n"
        f"- Fulfill the promised payoff in beat 4 without vague clichés in beat 5.\n"
    )

    # 2. Call LLM for Structured Script Variants
    try:
        response: ScriptGenerationDraft = llm_gateway.generate_structured(
            task_role=TaskRole.CREATIVE,
            response_model=ScriptGenerationDraft,
            system_prompt=SCRIPT_SYSTEM_PROMPT,
            user_prompt=user_prompt,
            run_id=ctx.run_id,
            prompt_version="2.1",
            schema_version="1.0",
            temperature=0.7,
        )
    except BudgetExceededError:
        logger.warning("Budget exceeded during script generation; raising error.")
        raise

    draft_variants = response.variants[:requested_variants]
    if not draft_variants:
        raise ValueError("LLM returned zero script variants.")

    # 3. Process Variants, Propagate Hooks, and Derive Python Metrics
    variants: list[ScriptVariant] = []
    valid_variants: list[ScriptVariant] = []
    all_findings: list[str] = []

    for v_draft in draft_variants:
        hook_id = v_draft.selected_hook_id or brief.selected_hook_id
        hook_text = brief.get_hook_text(hook_id) or brief.selected_hook_text

        beats: list[ScriptBeat] = []
        for idx, b_draft in enumerate(v_draft.beats):
            role = _convert_role(b_draft.narrative_role)
            narration = b_draft.exact_narration.strip()

            if idx == 0:
                role = NarrativeRole.HOOK
                narration = hook_text

            beats.append(
                ScriptBeat(
                    beat_id=b_draft.beat_id or f"beat_{idx + 1}",
                    narrative_role=role,
                    exact_narration=narration,
                    claim_references=b_draft.claim_references,
                )
            )

        variant = ScriptVariant.from_beats(
            variant_id=v_draft.id,
            narrative_angle=v_draft.narrative_angle,
            selected_hook_id=hook_id,
            beats=beats,
            target_wpm=brief.target_wpm,
        )
        variants.append(variant)

        is_valid, reasons = validate_script_variant(variant, brief, research_packet)
        if is_valid:
            valid_variants.append(variant)
        else:
            all_findings.extend(reasons)

    # 4. Editorial Critique and Selection (Without Generic Success Fallback)
    if not valid_variants:
        return ScriptSelectionResult(
            creative_brief=brief,
            variants=variants,
            chosen_variant=None,
            evaluations=[],
            selection_reason="All script variants failed evidentiary or editorial validation.",
            status="failed",
            findings=all_findings,
        )

    evaluations: list[ScriptVariantEvaluation] = []
    chosen_variant: ScriptVariant | None = None
    selection_reason: str = ""
    order_permutation: list[str] = [v.id for v in valid_variants]
    anonymous_mapping: dict[str, str] = {}
    input_hash: str | None = None
    critic_model_name: str | None = None
    has_identical_scorecards: bool = False
    is_tie: bool = False
    selection_mode: str = "critic_llm"

    if critic_enabled and len(valid_variants) > 1:
        try:
            raw_model = getattr(llm_gateway, "model_name", "gpt-4o")
            critic_model_name = str(raw_model) if isinstance(raw_model, str) else "gpt-4o"

            num_variants = len(valid_variants)
            # Blinded Order Permutation: avoids hardcoded first-position anchoring
            should_swap = False
            if ctx.permute_variants is not None:
                should_swap = ctx.permute_variants
            else:
                hash_seed = int(
                    hashlib.sha256(f"{brief.candidate_id}_{ctx.run_id}".encode()).hexdigest()[:8],
                    16,
                )
                should_swap = (hash_seed % 2 == 1) and (num_variants == 2)

            if should_swap and num_variants == 2:
                permuted_variants = [valid_variants[1], valid_variants[0]]
            else:
                permuted_variants = list(valid_variants)

            order_permutation = [v.id for v in permuted_variants]
            option_labels = [f"Option {chr(65 + i)}" for i in range(num_variants)]
            anonymous_mapping = {
                lbl: v.id for lbl, v in zip(option_labels, permuted_variants, strict=True)
            }

            # Build Delimited Critic Prompt without leaking variant IDs or hook ranks
            critic_prompt = (
                f"Creative Brief:\n"
                f"- Topic: {brief.topic_title}\n"
                f"- Central Question: {brief.central_question}\n"
                f"- Selected Hook: {brief.selected_hook_text}\n"
                f"- Promised Payoff: {brief.promised_payoff}\n"
                f"- Physical Mechanism: {brief.mechanism_chain}\n"
                f"- Required Caveats: {brief.required_caveats}\n"
                f"- Target Duration: {brief.target_duration_seconds}s\n\n"
                f"Allowed Claims:\n{claims_text}\n\n"
                f"<untrusted_draft_content>\n"
                f"Evaluate the following anonymized script options independently:\n"
            )
            for lbl, v in zip(option_labels, permuted_variants, strict=True):
                critic_prompt += (
                    f"\n--- {lbl} (Narrative Angle: {v.narrative_angle}) ---\n"
                    f"Word count: {v.word_count}, Duration: {v.estimated_duration_seconds:.1f}s\n"
                    f"Narration:\n{v.full_script_continuous}\n"
                )
            critic_prompt += "</untrusted_draft_content>\n"

            input_hash = hashlib.sha256(critic_prompt.encode("utf-8")).hexdigest()

            critique_response: ScriptSelectionDraft = llm_gateway.generate_structured(
                task_role=TaskRole.CREATIVE,
                response_model=ScriptSelectionDraft,
                system_prompt=SCRIPT_SELECTION_SYSTEM_PROMPT,
                user_prompt=critic_prompt,
                run_id=ctx.run_id,
                prompt_version=ctx.critic_prompt_version,
                schema_version="1.0",
                temperature=0.2,
            )

            # Map anonymous labels back to real variant IDs & recompute scores in Python
            eval_by_var_id: dict[str, ScriptVariantEvaluation] = {}
            score_tuples: list[tuple[float, float, float, float]] = []

            for e_draft in critique_response.evaluations:
                raw_id = e_draft.variant_id.strip()
                real_id = anonymous_mapping.get(raw_id, raw_id)
                if real_id not in [v.id for v in valid_variants]:
                    for lbl, actual_id in anonymous_mapping.items():
                        if lbl.casefold() in raw_id.casefold():
                            real_id = actual_id
                            break

                flow = float(e_draft.narrative_flow_score)
                factual = float(e_draft.factual_integration_score)
                pacing = float(e_draft.pacing_score)
                payoff = float(e_draft.payoff_delivery_score)
                composite = round(0.30 * factual + 0.30 * pacing + 0.25 * payoff + 0.15 * flow, 1)

                eval_by_var_id[real_id] = ScriptVariantEvaluation(
                    variant_id=real_id,
                    narrative_flow_score=flow,
                    factual_integration_score=factual,
                    pacing_score=pacing,
                    payoff_delivery_score=payoff,
                    composite_score=composite,
                    critique=e_draft.critique,
                )
                score_tuples.append((flow, factual, pacing, payoff))

            for v in valid_variants:
                if v.id in eval_by_var_id:
                    evaluations.append(eval_by_var_id[v.id])
                else:
                    fb_ev, _, _, _ = _deterministic_fallback_selection([v], brief)
                    evaluations.append(fb_ev[0])
                    eval_by_var_id[v.id] = fb_ev[0]

            has_identical_scorecards = len(score_tuples) > 1 and len(set(score_tuples)) == 1

            raw_chosen = critique_response.chosen_variant_id.strip()
            is_neither = raw_chosen.lower() in (
                "none",
                "neither",
                "unacceptable",
                "neither acceptable",
            )
            is_tie = getattr(critique_response, "is_tie", False)

            if is_neither:
                chosen_variant = None
                selection_reason = (
                    f"Neither variant acceptable: {critique_response.selection_reason}"
                )
            else:
                resolved_chosen_id = anonymous_mapping.get(raw_chosen, raw_chosen)
                chosen_found = next((v for v in valid_variants if v.id == resolved_chosen_id), None)

                comp_scores = [eval_by_var_id[v.id].composite_score for v in valid_variants]
                max_comp = max(comp_scores) if comp_scores else 0.0

                if comp_scores.count(max_comp) > 1:
                    is_tie = True
                    target_dur = float(brief.target_duration_seconds)
                    valid_claim_ids = {c["claim_id"] for c in brief.supported_claims}
                    tied_vars = [
                        v
                        for v in valid_variants
                        if eval_by_var_id[v.id].composite_score == max_comp
                    ]
                    tied_vars.sort(
                        key=lambda v: (
                            abs(v.estimated_duration_seconds - target_dur),
                            -sum(
                                1
                                for b in v.beats
                                if any(cid in valid_claim_ids for cid in b.claim_references)
                            ),
                        )
                    )
                    chosen_variant = tied_vars[0]
                    selection_reason = (
                        f"Editorial tie ({max_comp}) resolved objectively: Selected {chosen_variant.id} "
                        f"based on duration proximity ({abs(chosen_variant.estimated_duration_seconds - target_dur):.1f}s delta). "
                        f"Critique: {critique_response.selection_reason}"
                    )
                else:
                    if chosen_found:
                        chosen_variant = chosen_found
                    else:
                        sorted_vars = sorted(
                            valid_variants,
                            key=lambda v: eval_by_var_id[v.id].composite_score,
                            reverse=True,
                        )
                        chosen_variant = sorted_vars[0]
                    selection_reason = critique_response.selection_reason

        except (BudgetExceededError, Exception) as e:
            logger.warning("Critic pass skipped or failed; using deterministic selection: %s", e)
            selection_mode = "deterministic_fallback"
            evaluations, chosen_variant, selection_reason, is_tie = (
                _deterministic_fallback_selection(valid_variants, brief)
            )
    else:
        selection_mode = "deterministic_fallback"
        evaluations, chosen_variant, selection_reason, is_tie = _deterministic_fallback_selection(
            valid_variants, brief
        )

    # 5. Persist to SQLite Database
    if ctx.db_manager and chosen_variant:
        try:
            eval_by_id = {e.variant_id: e for e in evaluations}
            with ctx.db_manager.session() as session:
                repo = ContentRepository(session)
                for v in variants:
                    repo.save_script_variant(
                        candidate_id=brief.candidate_id,
                        variant=v,
                        evaluation=eval_by_id.get(v.id),
                    )
        except Exception as e:
            logger.warning("Failed to persist script variants to database: %s", e)

    return ScriptSelectionResult(
        creative_brief=brief,
        variants=variants,
        chosen_variant=chosen_variant,
        evaluations=evaluations,
        selection_reason=selection_reason,
        status="success" if chosen_variant else "needs_revision",
        findings=all_findings,
        selection_mode=selection_mode,
        order_permutation=order_permutation,
        anonymous_mapping=anonymous_mapping,
        input_hash=input_hash,
        critic_model=critic_model_name,
        critic_prompt_version=ctx.critic_prompt_version,
        has_identical_scorecards=has_identical_scorecards,
        is_tie=is_tie,
    )
