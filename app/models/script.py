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
    source_variant_id: str | None = Field(
        default=None,
        description="Explicit source variant ID linking this beat to its parent variant",
    )


class ScriptVariant(DomainBaseModel):
    """A complete script variant composed of ordered narrative beats."""

    id: str = Field(..., min_length=1, description="Variant identifier, e.g. variant_1")
    script_version_id: str = Field(
        default="v1", description="Explicit script lineage version ID shared across artifacts"
    )
    source_variant_id: str | None = Field(
        default=None,
        description="Explicit parent/source variant ID (e.g. variant_1) linking to final script",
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
        source_variant_id: str | None = None,
    ) -> ScriptVariant:
        """Construct a ScriptVariant, deriving continuous text and timing metrics in Python."""
        if not beats:
            raise ValueError("ScriptVariant must contain at least one ScriptBeat.")

        continuous = " ".join(b.exact_narration.strip() for b in beats if b.exact_narration.strip())
        wc = count_words(continuous)
        duration = calculate_estimated_duration(wc, target_wpm)
        version_id = script_version_id or variant_id
        src_var_id = source_variant_id or variant_id

        # Propagate script_version_id and source_variant_id down to beats
        for b in beats:
            b.script_version_id = version_id
            b.source_variant_id = src_var_id

        return cls(
            id=variant_id,
            script_version_id=version_id,
            source_variant_id=src_var_id,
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

    # Prompt 06 Typed Creative Brief Fields:
    central_question: str = Field(
        default="", description="Viewer-understandable central question anchoring the short"
    )
    core_claim_ids: list[str] = Field(
        default_factory=list, description="Verified claim IDs grounding this brief"
    )
    evidence_type: str = Field(
        default="observational",
        description="Classification of underlying scientific evidence (observational, experimental, simulation, theoretical)",
    )
    mechanism_chain: list[str] = Field(
        default_factory=list,
        description="Step-by-step physical or observational cause-to-effect mechanism",
    )
    intended_payoff: str = Field(
        default="", description="Precise payoff delivered by the resolution"
    )
    plain_language_explanations: list[str] = Field(
        default_factory=list,
        description="Accessible explanations converting technical jargon into physical clarity",
    )
    required_caveats: list[str] = Field(
        default_factory=list, description="Mandatory qualifiers and scope boundaries"
    )
    forbidden_implications: list[str] = Field(
        default_factory=list,
        description="Disallowed sensational claims, inverted physics, or false certainties",
    )
    supported_visual_references: list[str] = Field(
        default_factory=list,
        description="Verified visual references, instrument depictions, and observable cues",
    )
    duration_constraints: dict[str, Any] = Field(
        default_factory=lambda: {"min_seconds": 20, "max_seconds": 45, "target_seconds": 35},
        description="Hard and soft duration constraints for production",
    )
    production_limitations: list[str] = Field(
        default_factory=list,
        description="Explicit production limitations (e.g. no outbound searchlight beams from sensors, still-frame hold ceilings)",
    )
    is_deferrable: bool = Field(
        default=False,
        description="Whether this topic cannot support a coherent short and must be deferred",
    )
    deferral_reason: str | None = Field(
        default=None, description="Explicit reason if deferred or rejected from brief construction"
    )
    alternative_hooks: list[dict[str, Any]] = Field(
        default_factory=list,
        description="Available approved hook alternatives that script variants may adopt",
    )

    def get_hook_text(self, hook_id: str) -> str | None:
        """Resolve hook text for a given hook ID (primary or alternative)."""
        if hook_id == self.selected_hook_id:
            return self.selected_hook_text
        for alt in self.alternative_hooks:
            if isinstance(alt, dict) and alt.get("id") == hook_id:
                return alt.get("text")
            elif hasattr(alt, "id") and alt.id == hook_id:
                return getattr(alt, "text", None)
        return None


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
        default_factory=list, description="Generated script variants"
    )
    chosen_variant: ScriptVariant | None = Field(
        default=None, description="Selected script variant for storyboard generation"
    )
    evaluations: list[ScriptVariantEvaluation] = Field(
        default_factory=list, description="Rubric evaluations for all variants"
    )
    selection_reason: str = Field(
        default="", description="Rationale for choosing the winning variant"
    )
    status: str = Field(
        default="success", description="Outcome status: 'success', 'needs_revision', or 'failed'"
    )
    findings: list[str] = Field(
        default_factory=list, description="Structured failure, revision, or audit findings"
    )
    selection_mode: str = Field(
        default="critic_llm", description="Selection mode: 'critic_llm' or 'deterministic_fallback'"
    )
    order_permutation: list[str] = Field(
        default_factory=list, description="Order of variant IDs presented to critic"
    )
    anonymous_mapping: dict[str, str] = Field(
        default_factory=dict, description="Mapping from anonymous prompt label to real variant ID"
    )
    input_hash: str | None = Field(
        default=None, description="SHA-256 hash of critic input prompt for provenance tracking"
    )
    critic_model: str | None = Field(default=None, description="Model used for editorial critique")
    critic_prompt_version: str = Field(
        default="2.1", description="Version of the critic selection prompt"
    )
    has_identical_scorecards: bool = Field(
        default=False,
        description="Flag indicating variants received identical scores across all dimensions",
    )
    is_tie: bool = Field(
        default=False, description="Flag indicating top options evaluated as an editorial tie"
    )
