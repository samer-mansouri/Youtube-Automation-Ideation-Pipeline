"""Domain models for opening hooks and rubric evaluation."""

from __future__ import annotations

from enum import StrEnum

from pydantic import Field

from app.models.base import DomainBaseModel


class HookArchetype(StrEnum):
    """Editorial narrative archetype for the opening 3-second hook."""

    CONTRADICTION = "contradiction"
    SCALE_SHOCK = "scale_shock"
    FORBIDDEN_TECH = "forbidden_tech"
    EXISTENTIAL_WONDER = "existential_wonder"
    EXTREME_CHALLENGE = "extreme_challenge"


class RubricScores(DomainBaseModel):
    """Rubric evaluation scores (0-100) assessing hook strength and integrity."""

    curiosity_gap: float = Field(
        ..., ge=0.0, le=100.0, description="Strength of intrigue/knowledge gap"
    )
    payoff_strength: float = Field(
        ..., ge=0.0, le=100.0, description="Clarity and impact of promised revelation"
    )
    scientific_accuracy: float = Field(
        ..., ge=0.0, le=100.0, description="Truthfulness without sensational exaggeration"
    )
    visual_intrigue: float = Field(
        ..., ge=0.0, le=100.0, description="Immediate visual imagery potential"
    )
    composite_score: float = Field(
        ..., ge=0.0, le=100.0, description="Overall weighted ranking score"
    )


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
    rubric_scores: RubricScores | None = Field(
        default=None, description="Detailed rubric evaluation"
    )
    score_explanation: str | None = Field(
        default=None, description="Editorial explanation for rubric marks"
    )
