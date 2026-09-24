"""Web search providers (SearXNG and Tavily) and fallback search orchestrator."""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import httpx
from pydantic import HttpUrl

from app.config import Settings, get_settings
from app.models.diagnostics import ProviderResult, ProviderStatusEnum
from app.models.search import SearchResult
from app.redaction import redact_secrets, redact_text, register_secret
from app.storage.budget import BudgetExceededError, BudgetService
from app.storage.cache import CacheService

logger = logging.getLogger(__name__)

# Constants
DEFAULT_CACHE_TTL_SECONDS = 43200  # 12 hours
MAX_RESPONSE_BYTES = 5 * 1024 * 1024  # 5MB

# Dated 2024-08 Tavily credit pricing policy
TAVILY_PRICING_2024_08 = {
    "basic": 1.0,  # 1 credit per basic search call
    "advanced": 2.0,  # 2 credits per advanced search call
}


class SearchError(Exception):
    """Base exception for search operations."""

    pass


class SearxngFormatError(SearchError):
    """Raised when SearXNG returns HTTP 403 because JSON format is disabled."""

    pass


class SearxngUnavailableError(SearchError):
    """Raised when the local SearXNG service is unreachable."""

    pass


class TavilySearchError(SearchError):
    """Raised when the Tavily API returns an error."""

    pass


def _default_clock() -> datetime:
    return datetime.now(UTC)


def _parse_optional_date(val: Any) -> datetime | None:
    """Parse an optional published date string into a timezone-aware UTC datetime.

    If absent, invalid, or empty, returns None (date remains unknown).
    """
    if not val or not isinstance(val, str):
        return None
    cleaned = val.strip()
    if not cleaned:
        return None

    # Handle standard ISO formats and YYYY-MM-DD
    for fmt in (
        "%Y-%m-%dT%H:%M:%SZ",
        "%Y-%m-%dT%H:%M:%S%z",
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d",
    ):
        try:
            dt = datetime.strptime(cleaned, fmt)
            if dt.tzinfo is None:
                return dt.replace(tzinfo=UTC)
            return dt.astimezone(UTC)
        except ValueError:
            continue

    try:
        dt = datetime.fromisoformat(cleaned)
        if dt.tzinfo is None:
            return dt.replace(tzinfo=UTC)
        return dt.astimezone(UTC)
    except Exception:
        return None


def scrub_search_query(query: str) -> str:
    """Sanitize search query string before sending to external search engines.

    Strips file paths, credentials, and control characters.
    """
    if not query:
        return ""

    # Remove Windows drive paths (e.g. C:\Users\... or c:/...)
    scrubbed = re.sub(r"(?i)[a-z]:[\\/][^\s\"']*", "", query)
    # Remove POSIX paths (/Users/..., /home/..., /var/...)
    scrubbed = re.sub(r"(?:/Users|/home|/var|/tmp|/etc)[^\s\"']*", "", scrubbed)
    # Remove registered secrets and authorization tokens
    scrubbed = redact_text(scrubbed)
    scrubbed = scrubbed.replace("[REDACTED]", "").strip()
    # Normalize whitespace
    return re.sub(r"\s+", " ", scrubbed).strip()


@dataclass
class SearchExecutionResult:
    """Unified outcome of a search provider request."""

    results: list[SearchResult] = field(default_factory=list)
    provider_result: ProviderResult | None = None
    from_cache: bool = False
    unresponsive_engines: list[str] = field(default_factory=list)
    budget_exhausted: bool = False


