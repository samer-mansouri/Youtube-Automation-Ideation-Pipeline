"""Domain models for the bounded coordinating agent.

Defines action types, structured coordinator action recommendations,
decision traces, and policy validation results.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Literal

from pydantic import Field

from app.models.base import DomainBaseModel


class CoordinatorActionType(StrEnum):
    """Supported action types for the bounded coordinating agent."""

    FOCUSED_RESEARCH = "FOCUSED_RESEARCH"
    MISSING_CONTENT_GENERATION = "MISSING_CONTENT_GENERATION"
    REQUIRED_REVIEW = "REQUIRED_REVIEW"
    TARGETED_REVISION = "TARGETED_REVISION"
    RECOMMEND_REJECTION = "RECOMMEND_REJECTION"
    RECOMMEND_COMPLETION = "RECOMMEND_COMPLETION"


from pydantic import BaseModel, Field

class TargetArtifactVersions(BaseModel):
    """Artifact versions target specification for coordinator actions."""

    research_v: int = Field(default=0, ge=0, description="Target version of research packet")
    hook_v: int = Field(default=0, ge=0, description="Target version of hook result")
    script_v: int = Field(default=0, ge=0, description="Target version of script result")
    storyboard_v: int = Field(default=0, ge=0, description="Target version of storyboard result")
    review_v: int = Field(default=0, ge=0, description="Target version of review results")

    def items(self) -> list[tuple[str, int]]:
        return list(self.model_dump().items())

    def get(self, key: str, default: Any = None) -> Any:
        return getattr(self, key, default)

    def __getitem__(self, key: str) -> Any:
        return getattr(self, key)

    def __bool__(self) -> bool:
        return any(v > 0 for v in self.model_dump().values())


class CoordinatorAction(DomainBaseModel):
    """Structured action recommendation produced by the coordinator."""

    action_type: CoordinatorActionType = Field(
        ..., description="Categorical type of next action selected by coordinator"
    )
    target_artifact_type: Literal[
        "research", "hook", "script", "storyboard", "review", "candidate", "none"
    ] = Field(default="none", description="Target artifact type for action execution")
    target_artifact_versions: TargetArtifactVersions = Field(
        default_factory=TargetArtifactVersions,
        description="Artifact versions targeting by this action",
    )
    relevant_finding_ids: list[str] = Field(
        default_factory=list, description="Claim IDs or finding codes driving this action"
    )
    focused_instruction: str = Field(
        default="", description="Specific, bounded instruction for research expansion or revision"
    )
    rationale: str = Field(
        ...,
        min_length=1,
        description="Short decision rationale and expected observable improvement",
    )


class CoordinatorDecisionTrace(DomainBaseModel):
    """Audit log entry capturing a single coordinator action evaluation step."""

    step_index: int = Field(..., ge=0, description="Sequential index of decision step")
    proposed_action: CoordinatorAction = Field(
        ..., description="The action proposed by LLM coordinator or policy engine"
    )
    is_permitted: bool = Field(
        ..., description="Whether Python policy engine authorized the proposed action"
    )
    rejection_reason: str | None = Field(
        default=None, description="Explanation if action was rejected by policy engine"
    )
    pre_action_versions: dict[str, int] = Field(
        default_factory=dict, description="Artifact versions prior to action execution"
    )
    post_action_versions: dict[str, int] = Field(
        default_factory=dict, description="Artifact versions following action execution"
    )
    stage_outcome: str = Field(..., description="Workflow stage outcome resulting from action")
    budget_units_consumed: int = Field(
        default=0, ge=0, description="LLM/provider budget units consumed in step"
    )
    fingerprint: str = Field(..., description="Action/state cycle detection fingerprint")
