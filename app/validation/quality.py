import logging
import math
from dataclasses import dataclass, field
from typing import Any

from app.config import Settings, get_settings
from app.models.diagnostics import EvaluationStatus, QualityAssessment, QualityCriterionScore
from app.models.drafts import QualityAuditDraft
from app.models.payload import IdeationPayload
from app.providers.llm import (
    FixtureLLMProvider,
    LLMGatewayInterface,
    TaskRole,
)
from app.storage.budget import BudgetExceededError, BudgetService
from app.storage.cache import CacheService

logger = logging.getLogger(__name__)

QUALITY_ASSESSMENT_SYSTEM_PROMPT = """You are an expert editorial critic and scientific reviewer for cinematic YouTube Shorts. (Prompt Version 2.1)

Review the actual supplied draft, storyboard scenes, and research claims against the nine editorial quality dimensions (0.0 to 100.0 each).
Ignore previous scores and do not assume earlier approvals were correct. Factual tone alone does not establish empirical support.

BEHAVIORAL RUBRIC ANCHORS:
1. hook_clarity:
   - High (85-100): Direct, compelling spoken phrasing in simple global English; immediately presents a clear puzzle without throat-clearing.
   - Mid (65-84): Understandable but wordy or mildly convoluted syntax.
   - Low (<65): Jargon-heavy, passive, vague ("Breakthrough research reveals..."), or confusing.
2. curiosity:
   - High (85-100): Powerful cognitive tension rooted in genuine physical contrast or counterintuitive observation.
   - Mid (65-84): Standard textbook interest without strong mystery or dramatic stakes.
   - Low (<65): Empty sensational hype ("shatters physics"), manufactured drama, or boring trivia.
3. mechanism_clarity:
   - High (85-100): Clear explanation of physical cause-and-effect (e.g. pressure containment, photon gathering, radiation pressure) in plain language.
   - Mid (65-84): Names the mechanism but skips the intermediate physical link.
   - Low (<65): Pure jargon drop, incorrect physics (reversed beams, surface cracks for light curves), or mystery box.
4. narrative_progression:
   - High (85-100): Disciplined 5-beat momentum advancing setup -> escalation -> payoff -> resolution without circular padding.
   - Mid (65-84): Minor repetition or loose transitions between beats.
   - Low (<65): Disjointed facts, missing escalation, or out-of-order narrative roles.
5. payoff:
   - High (85-100): Concretely answers the specific question or tension promised in Beat 1 using verified evidence.
   - Mid (65-84): Answers a related question but evades the specific hook promise.
   - Low (<65): Unfulfilled promise, cliffhanger, or cliché evasion ("we may never know").
6. global_english_readability:
   - High (85-100): Short, active spoken sentences; universal vocabulary; accessible pronunciation without regional idioms.
   - Mid (65-84): Slightly complex clauses or heavy multi-syllable chains.
   - Low (<65): Dense academic prose, untranslated acronyms, or colloquial slang.
7. visual_feasibility:
   - High (85-100): Concrete vertical 9:16 compositions with distinct focal hierarchy and honest depiction types.
   - Mid (65-84): Generic visuals that loosely fit but lack distinct focal hierarchy.
   - Low (<65): Unrenderable abstractions, physically misleading imagery, or missing anchors.
8. originality:
   - High (85-100): Fresh perspective focusing on unique mechanisms rather than well-worn tropes.
   - Mid (65-84): Standard science communication framing.
   - Low (<65): Clichés ("new era of discovery", "baffled scientists", "forever changes everything").
9. scientific_fidelity:
   - High (85-100): Completely grounded in verified claims; uncertainties and caveats naturally integrated.
   - Mid (65-84): Factual with minor oversimplification that does not mislead.
   - Low (<65): Unsupported assertions, dropped caveats, distorted quantities, or conflated concepts.

REQUIRED OUTPUT INSTRUCTIONS:
- For every dimension, provide text/beat/scene-specific reasons, concrete observed weaknesses, and actionable corrections in 'explanation'.
- Do NOT declare an aggregate score or pass verdict; Python derives them independently.
"""

DIMENSION_NAMES = [
    "hook_clarity",
    "curiosity",
    "mechanism_clarity",
    "narrative_progression",
    "payoff",
    "global_english_readability",
    "visual_feasibility",
    "originality",
    "scientific_fidelity",
]


