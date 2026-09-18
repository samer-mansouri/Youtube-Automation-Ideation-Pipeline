"""Domain models for YouTube public metadata signals, comparison features, and enrichment results."""

from __future__ import annotations

from datetime import datetime

from pydantic import Field, HttpUrl, field_validator

from app.models.base import DomainBaseModel, utc_now
from app.models.diagnostics import ProviderResult


class YouTubeVideoMetadata(DomainBaseModel):
    """Public metadata for an individual YouTube video observed during comparison research.

    CAUTION: A short duration or videoDuration=short query filter does NOT prove a video
    is a YouTube Short. Do not fabricate vertical aspect ratio, feed eligibility, retention,
    or competitor analytics.
    """

    video_id: str = Field(..., min_length=1, description="Unique YouTube video ID")
    title: str = Field(..., min_length=1, description="Video title")
    channel_id: str = Field(default="", description="Publisher channel ID")
    channel_title: str = Field(default="", description="Publisher channel title")
    published_at: datetime = Field(..., description="Video publication timestamp in UTC")
    duration_seconds: int | None = Field(
        default=None, ge=0, description="Video duration in seconds if known"
    )
    duration_iso: str | None = Field(
        default=None, description="Raw ISO 8601 duration string, e.g. PT1M15S"
    )
    is_short_heuristic: bool | None = Field(
        default=None,
        description="Heuristic only (duration <= 60s); never a guaranteed Shorts classification",
    )
    view_count: int | None = Field(
        default=None, ge=0, description="Public view count if present/visible"
    )
    like_count: int | None = Field(
        default=None, ge=0, description="Public like count if present/visible"
    )
    comment_count: int | None = Field(
        default=None, ge=0, description="Public comment count if present/visible"
    )
    url: HttpUrl = Field(..., description="Canonical YouTube watch URL")
    retrieved_at: datetime = Field(
        default_factory=utc_now, description="Retrieval timestamp in UTC"
    )
    is_outlier: bool = Field(
        default=False, description="Whether flagged as a viral or channel outlier"
    )
    is_tiny_age: bool = Field(
        default=False, description="Whether published within the minimum age denominator"
    )

    @field_validator("published_at", "retrieved_at")
    @classmethod
    def _validate_tz(cls, v: datetime | None) -> datetime | None:
        if v is not None and v.tzinfo is None:
            raise ValueError("Datetime must be timezone-aware (UTC).")
        return v


class YouTubeComparisonSignals(DomainBaseModel):
    """Transparent comparison features computed from a sampled set of YouTube videos.

    Views per day is explicitly a lifetime-average rate, not current velocity.
    True velocity requires repeated snapshots over time.
    """

    sample_size: int = Field(default=0, ge=0, description="Total sampled videos")
    valid_views_count: int = Field(default=0, ge=0, description="Videos with non-null view counts")
    median_views: float | None = Field(
        default=None, ge=0.0, description="Median view count across valid sampled videos"
    )
    log10_median_views: float | None = Field(
        default=None, ge=0.0, description="Log10 of median views plus one"
    )
    median_lifetime_views_per_day: float | None = Field(
        default=None,
        ge=0.0,
        description="Lifetime-average views/day rate using minimum age denominator; not current velocity",
    )
    recent_results_count: int = Field(
        default=0, ge=0, description="Number of results published within lookback window"
    )
    channel_diversity: float = Field(
        default=0.0,
        ge=0.0,
        le=1.0,
        description="Ratio of unique channels to sample size (1.0 = all unique)",
    )
    flagged_outliers_count: int = Field(
        default=0, ge=0, description="Number of videos flagged as statistical outliers"
    )
    missing_data_count: int = Field(
        default=0, ge=0, description="Number of videos with missing or hidden statistics"
    )
    tiny_age_count: int = Field(
        default=0,
        ge=0,
        description="Number of videos younger than the minimum age threshold",
    )
    limitations: list[str] = Field(
        default_factory=list, description="Explicit analytical limitations and caveats"
    )


class YouTubeEnrichmentResult(DomainBaseModel):
    """Result of enriching an individual candidate topic with YouTube public comparison metadata."""

    candidate_id: str = Field(..., min_length=1, description="Candidate topic identifier")
    query: str = Field(..., min_length=1, description="Comparison search query dispatched")
    videos: list[YouTubeVideoMetadata] = Field(
        default_factory=list, description="Sampled video public metadata"
    )
    signals: YouTubeComparisonSignals | None = Field(
        default=None, description="Computed comparison features"
    )
    data_completeness: str = Field(
        default="none",
        description="Completeness classification: complete, partial, none, failed",
    )
    preliminary_rank: int = Field(
        ..., ge=1, description="Rank from preliminary ranking before enrichment (1-indexed)"
    )
    enriched_rank: int | None = Field(
        default=None,
        ge=1,
        description="Rank after enrichment reordering (1-indexed)",
    )
    preliminary_score: float | None = Field(
        default=None, ge=0.0, le=100.0, description="Preliminary score before enrichment"
    )
    enriched_score: float | None = Field(
        default=None,
        ge=0.0,
        le=100.0,
        description="Score after enrichment incorporating comparison signals",
    )
    provider_result: ProviderResult | None = Field(
        default=None, description="Diagnostic provider result"
    )
    from_cache: bool = Field(
        default=False, description="Whether results were served from local cache"
    )
    search_attempts_spent: int = Field(default=0, ge=0, description="Search API attempts consumed")
    details_attempts_spent: int = Field(
        default=0, ge=0, description="Details API attempts consumed"
    )
    quota_policy_version: str = Field(
        default="2026-09-18", description="Dated quota policy version"
    )
