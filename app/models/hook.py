"""Domain models for opening hooks and rubric evaluation."""

from __future__ import annotations

from enum import StrEnum
from typing import Any, Literal

from pydantic import Field, model_validator

from app.models.base import DomainBaseModel


class HookArchetype(StrEnum):
    """Editorial narrative archetype for the opening 3-second hook."""

    # Primary archetypes (Prompt 12)
    HOSTILE_ENVIRONMENT = "hostile_environment"
    INVERSE_REALITY = "inverse_reality"
    SCALE_SHOCK = "scale_shock"
    ENGINEERING_AGAINST_NATURE = "engineering_against_nature"
    HIDDEN_THREAT = "hidden_threat"
    FUTURE_THRESHOLD = "future_threshold"
    CALM_TO_TENSION_CONTRAST = "calm_to_tension_contrast"

    # Preserved backward-compatibility aliases
    CONTRADICTION = "contradiction"
    FORBIDDEN_TECH = "forbidden_tech"
    EXISTENTIAL_WONDER = "existential_wonder"
    EXTREME_CHALLENGE = "extreme_challenge"


HOOK_ARCHETYPE_DESCRIPTIONS: dict[HookArchetype, str] = {
    HookArchetype.HOSTILE_ENVIRONMENT: "A machine or organism against extreme conditions.",
    HookArchetype.INVERSE_REALITY: "A supported fact that reverses a familiar expectation.",
    HookArchetype.SCALE_SHOCK: "An intelligible, source-supported scale comparison.",
    HookArchetype.ENGINEERING_AGAINST_NATURE: "A specific physical obstacle and attempted solution.",
    HookArchetype.HIDDEN_THREAT: "A real, proportionate hazard, not invented panic.",
    HookArchetype.FUTURE_THRESHOLD: "A clearly qualified prototype/proposal and what it could enable.",
    HookArchetype.CALM_TO_TENSION_CONTRAST: "A truthful contrast that leads into explanation.",
}


class RubricScores(DomainBaseModel):
    """Rubric evaluation scores (0-100) assessing hook strength and integrity."""

    immediate_clarity: float = Field(
        default=0.0, ge=0.0, le=100.0, description="Clarity and directness of spoken hook"
    )
    curiosity_gap: float = Field(
        ..., ge=0.0, le=100.0, description="Strength of intrigue/knowledge gap"
    )
    visual_strength: float = Field(
        default=0.0, ge=0.0, le=100.0, description="Immediate visual imagery potential"
    )
    factual_faithfulness: float = Field(
        default=0.0, ge=0.0, le=100.0, description="Truthfulness and alignment with sources"
    )
    achievable_payoff: float = Field(
        default=0.0,
        ge=0.0,
        le=100.0,
        description="Whether promised payoff can be fulfilled by research",
    )
    originality: float = Field(
        default=0.0, ge=0.0, le=100.0, description="Novelty and avoidance of cliches"
    )
    composite_score: float = Field(
        ..., ge=0.0, le=100.0, description="Overall weighted ranking score"
    )

    # Backward compatibility fields
    payoff_strength: float | None = Field(default=None, ge=0.0, le=100.0)
    scientific_accuracy: float | None = Field(default=None, ge=0.0, le=100.0)
    visual_intrigue: float | None = Field(default=None, ge=0.0, le=100.0)

    @model_validator(mode="before")
    @classmethod
    def _map_legacy_fields(cls, data: Any) -> Any:
        if isinstance(data, dict):
            if "payoff_strength" in data and "achievable_payoff" not in data:
                data["achievable_payoff"] = data["payoff_strength"]
            if "scientific_accuracy" in data and "factual_faithfulness" not in data:
                data["factual_faithfulness"] = data["scientific_accuracy"]
            if "visual_intrigue" in data and "visual_strength" not in data:
                data["visual_strength"] = data["visual_intrigue"]
            if "composite_score" not in data and "curiosity_gap" in data:
                # Calculate composite score from components if missing
                faith = data.get("factual_faithfulness", data.get("scientific_accuracy", 80.0))
                curiosity = data.get("curiosity_gap", 80.0)
                clarity = data.get("immediate_clarity", 80.0)
                vis = data.get("visual_strength", data.get("visual_intrigue", 80.0))
                payoff = data.get("achievable_payoff", data.get("payoff_strength", 80.0))
                orig = data.get("originality", 80.0)
                data["composite_score"] = round(
                    0.25 * faith
                    + 0.20 * curiosity
                    + 0.15 * clarity
                    + 0.15 * vis
                    + 0.15 * payoff
                    + 0.10 * orig,
                    1,
                )
        return data


