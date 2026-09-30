"""Domain models for scene storyboard drafts, visual roles, and prompt generation."""

from __future__ import annotations

import re
from enum import StrEnum

from pydantic import Field, model_validator

from app.models.base import DomainBaseModel
from app.text import reanchor_phrase_trigger


class VisualRole(StrEnum):
    """Semantic function of the visual scene in the Shorts presentation."""

    ESTABLISHING = "establishing"
    DETAIL = "detail"
    SCALE_COMPARISON = "scale_comparison"
    ACTION_MECHANISM = "action_mechanism"
    CINEMATIC_PAYOFF = "cinematic_payoff"
    OUTRO = "outro"


class FocusPoint(StrEnum):
    """Compositional eye-level focus quadrant in the vertical (9:16) frame."""

    TOP = "top"
    CENTER = "center"
    BOTTOM = "bottom"


class DepictionType(StrEnum):
    """Honest scientific representation category to prevent speculative misinformation."""

    CONCEPTUAL_VISUALIZATION = "conceptual_visualization"
    TECHNICAL_DIAGRAM = "technical_diagram"
    SIMULATION_RECONSTRUCTION = "simulation_reconstruction"
    SPECULATIVE_FUTURE = "speculative_future"
    OPERATIONAL_HARDWARE = "operational_hardware"
    OBSERVED_REFERENCE = "observed_reference"


def resolve_canonical_negative_prompt(
    depiction_type: DepictionType | str,
    custom_negative_prompt: str | None = None,
) -> str:
    """Resolve a canonical negative prompt based on depiction type and custom exclusions.

    - Technical diagrams (DepictionType.TECHNICAL_DIAGRAM) must NOT blanket-ban 2D illustration.
      They ban photorealistic render, fake 3D clutter, distorted anatomy, text/watermarks.
    - Photorealistic/cinematic scenes ban distorted anatomy, cartoonish, 2D illustration, text/watermarks.
    """
    dt_val = (
        depiction_type.value
        if isinstance(depiction_type, DepictionType)
        else str(depiction_type).lower().strip()
    )

    if custom_negative_prompt and custom_negative_prompt.strip():
        if dt_val == DepictionType.TECHNICAL_DIAGRAM.value:
            cleaned = re.sub(
                r"\b2d\s+illustration\b", "", custom_negative_prompt, flags=re.IGNORECASE
            )
            cleaned = re.sub(r",\s*,", ", ", cleaned).strip(" ,")
            return (
                cleaned
                or "text, watermark, labels, blur, photorealistic render, fake 3D clutter, distorted anatomy"
            )
        return custom_negative_prompt.strip()

    if dt_val == DepictionType.TECHNICAL_DIAGRAM.value:
        return "text, watermark, labels, blur, photorealistic render, fake 3D clutter, distorted anatomy"
    return "text, watermark, labels, blur, distorted anatomy, cartoonish, 2D illustration"


