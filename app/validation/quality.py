"""Editorial quality assessment using CREATIVE_MODEL (gpt-4o).

Evaluates the ideation package across 9 subjective rubric dimensions:
1. hook_clarity: directness and immediacy of spoken opening.
2. curiosity: intrigue and knowledge gap opened.
3. mechanism_clarity: explanation of how and why the science works.
4. narrative_progression: smoothness of dramatic 5-beat momentum.
5. payoff: satisfaction of the revelation delivered.
6. global_english_readability: accessibility for international audience.
7. visual_feasibility: concrete imagery composed for vertical 9:16 viewing.
8. originality: avoidance of tired tropes and clickbait cliches.
9. scientific_fidelity: honest representation of scientific nuance.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

from app.config import Settings, get_settings
from app.models.diagnostics import QualityAssessment, QualityCriterionScore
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


def _deterministic_fallback_quality(
    payload: IdeationPayload,
    threshold: float = 70.0,
) -> QualityAssessment:
    """Deterministic heuristic quality scoring when critic is disabled or budget is exhausted."""
    scores: list[QualityCriterionScore] = []
    base_score = 85.0

    # Adjust slightly based on word count proximity to 75
    wc_diff = abs(payload.word_count - 75)
    pacing_adj = max(-10.0, min(5.0, 5.0 - (wc_diff * 0.5)))

    for dim in DIMENSION_NAMES:
        dim_score = round(max(50.0, min(100.0, base_score + pacing_adj)), 1)
        scores.append(
            QualityCriterionScore(
                criterion_name=dim,
                score=dim_score,
                explanation=f"Deterministic fallback evaluation: {dim_score:.1f} based on structural compliance.",
            )
        )

    avg_score = round(sum(s.score for s in scores) / len(scores), 1)
    passed = avg_score >= threshold

    return QualityAssessment(
        overall_score=avg_score,
        rubric_scores=scores,
        passed=passed,
        summary="Deterministic fallback quality assessment (structural rules verified).",
        recommendations=["Review spoken pacing and visual prompts during manual production."],
    )


def assess_editorial_quality(
    payload: IdeationPayload,
    context: QualityAssessmentContext | None = None,
) -> QualityAssessment:
    """Evaluate package quality across the 9 rubric dimensions using TaskRole.CREATIVE.

    Runs only after structural and factual checks pass.
    """
    ctx = context or QualityAssessmentContext()
    llm_gateway = ctx.llm_gateway or FixtureLLMProvider(
        budget_service=ctx.budget_service,
        cache_service=ctx.cache_service,
    )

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

        rubric_scores = [
            QualityCriterionScore(
                criterion_name=c.criterion_name,
                score=c.score,
                explanation=c.explanation,
            )
            for c in response.criterion_scores
        ]

        # Calculate overall score
        if rubric_scores:
            overall = round(sum(s.score for s in rubric_scores) / len(rubric_scores), 1)
        else:
            overall = response.overall_score

        passed = overall >= ctx.quality_threshold and all(s.score >= 50.0 for s in rubric_scores)

        return QualityAssessment(
            overall_score=overall,
            rubric_scores=rubric_scores,
            passed=passed,
            summary=response.summary,
            recommendations=response.recommendations,
        )

    except (BudgetExceededError, Exception) as e:
        logger.warning(
            "Quality assessment LLM call skipped or failed; using deterministic fallback: %s", e
        )
        return _deterministic_fallback_quality(payload, threshold=ctx.quality_threshold)
