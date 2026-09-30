"""Domain models for topic discovery candidates and provider provenance."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import Field, HttpUrl, field_validator, model_validator

from app.models.base import DomainBaseModel, utc_now


class ProcessingStatus(StrEnum):
    """Lifecycle stages for a candidate topic in the pipeline."""

    DISCOVERED = "discovered"
    TRIAGED = "triaged"
    SHORTLISTED = "shortlisted"
    ENRICHED = "enriched"
    REJECTED = "rejected"
    SELECTED = "selected"
    COMPLETED = "completed"
    FAILED = "failed"
    QUARANTINED = "quarantined"


class OriginMode(StrEnum):
    """Origin classification for candidate data isolation."""

    LIVE = "live"
    FIXTURE = "fixture"
    MIXED = "mixed"


class CandidateProvenance(DomainBaseModel):
    """A record of a candidate being seen by a specific discovery or search provider.

    Retains sightings across multiple providers without conflating sightings with independent sources.
    """

    provider_name: str = Field(
        ..., min_length=1, description="Name of provider, e.g. rss, nasa, searxng"
    )
    provider_item_id: str | None = Field(
        default=None, description="Original external ID if provided by provider"
    )
    discovery_run_id: str | None = Field(
        default=None, description="Identifier of discovery run capturing this sighting"
    )
    retrieved_at: datetime = Field(
        default_factory=utc_now, description="Timestamp when sighting was captured"
    )
    raw_metadata: dict[str, Any] = Field(
        default_factory=dict, description="Raw provider metadata fields"
    )
    origin_mode: OriginMode = Field(
        default=OriginMode.LIVE, description="Origin classification of this sighting"
    )

    @field_validator("retrieved_at")
    @classmethod
    def _validate_retrieved_at(cls, v: datetime) -> datetime:
        if v.tzinfo is None:
            raise ValueError("retrieved_at must be timezone-aware (UTC).")
        return v

    @field_validator("origin_mode", mode="before")
    @classmethod
    def _infer_origin_mode(cls, v: Any, info: Any) -> OriginMode:
        if isinstance(v, OriginMode):
            return v
        if isinstance(v, str):
            try:
                return OriginMode(v.lower())
            except ValueError:
                pass
        return OriginMode.LIVE


class CandidateHistorySummary(DomainBaseModel):
    """Aggregate metrics for candidate sightings history across all discovery runs."""

    total_sightings: int = Field(default=0, ge=0)
    unique_providers: int = Field(default=0, ge=0)
    first_seen_at: datetime | None = Field(default=None)
    last_seen_at: datetime | None = Field(default=None)
    max_exported_provenance: int = Field(default=20, ge=1)


class CandidateScore(DomainBaseModel):
    """Explainable component and composite scores on a 0-100 scale.

    Unknown measurements remain None rather than defaulting to zero.
    """

    novelty: float | None = Field(default=None, ge=0.0, le=100.0)
    visual_potential: float | None = Field(default=None, ge=0.0, le=100.0)
    scientific_depth: float | None = Field(default=None, ge=0.0, le=100.0)
    feasibility: float | None = Field(default=None, ge=0.0, le=100.0)
    public_curiosity: float | None = Field(default=None, ge=0.0, le=100.0)
    editorial_suitability: float | None = Field(default=None, ge=0.0, le=100.0)
    mechanism_clarity: float | None = Field(default=None, ge=0.0, le=100.0)
    demand: float | None = Field(default=None, ge=0.0, le=100.0)
    competition: float | None = Field(default=None, ge=0.0, le=100.0)
    enrichment_status: str = Field(
        default="NOT_CHECKED",
        description="Enrichment state: NOT_CHECKED, ENRICHED, or FAILED",
    )
    composite_score: float | None = Field(default=None, ge=0.0, le=100.0)
    score_explanations: dict[str, str] = Field(
        default_factory=dict,
        description="Reasoning breakdown explaining each non-empty component score",
    )


class Candidate(DomainBaseModel):
    """Persisted candidate topic discovery record."""

    id: str = Field(..., min_length=1, description="Deterministic candidate ID, e.g. cand_<hash>")
    provider: str = Field(..., min_length=1, description="Originating provider (rss, nasa, etc.)")
    source: str = Field(..., min_length=1, description="Specific feed or publisher source")
    canonical_url: HttpUrl = Field(..., description="Canonical URL of source publication")
    title: str = Field(..., min_length=1, description="Topic title (non-empty)")
    summary: str = Field(default="", description="Summary or abstract text")
    published_at: datetime | None = Field(
        default=None, description="Original publication timestamp if known"
    )
    retrieved_at: datetime = Field(default_factory=utc_now, description="Discovery timestamp")
    category: str = Field(default="future_science", description="Topic genre/domain category")
    provenance: list[CandidateProvenance] = Field(
        default_factory=list, description="All provider sightings"
    )
    history_summary: CandidateHistorySummary | None = Field(
        default=None, description="Aggregate metrics for sighting history"
    )
    preliminary_score: float | None = Field(
        default=None,
        ge=0.0,
        le=100.0,
        description="Local triage/ranking score before YouTube enrichment",
    )
    enriched_score: float | None = Field(
        default=None,
        ge=0.0,
        le=100.0,
        description="Score after optional YouTube public metadata enrichment",
    )
    score_details: CandidateScore | None = Field(
        default=None, description="Detailed component breakdown"
    )
    status: ProcessingStatus = Field(
        default=ProcessingStatus.DISCOVERED, description="Current processing status"
    )
    rejection_reason: str | None = Field(
        default=None, description="Explanation if rejected during triage"
    )
    origin_mode: OriginMode = Field(
        default=OriginMode.LIVE,
        description="Origin classification derived from sightings and provider sources",
    )
    quarantine_reason: str | None = Field(
        default=None,
        description="Explanation if candidate was quarantined due to data contamination or policy violation",
    )

    @property
    def is_quarantined(self) -> bool:
        """Return True if this candidate has been placed in quarantine."""
        return self.status == ProcessingStatus.QUARANTINED

    @model_validator(mode="after")
    def _derive_candidate_origin_mode(self) -> Candidate:
        derived_mode: OriginMode
        if not self.provenance:
            prov_lower = (self.provider or "").lower()
            src_lower = (self.source or "").lower()
            if (
                self.origin_mode == OriginMode.FIXTURE
                or "fixture" in prov_lower
                or "fixture" in src_lower
            ):
                derived_mode = OriginMode.FIXTURE
            elif self.origin_mode == OriginMode.MIXED:
                derived_mode = OriginMode.MIXED
            else:
                derived_mode = OriginMode.LIVE
        else:
            modes = set()
            for p in self.provenance:
                raw = p.raw_metadata or {}
                if (
                    p.origin_mode == OriginMode.FIXTURE
                    or "fixture_file" in raw
                    or "fixture" in (p.provider_name or "").lower()
                ):
                    modes.add(OriginMode.FIXTURE)
                else:
                    modes.add(OriginMode.LIVE)

            if OriginMode.FIXTURE in modes and OriginMode.LIVE in modes:
                derived_mode = OriginMode.MIXED
            elif OriginMode.FIXTURE in modes:
                derived_mode = OriginMode.FIXTURE
            else:
                derived_mode = OriginMode.LIVE

        object.__setattr__(self, "origin_mode", derived_mode)
        return self

    @field_validator("published_at", "retrieved_at")
    @classmethod
    def _validate_datetimes(cls, v: datetime | None) -> datetime | None:
        if v is not None and v.tzinfo is None:
            raise ValueError("Datetime must be timezone-aware (UTC).")
        return v