class SearxngClient:
    """HTTP client for querying the project-local SearXNG metasearch instance."""

    def __init__(
        self,
        http_client: httpx.Client | None = None,
        base_url: str | None = None,
        timeout_seconds: float = 15.0,
    ) -> None:
        self._external_client = http_client
        self.base_url = (base_url or "http://localhost:8080").rstrip("/")
        self.timeout_seconds = timeout_seconds

    def _get_client(self) -> httpx.Client:
        if self._external_client is not None:
            return self._external_client
        return httpx.Client(
            timeout=httpx.Timeout(self.timeout_seconds, connect=10.0),
            follow_redirects=False,
            headers={"User-Agent": "FutureScienceShortsEngine/1.0"},
        )

    def check_health(self) -> bool:
        """Check if SearXNG service is reachable."""
        client = self._get_client()
        try:
            resp = client.get(f"{self.base_url}/healthz")
            if resp.status_code == 200:
                return True
            resp = client.get(f"{self.base_url}/")
            return resp.status_code in (200, 301, 302)
        except Exception:
            return False
        finally:
            if self._external_client is None:
                client.close()

    def search(
        self,
        query: str,
        max_results: int = 10,
        language: str = "en",
    ) -> SearchExecutionResult:
        """Execute a JSON search query against SearXNG."""
        clean_query = query.strip()
        if not clean_query:
            return SearchExecutionResult(
                results=[],
                provider_result=ProviderResult(
                    provider_name="searxng",
                    status=ProviderStatusEnum.EMPTY,
                    items_count=0,
                    metadata={"query": ""},
                ),
            )

        endpoint_url = f"{self.base_url}/search"
        params = {
            "q": clean_query,
            "format": "json",
            "language": language,
        }

        start_time = time.monotonic()
        client = self._get_client()

        try:
            response = client.get(endpoint_url, params=params)
            latency_ms = (time.monotonic() - start_time) * 1000.0

            if response.status_code == 403:
                err_msg = (
                    "SearXNG JSON search format is disabled (HTTP 403). "
                    "Ensure 'formats: [html, json]' is configured in searxng/settings.yml."
                )
                logger.warning(err_msg)
                return SearchExecutionResult(
                    results=[],
                    provider_result=ProviderResult(
                        provider_name="searxng",
                        status=ProviderStatusEnum.FAILED,
                        items_count=0,
                        error_code="JSON_FORMAT_DISABLED",
                        error_message=err_msg,
                        latency_ms=latency_ms,
                        metadata={"endpoint": endpoint_url},
                    ),
                )

            if response.status_code != 200:
                err_msg = f"SearXNG returned HTTP {response.status_code}."
                logger.warning(err_msg)
                return SearchExecutionResult(
                    results=[],
                    provider_result=ProviderResult(
                        provider_name="searxng",
                        status=ProviderStatusEnum.FAILED,
                        items_count=0,
                        error_code=f"HTTP_{response.status_code}",
                        error_message=err_msg,
                        latency_ms=latency_ms,
                        metadata={"endpoint": endpoint_url},
                    ),
                )

            try:
                data = response.json()
            except Exception as exc:
                err_msg = f"SearXNG returned non-JSON response: {exc}"
                logger.error(err_msg)
                return SearchExecutionResult(
                    results=[],
                    provider_result=ProviderResult(
                        provider_name="searxng",
                        status=ProviderStatusEnum.FAILED,
                        items_count=0,
                        error_code="INVALID_JSON",
                        error_message=err_msg,
                        latency_ms=latency_ms,
                        metadata={"endpoint": endpoint_url},
                    ),
                )

            raw_results = data.get("results", [])
            unresponsive = [
                str(e[0]) if isinstance(e, list) and e else str(e)
                for e in data.get("unresponsive_engines", [])
            ]

            normalized_results: list[SearchResult] = []
            for item in raw_results[:max_results]:
                url_str = item.get("url")
                title_str = (item.get("title") or "").strip()
                if not url_str or not title_str:
                    continue

                try:
                    res = SearchResult(
                        title=title_str,
                        url=HttpUrl(url_str),
                        snippet=(item.get("content") or "").strip(),
                        provider="searxng",
                        query=clean_query,
                        retrieved_at=datetime.now(UTC),
                        published_date=_parse_optional_date(item.get("publishedDate")),
                        score=float(item.get("score")) if item.get("score") is not None else None,
                        engine=item.get("engine"),
                        raw_metadata={
                            "engine": item.get("engine"),
                            "template": item.get("template"),
                        },
                    )
                    normalized_results.append(res)
                except Exception as exc:
                    logger.debug("Skipping invalid SearXNG search result: %s", exc)

            status = ProviderStatusEnum.OK if normalized_results else ProviderStatusEnum.EMPTY
            return SearchExecutionResult(
                results=normalized_results,
                provider_result=ProviderResult(
                    provider_name="searxng",
                    status=status,
                    items_count=len(normalized_results),
                    latency_ms=latency_ms,
                    metadata={
                        "endpoint": endpoint_url,
                        "unresponsive_engines": unresponsive,
                    },
                ),
                unresponsive_engines=unresponsive,
            )

        except (httpx.ConnectError, httpx.NetworkError) as exc:
            latency_ms = (time.monotonic() - start_time) * 1000.0
            err_msg = (
                f"SearXNG service is unreachable at {endpoint_url}. "
                "Ensure container is running via 'docker compose up -d searxng'."
            )
            logger.warning(err_msg)
            return SearchExecutionResult(
                results=[],
                provider_result=ProviderResult(
                    provider_name="searxng",
                    status=ProviderStatusEnum.FAILED,
                    items_count=0,
                    error_code="SERVICE_UNREACHABLE",
                    error_message=err_msg,
                    latency_ms=latency_ms,
                    metadata={"endpoint": endpoint_url, "details": str(exc)},
                ),
            )

        except (httpx.TimeoutException, TimeoutError) as exc:
            latency_ms = (time.monotonic() - start_time) * 1000.0
            err_msg = f"SearXNG query timed out after {self.timeout_seconds}s: {exc}"
            logger.warning(err_msg)
            return SearchExecutionResult(
                results=[],
                provider_result=ProviderResult(
                    provider_name="searxng",
                    status=ProviderStatusEnum.FAILED,
                    items_count=0,
                    error_code="TIMEOUT",
                    error_message=err_msg,
                    latency_ms=latency_ms,
                    metadata={"endpoint": endpoint_url},
                ),
            )

        finally:
            if self._external_client is None:
                client.close()


