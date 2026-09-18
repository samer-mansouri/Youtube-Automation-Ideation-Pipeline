"""Domain models for web and metasearch results."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import Field, HttpUrl, field_validator

from app.models.base import DomainBaseModel, utc_now


class SearchResult(DomainBaseModel):
    """Normalized search result from SearXNG or Tavily.

    Search snippets are preliminary discovery leads and context hints,
    not verified scientific evidence.
    """

    title: str = Field(..., min_length=1, description="Result title (non-empty)")
    url: HttpUrl = Field(..., description="Target webpage URL")
    snippet: str = Field(default="", description="Summary excerpt or snippet text")
    provider: str = Field(
        ..., min_length=1, description="Originating provider (searxng, tavily, etc.)"
    )
    query: str = Field(..., min_length=1, description="Original search query")
    retrieved_at: datetime = Field(
        default_factory=utc_now, description="Discovery/search timestamp"
    )
    published_date: datetime | None = Field(
        default=None, description="Reported publication date if known (unknown when absent)"
    )
    score: float | None = Field(default=None, description="Provider ranking score if available")
    engine: str | None = Field(
        default=None, description="Underlying search engine (e.g. duckduckgo)"
    )
    raw_metadata: dict[str, Any] = Field(default_factory=dict, description="Raw provider metadata")

    @field_validator("retrieved_at", "published_date")
    @classmethod
    def _validate_datetimes(cls, v: datetime | None) -> datetime | None:
        if v is not None and v.tzinfo is None:
            raise ValueError("Datetime must be timezone-aware (UTC).")
        return v
