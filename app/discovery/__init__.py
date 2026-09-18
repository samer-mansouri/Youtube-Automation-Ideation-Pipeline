"""RSS and Atom feed discovery, academic triage filtering, and candidate persistence."""

from app.discovery.academic_filter import (
    AcademicFilter,
    AcademicFilterResult,
    clean_text_for_matching,
)
from app.discovery.feed_client import (
    DEFAULT_USER_AGENT,
    FeedClient,
    FeedFetchResult,
    ParsedFeedEntry,
    clean_html_markup,
)
from app.discovery.service import (
    FeedConfig,
    FeedDiscoveryRunResult,
    FeedDiscoveryService,
)

__all__ = [
    "AcademicFilter",
    "AcademicFilterResult",
    "clean_text_for_matching",
    "FeedClient",
    "FeedFetchResult",
    "ParsedFeedEntry",
    "clean_html_markup",
    "DEFAULT_USER_AGENT",
    "FeedConfig",
    "FeedDiscoveryRunResult",
    "FeedDiscoveryService",
]