class HookCandidate(DomainBaseModel):
    """A generated candidate opening hook with editorial rationale and claim grounding."""

    id: str = Field(..., min_length=1, description="Hook identifier, e.g. hook_1")
    text: str = Field(
        ..., min_length=1, description="Spoken hook text (first 3-5 seconds of narration)"
    )
    archetype: HookArchetype = Field(..., description="Narrative hook archetype")
    curiosity_gap: str = Field(
        ..., min_length=1, description="Specific psychological question or paradox raised"
    )
    promised_payoff: str = Field(
        ..., min_length=1, description="Concrete resolution or insight promised by the hook"
    )
    opening_visual_concept: str = Field(
        ..., min_length=1, description="Recommended opening visual beat"
    )
    claim_references: list[str] = Field(
        default_factory=list, description="IDs of claims directly supporting this hook statement"
    )
    qualification: str | None = Field(
        default=None,
        description="Any qualification that must survive into narration (e.g. prototype/simulation)",
    )
    rubric_scores: RubricScores | None = Field(
        default=None, description="Detailed rubric evaluation"
    )
    score_explanation: str | None = Field(
        default=None, description="Editorial explanation for rubric marks"
    )
    mandatory_qualifiers: list[str] = Field(
        default_factory=list,
        description="Mandatory scientific qualifiers that must survive into narration (Prompt 06)",
    )
    required_caveats: list[str] = Field(
        default_factory=list,
        description="Caveats and scope limits linked to the claims in this hook",
    )
    claim_caveat_mapping: dict[str, list[str]] = Field(
        default_factory=dict,
        description="Explicit mapping from referenced claim IDs to their required caveats/qualifiers",
    )
    word_count: int | None = Field(
        default=None,
        description="Derived word count computed in Python",
    )


class HookDecisionReport(DomainBaseModel):
    """Structured report on hook generation, filtering, evaluation, and selection."""

    candidate_id: str = Field(..., description="ID of the candidate topic")
    status: Literal["success", "needs_review", "failed"] = Field(
        ..., description="Overall outcome of hook generation and selection"
    )
    chosen_hook_id: str | None = Field(
        default=None, description="ID of selected hook if successful"
    )
    selection_reason: str | None = Field(
        default=None, description="Rationale for why the winning hook was chosen"
    )
    options: list[HookCandidate] = Field(
        default_factory=list, description="All generated hook candidates with scores and reasons"
    )
    rejection_reasons: dict[str, list[str]] = Field(
        default_factory=dict, description="Reasons why specific options were rejected or penalized"
    )
    critic_status: Literal["evaluated", "disabled", "fallback", "skipped"] = Field(
        default="evaluated", description="Status of the creative critic LLM pass"
    )
    prompt_version: str = Field(default="1.0", description="Version of hook prompt used")
    model_name: str = Field(default="", description="Effective LLM model used for generation")
    task_role: str = Field(default="creative", description="Task role used for generation")
    attempts_made: int = Field(default=1, description="Number of generation/correction attempts")
    usage_summary: dict[str, Any] = Field(
        default_factory=dict, description="Token and cost usage summary for this run"
    )


class HookGenerationResult(DomainBaseModel):
    """Result of generate_hooks containing options, chosen hook, and full decision report."""

    options: list[HookCandidate] = Field(
        ..., description="All generated hook candidates with scores and reasons"
    )
    chosen_hook: HookCandidate | None = Field(
        default=None, description="Selected best hook, or None if review required"
    )
    decision_report: HookDecisionReport = Field(
        ..., description="Complete audit report on decisions and scores"
    )
