"""Domain models for the bounded coordinating agent.

Defines action types, structured coordinator action recommendations,
proposal schemas, decision traces, and policy validation results.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

from app.models.base import DomainBaseModel


class CoordinatorActionType(StrEnum):
    """Supported action types for the bounded coordinating agent."""

    FOCUSED_RESEARCH = "FOCUSED_RESEARCH"
    MISSING_CONTENT_GENERATION = "MISSING_CONTENT_GENERATION"
    REQUIRED_REVIEW = "REQUIRED_REVIEW"
    TARGETED_REVISION = "TARGETED_REVISION"
    RECOMMEND_REJECTION = "RECOMMEND_REJECTION"
    RECOMMEND_COMPLETION = "RECOMMEND_COMPLETION"


class TargetArtifactVersions(BaseModel):
    """Artifact versions target specification for coordinator actions."""

    research_v: int = Field(default=0, ge=0, description="Target version of research packet")
    hook_v: int = Field(default=0, ge=0, description="Target version of hook result")
    script_v: int = Field(default=0, ge=0, description="Target version of script result")
    storyboard_v: int = Field(default=0, ge=0, description="Target version of storyboard result")
    review_v: int = Field(default=0, ge=0, description="Target version of review results")

    @model_validator(mode="before")
    @classmethod
    def _normalize_keys(cls, data: Any) -> Any:
        if isinstance(data, dict):
            mapping = {
                "research_version": "research_v",
                "hook_version": "hook_v",
                "script_version": "script_v",
                "storyboard_version": "storyboard_v",
                "review_version": "review_v",
            }
            for old_k, new_k in mapping.items():
                if old_k in data and new_k not in data:
                    data[new_k] = data[old_k]
        return data

    @property
    def research_version(self) -> int:
        return self.research_v

    @property
    def hook_version(self) -> int:
        return self.hook_v

    @property
    def script_version(self) -> int:
        return self.script_v

    @property
    def storyboard_version(self) -> int:
        return self.storyboard_v

    @property
    def review_version(self) -> int:
        return self.review_v

    def items(self) -> list[tuple[str, int]]:
        return list(self.model_dump().items())

    def get(self, key: str, default: Any = None) -> Any:
        return getattr(self, key, default)

    def __getitem__(self, key: str) -> Any:
        return getattr(self, key)


class CoordinatorProposal(BaseModel):
    """Proposal schema for LLM coordinator decisions (omits version numbers).

    Allows the model to choose from allowed action/target identifiers while Python
    binds immutable current versions from state, avoiding version calculation errors.
    """

    action_type: CoordinatorActionType = Field(
        ..., description="Selected action type strictly from PERMISSIBLE NEXT ACTIONS"
    )
    target_artifact_type: Literal[
        "research", "hook", "script", "storyboard", "review", "candidate", "none"
    ] = Field(default="none", description="Target artifact type for action execution")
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
    action_index: int | None = Field(
        default=None,
        description="Optional 1-based index corresponding to numbered permissible actions",
    )


class CoordinatorAction(DomainBaseModel):
    """Structured action recommendation produced by the coordinator."""

    action_type: CoordinatorActionType = Field(
        ..., description="Categorical type of next action selected by coordinator"
    )
    target_artifact_type: Literal[
        "research", "hook", "script", "storyboard", "review", "candidate", "none"
    ] = Field(default="none", description="Target artifact type for action execution")
    target_artifact_versions: TargetArtifactVersions | None = Field(
        default=None,
        description="Artifact versions targeting by this action",
    )
    base_artifact_versions: dict[str, int] = Field(
        default_factory=dict,
        description="Immutable state versions when action was computed in Python",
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
    """Audit log entry capturing a single coordinator action evaluation step.

    Preserves raw proposed actions alongside executed fallbacks without overwriting.
    """

    step_index: int = Field(..., ge=0, description="Sequential index of decision step")
    raw_proposed_action: CoordinatorAction = Field(
        ..., description="The exact raw action proposed by LLM coordinator or policy engine"
    )
    proposed_action: CoordinatorAction = Field(
        ..., description="Backwards-compatible view of proposed action"
    )
    is_permitted: bool = Field(
        ..., description="Whether Python policy engine authorized the proposed action"
    )
    rejection_reason: str | None = Field(
        default=None, description="Explanation if proposed action was rejected by policy engine"
    )
    executed_action: CoordinatorAction = Field(
        ..., description="The action actually executed (authorized action or fallback)"
    )
    is_fallback: bool = Field(
        default=False, description="Whether the executed action was a correction/fallback"
    )
    fallback_reason: str | None = Field(
        default=None, description="Reason why fallback was executed instead of proposed action"
    )
    execution_start: str | None = Field(
        default=None, description="ISO timestamp or float string when action started"
    )
    execution_end: str | None = Field(
        default=None, description="ISO timestamp or float string when action ended"
    )
    pre_action_versions: dict[str, int] = Field(
        default_factory=dict, description="Artifact versions prior to action execution"
    )
    post_action_versions: dict[str, int] = Field(
        default_factory=dict, description="Artifact versions following action execution"
    )
    affected_versions: dict[str, Any] = Field(
        default_factory=dict,
        description="Versions changed during step execution: {name: (old, new)}",
    )
    provider_event_id: str | None = Field(
        default=None, description="ID linking to provider API event"
    )
    budget_event_id: str | None = Field(
        default=None, description="ID linking to budget ledger event"
    )
    stage_outcome: str = Field(..., description="Workflow stage outcome resulting from action")
    budget_units_consumed: int = Field(
        default=0, ge=0, description="LLM/provider budget units consumed in step"
    )
    fingerprint: str = Field(..., description="Action/state cycle detection fingerprint")

    @model_validator(mode="before")
    @classmethod
    def _sync_actions(cls, data: Any) -> Any:
        if isinstance(data, dict):
            if "raw_proposed_action" in data and "proposed_action" not in data:
                data["proposed_action"] = data["raw_proposed_action"]
            elif "proposed_action" in data and "raw_proposed_action" not in data:
                data["raw_proposed_action"] = data["proposed_action"]
            if "executed_action" not in data:
                data["executed_action"] = data.get("proposed_action") or data.get(
                    "raw_proposed_action"
                )
        return data
