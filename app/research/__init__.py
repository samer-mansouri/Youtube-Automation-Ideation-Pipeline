"""Source retrieval, evidence extraction, and claim grounding."""

from app.research.retrieval import (
    ContentHTMLParser,
    InaccessibleSourceError,
    OversizedContentError,
    RetrievalError,
    SafeSourceFetcher,
    SSRFSecurityError,
    is_safe_public_ip,
    load_authoritative_registry,
    match_authoritative_source,
    validate_source_url,
)
from app.research.service import (
    ResearchService,
    verify_excerpt_in_source,
)

__all__ = [
    # Retrieval & Safety
    "ContentHTMLParser",
    "RetrievalError",
    "SSRFSecurityError",
    "OversizedContentError",
    "InaccessibleSourceError",
    "SafeSourceFetcher",
    "is_safe_public_ip",
    "validate_source_url",
    "load_authoritative_registry",
    "match_authoritative_source",
    # Research Service
    "ResearchService",
    "verify_excerpt_in_source",
]
