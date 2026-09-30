"""Hook generation, validation, and rubric-based selection service.

Orchestrates:
1. Grounded generation of 5 diverse hook candidates via CREATIVE_MODEL (gpt-4o)
2. Zero-LLM deterministic Python checks (banned openings, word count bounds, duplicates, claim integrity)
3. Optional bounded correction loop under shared run budget
4. Editorial creative critique via CREATIVE_MODEL (gpt-4o) with factual hard gates
5. Deterministic fallback scoring when critic is disabled
6. Reproducible multi-criteria tie-breaking
7. Audit report persistence and explicit human review states
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Literal

from app.config import Settings, get_settings
from app.models.drafts import (
    HookBatchCritiqueDraft,
    HookCandidateDraft,
    HookFactualAuditDraft,
    HookGenerationDraft,
)
from app.models.hook import (
    HookArchetype,
    HookCandidate,
    HookDecisionReport,
    HookGenerationResult,
    RubricScores,
)
from app.models.research import EvidenceStatus, ResearchPacket
from app.providers.llm import (
    FixtureLLMProvider,
    LLMGatewayInterface,
    TaskRole,
)
from app.storage.budget import BudgetExceededError, BudgetService
from app.storage.cache import CacheService
from app.storage.db import DatabaseManager
from app.storage.repository import ContentRepository
from app.validation.hooks import (
    count_words,
    validate_hook_candidate,
)

logger = logging.getLogger(__name__)

# Weight coefficients for the 6 creative rubric dimensions (sum = 1.0)
RUBRIC_WEIGHTS: dict[str, float] = {
    "factual_faithfulness": 0.25,
    "curiosity_gap": 0.20,
    "immediate_clarity": 0.15,
    "visual_strength": 0.15,
    "achievable_payoff": 0.15,
    "originality": 0.10,
}

HOOK_SYSTEM_PROMPT = """You are an elite science documentary writer specializing in cinematic YouTube Shorts on future science, space, and extreme engineering. (Prompt Version 2.1)

Your task is to generate a small configurable set of genuinely different opening hooks for a Short.
Each hook is the spoken first sentence (roughly 6-16 words, 3-5 seconds of narration).

Audience & Quality Principles:
- Global English: simple, direct, accessible to worldwide viewers without colloquial or idiom barriers.
- Desired emotions: intellectual curiosity, visceral awe, and scientific wonder. Do not force every opening into secrets or threat angles.
- Intelligible opening: a concrete contrast, scale with a defined metric, a causal surprise, or a visual question.
- Promised Payoff: each opening must name its promised payoff that the script narrative will deliver.
- Feasible First Image: provide a concrete first visual concept that can realistically be depicted.
- Accurate and Compatible: the opening must remain accurate on its own and compatible with the planned ending.
  * A future mission (e.g. PRIMA) cannot sound operational or currently deployed.
  * An LRD model cannot become a demonstrated lifespan.
  * A measured gas property cannot become a claim about stellar chemistry.
- Hype-Free: avoid unsupported superlatives, sensationalism, and unproven comparisons (never say "million times larger", "defies physics", or "shatters science").
- Python computes lengths and word counts; do not certify counts or truth.

Available Archetypes (select genuinely different approaches; do not force every archetype):
1. Hostile Environment: a machine or organism against extreme conditions.
2. Inverse Reality: a supported fact that reverses a familiar expectation.
3. Scale Shock: an intelligible, source-supported scale with defined metric.
4. Engineering Against Nature: a specific physical obstacle and attempted solution.
5. Hidden Threat: a real, proportionate hazard, not invented panic.
6. Future Threshold: a clearly qualified prototype/proposal and what it could enable.
7. Calm-to-Tension Contrast: a truthful contrast that leads into explanation.

