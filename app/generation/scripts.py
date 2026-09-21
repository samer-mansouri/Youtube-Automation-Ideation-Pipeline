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

SCRIPT_SYSTEM_PROMPT = """You are an elite science documentary writer specializing in cinematic YouTube Shorts on future science, space, and extreme engineering. (Prompt Version 2.0)

Your task is to write distinct, highly engaging script variants for a 35-second Short.

Audience & Craft Principles:
- Global English: simple, direct, accessible worldwide without colloquial or idiom barriers. Use concrete nouns and vivid active verbs.
- Desired emotions: intellectual curiosity, visceral awe, and scientific wonder.
- Clear Cause & Mechanism: explain physical mechanisms and obstacles in understandable terms without clunky jargon.
- Advancing Beats & Payoff: ensure each beat moves the narrative forward to deliver a substantive, satisfying payoff that fulfills the opening hook's promise.
- Scientific Integrity: preserve all stated scientific qualifications, caveats, and uncertainties. Never invent facts or exaggerate preliminary findings.
- Seamless Loop is OPTIONAL: do NOT force artificial secrecy, danger, conspiracy, cliffhangers, or rigid repetitive wording into every subject. Match tone naturally to the science topic.

STRICT STRUCTURAL CONSTRAINTS:
1. Each variant MUST contain exactly 5 ordered beats:
   - beat_1: narrative_role="hook"
   - beat_2: narrative_role="setup"
   - beat_3: narrative_role="escalation"
   - beat_4: narrative_role="payoff"
   - beat_5: narrative_role="resolution"
2. Beat 1 MUST use the exact chosen hook text verbatim. Never alter or rephrase beat 1.
3. Keep total narration length between 65 and 90 words (~25 to 35 seconds spoken at 155 WPM; absolute limits 20-45s). Word count estimates speech time; do not invent frame-accurate timestamps.
4. Every factual beat must cite the claim IDs from the research packet that support its statements.
5. Provide materially distinct narrative angles across variants (e.g. awe/scale, engineering limit/mechanism, hostile reality).
"""

