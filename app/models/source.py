"""Domain models for retrieved source documents and extracted text passages."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from pydantic import Field, HttpUrl, field_validator

from app.models.base import DomainBaseModel, utc_now
from app.models.candidate import OriginMode


class SourceType(StrEnum):
    """Classification of external evidence publishers."""

    ACADEMIC_PAPER = "academic_paper"
    PREPRINT = "preprint"
    INSTITUTIONAL_RELEASE = "institutional_release"
    TECHNICAL_ARTICLE = "technical_article"
    NEWS_COVERAGE = "news_coverage"
    OFFICIAL_DOCS = "official_docs"
    OTHER = "other"


class ExtractionStatus(StrEnum):
    """Status of content retrieval and passage extraction from the source."""

    PENDING = "pending"
    EXTRACTED = "extracted"
    UNREACHABLE = "unreachable"
    FAILED = "failed"
    REJECTED_UNTRUSTED = "rejected_untrusted"


class ExtractedPassage(DomainBaseModel):
    """A factual excerpt extracted from a retrieved source document."""

    passage_id: str = Field(..., min_length=1, description="Unique passage identifier, e.g. pass_1")
    text: str = Field(..., min_length=1, description="Exact factual text excerpt")
    locator: str | None = Field(default=None, description="Section, paragraph, or page reference")
    relevance_score: float | None = Field(
        default=None, ge=0.0, le=100.0, description="Estimated passage relevance to topic"
    )


class SourceDocument(DomainBaseModel):
    """Persisted record of an externally retrieved research document."""

    id: str = Field(..., min_length=1, description="Source document ID, e.g. src_<hash>")
    url: HttpUrl = Field(..., description="Original publication or document URL")
    publisher: str = Field(
        ..., min_length=1, description="Publisher or host name (e.g. arXiv, NASA JPL)"
    )
    retrieved_at: datetime = Field(default_factory=utc_now, description="Retrieval timestamp")
    source_type: SourceType = Field(
        default=SourceType.OTHER, description="Publisher classification"
    )
    content_hash: str = Field(..., min_length=1, description="SHA-256 hash of raw retrieved body")
    relevant_passages: list[ExtractedPassage] = Field(
        default_factory=list, description="Extracted factual quotes"
    )
    extraction_status: ExtractionStatus = Field(
        default=ExtractionStatus.PENDING, description="Current retrieval/extraction state"
    )
    publication_date: datetime | None = Field(
        default=None, description="Original publication timestamp if available"
    )
    http_status: int | None = Field(
        default=None, description="HTTP response status code if web retrieved"
    )
    resolved_url: HttpUrl | None = Field(
        default=None, description="Final resolved/redirected URL after HTTP fetching"
    )
    response_headers: dict[str, str] = Field(
        default_factory=dict, description="Captured response headers"
    )
    origin_mode: OriginMode = Field(
        default=OriginMode.LIVE, description="Origin classification of document"
    )
    is_primary_candidate_url: bool = Field(
        default=False,
        description="Whether this document was retrieved from the primary candidate URL",
    )

    @field_validator("retrieved_at", "publication_date")
    @classmethod
    def _validate_datetimes(cls, v: datetime | None) -> datetime | None:
        if v is not None and v.tzinfo is None:
            raise ValueError("Datetime must be timezone-aware (UTC).")
        return v
