"""Domain models for script beats, narrative structure, and script variants."""

from __future__ import annotations

from enum import StrEnum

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


class ScriptVariant(DomainBaseModel):
    """A complete script variant composed of ordered narrative beats."""

    id: str = Field(..., min_length=1, description="Variant identifier, e.g. variant_1")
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
    ) -> ScriptVariant:
        """Construct a ScriptVariant, deriving continuous text and timing metrics in Python."""
        if not beats:
            raise ValueError("ScriptVariant must contain at least one ScriptBeat.")

        continuous = " ".join(b.exact_narration.strip() for b in beats if b.exact_narration.strip())
        wc = count_words(continuous)
        duration = calculate_estimated_duration(wc, target_wpm)

        return cls(
            id=variant_id,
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
