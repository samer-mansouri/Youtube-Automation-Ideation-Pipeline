"""Data models for Batch Generation V1 checkpoints, candidate pool freezing, and summary reports."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field


def _utcnow() -> datetime:
    return datetime.now(UTC)


class BatchTerminalState(StrEnum):
    """Explicit terminal states of a batch execution run."""

    TARGET_REACHED = "TARGET_REACHED"
    CANDIDATE_POOL_EXHAUSTED = "CANDIDATE_POOL_EXHAUSTED"
    MAX_ATTEMPTS_REACHED = "MAX_ATTEMPTS_REACHED"
    BUDGET_EXHAUSTED = "BUDGET_EXHAUSTED"
    INTERRUPTED = "INTERRUPTED"
    FAILED_CONFIGURATION = "FAILED_CONFIGURATION"


class FrozenCandidateEntry(BaseModel):
    """Immutable record of a candidate frozen into the batch generation pool."""

    candidate_id: str
    rank: int
    discovery_run_id: str | None = None
    score: float | None = None
    canonical_url: str
    origin_mode: str = "live"
    eligibility_status: str = "eligible"
    youtube_enrichment_status: str = "NOT_CHECKED_BUDGET_OR_RANK"


class RejectionRecord(BaseModel):
    """Detailed record of a failed or excluded candidate attempt."""

    candidate_id: str
    stage: str
    error_code: str
    reason: str
    timestamp: datetime = Field(default_factory=_utcnow)


class BatchBudgetLimits(BaseModel):
    """Explicit call ceilings for billable providers during a batch execution."""

    max_openai_calls: int | None = None
    max_tavily_calls: int | None = None
    max_youtube_units: int | None = None
    max_youtube_searches: int | None = None
    max_tavily_credits: int | None = None


class BatchCheckpoint(BaseModel):
    """Persistent state representation of an active or completed batch execution run."""

    batch_id: str
    target: int
    max_attempts: int
    pool_size: int
    allow_degraded: bool = False
    is_live: bool = False
    engine: str = "legacy"
    routing_mode: str = "fixed"
    campaign_id: str | None = None
    frozen_pool: list[FrozenCandidateEntry] = Field(default_factory=list)
    attempted_candidate_ids: list[str] = Field(default_factory=list)
    accepted_project_ids: list[str] = Field(default_factory=list)
    degraded_project_ids: list[str] = Field(default_factory=list)
    rejected_records: list[RejectionRecord] = Field(default_factory=list)
    provider_retries: dict[str, int] = Field(default_factory=dict)
    usage_summary: dict[str, Any] = Field(default_factory=dict)
    budget_limits: BatchBudgetLimits = Field(default_factory=BatchBudgetLimits)
    terminal_state: BatchTerminalState | None = None
    created_at: datetime = Field(default_factory=_utcnow)
    updated_at: datetime = Field(default_factory=_utcnow)


class BatchSummary(BaseModel):
    """Final exported report structure for batch_summary.json and batch_summary.md."""

    batch_id: str
    target: int
    fully_valid_count: int
    degraded_accepted_count: int
    attempted_distinct_candidates_count: int
    provider_retry_count: int
    engine: str = "legacy"
    routing_mode: str = "fixed"
    campaign_id: str | None = None
    accepted_projects: list[dict[str, Any]] = Field(default_factory=list)
    degraded_accepted_projects: list[dict[str, Any]] = Field(default_factory=list)
    rejected_candidates: list[dict[str, Any]] = Field(default_factory=list)
    remaining_candidates_count: int
    usage_summary: dict[str, Any] = Field(default_factory=dict)
    terminal_state: str
    target_reached: bool
    requires_human_review: bool = True
    production_approved: str = "NO"
    # Self-describing fields added in M11 (batch output completeness)
    frozen_pool_size: int = 0
    attempted_candidate_ids: list[str] = Field(default_factory=list)
    rejected_candidate_ids: list[str] = Field(default_factory=list)
    accepted_package_paths: list[str] = Field(default_factory=list)
    stop_state_reason: str | None = None