class TavilyClient:
    """HTTP client for querying Tavily search API with basic depth controls."""

    def __init__(
        self,
        api_key: str | None = None,
        http_client: httpx.Client | None = None,
        base_url: str = "https://api.tavily.com",
        search_depth: str = "basic",
        budget_tracker: Any | None = None,
    ) -> None:
        self.api_key = api_key
        if self.api_key:
            register_secret(self.api_key)
        self._external_client = http_client
        self.base_url = base_url.rstrip("/")
        self.search_depth = search_depth
        self.budget_tracker = budget_tracker

    def _get_client(self) -> httpx.Client:
        if self._external_client is not None:
            return self._external_client
        return httpx.Client(
            timeout=httpx.Timeout(15.0, connect=10.0),
            follow_redirects=False,
            headers={"User-Agent": "FutureScienceShortsEngine/1.0"},
        )

    def check_health(self) -> bool:
        """Check if Tavily client is configured and endpoint is reachable."""
        if not self.api_key:
            return False
        client = self._get_client()
        try:
            resp = client.get(self.base_url)
            return resp.status_code < 500
        except Exception:
            return False
        finally:
            if self._external_client is None:
                client.close()

    def search(
        self,
        query: str,
        max_results: int = 10,
    ) -> SearchExecutionResult:
        """Execute a Tavily web search using explicit basic depth."""
        if not self.api_key:
            err_msg = "Tavily search client is disabled: missing TAVILY_API_KEY."
            return SearchExecutionResult(
                results=[],
                provider_result=ProviderResult(
                    provider_name="tavily",
                    status=ProviderStatusEnum.DISABLED,
                    items_count=0,
                    error_message=err_msg,
                ),
            )

        clean_query = query.strip()
        if not clean_query:
            return SearchExecutionResult(
                results=[],
                provider_result=ProviderResult(
                    provider_name="tavily",
                    status=ProviderStatusEnum.EMPTY,
                    items_count=0,
                ),
            )

        if self.budget_tracker is not None:
            self.budget_tracker.consume_tavily_call(search_depth=self.search_depth)

        endpoint_url = f"{self.base_url}/search"
        payload = {
            "api_key": self.api_key,
            "query": clean_query,
            "search_depth": self.search_depth,
            "max_results": max_results,
            "include_answer": False,
            "include_images": False,
            "include_raw_content": False,
        }

        extra_secrets = [self.api_key]
        start_time = time.monotonic()
        client = self._get_client()

        try:
            response = client.post(endpoint_url, json=payload)
            latency_ms = (time.monotonic() - start_time) * 1000.0

            if response.status_code == 401 or response.status_code == 403:
                err_msg = "Tavily API key unauthorized or forbidden (HTTP 401/403)."
                return SearchExecutionResult(
                    results=[],
                    provider_result=ProviderResult(
                        provider_name="tavily",
                        status=ProviderStatusEnum.FAILED,
                        items_count=0,
                        error_code="UNAUTHORIZED",
                        error_message=err_msg,
                        latency_ms=latency_ms,
                    ),
                )

            if response.status_code == 429:
                err_msg = "Tavily rate limit or credit quota exceeded (HTTP 429)."
                return SearchExecutionResult(
                    results=[],
                    provider_result=ProviderResult(
                        provider_name="tavily",
                        status=ProviderStatusEnum.DEGRADED,
                        items_count=0,
                        error_code="RATE_LIMITED",
                        error_message=err_msg,
                        latency_ms=latency_ms,
                    ),
                )

            if response.status_code != 200:
                body_safe = redact_secrets(response.text[:200], extra_secrets=extra_secrets)
                err_msg = f"Tavily returned HTTP {response.status_code}: {body_safe}"
                return SearchExecutionResult(
                    results=[],
                    provider_result=ProviderResult(
                        provider_name="tavily",
                        status=ProviderStatusEnum.FAILED,
                        items_count=0,
                        error_code=f"HTTP_{response.status_code}",
                        error_message=err_msg,
                        latency_ms=latency_ms,
                    ),
                )

            try:
                data = response.json()
            except Exception as exc:
                err_msg = f"Tavily returned non-JSON response: {redact_secrets(str(exc), extra_secrets=extra_secrets)}"
                return SearchExecutionResult(
                    results=[],
                    provider_result=ProviderResult(
                        provider_name="tavily",
                        status=ProviderStatusEnum.FAILED,
                        items_count=0,
                        error_code="INVALID_JSON",
                        error_message=err_msg,
                        latency_ms=latency_ms,
                    ),
                )

            raw_results = data.get("results", [])
            normalized_results: list[SearchResult] = []
            for item in raw_results:
                url_str = item.get("url")
                title_str = (item.get("title") or "").strip()
                if not url_str or not title_str:
                    continue

                try:
                    res = SearchResult(
                        title=title_str,
                        url=HttpUrl(url_str),
                        snippet=(item.get("content") or "").strip(),
                        provider="tavily",
                        query=clean_query,
                        retrieved_at=datetime.now(UTC),
                        published_date=_parse_optional_date(item.get("published_date")),
                        score=float(item.get("score")) if item.get("score") is not None else None,
                        raw_metadata={
                            "search_depth": self.search_depth,
                            "response_time": data.get("response_time"),
                        },
                    )
                    normalized_results.append(res)
                except Exception as exc:
                    logger.debug("Skipping invalid Tavily search result: %s", exc)

            status = ProviderStatusEnum.OK if normalized_results else ProviderStatusEnum.EMPTY
            return SearchExecutionResult(
                results=normalized_results,
                provider_result=ProviderResult(
                    provider_name="tavily",
                    status=status,
                    items_count=len(normalized_results),
                    latency_ms=latency_ms,
                    metadata={"search_depth": self.search_depth},
                ),
            )

        except (httpx.TimeoutException, TimeoutError) as exc:
            latency_ms = (time.monotonic() - start_time) * 1000.0
            err_msg = f"Tavily search request timed out: {redact_secrets(str(exc), extra_secrets=extra_secrets)}"
            return SearchExecutionResult(
                results=[],
                provider_result=ProviderResult(
                    provider_name="tavily",
                    status=ProviderStatusEnum.FAILED,
                    items_count=0,
                    error_code="TIMEOUT",
                    error_message=err_msg,
                    latency_ms=latency_ms,
                ),
            )

        except Exception as exc:
            latency_ms = (time.monotonic() - start_time) * 1000.0
            err_msg = f"Tavily search request error: {redact_secrets(str(exc), extra_secrets=extra_secrets)}"
            return SearchExecutionResult(
                results=[],
                provider_result=ProviderResult(
                    provider_name="tavily",
                    status=ProviderStatusEnum.FAILED,
                    items_count=0,
                    error_code="REQUEST_ERROR",
                    error_message=err_msg,
                    latency_ms=latency_ms,
                ),
            )

        finally:
            if self._external_client is None:
                client.close()


