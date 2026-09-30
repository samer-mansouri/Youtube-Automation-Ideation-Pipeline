"""Candidate normalization layer for canonicalizing URLs, normalizing text, and preserving raw provenance."""

from __future__ import annotations

import html
import re
import unicodedata
from datetime import UTC, datetime
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from pydantic import HttpUrl

from app.models.base import generate_candidate_id, utc_now
from app.models.candidate import Candidate, CandidateProvenance, CandidateScore, ProcessingStatus

CANONICALIZATION_VERSION = "1.0"

# Common tracking parameters to strip during canonicalization
TRACKING_PARAMS = {
    "utm_source",
    "utm_medium",
    "utm_campaign",
    "utm_term",
    "utm_content",
    "utm_id",
    "fbclid",
    "gclid",
    "gclsrc",
    "dclid",
    "msclkid",
    "zanpid",
    "igshid",
    "mc_cid",
    "mc_eid",
    "ref",
    "source",
    "campaign",
    "trk",
    "_hsenc",
    "_hsmi",
}

HTML_TAG_REGEX = re.compile(r"<!--.*?-->|</?[a-zA-Z][a-zA-Z0-9]*(?:\s+[^>]*?)?>", re.DOTALL)
WHITESPACE_REGEX = re.compile(r"\s+")


def normalize_text(text: str | None) -> str:
    """Normalize text encoding to NFC, remove HTML tags, unescape entities, and collapse whitespace."""
    if not text:
        return ""

    # Remove HTML markup tags first, before unescaping entities,
    # so entity-encoded or raw math inequalities (< 1, > 6) are preserved.
    stripped_tags = HTML_TAG_REGEX.sub(" ", text)

    # Unescape HTML entities after tags are removed
    unescaped = html.unescape(stripped_tags)

    # Normalize Unicode characters into standard NFC canonical composition
    nfc_normalized = unicodedata.normalize("NFC", unescaped)

    # Collapse multiple whitespace characters and strip
    collapsed = WHITESPACE_REGEX.sub(" ", nfc_normalized).strip()
    return collapsed


def canonicalize_url(url: str) -> str:
    """Canonicalize a URL conservatively.

    - Strips URL fragments (#...).
    - Strips known marketing/tracking query parameters (utm_*, fbclid, etc.).
    - Strictly preserves meaningful query parameters (?v=..., ?id=..., ?article=...).
    - Normalizes scheme and hostname to lowercase.
    - Normalizes trailing slashes for standard root paths.
    """
    if not url:
        return ""

    url_clean = url.strip()
    parsed = urlparse(url_clean)

    scheme = parsed.scheme.lower()
    netloc = parsed.netloc.lower()

    # Normalize path: remove redundant slashes, maintain single slash for root
    path = parsed.path
    if not path or path == "/":
        path = "/"
    else:
        # Strip trailing slash for non-root paths unless it has an extension
        path = path.rstrip("/")

    # Filter out tracking query parameters while preserving meaningful query parameters
    query_params = parse_qsl(parsed.query, keep_blank_values=True)
    meaningful_params = [
        (k, v)
        for k, v in query_params
        if k.lower() not in TRACKING_PARAMS and not k.lower().startswith("utm_")
    ]

    # Re-encode query parameters sorted for deterministic canonical form
    sorted_query = urlencode(sorted(meaningful_params))

    # Assemble canonical URL without fragment
    canonical = urlunparse((scheme, netloc, path, parsed.params, sorted_query, ""))
    return canonical


def normalize_candidate_sighting(
    title: str,
    url: str,
    summary: str = "",
    provider: str = "rss",
    source: str = "unknown",
    category: str = "future_science",
    published_at: datetime | None = None,
    retrieved_at: datetime | None = None,
    raw_metadata: dict[str, Any] | None = None,
    academic_triage: dict[str, Any] | None = None,
) -> Candidate:
    """Create a normalized Candidate domain model from raw provider discovery data.

    Preserves raw source title, URL, and metadata in provenance for complete auditability.
    """
    canonical_url_str = canonicalize_url(url)
    clean_title = normalize_text(title)
    clean_summary = normalize_text(summary)

    retrieved_dt = retrieved_at or utc_now()
    if retrieved_dt.tzinfo is None:
        retrieved_dt = retrieved_dt.replace(tzinfo=UTC)

    pub_dt = published_at
    if pub_dt is not None and pub_dt.tzinfo is None:
        pub_dt = pub_dt.replace(tzinfo=UTC)

    # Generate deterministic candidate ID from canonical URL
    candidate_id = generate_candidate_id(canonical_url_str)

    metadata: dict[str, Any] = dict(raw_metadata or {})
    metadata["raw_title"] = title
    metadata["raw_url"] = url
    metadata["raw_summary"] = summary
    metadata["canonicalization_version"] = CANONICALIZATION_VERSION
    if academic_triage:
        metadata["academic_triage"] = academic_triage

    provenance = CandidateProvenance(
        provider_name=provider,
        provider_item_id=metadata.get("item_id"),
        retrieved_at=retrieved_dt,
        raw_metadata=metadata,
    )

    candidate = Candidate(
        id=candidate_id,
        provider=provider,
        source=source,
        canonical_url=HttpUrl(canonical_url_str),
        title=clean_title,
        summary=clean_summary,
        published_at=pub_dt,
        retrieved_at=retrieved_dt,
        category=category,
        provenance=[provenance],
        preliminary_score=None,
        enriched_score=None,
        score_details=CandidateScore(),
        status=ProcessingStatus.DISCOVERED,
    )
    return candidate
