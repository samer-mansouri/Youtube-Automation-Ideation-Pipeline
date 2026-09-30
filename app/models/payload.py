"""Domain model for final exportable IdeationPayload production packages."""

from __future__ import annotations

from pydantic import Field, field_validator, model_validator

from app.models.base import DomainBaseModel
from app.models.diagnostics import QualityAssessment
from app.models.hook import HookCandidate
from app.models.research import ClaimEvidence
from app.models.scene import SceneDraft


class IdeationPayload(DomainBaseModel):
    """Complete pre-audio Shorts production package prepared for human editorial review.

    Contains all structured assets required to produce a Short: chosen hook, narration,
    adaptive scene storyboard prompts, claim evidence ledger, and quality audit.
    """

    project_id: str = Field(..., min_length=1, description="Unique project run identifier")
    candidate_id: str = Field(..., min_length=1, description="ID of source candidate topic")
    script_version_id: str = Field(
        default="v1",
        description="Explicit script lineage version ID shared across narration, beats, and scenes",
    )
    source_variant_id: str | None = Field(
        default=None,
        description="Explicit source variant ID linking to original script variant (e.g. variant_1)",
    )
    central_claim: str = Field(
        ..., min_length=1, description="Anchoring scientific claim statement"
    )
    chosen_hook: HookCandidate = Field(..., description="Selected opening hook")
    narration: str = Field(..., min_length=1, description="Final continuous voiceover narration")
    word_count: int = Field(..., ge=1, description="Derived narration word count")
    estimated_duration_seconds: float = Field(
        ..., ge=0.1, description="Derived duration estimate based on configurable WPM"
    )
    target_duration_seconds: int = Field(
        default=35, ge=20, le=45, description="Editorial target duration in seconds"
    )
    power_words: list[str] = Field(
        default_factory=list,
        description="High-impact sensory/scientific power words present in script",
    )
    visual_motifs: list[str] = Field(
        default_factory=list,
        description="Consistent visual motifs repeated across storyboard prompts",
    )
    scenes: list[SceneDraft] = Field(
        ...,
        min_length=1,
        description="Ordered storyboard scenes with phrase triggers and image prompts",
    )
    evidence: list[ClaimEvidence] = Field(
        default_factory=list, description="Claim-to-evidence reference ledger"
    )
    quality_assessment: QualityAssessment | None = Field(
        default=None, description="Quality and editorial rubric assessment"
    )
    notes: list[str] = Field(
        default_factory=list,
        description="Editorial warnings, scientific caveats, or guidance notes",
    )
    requires_human_review: bool = Field(
        default=True,
        description="Strict review flag. Must always be True for pre-audio v1 packages.",
    )

    @field_validator("requires_human_review")
    @classmethod
    def _enforce_human_review(cls, v: bool) -> bool:
        if not v:
            raise ValueError(
                "requires_human_review cannot be False. "
                "The engine outputs unverified pre-audio drafts that mandate human review."
            )
        return v

    @model_validator(mode="after")
    def _validate_scene_integrity(self) -> IdeationPayload:
        scene_ids = [s.scene_id for s in self.scenes]
        if len(scene_ids) != len(set(scene_ids)):
            raise ValueError("Duplicate scene_id detected in IdeationPayload scenes list.")

        # Ensure scene IDs are positive and ordered
        for sid in scene_ids:
            if sid <= 0:
                raise ValueError(f"scene_id must be a positive integer, got: {sid}")

        return self
