"""Domain models for script beats, narrative structure, and script variants."""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from pydantic import Field, model_validator

from app.models.base import DomainBaseModel
from app.text import calculate_estimated_duration, count_words


class NarrativeRole(StrEnum):
    """Dramatic progression role for a single script beat."""

    HOOK = "hook"
    SETUP = "setup"
    ESCALATION = "escalation"
    PAYOFF = "payoff"
    RESOLUTION = "resolution"


class ScriptBeat(DomainBaseModel):
    """An individual narrative beat with spoken text and evidentiary claim links."""

    beat_id: str = Field(..., min_length=1, description="Beat identifier, e.g. beat_1")
    narrative_role: NarrativeRole = Field(..., description="Role in narrative progression")
    exact_narration: str = Field(
        ..., min_length=1, description="Spoken dialogue or voiceover for this beat"
    )
    claim_references: list[str] = Field(
        default_factory=list, description="IDs of claims grounding the facts in this beat"
    )
    script_version_id: str = Field(default="v1", description="Explicit script lineage version ID")


class ScriptVariant(DomainBaseModel):
    """A complete script variant composed of ordered narrative beats."""

    id: str = Field(..., min_length=1, description="Variant identifier, e.g. variant_1")
    script_version_id: str = Field(
        default="v1", description="Explicit script lineage version ID shared across artifacts"
    )
    narrative_angle: str = Field(
        ..., min_length=1, description="Conceptual storytelling angle or perspective"
    )
    selected_hook_id: str = Field(..., min_length=1, description="ID of the hook used in beat 1")
    beats: list[ScriptBeat] = Field(
        ..., min_length=1, description="Ordered narrative beats from hook to payoff"
    )
    full_script_continuous: str = Field(
        ...,
        min_length=1,
        description="Continuous narration derived in Python by joining beat texts with spaces",
    )
    word_count: int = Field(
        ..., ge=1, description="Derived word/token count of the continuous narration"
    )
    estimated_duration_seconds: float = Field(
        ..., ge=0.1, description="Derived duration estimate: word_count / target_wpm * 60"
    )

    @classmethod
    def from_beats(
        cls,
        variant_id: str,
        narrative_angle: str,
        selected_hook_id: str,
        beats: list[ScriptBeat],
        target_wpm: int = 155,
        script_version_id: str | None = None,
    ) -> ScriptVariant:
        """Construct a ScriptVariant, deriving continuous text and timing metrics in Python."""
        if not beats:
            raise ValueError("ScriptVariant must contain at least one ScriptBeat.")

        continuous = " ".join(b.exact_narration.strip() for b in beats if b.exact_narration.strip())
        wc = count_words(continuous)
        duration = calculate_estimated_duration(wc, target_wpm)
        version_id = script_version_id or variant_id

        # Propagate script_version_id down to beats
        for b in beats:
            b.script_version_id = version_id

        return cls(
            id=variant_id,
            script_version_id=version_id,
            narrative_angle=narrative_angle,
            selected_hook_id=selected_hook_id,
            beats=beats,
            full_script_continuous=continuous,
            word_count=wc,
            estimated_duration_seconds=duration,
        )

    @model_validator(mode="after")
    def _validate_continuous_text(self) -> ScriptVariant:
        if not self.beats:
            raise ValueError("ScriptVariant beats list cannot be empty.")
        derived = " ".join(
            b.exact_narration.strip() for b in self.beats if b.exact_narration.strip()
        )
        if not derived:
            raise ValueError("Continuous narration from beats cannot be empty.")
        return self


class CreativeBrief(DomainBaseModel):
    """Structured creative brief anchoring script and storyboard generation."""

    candidate_id: str = Field(..., min_length=1, description="Candidate topic ID")
    topic_title: str = Field(..., min_length=1, description="Working topic title")
    topic_summary: str = Field(
        ..., min_length=1, description="Topic overview and core significance"
    )
    selected_hook_id: str = Field(..., min_length=1, description="ID of winning opening hook")
    selected_hook_text: str = Field(
        ..., min_length=1, description="Verbatim dialogue of winning hook"
    )
    promised_payoff: str = Field(..., min_length=1, description="Payoff promised to the audience")
    supported_claims: list[dict[str, Any]] = Field(
        default_factory=list, description="Verified claims supporting narration"
    )
    uncertainties: list[str] = Field(
        default_factory=list, description="Scientific uncertainties and caveats"
    )
    visual_facts: list[str] = Field(
        default_factory=list, description="Confirmed visual elements and concrete mechanics"
    )
    audience: str = Field(default="global English", description="Target audience language/tone")
    target_duration_seconds: int = Field(
        default=35, ge=20, le=45, description="Target duration in seconds"
    )
    target_wpm: int = Field(default=155, gt=0, description="Target narration speaking rate")
    preferred_word_bounds: tuple[int, int] = Field(
        default=(65, 90), description="Preferred word count range (style preference)"
    )
    allowed_duration_bounds: tuple[int, int] = Field(
        default=(20, 45), description="Hard allowed duration bounds in seconds"
    )


class ScriptVariantEvaluation(DomainBaseModel):
    """Editorial rubric evaluation of a single script variant."""

    variant_id: str = Field(..., min_length=1, description="Evaluated variant ID")
    narrative_flow_score: float = Field(
        ..., ge=0.0, le=100.0, description="Smoothness of transitions"
    )
    factual_integration_score: float = Field(
        ..., ge=0.0, le=100.0, description="Natural incorporation of claims"
    )
    pacing_score: float = Field(
        ..., ge=0.0, le=100.0, description="Word count and duration suitability"
    )
    payoff_delivery_score: float = Field(
        ..., ge=0.0, le=100.0, description="Fulfillment of promised revelation"
    )
    composite_score: float = Field(
        ..., ge=0.0, le=100.0, description="Weighted editorial quality score"
    )
    critique: str = Field(..., min_length=1, description="Editorial explanation of marks")


class ScriptSelectionResult(DomainBaseModel):
    """Result of script variant generation, evaluation, and selection."""

    creative_brief: CreativeBrief = Field(..., description="Creative brief used for generation")
    variants: list[ScriptVariant] = Field(
        ..., min_length=1, description="Generated script variants"
    )
    chosen_variant: ScriptVariant = Field(
        ..., description="Selected script variant for storyboard generation"
    )
    evaluations: list[ScriptVariantEvaluation] = Field(
        ..., description="Rubric evaluations for all variants"
    )
    selection_reason: str = Field(
        ..., min_length=1, description="Rationale for choosing the winning variant"
    )
