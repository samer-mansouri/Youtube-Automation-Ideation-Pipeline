"""NASA topic discovery adapter (APOD metadata, bounded lookback, safe key handling, and caching)."""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
from pydantic import HttpUrl

from app.config import Settings, get_settings
from app.models.base import generate_candidate_id, normalize_canonical_url
from app.models.candidate import Candidate, CandidateProvenance, ProcessingStatus
from app.models.diagnostics import ProviderResult, ProviderStatusEnum
from app.redaction import redact_secrets, redact_text
from app.storage.cache import CacheService
from app.storage.db import DatabaseManager
from app.storage.repository import CandidateRepository

logger = logging.getLogger(__name__)

# Constants
MAX_RESPONSE_BYTES = 5 * 1024 * 1024  # 5MB response body ceiling
MAX_LOOKBACK_DAYS = 30
DEFAULT_CACHE_TTL_SECONDS = 86400  # 24 hours (historical APOD entries are immutable)


class NasaProviderError(Exception):
    """Base exception for NASA provider operations."""

    pass


class NasaProviderDisabledError(NasaProviderError):
    """Raised when the NASA provider is disabled or missing credentials without explicit demo mode."""

    pass


class NasaRateLimitError(NasaProviderError):
    """Raised when the NASA API responds with rate limiting (HTTP 429 or 403 OVER_RATE_LIMIT)."""

    pass


class NasaUpstreamError(NasaProviderError):
    """Raised when the NASA API experiences upstream 5xx errors or connectivity failure."""

    pass


class NasaResponseError(NasaProviderError):
    """Raised when the NASA API returns malformed or unexpectedly large data."""

    pass


def _default_clock() -> datetime:
    return datetime.now(UTC)


@dataclass
class NasaDiscoveryResult:
    """Outcome of a NASA discovery run."""

    candidates: list[Candidate] = field(default_factory=list)
    provider_result: ProviderResult | None = None
    from_cache: bool = False
    is_demo_key: bool = False
    disabled: bool = False