class SceneDraft(DomainBaseModel):
    """A semantic visual beat triggered at an exact phrase offset in narration."""

    scene_id: int = Field(..., gt=0, description="Positive 1-based sequential scene number")
    script_version_id: str = Field(
        default="v1", description="Script version identifier anchoring this visual scene"
    )
    source_variant_id: str | None = Field(
        default=None, description="Explicit source variant ID anchoring this scene"
    )
    spoken_phrase_trigger: str = Field(
        ...,
        min_length=1,
        description="Exact contiguous narration slice triggering this visual change",
    )
    token_start_offset: int = Field(
        ..., ge=0, description="Derived start token index in continuous script"
    )
    token_end_offset: int = Field(
        ..., ge=0, description="Derived end token index in continuous script"
    )
    char_start_offset: int = Field(
        ..., ge=0, description="Derived 0-based character start index in narration"
    )
    char_end_offset: int = Field(
        ..., ge=0, description="Derived 0-based character end index in narration"
    )
    visual_role: VisualRole = Field(
        ..., description="Role of this visual cut in the Short's pacing"
    )
    focus_point: FocusPoint = Field(
        ..., description="Subject focal zone in frame (top, center, bottom)"
    )
    image_prompt: str = Field(
        ..., min_length=1, description="Cinematic text prompt for external image generator"
    )
    negative_prompt: str | None = Field(
        default=None, description="Negative visual exclusions (avoid cliches)"
    )
    suggested_camera_motion: str | None = Field(
        default=None,
        description="Suggested camera motion (slow zoom-in, upward tilt, tracking shot)",
    )
    motif_ids: list[str] = Field(
        default_factory=list,
        description="IDs of visual recurring motifs maintained for visual continuity",
    )
    claim_references: list[str] = Field(
        default_factory=list, description="IDs of claims grounding the facts depicted in this scene"
    )
    depiction_type: DepictionType = Field(
        ..., description="Scientific depiction honesty classification"
    )
    scientific_cautions: list[str] = Field(
        default_factory=list, description="Mandatory constraints to avoid misleading visuals"
    )
    is_reused: bool = Field(
        default=False, description="Whether this scene reuses an earlier image with crop/zoom"
    )
    reused_from_scene_id: int | None = Field(
        default=None, description="The 1-based scene_id being reused if is_reused is True"
    )
    manual_overlay_notes: str | None = Field(
        default=None, description="Notes for manual labels, diagrams, or overlay graphics"
    )

    @classmethod
    def from_narration_trigger(
        cls,
        scene_id: int,
        narration: str,
        trigger: str,
        visual_role: VisualRole,
        focus_point: FocusPoint,
        image_prompt: str,
        depiction_type: DepictionType,
        negative_prompt: str | None = None,
        suggested_camera_motion: str | None = None,
        motif_ids: list[str] | None = None,
        claim_references: list[str] | None = None,
        scientific_cautions: list[str] | None = None,
        is_reused: bool = False,
        reused_from_scene_id: int | None = None,
        manual_overlay_notes: str | None = None,
    ) -> SceneDraft:
        """Create SceneDraft by resolving trigger against narration in Python to compute exact offsets."""
        matched_slice, t_start, t_end, c_start, c_end = reanchor_phrase_trigger(narration, trigger)
        return cls(
            scene_id=scene_id,
            spoken_phrase_trigger=matched_slice,
            token_start_offset=t_start,
            token_end_offset=t_end,
            char_start_offset=c_start,
            char_end_offset=c_end,
            visual_role=visual_role,
            focus_point=focus_point,
            image_prompt=image_prompt,
            negative_prompt=negative_prompt,
            suggested_camera_motion=suggested_camera_motion,
            motif_ids=motif_ids or [],
            claim_references=claim_references or [],
            depiction_type=depiction_type,
            scientific_cautions=scientific_cautions or [],
            is_reused=is_reused,
            reused_from_scene_id=reused_from_scene_id,
            manual_overlay_notes=manual_overlay_notes,
        )

    @model_validator(mode="after")
    def _validate_scene_draft(self) -> SceneDraft:
        if self.token_start_offset > self.token_end_offset:
            raise ValueError(
                f"token_start_offset ({self.token_start_offset}) cannot exceed "
                f"token_end_offset ({self.token_end_offset})."
            )
        if self.char_start_offset >= self.char_end_offset:
            raise ValueError(
                f"char_start_offset ({self.char_start_offset}) must be strictly less than "
                f"char_end_offset ({self.char_end_offset})."
            )
        if not self.negative_prompt or not self.negative_prompt.strip():
            object.__setattr__(
                self,
                "negative_prompt",
                resolve_canonical_negative_prompt(self.depiction_type, self.negative_prompt),
            )
        elif (
            self.depiction_type == DepictionType.TECHNICAL_DIAGRAM
            and "2d illustration" in self.negative_prompt.lower()
        ):
            object.__setattr__(
                self,
                "negative_prompt",
                resolve_canonical_negative_prompt(self.depiction_type, self.negative_prompt),
            )
        return self


class VisualStyleGuide(DomainBaseModel):
    """Compact visual style guide ensuring aesthetic and scientific continuity across scenes."""

    subject_design: str = Field(
        ...,
        min_length=1,
        description="Consistent visual design of main recurring subject or machine",
    )
    materials: str = Field(
        ..., min_length=1, description="Surface materials, textures, and physical finishes"
    )
    environment: str = Field(
        ...,
        min_length=1,
        description="Cosmic or planetary environment aesthetic and atmospheric qualities",
    )
    lighting: str = Field(
        ..., min_length=1, description="Key light source, contrast, exposure, and color temperature"
    )
    color_language: str = Field(
        ..., min_length=1, description="Controlled color palette and thematic color coding"
    )
    scale_cues: str = Field(
        ...,
        min_length=1,
        description="Visual references used to anchor intelligible physical scale",
    )


class StoryboardResult(DomainBaseModel):
    """Container for the generated storyboard scenes, visual style guide, and trigger metrics."""

    scenes: list[SceneDraft] = Field(
        ..., min_length=1, description="Ordered scenes partitioning the narration"
    )
    style_guide: VisualStyleGuide = Field(
        ..., description="Visual style guide anchoring generation"
    )
    scene_count: int = Field(..., ge=1, description="Total number of generated visual scenes")
    unique_asset_count: int = Field(
        default=0,
        ge=0,
        description="Total number of unique visual assets (excluding reused crop/zooms)",
    )
    narration: str = Field(
        ..., min_length=1, description="Full script narration anchored by scenes"
    )

    @model_validator(mode="after")
    def _compute_asset_counts(self) -> StoryboardResult:
        if self.scenes:
            actual_unique = sum(1 for s in self.scenes if not s.is_reused)
            if self.unique_asset_count == 0 or self.unique_asset_count != actual_unique:
                object.__setattr__(self, "unique_asset_count", actual_unique)
            if self.scene_count != len(self.scenes):
                object.__setattr__(self, "scene_count", len(self.scenes))
        return self