STRICT NEGATIVE CONSTRAINTS:
- NEVER start with banned openings: "Did you know", "Imagine", "Have you ever wondered", "In this video", "Today we will", "Scientists have discovered something amazing".
- Opening visual concept must be a concrete physical description, not AI jargon or a prompt template.
- Only reference claim IDs that exist in the provided research packet.
"""

CRITIC_SYSTEM_PROMPT = """You are an expert editorial science reviewer for cinematic YouTube Shorts.
Evaluate the candidate opening hooks against the provided factual research packet.

Evaluate each hook on 6 dimensions (scores 0.0 to 100.0):
1. immediate_clarity: directness and simplicity of spoken phrasing in global English.
2. curiosity_gap: psychological intrigue or knowledge gap opened.
3. visual_strength: concrete mental imagery evoked for the opening visual beat.
4. factual_faithfulness: truthfulness and strict adherence to verified research facts.
5. achievable_payoff: whether the promised revelation can actually be delivered by the research packet.
6. originality: avoidance of cliches and generic science tropes.

CRITICAL FACTUAL GATE:
If a hook asserts unsupported claims, exaggerates preliminary findings into proven facts, or claims speculative proposals are already operational, set `unsupported_claim_detected = true` and mark factual_faithfulness <= 40.0.
"""


@dataclass
class HookGenerationContext:
    """Execution context and dependency container for hook generation."""

    run_id: str = "default_run"
    llm_gateway: LLMGatewayInterface | None = None
    db_manager: DatabaseManager | None = None
    budget_service: BudgetService | None = None
    cache_service: CacheService | None = None
    settings: Settings = field(default_factory=get_settings)
    critic_enabled: bool | None = None
    candidate_title: str | None = None
    candidate_summary: str | None = None
    candidate_category: str | None = None


def calculate_rubric_composite(
    faithfulness: float,
    curiosity: float,
    clarity: float,
    visual: float,
    payoff: float,
    originality: float,
) -> float:
    """Calculate the weighted composite score (0-100) across the 6 rubric dimensions."""
    composite = (
        RUBRIC_WEIGHTS["factual_faithfulness"] * faithfulness
        + RUBRIC_WEIGHTS["curiosity_gap"] * curiosity
        + RUBRIC_WEIGHTS["immediate_clarity"] * clarity
        + RUBRIC_WEIGHTS["visual_strength"] * visual
        + RUBRIC_WEIGHTS["achievable_payoff"] * payoff
        + RUBRIC_WEIGHTS["originality"] * originality
    )
    return round(max(0.0, min(100.0, composite)), 1)


def deterministic_fallback_rubric(
    hook: HookCandidateDraft,
    research_packet: ResearchPacket,
    settings: Settings,
) -> RubricScores:
    """Compute deterministic rubric scores when the creative critic LLM pass is disabled.

    Evaluates word counts, referenced claim statuses, visual concretes, and archetype integrity.
    """
    # 1. Factual Faithfulness
    claim_map = {c.claim_id: c for c in research_packet.claim_ledger}
    claim_map[research_packet.central_claim.claim_id] = research_packet.central_claim

    ref_statuses = [claim_map[cid].status for cid in hook.claim_references if cid in claim_map]
    if not ref_statuses:
        faithfulness = 75.0
    elif any(s in (EvidenceStatus.UNSUPPORTED, EvidenceStatus.CONTRADICTED) for s in ref_statuses):
        faithfulness = 20.0
    elif all(s == EvidenceStatus.SUPPORTED for s in ref_statuses):
        faithfulness = 95.0
    else:
        faithfulness = 80.0

    # 2. Immediate Clarity
    n_words = count_words(hook.text)
    if settings.HOOK_TARGET_MIN_WORDS <= n_words <= settings.HOOK_TARGET_MAX_WORDS:
        clarity = 92.0
    elif settings.HOOK_MIN_WORDS <= n_words <= settings.HOOK_MAX_WORDS:
        clarity = 78.0
    else:
        clarity = 50.0

    # 3. Curiosity Gap
    gap_len = len(hook.curiosity_gap.strip())
    curiosity = 88.0 if gap_len >= 25 else 72.0

    # 4. Visual Strength
    vis_len = len(hook.opening_visual_concept.strip())
    visual = 88.0 if vis_len >= 25 else 70.0

    # 5. Achievable Payoff
    payoff_len = len(hook.promised_payoff.strip())
    payoff = 86.0 if payoff_len >= 25 else 68.0

    # 6. Originality
    originality = 82.0

    composite = calculate_rubric_composite(
        faithfulness=faithfulness,
        curiosity=curiosity,
        clarity=clarity,
        visual=visual,
        payoff=payoff,
        originality=originality,
    )

    return RubricScores(
        immediate_clarity=clarity,
        curiosity_gap=curiosity,
        visual_strength=visual,
        factual_faithfulness=faithfulness,
        achievable_payoff=payoff,
        originality=originality,
        composite_score=composite,
    )


def audit_hook_claim_semantics(
    hook: HookCandidate,
    research_packet: ResearchPacket,
    llm_gateway: LLMGatewayInterface,
    run_id: str,
) -> HookFactualAuditDraft:
    """Execute an optional extraction-role semantic claim support audit.

    Uses EXTRACTION_MODEL (gpt-4o-mini) to verify that the hook does not exaggerate
    preliminary findings into established fact.
    """
    claim_map = {c.claim_id: c for c in research_packet.claim_ledger}
    claim_map[research_packet.central_claim.claim_id] = research_packet.central_claim

    referenced_claims_text = "\n".join(
        f"Claim {cid}: {claim_map[cid].claim_text} [Status: {claim_map[cid].status}, Qualification: {claim_map[cid].qualification or 'None'}]"
        for cid in hook.claim_references
        if cid in claim_map
    )

    user_prompt = (
        f'Hook text: "{hook.text}"\n'
        f'Promised payoff: "{hook.promised_payoff}"\n'
        f'Qualification provided in hook: "{hook.qualification or "None"}"\n\n'
        f"Referenced Verified Claims:\n{referenced_claims_text}\n\n"
        "Audit whether the hook text is strictly supported by the referenced claims. "
        "Flag any exaggeration or omitted mandatory qualifications."
    )

    return llm_gateway.generate_structured(
        task_role=TaskRole.EXTRACTION,
        response_model=HookFactualAuditDraft,
        system_prompt="You are a strict scientific factual auditor. Verify claim support without leniency.",
        user_prompt=user_prompt,
        run_id=run_id,
        prompt_version="1.0",
        schema_version="1.0",
        temperature=0.0,
    )


def _format_research_context(research_packet: ResearchPacket) -> str:
    """Format research packet data for inclusion in prompts."""
    lines = [
        f"Topic ID: {research_packet.candidate_id}",
        f"Candidate Topic: {research_packet.central_claim.claim_text.split(':', 1)[0] if ':' in research_packet.central_claim.claim_text else research_packet.candidate_id}",
        f"Central Claim ({research_packet.central_claim.claim_id}): {research_packet.central_claim.claim_text}",
        f"Central Claim Status: {research_packet.central_claim.status}",
    ]
    if research_packet.central_claim.qualification:
        lines.append(f"Central Claim Qualification: {research_packet.central_claim.qualification}")

    if research_packet.claim_ledger:
        lines.append("\nVerified Claim Ledger:")
        for c in research_packet.claim_ledger:
            qual = f" (Caveat: {c.qualification})" if c.qualification else ""
            lines.append(f"- [{c.claim_id}] {c.claim_text} [Status: {c.status}]{qual}")

    if research_packet.visual_facts:
        lines.append("\nConfirmed Visual Facts:")
        for vf in research_packet.visual_facts:
            lines.append(f"- {vf}")

    if research_packet.uncertainties:
        lines.append("\nUncertainties & Bounds:")
        for u in research_packet.uncertainties:
            lines.append(f"- {u}")

    if research_packet.rejected_claims:
        lines.append("\nExplicitly Rejected / False Claims:")
        for rc in research_packet.rejected_claims:
            lines.append(f"- {rc}")

    return "\n".join(lines)


def generate_hooks(
    research_packet: ResearchPacket,
    context: HookGenerationContext | dict[str, Any] | None = None,
    topic_title: str | None = None,
) -> HookGenerationResult:
    """Generate, validate, critique, and select the optimal opening hook.

    Args:
        research_packet: Verified factual research synthesis.
        context: Execution context containing services, settings, and run tracking.
        topic_title: Optional topic title to guide hook generation context.

    Returns:
        HookGenerationResult containing 5 hook options with rationale, chosen hook, and report.
    """
    # 1. Normalize context
    if context is None:
        ctx = HookGenerationContext()
    elif isinstance(context, dict):
        ctx = HookGenerationContext(**context)
    else:
        ctx = context

    settings = ctx.settings
    critic_enabled = (
        ctx.critic_enabled if ctx.critic_enabled is not None else settings.HOOK_CRITIC_ENABLED
    )
    llm_gateway = ctx.llm_gateway or FixtureLLMProvider(settings=settings)

    rejection_reasons: dict[str, list[str]] = {}
    attempts_made = 0

    # 2. Gate check: reject or unsupported research packets cannot generate hooks
    if research_packet.decision == "reject" or research_packet.central_claim.status in (
        EvidenceStatus.UNSUPPORTED,
        EvidenceStatus.CONTRADICTED,
    ):
        logger.warning(
            "Candidate '%s' blocked at hook generation: research packet decision is '%s' with central claim status '%s'",
            research_packet.candidate_id,
            research_packet.decision,
            research_packet.central_claim.status,
        )
        report = HookDecisionReport(
            candidate_id=research_packet.candidate_id,
            status="needs_review",
            chosen_hook_id=None,
            selection_reason=None,
            options=[],
            rejection_reasons={
                "research_packet": [
                    f"Factual research packet gated: decision='{research_packet.decision}', "
                    f"central_claim_status='{research_packet.central_claim.status}'"
                ]
            },
            critic_status="skipped",
            attempts_made=0,
        )
        return HookGenerationResult(options=[], chosen_hook=None, decision_report=report)

    # 3. First LLM Call: Generate Hook Candidates (TaskRole.CREATIVE)
    research_context = _format_research_context(research_packet)
    user_prompt = (
        f"Generate 5 materially different hook candidates for this topic.\n\n"
        f"{research_context}\n\n"
        "Produce exactly 5 distinct options matching diverse archetypes. "
        "Ensure all promised payoffs can be supported by the claims above."
    )

    draft_hooks: list[HookCandidateDraft] = []
    try:
        attempts_made += 1
        draft_response = llm_gateway.generate_structured(
            task_role=TaskRole.CREATIVE,
            response_model=HookGenerationDraft,
            system_prompt=HOOK_SYSTEM_PROMPT,
            user_prompt=user_prompt,
            run_id=ctx.run_id,
            prompt_version="1.0",
            schema_version="1.0",
            temperature=0.7,
        )
        draft_hooks = draft_response.hooks
    except BudgetExceededError as e:
        logger.error(
            "Budget exceeded during hook generation for candidate '%s': %s",
            research_packet.candidate_id,
            e,
        )
        report = HookDecisionReport(
            candidate_id=research_packet.candidate_id,
            status="failed",
            chosen_hook_id=None,
            selection_reason=None,
            options=[],
            rejection_reasons={"budget": [str(e)]},
            critic_status="skipped",
            attempts_made=attempts_made,
        )
        return HookGenerationResult(options=[], chosen_hook=None, decision_report=report)
    except Exception as e:
        logger.error(
            "LLM hook generation error for candidate '%s': %s", research_packet.candidate_id, e
        )
        report = HookDecisionReport(
            candidate_id=research_packet.candidate_id,
            status="failed",
            chosen_hook_id=None,
            selection_reason=None,
            options=[],
            rejection_reasons={"generation_error": [str(e)]},
            critic_status="skipped",
            attempts_made=attempts_made,
        )
        return HookGenerationResult(options=[], chosen_hook=None, decision_report=report)

    # 4. Deterministic Python Validation (Zero LLM Calls)
    seen_texts: set[str] = set()
    valid_drafts: list[HookCandidateDraft] = []

    for h_draft in draft_hooks:
        is_valid, reasons = validate_hook_candidate(
            hook=h_draft,
            research_packet=research_packet,
            banned_openings=settings.HOOK_BANNED_OPENINGS,
            min_words=settings.HOOK_MIN_WORDS,
            max_words=settings.HOOK_MAX_WORDS,
            seen_texts=seen_texts,
        )
        if is_valid:
            valid_drafts.append(h_draft)
        else:
            rejection_reasons[h_draft.id] = reasons

    # Bounded Correction Attempt (if < 5 valid options and correction allowed)
    if (
        len(valid_drafts) < settings.HOOK_CANDIDATES
        and attempts_made <= settings.HOOK_MAX_CORRECTION_ATTEMPTS
    ):
        missing_count = settings.HOOK_CANDIDATES - len(valid_drafts)
        try:
            attempts_made += 1
            correction_prompt = (
                f"{user_prompt}\n\n"
                f"Note: Some initial options were rejected due to editorial checks: {rejection_reasons}. "
                f"Please provide {missing_count} fresh, valid replacement options."
            )
            retry_response = llm_gateway.generate_structured(
                task_role=TaskRole.CREATIVE,
                response_model=HookGenerationDraft,
                system_prompt=HOOK_SYSTEM_PROMPT,
                user_prompt=correction_prompt,
                run_id=ctx.run_id,
                prompt_version="1.0",
                schema_version="1.0",
                temperature=0.7,
            )
            existing_ids = {h.id for h in draft_hooks}
            from app.validation.hooks import normalize_for_duplicate_check

            accepted_texts = {normalize_for_duplicate_check(v.text) for v in valid_drafts}
            for h_draft in retry_response.hooks:
                if len(valid_drafts) >= settings.HOOK_CANDIDATES:
                    break
                # Do not penalize or re-evaluate already accepted options
                if (
                    h_draft.id in existing_ids
                    or normalize_for_duplicate_check(h_draft.text) in accepted_texts
                ):
                    continue

                draft_hooks.append(h_draft)
                existing_ids.add(h_draft.id)
                is_valid, reasons = validate_hook_candidate(
                    hook=h_draft,
                    research_packet=research_packet,
                    banned_openings=settings.HOOK_BANNED_OPENINGS,
                    min_words=settings.HOOK_MIN_WORDS,
                    max_words=settings.HOOK_MAX_WORDS,
                    seen_texts=seen_texts,
                )
                if is_valid:
                    valid_drafts.append(h_draft)
                    accepted_texts.add(normalize_for_duplicate_check(h_draft.text))
                else:
                    rejection_reasons[h_draft.id] = reasons
        except (BudgetExceededError, Exception) as e:
            logger.warning("Correction attempt skipped or failed: %s", e)

    # 5. Creative Critic Evaluation or Deterministic Fallback
    evaluations_by_id: dict[str, Any] = {}
    critic_status: Literal["evaluated", "disabled", "fallback", "skipped"] = "skipped"

    if valid_drafts:
        if critic_enabled:
            try:
                critic_user_prompt = (
                    f"Candidate Research Facts:\n{research_context}\n\n"
                    f"Evaluate these surviving candidate hooks:\n"
                )
                for vd in valid_drafts:
                    critic_user_prompt += (
                        f"- ID: {vd.id}\n"
                        f'  Text: "{vd.text}"\n'
                        f"  Archetype: {vd.archetype}\n"
                        f"  Curiosity Gap: {vd.curiosity_gap}\n"
                        f"  Promised Payoff: {vd.promised_payoff}\n"
                        f"  Visual Concept: {vd.opening_visual_concept}\n"
                        f"  Referenced Claims: {vd.claim_references}\n"
                        f"  Qualification: {vd.qualification or 'None'}\n\n"
                    )

                critique_response = llm_gateway.generate_structured(
                    task_role=TaskRole.CREATIVE,
                    response_model=HookBatchCritiqueDraft,
                    system_prompt=CRITIC_SYSTEM_PROMPT,
                    user_prompt=critic_user_prompt,
                    run_id=ctx.run_id,
                    prompt_version="1.0",
                    schema_version="1.0",
                    temperature=0.2,
                )
                for ev in critique_response.evaluations:
                    evaluations_by_id[ev.hook_id] = ev
                critic_status = "evaluated"
            except BudgetExceededError as e:
                logger.warning(
                    "Budget exceeded during critic pass; falling back to deterministic rubric: %s",
                    e,
                )
                critic_status = "fallback"
            except Exception as e:
                logger.warning("Critic LLM error; falling back to deterministic rubric: %s", e)
                critic_status = "fallback"
        else:
            critic_status = "disabled"

    # 6. Build HookCandidate Domain Objects and Apply Factual Hard Gates
    candidates_list: list[HookCandidate] = []
    eligible_for_selection: list[HookCandidate] = []

    for h_draft in draft_hooks:
        # Check archetype validity
        try:
            arch = HookArchetype(h_draft.archetype)
        except ValueError:
            # Match case-insensitively or default
            matched = False
            for a in HookArchetype:
                if a.value.lower() == h_draft.archetype.lower():
                    arch = a
                    matched = True
                    break
            if not matched:
                arch = HookArchetype.INVERSE_REALITY

        # Determine rubric scores
        rubric: RubricScores | None = None
        explanation: str | None = None
        is_hard_gated = False

        if h_draft.id in rejection_reasons:
            # Rejected by deterministic checks
            rubric = deterministic_fallback_rubric(h_draft, research_packet, settings)
            explanation = (
                f"Rejected in deterministic validation: {'; '.join(rejection_reasons[h_draft.id])}"
            )
        elif critic_status == "evaluated" and h_draft.id in evaluations_by_id:
            crit = evaluations_by_id[h_draft.id]
            composite = calculate_rubric_composite(
                faithfulness=crit.factual_faithfulness,
                curiosity=crit.curiosity_gap,
                clarity=crit.immediate_clarity,
                visual=crit.visual_strength,
                payoff=crit.achievable_payoff,
                originality=crit.originality,
            )
            rubric = RubricScores(
                immediate_clarity=crit.immediate_clarity,
                curiosity_gap=crit.curiosity_gap,
                visual_strength=crit.visual_strength,
                factual_faithfulness=crit.factual_faithfulness,
                achievable_payoff=crit.achievable_payoff,
                originality=crit.originality,
                composite_score=composite,
            )
            explanation = crit.critique

            # Hard Gate Check
            if crit.unsupported_claim_detected or crit.factual_faithfulness < 50.0:
                is_hard_gated = True
                rejection_reasons.setdefault(h_draft.id, []).append(
                    f"factual_hard_gate: unsupported claims detected by critic ({crit.critique})"
                )
        else:
            # Deterministic fallback scoring
            rubric = deterministic_fallback_rubric(h_draft, research_packet, settings)
            explanation = "Deterministic rubric evaluation (critic disabled or fallback)."

        # Derive word count in Python
        hook_word_count = count_words(h_draft.text)

        # Build claim-caveat mapping from research packet
        claim_caveat_map: dict[str, list[str]] = {}
        mandatory_quals: list[str] = []
        req_caveats: list[str] = []

        all_claims = list(research_packet.claim_ledger)
        if research_packet.central_claim.claim_id not in {c.claim_id for c in all_claims}:
            all_claims.append(research_packet.central_claim)

        for cid in h_draft.claim_references:
            matched_claim = next((c for c in all_claims if c.claim_id == cid), None)
            c_cavs = []
            if matched_claim:
                if getattr(matched_claim, "qualification", None):
                    c_cavs.append(matched_claim.qualification)
                    if matched_claim.qualification not in mandatory_quals:
                        mandatory_quals.append(matched_claim.qualification)
                if getattr(matched_claim, "uncertainty_notes", None):
                    c_cavs.append(matched_claim.uncertainty_notes)
                    if matched_claim.uncertainty_notes not in req_caveats:
                        req_caveats.append(matched_claim.uncertainty_notes)
            if c_cavs:
                claim_caveat_map[cid] = c_cavs

        candidate = HookCandidate(
            id=h_draft.id,
            text=h_draft.text,
            archetype=arch,
            curiosity_gap=h_draft.curiosity_gap,
            promised_payoff=h_draft.promised_payoff,
            opening_visual_concept=h_draft.opening_visual_concept,
            claim_references=h_draft.claim_references,
            qualification=h_draft.qualification,
            mandatory_qualifiers=mandatory_quals,
            required_caveats=req_caveats,
            claim_caveat_mapping=claim_caveat_map,
            word_count=hook_word_count,
            rubric_scores=rubric,
            score_explanation=explanation,
        )
        candidates_list.append(candidate)

        if h_draft.id not in rejection_reasons and not is_hard_gated:
            eligible_for_selection.append(candidate)

    # 7. Reproducible Multi-Criteria Tie-Breaking & Selection
    chosen_hook: HookCandidate | None = None
    selection_reason: str | None = None
    status: Literal["success", "needs_review", "failed"] = "needs_review"

    if eligible_for_selection:
        # Multi-criteria sort key evaluating evidence without arbitrary first-option position bias
        # 1. -composite_score
        # 2. -factual_faithfulness
        # 3. -curiosity_gap
        # 4. -visual_strength
        # 5. -achievable_payoff
        # 6. -immediate_clarity
        # 7. -claim_references count
        # 8. id
        def _sort_key(h: HookCandidate) -> tuple:
            r = h.rubric_scores
            if r is None:
                return (0, 0, 0, 0, 0, 0, 0, h.id)
            return (
                -r.composite_score,
                -r.factual_faithfulness,
                -r.curiosity_gap,
                -r.visual_strength,
                -r.achievable_payoff,
                -r.immediate_clarity,
                -len(h.claim_references),
                h.id,
            )

        eligible_for_selection.sort(key=_sort_key)
        chosen_hook = eligible_for_selection[0]
        status = "success"
        r_chosen = chosen_hook.rubric_scores
        comp_str = f"{r_chosen.composite_score:.1f}" if r_chosen else "N/A"
        selection_reason = (
            f"Selected '{chosen_hook.id}' ({chosen_hook.archetype.value}) with composite score {comp_str}. "
            f"Grounding: {chosen_hook.score_explanation or 'Factual integrity confirmed'}."
        )
    else:
        status = "needs_review"
        selection_reason = "All candidate hooks were rejected or hard-gated by deterministic checks or factual critique."

    # 8. Persistence (ContentRepository)
    if ctx.db_manager:
        try:
            with ctx.db_manager.session() as session:
                repo = ContentRepository(session)
                repo.save_hooks(research_packet.candidate_id, candidates_list)
        except Exception as e:
            logger.error(
                "Failed to persist hooks to database for candidate '%s': %s",
                research_packet.candidate_id,
                e,
            )

    # 9. Assemble Decision Report
    report = HookDecisionReport(
        candidate_id=research_packet.candidate_id,
        status=status,
        chosen_hook_id=chosen_hook.id if chosen_hook else None,
        selection_reason=selection_reason,
        options=candidates_list,
        rejection_reasons=rejection_reasons,
        critic_status=critic_status,
        prompt_version="1.0",
        model_name=getattr(llm_gateway, "creative_model", "gpt-4o"),
        task_role="creative",
        attempts_made=attempts_made,
    )

    return HookGenerationResult(
        options=candidates_list,
        chosen_hook=chosen_hook,
        decision_report=report,
    )