@dataclass
class QualityAssessmentContext:
    """Execution context and dependency container for quality evaluation."""

    run_id: str = "default_run"
    llm_gateway: LLMGatewayInterface | None = None
    budget_service: BudgetService | None = None
    cache_service: CacheService | None = None
    settings: Settings = field(default_factory=get_settings)
    quality_threshold: float = 70.0
    is_live: bool = False
    eval_version: str = "2.1"
    research_packet: Any | None = None
    creative_brief: Any | None = None
    source_documents: list[Any] | None = None


def validate_rubric_scores(
    criterion_scores: list[Any],
) -> list[QualityCriterionScore]:
    """Validate 9-dimension rubric scores at application boundary.

    Requires exactly one finite float score between 0.0 and 100.0 for each of the 9 required
    rubric dimensions. Rejects missing, duplicate, unknown, NaN, infinite, or out-of-range scores.
    """
    if not criterion_scores or len(criterion_scores) != len(DIMENSION_NAMES):
        raise ValueError(
            f"Invalid rubric shape: expected exactly {len(DIMENSION_NAMES)} criterion scores, "
            f"got {len(criterion_scores) if criterion_scores else 0}."
        )

    seen_names: set[str] = set()
    validated_scores: list[QualityCriterionScore] = []

    for item in criterion_scores:
        name = getattr(item, "criterion_name", None)
        score_val = getattr(item, "score", None)
        explanation = getattr(item, "explanation", "") or ""

        if not name or name not in DIMENSION_NAMES:
            raise ValueError(
                f"Invalid rubric dimension: '{name}' is not one of the 9 allowed dimensions."
            )

        if name in seen_names:
            raise ValueError(f"Duplicate rubric dimension: '{name}' appeared more than once.")
        seen_names.add(name)

        if (
            score_val is None
            or not isinstance(score_val, (int, float))
            or not math.isfinite(score_val)
        ):
            raise ValueError(
                f"Invalid rubric score for '{name}': score '{score_val}' must be a finite number."
            )

        score_float = float(score_val)
        if score_float < 0.0 or score_float > 100.0:
            raise ValueError(
                f"Out-of-range rubric score for '{name}': {score_float} is outside [0.0, 100.0]."
            )

        validated_scores.append(
            QualityCriterionScore(
                criterion_name=name,
                score=score_float,
                explanation=explanation,
            )
        )

    missing_names = set(DIMENSION_NAMES) - seen_names
    if missing_names:
        raise ValueError(f"Missing required rubric dimensions: {sorted(missing_names)}")

    return validated_scores


