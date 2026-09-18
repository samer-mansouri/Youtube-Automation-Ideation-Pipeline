"""Base models, configuration conventions, and identification helpers."""

from __future__ import annotations

import hashlib
import uuid
from datetime import UTC, datetime
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from pydantic import BaseModel, ConfigDict, Field


def utc_now() -> datetime:
    """Return the current timezone-aware UTC datetime."""
    return datetime.now(UTC)


def normalize_canonical_url(url: str) -> str:
    """Normalize a URL for deduplication and deterministic candidate ID generation.

    Canonicalization steps:
    1. Strip leading/trailing whitespace.
    2. Lowercase scheme and netloc (hostname).
    3. Remove default ports (:80, :443).
    4. Strip trailing slash on path (except root '/').
    5. Sort query parameters alphabetically.
    6. Strip URL fragments.
    """
    raw = url.strip()
    parsed = urlparse(raw)

    scheme = parsed.scheme.lower()
    netloc = parsed.netloc.lower()
    if netloc.endswith(":80") and scheme == "http":
        netloc = netloc[:-3]
    elif netloc.endswith(":443") and scheme == "https":
        netloc = netloc[:-4]

    path = parsed.path
    if path != "/" and path.endswith("/"):
        path = path.rstrip("/")

    query_params = sorted(parse_qsl(parsed.query, keep_blank_values=True))
    normalized_query = urlencode(query_params)

    return urlunparse((scheme, netloc, path, parsed.params, normalized_query, ""))


def generate_candidate_id(canonical_url: str) -> str:
    """Generate a deterministic, collision-resistant candidate ID from a canonical URL.

    Uses SHA-256 hash of the normalized canonical URL, truncated to 16 hex characters.
    Entropy: 64 bits ($1.84 \times 10^{19}$ values), with collision probability < 1 in 1 billion
    for up to 100,000 candidates.
    """
    norm_url = normalize_canonical_url(canonical_url)
    digest = hashlib.sha256(norm_url.encode("utf-8")).hexdigest()[:16]
    return f"cand_{digest}"


def generate_project_id() -> str:
    """Generate a unique UUIDv4 project identifier."""
    return f"proj_{uuid.uuid4().hex[:16]}"


class DomainBaseModel(BaseModel):
    """Base model for all domain entities enforcing versioning and strict schema rules."""

    model_config = ConfigDict(
        extra="forbid",
        populate_by_name=True,
        str_strip_whitespace=True,
        validate_assignment=True,
    )

    schema_version: str = Field(
        default="1.0",
        description="Explicit domain schema version for persistence contracts.",
    )
