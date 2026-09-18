"""Domain models for duplicate detection, similarity methods, and decision tracking."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from pydantic import Field, field_validator

from app.models.base import DomainBaseModel, utc_now


class DuplicateDecisionType(StrEnum):
    """Categorical classification of a duplicate evaluation decision."""

    EXACT_DUPLICATE = "exact_duplicate"
    LIKELY_DUPLICATE = "likely_duplicate"
    RELATED_NEW_ANGLE = "related_new_angle"
    NOVEL = "novel"
    NEEDS_REVIEW = "needs_review"


class SimilarityMethod(StrEnum):
    """Underlying algorithm or approach used to evaluate similarity."""

    CANONICAL_URL = "canonical_url"
    NORMALIZED_TITLE = "normalized_title"
    LEXICAL_SHINGLE = "lexical_shingle"
    SEMANTIC = "semantic"


class HistoryState(StrEnum):
    """Lifecycle status of the historically compared item."""

    NONE = "none"
    CANDIDATE = "candidate"
    DRAFT = "draft"
    REJECTED = "rejected"
    PUBLISHED = "published"


class SemanticBackendInfo(DomainBaseModel):
    """Metadata describing the similarity engine configuration.

    Explicitly reports lexical vs. semantic mode; lexical matching is never
    misrepresented as semantic embeddings.
    """

    backend: str = Field(default="lexical", description="Backend identifier: lexical, openai, etc.")
    model: str | None = Field(default=None, description="Embedding or comparison model name")
    version: str = Field(default="1.0", description="Algorithm or detector version")
    dimension: int | None = Field(
        default=None, description="Embedding vector dimension if semantic"
    )
    is_semantic: bool = Field(
        default=False, description="True only if true semantic embeddings were used"
    )


class ConceptComparisonInput(DomainBaseModel):
    """Input representation for stage-14 concept-level duplicate evaluation.

    The explanatory angle and payoff are primary; visual motifs are auxiliary.
    """

    topic: str = Field(
        ..., min_length=1, description="Broad scientific subject (e.g. Venus, Black Hole)"
    )
    central_claim: str = Field(..., min_length=1, description="Core factual/scientific claim")
    angle: str = Field(..., min_length=1, description="Explanatory perspective or mechanism")
    payoff: str = Field(..., min_length=1, description="Audience takeaway or cinematic resolution")
    visual_motifs: list[str] = Field(
        default_factory=list,
        description="Auxiliary visual cues (never the primary identity)",
    )


class DuplicateDecision(DomainBaseModel):
    """Auditable record of a duplicate evaluation between a candidate/concept and existing history."""

    candidate_id: str = Field(..., min_length=1, description="Subject candidate being evaluated")
    matched_id: str | None = Field(
        default=None,
        description="Matched candidate or project ID from current batch or history",
    )
    decision: DuplicateDecisionType = Field(..., description="Decision classification")
    similarity_method: SimilarityMethod = Field(
        ..., description="Algorithm used to assess similarity"
    )
    similarity_score: float = Field(
        ...,
        ge=0.0,
        le=1.0,
        description="Normalized similarity metric on a 0.0 to 1.0 scale",
    )
    threshold: float = Field(
        ...,
        ge=0.0,
        le=1.0,
        description="Decision threshold evaluated against",
    )
    reason: str = Field(..., min_length=1, description="Transparent explanation for the decision")
    compared_history_state: HistoryState = Field(
        default=HistoryState.NONE,
        description="History state of matched record (e.g. draft, rejected, published)",
    )
    backend_info: SemanticBackendInfo = Field(
        default_factory=SemanticBackendInfo,
        description="Metadata of the detector backend",
    )
    is_override: bool = Field(
        default=False,
        description="Whether a manual user override bypassed automated duplicate gating",
    )
    created_at: datetime = Field(
        default_factory=utc_now,
        description="Timestamp when evaluation was performed",
    )

    @field_validator("created_at")
    @classmethod
    def _validate_tz(cls, v: datetime) -> datetime:
        if v.tzinfo is None:
            raise ValueError("created_at must be timezone-aware (UTC).")
        return v
