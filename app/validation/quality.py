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

QUALITY_ASSESSMENT_SYSTEM_PROMPT = """You are an elite executive producer and editorial director for cinematic science YouTube Shorts.

Your task is to evaluate the complete ideation package across nine quality dimensions (score 0.0 to 100.0 each):
1. hook_clarity: directness and simplicity of spoken phrasing in global English.
2. curiosity: psychological intrigue and wonder evoked.
3. mechanism_clarity: clear explanation of physical principles without jargon.
4. narrative_progression: momentum and smooth transitions through the 5 beats.
5. payoff: fulfillment of the revelation promised to the audience.
6. global_english_readability: accessible worldwide without colloquial barriers.
7. visual_feasibility: concrete, photorealistic scenes composed for vertical 9:16 framing.
8. originality: fresh conceptual perspective avoiding tired tropes.
9. scientific_fidelity: strict adherence to verified facts and preserved caveats.

Compute overall_score as the balanced average. Set passed = true if overall_score >= 70.0 and no dimension is below 50.0.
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

    # Format user prompt
    scenes_summary = "\n".join(
        f'- Scene {s.scene_id} [{s.visual_role}, focus: {s.focus_point}]: "{s.spoken_phrase_trigger}" -> {s.image_prompt}'
        for s in payload.scenes
    )

    user_prompt = (
        f"Topic ID: {payload.candidate_id}\n"
        f"Central Claim: {payload.central_claim}\n\n"
        f'Opening Hook:\n"{payload.chosen_hook.text}"\n'
        f"Promised Payoff: {payload.chosen_hook.promised_payoff}\n\n"
        f"Spoken Narration ({payload.word_count} words, {payload.estimated_duration_seconds:.1f}s):\n"
        f'"{payload.narration}"\n\n'
        f"Power Words: {', '.join(payload.power_words)}\n\n"
        f"Visual Storyboard:\n{scenes_summary}\n\n"
        f"Please evaluate this complete package across all nine editorial quality dimensions.\n"
    )

    try:
        response: QualityAuditDraft = llm_gateway.generate_structured(
            task_role=TaskRole.CREATIVE,
            response_model=QualityAuditDraft,
            system_prompt=QUALITY_ASSESSMENT_SYSTEM_PROMPT,
            user_prompt=user_prompt,
            run_id=ctx.run_id,
            prompt_version="1.0",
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
            eval_version="1.0",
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
            eval_version="1.0",
            eval_error_reason=str(e),
        )