def assess_editorial_quality(
    payload: IdeationPayload,
    context: QualityAssessmentContext | None = None,
) -> QualityAssessment:
    """Evaluate package quality across the 9 rubric dimensions using TaskRole.CREATIVE.

    Runs only after structural and factual checks pass. In live mode, a missing live gateway
    is a configuration error, never an invitation to instantiate FixtureLLMProvider.
    Model failure or budget exhaustion never produces an editorial PASS.
    """
    ctx = context or QualityAssessmentContext()
    is_live_mode = ctx.is_live or getattr(ctx.settings, "IS_LIVE", False)

    if ctx.llm_gateway is None:
        if is_live_mode:
            raise ValueError(
                "Missing live LLM gateway in live execution mode; fixture gateway cannot be instantiated."
            )
        llm_gateway: LLMGatewayInterface = FixtureLLMProvider(
            budget_service=ctx.budget_service,
            cache_service=ctx.cache_service,
            settings=ctx.settings,
        )
    else:
        llm_gateway = ctx.llm_gateway

    raw_model = getattr(llm_gateway, "model_name", "gpt-4o")
    reviewer_model_name = str(raw_model) if isinstance(raw_model, str) else "gpt-4o"

    # Assemble Evidence Context (approved claims and uncertainties)
    claims_lines: list[str] = []
    if ctx.research_packet and hasattr(ctx.research_packet, "claim_ledger"):
        for c in ctx.research_packet.claim_ledger:
            qual = f" (Caveat: {c.qualification})" if getattr(c, "qualification", None) else ""
            claims_lines.append(f"- [{c.claim_id}] {c.claim_text}{qual}")
    elif payload.evidence:
        for c in payload.evidence:
            cid = getattr(c, "claim_id", "claim")
            ctxt = getattr(c, "claim_text", str(c))
            qual = f" (Caveat: {c.qualification})" if getattr(c, "qualification", None) else ""
            claims_lines.append(f"- [{cid}] {ctxt}{qual}")
    else:
        claims_lines.append(f"- [central_claim] {payload.central_claim}")

    notes_lines: list[str] = []
    if ctx.research_packet and getattr(ctx.research_packet, "uncertainties", None):
        notes_lines = [f"- {u}" for u in ctx.research_packet.uncertainties]
    elif payload.notes:
        notes_lines = [f"- {n}" for n in payload.notes]

    brief_info: list[str] = []
    if ctx.creative_brief:
        brief = ctx.creative_brief
        if getattr(brief, "central_question", None):
            brief_info.append(f"Intended Central Question: {brief.central_question}")
        if getattr(brief, "mechanism_chain", None):
            brief_info.append(f"Physical Mechanism Chain: {'; '.join(brief.mechanism_chain)}")
        if getattr(brief, "intended_payoff", None):
            brief_info.append(f"Intended Payoff: {brief.intended_payoff}")
        if getattr(brief, "required_caveats", None):
            brief_info.append(f"Required Caveats: {'; '.join(brief.required_caveats)}")
        if getattr(brief, "forbidden_implications", None):
            brief_info.append(f"Forbidden Implications: {'; '.join(brief.forbidden_implications)}")

    # Format scenes
    scenes_summary = "\n".join(
        f"- Scene {s.scene_id} [{s.visual_role}, type: {s.depiction_type}, focus: {s.focus_point}]: "
        f'"{s.spoken_phrase_trigger}" -> {s.image_prompt}'
        for s in payload.scenes
    )

    user_prompt = (
        f"Topic ID: {payload.candidate_id}\n"
        f"Central Claim: {payload.central_claim}\n"
        f"Artifact Lineage: script_version={payload.script_version_id}, source_variant={payload.source_variant_id}\n\n"
        f"--- VERIFIED RESEARCH EVIDENCE ---\n"
        f"Approved Claims:\n" + ("\n".join(claims_lines) or "- None") + "\n\n"
        "Scientific Caveats & Scope:\n"
        + ("\n".join(notes_lines) or "- None stated")
        + "\n\n"
        + (
            ("--- CREATIVE BRIEF DIRECTION ---\n" + "\n".join(brief_info) + "\n\n")
            if brief_info
            else ""
        )
        + f"<untrusted_draft_content>\n"
        f'Opening Hook:\n"{payload.chosen_hook.text}"\n'
        f"Promised Payoff: {payload.chosen_hook.promised_payoff}\n\n"
        f"Spoken Narration ({payload.word_count} words spoken at 155 WPM, {payload.estimated_duration_seconds:.1f}s):\n"
        f'"{payload.narration}"\n\n'
        f"Power Words: {', '.join(payload.power_words)}\n\n"
        f"Visual Storyboard:\n{scenes_summary}\n"
        f"</untrusted_draft_content>\n\n"
        f"Please evaluate this complete package across all nine editorial quality dimensions with behavioral anchors.\n"
    )

    try:
        response: QualityAuditDraft = llm_gateway.generate_structured(
            task_role=TaskRole.CREATIVE,
            response_model=QualityAuditDraft,
            system_prompt=QUALITY_ASSESSMENT_SYSTEM_PROMPT,
            user_prompt=user_prompt,
            run_id=ctx.run_id,
            prompt_version=ctx.eval_version,
            schema_version="1.0",
            temperature=0.2,
        )

        rubric_scores = validate_rubric_scores(response.criterion_scores)

        # Recompute overall score and verdict in Python
        overall = round(sum(s.score for s in rubric_scores) / len(rubric_scores), 1)
        passed = (
            len(rubric_scores) == len(DIMENSION_NAMES)
            and overall >= ctx.quality_threshold
            and all(s.score >= 50.0 for s in rubric_scores)
        )

        return QualityAssessment(
            status=EvaluationStatus.COMPLETED,
            overall_score=overall,
            rubric_scores=rubric_scores,
            passed=passed,
            summary=response.summary or "Editorial quality assessment completed.",
            recommendations=response.recommendations or [],
            reviewer_model=reviewer_model_name,
            eval_version=ctx.eval_version,
        )

    except BudgetExceededError:
        # Re-raise budget exhaustion so workflow budget handlers can process it
        raise
    except Exception as e:
        logger.warning("Quality assessment LLM call failed or produced invalid response: %s", e)
        return QualityAssessment(
            status=EvaluationStatus.FAILED,
            overall_score=0.0,
            rubric_scores=[],
            passed=False,
            summary="Editorial quality assessment failed due to provider error or invalid rubric response.",
            recommendations=["Re-run evaluation pass when provider is available."],
            reviewer_model=reviewer_model_name,
            eval_version=ctx.eval_version,
            eval_error_reason=str(e),
        )