SCRIPT_SELECTION_SYSTEM_PROMPT = """You are an expert editorial science reviewer for cinematic YouTube Shorts.
Evaluate the candidate script variants against the provided creative brief and factual research.

Evaluation criteria (0.0 to 100.0):
1. narrative_flow_score: smoothness of beat-to-beat transitions and emotional momentum.
2. factual_integration_score: accuracy and natural incorporation of supported claims without clunky exposition.
3. pacing_score: suitability of word count and rhythm for 35 seconds (~65-90 words).
4. payoff_delivery_score: fulfillment of the revelation promised by the opening hook.

Select the single best variant to proceed to visual storyboarding and provide a clear editorial reason.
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


def build_creative_brief(
    research_packet: ResearchPacket,
    chosen_hook: HookCandidate | Any,
    candidate: Any = None,
    candidate_id: str | None = None,
    topic_title: str | None = None,
    topic_summary: str | None = None,
    promised_payoff: str | None = None,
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

    # Extract verified/supported claims from research packet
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
    )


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
) -> tuple[list[ScriptVariantEvaluation], ScriptVariant, str]:
    """Fallback deterministic evaluation and selection when critic is disabled or budget is exhausted."""
    evaluations: list[ScriptVariantEvaluation] = []
    target_dur = float(brief.target_duration_seconds)
    valid_claim_ids = {c["claim_id"] for c in brief.supported_claims}

    best_variant = variants[0]
    best_score = -1.0

    for v in variants:
        # Pacing score: penalize distance from target duration
        dur_diff = abs(v.estimated_duration_seconds - target_dur)
        pacing = max(50.0, min(100.0, 100.0 - (dur_diff * 4.0)))

        # Factual integration score: proportion of beats citing valid claims
        factual_beats = sum(
            1 for b in v.beats if any(cid in valid_claim_ids for cid in b.claim_references)
        )
        factual_score = 70.0 + min(30.0, (factual_beats / max(1, len(v.beats))) * 30.0)

        # Baseline scores
        flow = 88.0
        payoff = 90.0

        composite = round(
            0.30 * factual_score + 0.30 * pacing + 0.25 * payoff + 0.15 * flow,
            1,
        )

        evaluation = ScriptVariantEvaluation(
            variant_id=v.id,
            narrative_flow_score=flow,
            factual_integration_score=round(factual_score, 1),
            pacing_score=round(pacing, 1),
            payoff_delivery_score=payoff,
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

    reason = (
        f"Selected {best_variant.id} via deterministic rubric (composite {best_score}): "
        f"optimal pacing at {best_variant.estimated_duration_seconds:.1f}s with narrative angle '{best_variant.narrative_angle}'."
    )
    return evaluations, best_variant, reason


def generate_script_variants(
    brief: CreativeBrief,
    context: ScriptGenerationContext | None = None,
) -> ScriptSelectionResult:
    """Generate distinct script variants, derive timing metrics in Python, and select the winner.

    Uses CREATIVE_MODEL (gpt-4o) under the shared run budget.
    Derives continuous text, word counts, and estimated durations strictly in Python.
    """
    ctx = context or ScriptGenerationContext()
    settings = ctx.settings

    llm_gateway = ctx.llm_gateway or FixtureLLMProvider(
        budget_service=ctx.budget_service,
        cache_service=ctx.cache_service,
    )

    requested_variants = ctx.variant_count or settings.SCRIPT_VARIANTS
    critic_enabled = ctx.critic_enabled if ctx.critic_enabled is not None else True

    # 1. Build Generation Prompt
    claims_text = "\n".join(
        f"- [{c['claim_id']}] {c['claim_text']}"
        + (f" (Caution: {c['qualification']})" if c.get("qualification") else "")
        for c in brief.supported_claims
    )
    uncertainties_text = "\n".join(f"- {u}" for u in brief.uncertainties) or "- None stated"
    visuals_text = "\n".join(f"- {v}" for v in brief.visual_facts) or "- None stated"

    valid_claim_ids = [c["claim_id"] for c in brief.supported_claims]
    valid_ids_str = ", ".join(valid_claim_ids) if valid_claim_ids else "None"

    user_prompt = (
        f"Topic: {brief.topic_title}\n"
        f"Summary: {brief.topic_summary}\n\n"
        f"Chosen Opening Hook (MUST be beat 1 verbatim):\n"
        f'"{brief.selected_hook_text}"\n\n'
        f"Promised Payoff: {brief.promised_payoff}\n\n"
        f"Supported Scientific Claims:\n{claims_text}\n\n"
        f"Uncertainties & Caveats (must NOT be erased):\n{uncertainties_text}\n\n"
        f"Confirmed Visual Facts:\n{visuals_text}\n\n"
        f"Allowed Claim IDs: [{valid_ids_str}]\n\n"
        f"Requirements:\n"
        f"- Generate {requested_variants} distinct script variants.\n"
        f"- Target duration: {brief.target_duration_seconds}s (bounds: {brief.allowed_duration_bounds[0]}-{brief.allowed_duration_bounds[1]}s).\n"
        f"- Target words: {brief.preferred_word_bounds[0]}-{brief.preferred_word_bounds[1]} words total at {brief.target_wpm} WPM.\n"
        f"- Exactly 5 beats per variant: hook -> setup -> escalation -> payoff -> resolution.\n"
        f"- Beat 1 MUST use the exact chosen hook text verbatim.\n"
        f"- Only cite valid claim IDs from [{valid_ids_str}]. Do NOT invent new claim IDs.\n"
        f"- IMPORTANT: If any cited claim has a caution/qualification caveat, the narration beat citing that claim MUST include keywords from the qualification caveat text.\n"
    )

    # 2. Call LLM for Structured Script Variants
    try:
        response: ScriptGenerationDraft = llm_gateway.generate_structured(
            task_role=TaskRole.CREATIVE,
            response_model=ScriptGenerationDraft,
            system_prompt=SCRIPT_SYSTEM_PROMPT,
            user_prompt=user_prompt,
            run_id=ctx.run_id,
            prompt_version="1.0",
            schema_version="1.0",
            temperature=0.7,
        )
    except BudgetExceededError:
        logger.warning("Budget exceeded during script generation; raising error.")
        raise

    draft_variants = response.variants[:requested_variants]
    if not draft_variants:
        raise ValueError("LLM returned zero script variants.")

    # 3. Process Variants, Enforce Beat 1 Verbatim Hook, and Derive Python Metrics
    variants: list[ScriptVariant] = []
    for v_draft in draft_variants:
        beats: list[ScriptBeat] = []
        for idx, b_draft in enumerate(v_draft.beats):
            role = _convert_role(b_draft.narrative_role)
            narration = b_draft.exact_narration.strip()

            # Enforce Beat 1 verbatim hook rule
            if idx == 0:
                role = NarrativeRole.HOOK
                narration = brief.selected_hook_text

            beats.append(
                ScriptBeat(
                    beat_id=b_draft.beat_id or f"beat_{idx + 1}",
                    narrative_role=role,
                    exact_narration=narration,
                    claim_references=b_draft.claim_references,
                )
            )

        # Build domain variant with derived metrics
        variant = ScriptVariant.from_beats(
            variant_id=v_draft.id,
            narrative_angle=v_draft.narrative_angle,
            selected_hook_id=brief.selected_hook_id,
            beats=beats,
            target_wpm=brief.target_wpm,
        )
        variants.append(variant)

    # 4. Editorial Critique and Selection
    evaluations: list[ScriptVariantEvaluation] = []
    chosen_variant: ScriptVariant = variants[0]
    selection_reason: str = ""

    if critic_enabled and len(variants) > 1:
        try:
            critic_prompt = (
                f"Creative Brief:\n"
                f"- Topic: {brief.topic_title}\n"
                f"- Selected Hook: {brief.selected_hook_text}\n"
                f"- Promised Payoff: {brief.promised_payoff}\n"
                f"- Target Duration: {brief.target_duration_seconds}s\n\n"
                f"Evaluate the following script variants:\n"
            )
            for v in variants:
                critic_prompt += (
                    f"\n--- Variant ID: {v.id} (Angle: {v.narrative_angle}) ---\n"
                    f"Word count: {v.word_count}, Duration: {v.estimated_duration_seconds}s\n"
                    f"Narration:\n{v.full_script_continuous}\n"
                )

            critique_response: ScriptSelectionDraft = llm_gateway.generate_structured(
                task_role=TaskRole.CREATIVE,
                response_model=ScriptSelectionDraft,
                system_prompt=SCRIPT_SELECTION_SYSTEM_PROMPT,
                user_prompt=critic_prompt,
                run_id=ctx.run_id,
                prompt_version="1.0",
                schema_version="1.0",
                temperature=0.2,
            )

            eval_map = {e.variant_id: e for e in critique_response.evaluations}
            for v in variants:
                if v.id in eval_map:
                    e_draft = eval_map[v.id]
                    evaluations.append(
                        ScriptVariantEvaluation(
                            variant_id=v.id,
                            narrative_flow_score=e_draft.narrative_flow_score,
                            factual_integration_score=e_draft.factual_integration_score,
                            pacing_score=e_draft.pacing_score,
                            payoff_delivery_score=e_draft.payoff_delivery_score,
                            composite_score=e_draft.composite_score,
                            critique=e_draft.critique,
                        )
                    )
                else:
                    # Fallback evaluation for unreviewed variant
                    evaluations.append(
                        ScriptVariantEvaluation(
                            variant_id=v.id,
                            narrative_flow_score=85.0,
                            factual_integration_score=85.0,
                            pacing_score=85.0,
                            payoff_delivery_score=85.0,
                            composite_score=85.0,
                            critique="Default evaluation mark.",
                        )
                    )

            # Match chosen variant
            chosen_found = next(
                (v for v in variants if v.id == critique_response.chosen_variant_id),
                None,
            )
            if chosen_found:
                chosen_variant = chosen_found
                selection_reason = critique_response.selection_reason
            else:
                chosen_variant = variants[0]
                selection_reason = (
                    f"Selected first variant ({variants[0].id}) as critic ID did not match."
                )

        except (BudgetExceededError, Exception) as e:
            logger.warning("Critic pass skipped or failed; using deterministic selection: %s", e)
            evaluations, chosen_variant, selection_reason = _deterministic_fallback_selection(
                variants, brief
            )
    else:
        evaluations, chosen_variant, selection_reason = _deterministic_fallback_selection(
            variants, brief
        )

    # 5. Persist to SQLite Database
    if ctx.db_manager:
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
    )
