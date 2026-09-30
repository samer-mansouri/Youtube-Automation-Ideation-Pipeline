"""Domain models for validation, quality evaluation, provider results, usage tracking, and run manifests."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import Field, field_validator

from app.models.base import DomainBaseModel, utc_now


class ValidationSeverity(StrEnum):
    """Severity classification for validation findings."""

    INFO = "info"
    WARNING = "warning"
    ERROR = "error"
    CRITICAL = "critical"


class SemanticAuditStatus(StrEnum):
    """Categorical status of semantic claim audit."""

    PASS = "PASS"
    FAIL = "FAIL"
    INCONCLUSIVE = "INCONCLUSIVE"
    SKIPPED = "SKIPPED"
    UNAVAILABLE = "UNAVAILABLE"
    SIMULATED = "SIMULATED"
    BLOCKED = "BLOCKED"


class ValidationLayerStatus(StrEnum):
    """Categorical evaluation status for a distinct package validation layer."""

    PASS = "PASS"
    FAIL = "FAIL"
    BLOCKED = "BLOCKED"
    INCONCLUSIVE = "INCONCLUSIVE"
    NOT_APPLICABLE = "NOT_APPLICABLE"
    LEGACY_UNVERIFIED = "LEGACY_UNVERIFIED"
    REQUIRED = "REQUIRED"
    DEGRADED = "DEGRADED"


class PackageValidationStatus(StrEnum):
    """Overall status of an exported package."""

    VALID = "VALID"
    MACHINE_VALID_READY_FOR_REVIEW = "MACHINE_VALID_READY_FOR_REVIEW"
    INVALID = "INVALID"
    NEEDS_REVIEW = "NEEDS_REVIEW / INVALID_FOR_PRODUCTION"
    STRUCTURALLY_VALID_REQUIRES_REAUDIT = "STRUCTURALLY_VALID_REQUIRES_REAUDIT"
    BLOCKED = "BLOCKED / INCOMPLETE_PACKAGE"
    DEGRADED_READY_FOR_REVIEW = "DEGRADED_READY_FOR_REVIEW"


class ValidationIssue(DomainBaseModel):
    """Diagnostic issue produced during structural or content verification."""

    code: str = Field(
        ..., min_length=1, description="Unique machine-readable issue code, e.g. ERR_MISSING_CLAIM"
    )
    field_path: str = Field(
        ..., min_length=1, description="Dot-notated path to the offending field or model"
    )
    severity: ValidationSeverity = Field(..., description="Severity level")
    message: str = Field(..., min_length=1, description="Human-readable explanation of the issue")
    repair_hint: str | None = Field(
        default=None, description="Actionable recommendation for resolving the issue"
    )


class QualityCriterionScore(DomainBaseModel):
    """Score and evaluation for an individual editorial rubric dimension."""

    criterion_name: str = Field(
        ..., min_length=1, description="Name of dimension, e.g. pacing, clarity, visual_grounding"
    )
    score: float = Field(..., ge=0.0, le=100.0, description="Criterion score on a 0-100 scale")
    explanation: str = Field(
        ..., min_length=1, description="Editorial rationale explaining the awarded score"
    )


class EvaluationStatus(StrEnum):
    """Execution status of an editorial evaluation."""

    COMPLETED = "COMPLETED"
    NOT_EVALUATED = "NOT_EVALUATED"
    FAILED = "FAILED"
    BLOCKED = "BLOCKED"
    LEGACY_UNVERIFIED = "LEGACY_UNVERIFIED"


class QualityAssessment(DomainBaseModel):
    """Subjective qualitative evaluation of script variants and hook candidates."""

    status: EvaluationStatus = Field(
        default=EvaluationStatus.COMPLETED, description="Status of the quality evaluation pass"
    )
    overall_score: float = Field(
        default=0.0, ge=0.0, le=100.0, description="Aggregated overall quality score"
    )
    rubric_scores: list[QualityCriterionScore] = Field(
        default_factory=list, description="Individual rubric evaluations"
    )
    passed: bool = Field(
        default=False,
        description="Whether the package satisfies minimum editorial quality thresholds",
    )
    summary: str = Field(default="", description="High-level editorial summary")
    recommendations: list[str] = Field(
        default_factory=list, description="Suggestions for manual revision or refinement"
    )
    reviewer_model: str | None = Field(
        default=None, description="Model or gateway used for quality evaluation"
    )
    eval_version: str = Field(default="1.0", description="Version of the evaluation prompt/schema")
    eval_error_reason: str | None = Field(
        default=None, description="Failure or blockage reason if evaluation could not complete"
    )


class ProviderStatusEnum(StrEnum):
    """Provider execution outcome. Distinguishes empty success from degraded or failed states."""

    OK = "ok"
    EMPTY = "empty"
    DISABLED = "disabled"
    DEGRADED = "degraded"
    FAILED = "failed"


class ProviderResult(DomainBaseModel):
    """Diagnostic record of an external provider interaction."""

    provider_name: str = Field(
        ..., min_length=1, description="Name of the external provider or service"
    )
    status: ProviderStatusEnum = Field(..., description="Execution outcome")
    items_count: int = Field(default=0, ge=0, description="Number of results returned")
    error_code: str | None = Field(default=None, description="Provider error code if failed")
    error_message: str | None = Field(default=None, description="Sanitized provider error message")
    latency_ms: float | None = Field(
        default=None, ge=0.0, description="Network round-trip latency in milliseconds"
    )
    metadata: dict[str, Any] = Field(
        default_factory=dict, description="Redacted operational metadata"
    )


class UsageRecord(DomainBaseModel):
    """Audit ledger entry tracking token consumption, call counts, and estimated cost."""

    provider: str = Field(..., min_length=1, description="Service provider (e.g. openai)")
    model: str | None = Field(default=None, description="Specific model utilized, e.g. gpt-4o-mini")
    task_role: str | None = Field(default=None, description="Task role: extraction or creative")
    input_tokens: int | None = Field(default=None, ge=0, description="Prompt input tokens consumed")
    output_tokens: int | None = Field(
        default=None, ge=0, description="Completion output tokens generated"
    )
    cached_tokens: int | None = Field(default=None, ge=0, description="Cached prompt tokens reused")
    total_calls: int = Field(default=1, ge=0, description="Number of HTTP/SDK calls made")
    estimated_cost_usd: float | None = Field(
        default=None, ge=0.0, description="Estimated cost based on dated pricing table"
    )
    tokens_unknown_reason: str | None = Field(
        default=None, description="Reason if token counts are unknown or unmeasured"
    )
    cost_unknown_reason: str | None = Field(
        default=None, description="Reason if cost is unknown or unconfigured"
    )
    run_id: str | None = Field(default=None, description="Associated pipeline run ID")
    request_id: str | None = Field(
        default=None, description="Unique pre-dispatch request/receipt ID"
    )
    is_cache_hit: bool = Field(
        default=False, description="Whether this record was served from cache"
    )
    cache_provenance: dict[str, Any] | None = Field(
        default=None, description="Cache key and origin provenance if served from cache"
    )
    receipt_id: str | None = Field(
        default=None, description="Provider receipt ID or transaction token"
    )
    timestamp: datetime = Field(default_factory=utc_now, description="Timestamp of usage record")

    @field_validator("timestamp")
    @classmethod
    def _validate_timestamp(cls, v: datetime) -> datetime:
        if v.tzinfo is None:
            raise ValueError("timestamp must be timezone-aware (UTC).")
        return v


class RunManifest(DomainBaseModel):
    """Comprehensive execution manifest recorded for every pipeline execution."""

    project_id: str = Field(..., min_length=1, description="Project identifier")
    candidate_id: str | None = Field(
        default=None, description="Target candidate identifier if selected"
    )
    source_variant_id: str | None = Field(
        default=None, description="Identifier of the winning/source script variant"
    )
    created_at: datetime = Field(default_factory=utc_now, description="Execution start timestamp")
    completed_at: datetime | None = Field(
        default=None, description="Execution completion timestamp"
    )
    app_version: str = Field(default="0.1.0", description="Application release version")
    settings_snapshot: dict[str, Any] = Field(
        default_factory=dict, description="Redacted settings snapshot used for this run"
    )
    provider_results: list[ProviderResult] = Field(
        default_factory=list, description="Diagnostic provider reports"
    )
    usage_summary: list[UsageRecord] = Field(
        default_factory=list, description="Token and API call usage ledgers"
    )
    validation_issues: list[ValidationIssue] = Field(
        default_factory=list, description="Structural and evidentiary audit issues"
    )
    ready_for_review: bool = Field(
        default=False, description="Flag indicating package is ready for human editorial review"
    )
    is_fixture_demo: bool = Field(
        default=False, description="Explicit indicator if run generated from offline test fixtures"
    )
    metadata: dict[str, Any] = Field(
        default_factory=dict,
        description="Operational metadata, effective models, token metrics, and provenance",
    )
    rewrite_history: list[dict[str, Any]] = Field(
        default_factory=list,
        description="Chronological record of script repair and rewrite iterations",
    )
    routing_mode: str = Field(
        default="fixed",
        description="Graph routing mode: fixed or agent",
    )
    coordinator_traces: list[dict[str, Any]] = Field(
        default_factory=list,
        description="Decision traces recorded by the bounded coordinating agent",
    )

    @field_validator("created_at", "completed_at")
    @classmethod
    def _validate_datetimes(cls, v: datetime | None) -> datetime | None:
        if v is not None and v.tzinfo is None:
            raise ValueError("Datetime must be timezone-aware (UTC).")
        return v
