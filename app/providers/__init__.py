"""Provider interfaces and adapters for Future Science Shorts Ideation Engine."""

from app.providers.nasa import (
    NasaClient,
    NasaDiscoveryResult,
    NasaProviderDisabledError,
    NasaProviderError,
    NasaRateLimitError,
    NasaResponseError,
    NasaUpstreamError,
)
from app.providers.search_clients import (
    SearchError,
    SearchExecutionResult,
    SearxngClient,
    SearxngFormatError,
    SearxngUnavailableError,
    TavilyClient,
    TavilySearchError,
    WebSearchService,
    scrub_search_query,
)

__all__ = [
    # NASA
    "NasaClient",
    "NasaDiscoveryResult",
    "NasaProviderDisabledError",
    "NasaProviderError",
    "NasaRateLimitError",
    "NasaResponseError",
    "NasaUpstreamError",
    # Search
    "SearchError",
    "SearchExecutionResult",
    "SearxngClient",
    "SearxngFormatError",
    "SearxngUnavailableError",
    "TavilyClient",
    "TavilySearchError",
    "WebSearchService",
    "scrub_search_query",
]
