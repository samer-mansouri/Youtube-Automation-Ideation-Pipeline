"""Provider interfaces and adapters for Future Science Shorts Ideation Engine."""

from app.providers.llm import (
    FixtureLLMProvider,
    LLMAuthenticationError,
    LLMError,
    LLMGatewayInterface,
    LLMRefusalError,
    LLMResponseValidationError,
    LLMTruncationError,
    LLMUnsupportedFeatureError,
    OpenAITextGateway,
    TaskRole,
)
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
from app.providers.youtube import (
    YouTubeAuthError,
    YouTubeClient,
    YouTubeEnrichmentService,
    YouTubeError,
    YouTubeQuotaExhaustedError,
    YouTubeTimeoutError,
)
from app.providers.youtube_metrics import (
    classify_short_heuristic,
    compute_comparison_signals,
    parse_iso8601_duration,
)

__all__ = [
    # LLM
    "TaskRole",
    "LLMError",
    "LLMAuthenticationError",
    "LLMRefusalError",
    "LLMTruncationError",
    "LLMResponseValidationError",
    "LLMUnsupportedFeatureError",
    "LLMGatewayInterface",
    "OpenAITextGateway",
    "FixtureLLMProvider",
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
    # YouTube
    "YouTubeClient",
    "YouTubeEnrichmentService",
    "YouTubeError",
    "YouTubeAuthError",
    "YouTubeQuotaExhaustedError",
    "YouTubeTimeoutError",
    "parse_iso8601_duration",
    "classify_short_heuristic",
    "compute_comparison_signals",
]