class NasaClient:
    """Client for discovering space science and extreme engineering candidates via NASA APOD metadata."""

    def __init__(
        self,
        http_client: httpx.Client | None = None,
        cache_service: CacheService | None = None,
        settings: Settings | None = None,
        clock: Callable[[], datetime] | None = None,
        db_manager: DatabaseManager | None = None,
    ) -> None:
        self._external_http_client = http_client
        self.cache_service = cache_service
        self._settings = settings
        self._clock = clock or _default_clock
        self.db_manager = db_manager

    @property
    def settings(self) -> Settings:
        return self._settings or get_settings()

    def current_time(self) -> datetime:
        now = self._clock()
        if now.tzinfo is None:
            return now.replace(tzinfo=UTC)
        return now

    def _get_http_client(self) -> httpx.Client:
        if self._external_http_client is not None:
            return self._external_http_client
        return httpx.Client(
            timeout=httpx.Timeout(15.0, connect=10.0),
            follow_redirects=False,
            headers={"User-Agent": "FutureScienceShortsEngine/1.0"},
        )

    def _resolve_auth(self) -> tuple[str | None, bool]:
        """Resolve API key and whether demo mode is explicitly active.

        Missing key cleanly disables the adapter by default.
        Demo mode is only active when NASA_ALLOW_DEMO_KEY is explicitly set to True.
        """
        if not self.settings.NASA_ENABLED:
            return None, False

        if self.settings.NASA_API_KEY and self.settings.NASA_API_KEY.get_secret_value().strip():
            key_val = self.settings.NASA_API_KEY.get_secret_value().strip()
            from app.redaction import register_secret

            register_secret(key_val)
            return key_val, False

        if self.settings.NASA_ALLOW_DEMO_KEY:
            return "DEMO_KEY", True

        return None, False

    def is_available(self) -> bool:
        """Check whether the NASA adapter is enabled and has valid authentication."""
        api_key, _ = self._resolve_auth()
        return api_key is not None

    def calculate_date_range(self, lookback_days: int | None = None) -> tuple[str, str]:
        """Calculate bounded YYYY-MM-DD start and end dates based on lookback days."""
        days = lookback_days if lookback_days is not None else self.settings.NASA_LOOKBACK_DAYS
        clamped_days = max(1, min(MAX_LOOKBACK_DAYS, days))
        now = self.current_time()
        start_dt = now - timedelta(days=clamped_days)
        return start_dt.strftime("%Y-%m-%d"), now.strftime("%Y-%m-%d")

    def normalize_entry(
        self,
        entry: dict[str, Any],
        retrieved_at: datetime | None = None,
    ) -> Candidate:
        """Normalize a raw APOD API response entry into a typed Candidate model.

        Distinguishes content/media URL from the authoritative explanation page.
        Carries publication/event date semantics explicitly.
        Preserves copyright/credit metadata without downloading any media.
        """
        now = retrieved_at or self.current_time()

        date_str = entry.get("date")
        if not date_str:
            raise NasaResponseError("NASA APOD entry missing required 'date' field.")

        try:
            pub_date = datetime.strptime(date_str, "%Y-%m-%d").replace(tzinfo=UTC)
        except ValueError as exc:
            raise NasaResponseError(f"Invalid APOD date format '{date_str}': {exc}") from exc

        # Authoritative permanent explanation page for APOD
        yymmdd = pub_date.strftime("%y%m%d")
        authoritative_url_str = f"https://apod.nasa.gov/apod/ap{yymmdd}.html"
        canonical_url_str = normalize_canonical_url(authoritative_url_str)
        candidate_id = generate_candidate_id(canonical_url_str)

        title = (entry.get("title") or "").strip()
        if not title:
            title = f"NASA Astronomy Picture of the Day ({date_str})"

        explanation = (entry.get("explanation") or "").strip()
        media_type = (entry.get("media_type") or "image").strip().lower()
        media_url = entry.get("url")
        hd_media_url = entry.get("hdurl")
        copyright_credit = entry.get("copyright")
        if copyright_credit:
            copyright_credit = str(copyright_credit).strip().replace("\n", " ")

        raw_metadata: dict[str, Any] = {
            "apod_date": date_str,
            "media_type": media_type,
            "media_url": media_url,
            "hd_media_url": hd_media_url,
            "copyright": copyright_credit,
            "authoritative_page_url": canonical_url_str,
            "curation_notice": (
                "APOD date represents NASA curation/feature date, "
                "not necessarily the date of the underlying discovery or observation."
            ),
        }

        provenance = CandidateProvenance(
            provider_name="nasa",
            provider_item_id=f"apod:{date_str}",
            retrieved_at=now,
            raw_metadata=raw_metadata,
        )

        return Candidate(
            id=candidate_id,
            provider="nasa",
            source="nasa_apod",
            canonical_url=HttpUrl(canonical_url_str),
            title=title,
            summary=explanation,
            published_at=pub_date,
            retrieved_at=now,
            category="space",
            provenance=[provenance],
            status=ProcessingStatus.DISCOVERED,
        )

    def discover(
        self,
        lookback_days: int | None = None,
        persist: bool = True,
    ) -> NasaDiscoveryResult:
        """Discover candidates from NASA APOD within the bounded lookback window.

        Respects caching, safe authentication, size limits, and per-provider fault isolation.
        """
        api_key, is_demo_key = self._resolve_auth()
        if api_key is None:
            msg = (
                "NASA adapter is disabled: NASA_API_KEY is not configured and "
                "NASA_ALLOW_DEMO_KEY is not set to true."
            )
            logger.info(msg)
            return NasaDiscoveryResult(
                candidates=[],
                provider_result=ProviderResult(
                    provider_name="nasa",
                    status=ProviderStatusEnum.DISABLED,
                    items_count=0,
                    error_message=msg,
                    metadata={"reason": "missing_credentials_and_demo_disabled"},
                ),
                disabled=True,
            )

        start_date, end_date = self.calculate_date_range(lookback_days)
        search_params = {"start_date": start_date, "end_date": end_date}

        # Check Cache
        if self.cache_service is not None:
            cache_key, query_hash, identity = CacheService.generate_search_cache_key(
                provider="nasa",
                query="apod",
                search_params=search_params,
            )
            cached_entries = self.cache_service.get(cache_key)
            if cached_entries is not None and isinstance(cached_entries, list):
                logger.debug("NASA APOD cache hit for range %s to %s", start_date, end_date)
                candidates: list[Candidate] = []
                for item in cached_entries:
                    try:
                        candidates.append(self.normalize_entry(item))
                    except Exception as exc:
                        logger.warning("Skipping malformed cached APOD entry: %s", exc)

                if persist and self.db_manager and candidates:
                    self._persist_candidates(candidates)

                return NasaDiscoveryResult(
                    candidates=candidates,
                    provider_result=ProviderResult(
                        provider_name="nasa",
                        status=ProviderStatusEnum.OK if candidates else ProviderStatusEnum.EMPTY,
                        items_count=len(candidates),
                        latency_ms=0.0,
                        metadata={
                            "start_date": start_date,
                            "end_date": end_date,
                            "from_cache": True,
                            "is_demo_key": is_demo_key,
                        },
                    ),
                    from_cache=True,
                    is_demo_key=is_demo_key,
                )
        else:
            cache_key, query_hash, identity = None, None, None

        # Execute HTTP Request strictly against official NASA endpoint
        endpoint_url = (
            f"{self.settings.NASA_BASE_URL.rstrip('/')}{self.settings.NASA_APOD_ENDPOINT}"
        )
        req_params = {
            "api_key": api_key,
            "start_date": start_date,
            "end_date": end_date,
            "thumbs": "true",
        }

        extra_secrets = [api_key] if api_key and api_key != "DEMO_KEY" else None

        # Redacted query parameters for safe logging and diagnostics
        safe_metadata = {
            "start_date": start_date,
            "end_date": end_date,
            "endpoint": redact_text(endpoint_url, extra_secrets=extra_secrets),
            "is_demo_key": is_demo_key,
        }

        start_time = time.monotonic()
        client = self._get_http_client()

        try:
            response = client.get(endpoint_url, params=req_params)
            duration_ms = (time.monotonic() - start_time) * 1000.0

            # Verify response size
            content_len_header = response.headers.get("content-length")
            if content_len_header and int(content_len_header) > MAX_RESPONSE_BYTES:
                raise NasaResponseError(
                    f"Response size {content_len_header} exceeds ceiling of {MAX_RESPONSE_BYTES} bytes."
                )

            body_bytes = response.content
            if len(body_bytes) > MAX_RESPONSE_BYTES:
                raise NasaResponseError(
                    f"Response body {len(body_bytes)} exceeds ceiling of {MAX_RESPONSE_BYTES} bytes."
                )

            # Handle HTTP errors
            if response.status_code == 429:
                err_msg = "NASA API rate limit exceeded (HTTP 429)."
                logger.warning(err_msg)
                return NasaDiscoveryResult(
                    candidates=[],
                    provider_result=ProviderResult(
                        provider_name="nasa",
                        status=ProviderStatusEnum.DEGRADED,
                        items_count=0,
                        error_code="RATE_LIMITED",
                        error_message=err_msg,
                        latency_ms=duration_ms,
                        metadata=safe_metadata,
                    ),
                    is_demo_key=is_demo_key,
                )

            if response.status_code == 403:
                # Could be invalid key or OVER_RATE_LIMIT
                body_text = response.text
                safe_text = redact_secrets(body_text, extra_secrets=extra_secrets)
                if "OVER_RATE_LIMIT" in safe_text:
                    err_msg = "NASA API rate limit exceeded (HTTP 403 OVER_RATE_LIMIT)."
                    error_code = "RATE_LIMITED"
                    status = ProviderStatusEnum.DEGRADED
                else:
                    err_msg = f"NASA API key forbidden or invalid (HTTP 403): {safe_text[:200]}"
                    error_code = "FORBIDDEN"
                    status = ProviderStatusEnum.FAILED

                logger.warning(redact_secrets(err_msg, extra_secrets=extra_secrets))
                return NasaDiscoveryResult(
                    candidates=[],
                    provider_result=ProviderResult(
                        provider_name="nasa",
                        status=status,
                        items_count=0,
                        error_code=error_code,
                        error_message=err_msg,
                        latency_ms=duration_ms,
                        metadata=safe_metadata,
                    ),
                    is_demo_key=is_demo_key,
                )

            if response.status_code >= 500:
                err_msg = f"NASA API server error (HTTP {response.status_code})."
                logger.warning(err_msg)
                return NasaDiscoveryResult(
                    candidates=[],
                    provider_result=ProviderResult(
                        provider_name="nasa",
                        status=ProviderStatusEnum.FAILED,
                        items_count=0,
                        error_code=f"HTTP_{response.status_code}",
                        error_message=err_msg,
                        latency_ms=duration_ms,
                        metadata=safe_metadata,
                    ),
                    is_demo_key=is_demo_key,
                )

            if response.status_code != 200:
                err_msg = f"NASA API returned unexpected HTTP status {response.status_code}."
                logger.warning(err_msg)
                return NasaDiscoveryResult(
                    candidates=[],
                    provider_result=ProviderResult(
                        provider_name="nasa",
                        status=ProviderStatusEnum.FAILED,
                        items_count=0,
                        error_code=f"HTTP_{response.status_code}",
                        error_message=err_msg,
                        latency_ms=duration_ms,
                        metadata=safe_metadata,
                    ),
                    is_demo_key=is_demo_key,
                )

            # Parse JSON
            try:
                data = response.json()
            except Exception as exc:
                safe_err = redact_secrets(str(exc))
                err_msg = f"NASA API returned non-JSON response: {safe_err}"
                logger.error(err_msg)
                return NasaDiscoveryResult(
                    candidates=[],
                    provider_result=ProviderResult(
                        provider_name="nasa",
                        status=ProviderStatusEnum.FAILED,
                        items_count=0,
                        error_code="INVALID_JSON",
                        error_message=err_msg,
                        latency_ms=duration_ms,
                        metadata=safe_metadata,
                    ),
                    is_demo_key=is_demo_key,
                )

            if isinstance(data, dict):
                entries = [data]
            elif isinstance(data, list):
                entries = data
            else:
                err_msg = f"Unexpected APOD response structure: expected list or dict, got {type(data).__name__}"
                return NasaDiscoveryResult(
                    candidates=[],
                    provider_result=ProviderResult(
                        provider_name="nasa",
                        status=ProviderStatusEnum.FAILED,
                        items_count=0,
                        error_code="UNEXPECTED_DATA_STRUCTURE",
                        error_message=err_msg,
                        latency_ms=duration_ms,
                        metadata=safe_metadata,
                    ),
                    is_demo_key=is_demo_key,
                )

            # Store in cache
            if self.cache_service is not None and cache_key and query_hash and identity:
                try:
                    self.cache_service.set(
                        cache_key=cache_key,
                        provider="nasa",
                        query_hash=query_hash,
                        cache_identity=identity,
                        response_data=entries,
                        ttl_seconds=DEFAULT_CACHE_TTL_SECONDS,
                    )
                except Exception as exc:
                    logger.warning("Failed to write APOD response to cache: %s", exc)

            # Normalize entries
            candidates = []
            for item in entries:
                try:
                    candidates.append(self.normalize_entry(item))
                except Exception as exc:
                    logger.warning("Skipping invalid APOD entry: %s", redact_secrets(str(exc)))

            if persist and self.db_manager and candidates:
                self._persist_candidates(candidates)

            status_enum = ProviderStatusEnum.OK if candidates else ProviderStatusEnum.EMPTY
            return NasaDiscoveryResult(
                candidates=candidates,
                provider_result=ProviderResult(
                    provider_name="nasa",
                    status=status_enum,
                    items_count=len(candidates),
                    latency_ms=duration_ms,
                    metadata=safe_metadata,
                ),
                from_cache=False,
                is_demo_key=is_demo_key,
            )

        except (httpx.TimeoutException, TimeoutError) as exc:
            duration_ms = (time.monotonic() - start_time) * 1000.0
            err_msg = f"NASA API request timed out: {redact_secrets(str(exc))}"
            logger.warning(err_msg)
            return NasaDiscoveryResult(
                candidates=[],
                provider_result=ProviderResult(
                    provider_name="nasa",
                    status=ProviderStatusEnum.FAILED,
                    items_count=0,
                    error_code="TIMEOUT",
                    error_message=err_msg,
                    latency_ms=duration_ms,
                    metadata=safe_metadata,
                ),
                is_demo_key=is_demo_key,
            )

        except (httpx.RequestError, NasaResponseError) as exc:
            duration_ms = (time.monotonic() - start_time) * 1000.0
            err_msg = f"NASA API request error: {redact_secrets(str(exc))}"
            logger.warning(err_msg)
            return NasaDiscoveryResult(
                candidates=[],
                provider_result=ProviderResult(
                    provider_name="nasa",
                    status=ProviderStatusEnum.FAILED,
                    items_count=0,
                    error_code="REQUEST_ERROR",
                    error_message=err_msg,
                    latency_ms=duration_ms,
                    metadata=safe_metadata,
                ),
                is_demo_key=is_demo_key,
            )

        finally:
            # If we created a temporary client, close it
            if self._external_http_client is None:
                client.close()

    def load_from_fixture(
        self,
        fixture_path: Path,
        persist: bool = True,
    ) -> NasaDiscoveryResult:
        """Ingest candidates directly from an offline JSON fixture with zero network activity."""
        if not fixture_path.exists():
            raise FileNotFoundError(f"NASA fixture file not found: {fixture_path}")

        with fixture_path.open("r", encoding="utf-8") as f:
            data = json.load(f)

        entries = data if isinstance(data, list) else [data]
        candidates = []
        for item in entries:
            try:
                candidates.append(self.normalize_entry(item))
            except Exception as exc:
                logger.warning("Skipping invalid fixture entry: %s", exc)

        if persist and self.db_manager and candidates:
            self._persist_candidates(candidates)

        return NasaDiscoveryResult(
            candidates=candidates,
            provider_result=ProviderResult(
                provider_name="nasa",
                status=ProviderStatusEnum.OK if candidates else ProviderStatusEnum.EMPTY,
                items_count=len(candidates),
                latency_ms=0.0,
                metadata={"from_fixture": True, "fixture_path": str(fixture_path)},
            ),
            from_cache=False,
            is_demo_key=False,
        )

    def check_health(self, live: bool = False) -> dict[str, Any]:
        """Check provider health and configuration.

        In offline mode (live=False), validates configuration and endpoint URL syntax.
        In live mode (live=True), performs an authenticated HEAD/GET request.
        """
        api_key, is_demo_key = self._resolve_auth()
        configured = api_key is not None
        endpoint_url = (
            f"{self.settings.NASA_BASE_URL.rstrip('/')}{self.settings.NASA_APOD_ENDPOINT}"
        )

        if not self.settings.NASA_ENABLED:
            return {
                "status": "disabled",
                "configured": False,
                "is_demo_key": False,
                "endpoint": endpoint_url,
                "detail": "NASA provider is disabled in settings.",
            }

        if not configured:
            return {
                "status": "disabled",
                "configured": False,
                "is_demo_key": False,
                "endpoint": endpoint_url,
                "detail": "Missing NASA_API_KEY and NASA_ALLOW_DEMO_KEY is false.",
            }

        if not live:
            mode_desc = "demo_key" if is_demo_key else "api_key"
            return {
                "status": "ok",
                "configured": True,
                "is_demo_key": is_demo_key,
                "endpoint": endpoint_url,
                "detail": f"Configuration valid ({mode_desc}, offline check).",
            }

        # Live health check: fetch today's APOD metadata
        client = self._get_http_client()
        try:
            start_time = time.monotonic()
            resp = client.get(endpoint_url, params={"api_key": api_key, "count": 1})
            dur_ms = (time.monotonic() - start_time) * 1000.0
            if resp.status_code == 200:
                return {
                    "status": "ok",
                    "configured": True,
                    "is_demo_key": is_demo_key,
                    "endpoint": endpoint_url,
                    "latency_ms": dur_ms,
                    "detail": "APOD endpoint reachable and authenticated.",
                }
            return {
                "status": "degraded" if resp.status_code in (403, 429) else "failed",
                "configured": True,
                "is_demo_key": is_demo_key,
                "endpoint": endpoint_url,
                "status_code": resp.status_code,
                "latency_ms": dur_ms,
                "detail": f"NASA API returned HTTP {resp.status_code}.",
            }
        except Exception as exc:
            return {
                "status": "failed",
                "configured": True,
                "is_demo_key": is_demo_key,
                "endpoint": endpoint_url,
                "detail": f"Live health check failed: {redact_secrets(str(exc))}",
            }
        finally:
            if self._external_http_client is None:
                client.close()

    def _persist_candidates(self, candidates: list[Candidate]) -> int:
        """Upsert discovered candidates and append sighting provenance to local SQLite."""
        if self.cache_service and getattr(self.cache_service, "session", None) is not None:
            session = self.cache_service.session
            repo = CandidateRepository(session)
            for cand in candidates:
                raw_sighting = cand.provenance[0].raw_metadata if cand.provenance else {}
                repo.upsert_candidate(candidate=cand, raw_sighting=raw_sighting)
            session.flush()
            return len(candidates)

        if not self.db_manager:
            return 0

        persisted_count = 0
        with self.db_manager.session() as session:
            repo = CandidateRepository(session)
            for cand in candidates:
                raw_sighting = cand.provenance[0].raw_metadata if cand.provenance else {}
                repo.upsert_candidate(candidate=cand, raw_sighting=raw_sighting)
                persisted_count += 1
            session.commit()

        return persisted_count
