"""Discovery layer: ingestion, normalization, relevance filtering, explainable scoring, and orchestration."""

from app.discovery.academic_filter import (
    AcademicFilter,
    AcademicFilterResult,
    clean_text_for_matching,
)
from app.discovery.deduplication import (
    DuplicateDetector,
    LexicalDuplicateDetector,
    SemanticDuplicateDetectorInterface,
    compute_title_hash,
    normalize_title_for_hash,
)
from app.discovery.feed_client import (
    DEFAULT_USER_AGENT,
    FeedClient,
    FeedFetchResult,
    ParsedFeedEntry,
    clean_html_markup,
)
from app.discovery.normalization import (
    CANONICALIZATION_VERSION,
    canonicalize_url,
    normalize_candidate_sighting,
    normalize_text,
)
from app.discovery.orchestrator import (
    DiscoveryOrchestrator,
    DiscoverySummary,
)
from app.discovery.relevance import (
    RelevanceDecision,
    RelevanceFilter,
)
from app.discovery.scoring import (
    CandidateScorer,
    rank_candidates,
    tie_break_key,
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
    "CANONICALIZATION_VERSION",
    "canonicalize_url",
    "normalize_candidate_sighting",
    "normalize_text",
    "RelevanceDecision",
    "RelevanceFilter",
    "CandidateScorer",
    "rank_candidates",
    "tie_break_key",
    "DiscoveryOrchestrator",
    "DiscoverySummary",
    "DuplicateDetector",
    "LexicalDuplicateDetector",
    "SemanticDuplicateDetectorInterface",
    "compute_title_hash",
    "normalize_title_for_hash",
]