class WebSearchService:
    """Orchestrates web search queries following the strict policy:

    Cache -> SearXNG -> Tavily fallback (only when enabled, key present, trigger met, and budget reserved).
    """

    def __init__(
        self,
        searxng_client: SearxngClient | None = None,
        tavily_client: TavilyClient | None = None,
        cache_service: CacheService | None = None,
        budget_service: BudgetService | None = None,
        settings: Settings | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.searxng_client = searxng_client or SearxngClient(
            base_url=self.settings.SEARXNG_BASE_URL,
            timeout_seconds=self.settings.SEARXNG_TIMEOUT_SECONDS,
        )
        self.tavily_client = tavily_client or (
            TavilyClient(
                api_key=self.settings.TAVILY_API_KEY.get_secret_value()
                if self.settings.TAVILY_API_KEY
                else None,
                base_url=self.settings.TAVILY_BASE_URL,
                search_depth=self.settings.TAVILY_SEARCH_DEPTH,
            )
            if self.settings.TAVILY_ENABLED
            else None
        )
        self.cache_service = cache_service
        self.budget_service = budget_service
        self.clock = clock or _default_clock

    def search(
        self,
        query: str,
        run_id: str | None = None,
        max_results: int | None = None,
        allow_fallback: bool = True,
    ) -> SearchExecutionResult:
        """Execute search with caching and budgeted fallback.

        Search snippets are discovery leads, not verified scientific evidence.
        """
        limit = max_results or self.settings.SEARXNG_MAX_RESULTS
        clean_query = scrub_search_query(query)
        if not clean_query:
            return SearchExecutionResult(
                results=[],
                provider_result=ProviderResult(
                    provider_name="web_search",
                    status=ProviderStatusEnum.EMPTY,
                    items_count=0,
                    metadata={"reason": "empty_or_scrubbed_query"},
                ),
            )

        search_params = {"max_results": limit}

        # Step 1: Check Cache
        if self.cache_service is not None:
            cache_key, query_hash, identity = CacheService.generate_search_cache_key(
                provider="web_search",
                query=clean_query,
                search_params=search_params,
            )
            cached_data = self.cache_service.get(cache_key)
            if cached_data is not None and isinstance(cached_data, list):
                logger.debug("Web search cache hit for query: %s", clean_query)
                results: list[SearchResult] = []
                for item in cached_data:
                    try:
                        results.append(SearchResult.model_validate(item))
                    except Exception as exc:
                        logger.warning("Skipping invalid cached search result: %s", exc)

                return SearchExecutionResult(
                    results=results,
                    provider_result=ProviderResult(
                        provider_name="web_search",
                        status=ProviderStatusEnum.OK if results else ProviderStatusEnum.EMPTY,
                        items_count=len(results),
                        latency_ms=0.0,
                        metadata={"from_cache": True, "query": clean_query},
                    ),
                    from_cache=True,
                )
        else:
            cache_key, query_hash, identity = None, None, None

        # Step 2: Query SearXNG (Primary Local Search)
        searxng_result: SearchExecutionResult | None = None
        if self.settings.SEARXNG_ENABLED and self.searxng_client is not None:
            searxng_result = self.searxng_client.search(clean_query, max_results=limit)
            if searxng_result.results:
                # Cache successful results
                self._save_to_cache(cache_key, query_hash, identity, searxng_result.results)
                return searxng_result

        # Step 3: Evaluate Tavily Fallback
        # Trigger condition: SearXNG disabled, failed, or returned empty results
        searxng_failed_or_empty = (
            not self.settings.SEARXNG_ENABLED
            or searxng_result is None
            or not searxng_result.results
        )

        can_fallback = (
            allow_fallback
            and searxng_failed_or_empty
            and self.settings.TAVILY_ENABLED
            and self.settings.TAVILY_FALLBACK_ENABLED
            and self.tavily_client is not None
            and bool(self.settings.TAVILY_API_KEY)
        )

        if not can_fallback:
            return searxng_result or SearchExecutionResult(
                results=[],
                provider_result=ProviderResult(
                    provider_name="web_search",
                    status=ProviderStatusEnum.EMPTY,
                    items_count=0,
                ),
            )

        # Budget Check & Reservation for Tavily
        # 1 credit for basic, 2 for advanced
        cost_policy_units = TAVILY_PRICING_2024_08.get(self.settings.TAVILY_SEARCH_DEPTH, 1.0)
        reservation_id: str | None = None

        if self.budget_service is not None and run_id:
            try:
                reservation_id = self.budget_service.check_and_reserve(
                    run_id=run_id,
                    provider="tavily",
                    unit_type="credits",
                    estimated_units=cost_policy_units,
                )
            except BudgetExceededError as exc:
                logger.warning("Tavily fallback denied by budget: %s", exc)
                return SearchExecutionResult(
                    results=[],
                    provider_result=ProviderResult(
                        provider_name="tavily",
                        status=ProviderStatusEnum.DEGRADED,
                        items_count=0,
                        error_code="BUDGET_EXCEEDED",
                        error_message=str(exc),
                        metadata={"budget_exhausted": True},
                    ),
                    budget_exhausted=True,
                )

        # Execute Tavily Search
        logger.info("Executing Tavily fallback search for query: %s", clean_query)
        try:
            tavily_res = self.tavily_client.search(clean_query, max_results=limit)
            if self.budget_service is not None and reservation_id:
                if tavily_res.results:
                    self.budget_service.commit_reservation(
                        reservation_id, actual_units=cost_policy_units
                    )
                else:
                    self.budget_service.fail_reservation(reservation_id)

            if tavily_res.results:
                self._save_to_cache(cache_key, query_hash, identity, tavily_res.results)

            return tavily_res

        except Exception as exc:
            if self.budget_service is not None and reservation_id:
                self.budget_service.fail_reservation(reservation_id)
            safe_err = redact_text(str(exc))
            return SearchExecutionResult(
                results=[],
                provider_result=ProviderResult(
                    provider_name="tavily",
                    status=ProviderStatusEnum.FAILED,
                    items_count=0,
                    error_message=f"Tavily fallback error: {safe_err}",
                ),
            )

    def _save_to_cache(
        self,
        cache_key: str | None,
        query_hash: str | None,
        identity: dict[str, Any] | None,
        results: list[SearchResult],
    ) -> None:
        """Safely cache search results."""
        if not (self.cache_service and cache_key and query_hash and identity):
            return
        try:
            serialized = [r.model_dump(mode="json") for r in results]
            self.cache_service.set(
                cache_key=cache_key,
                provider="web_search",
                query_hash=query_hash,
                cache_identity=identity,
                response_data=serialized,
                ttl_seconds=DEFAULT_CACHE_TTL_SECONDS,
            )
        except Exception as exc:
            logger.warning("Failed to store search results in cache: %s", exc)
