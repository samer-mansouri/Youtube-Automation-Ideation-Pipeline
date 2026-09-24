"""YouTube Data API v3 research adapter for public comparison signals and quota management."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

import httpx
from pydantic import HttpUrl

from app.config import Settings, get_settings
from app.models.base import utc_now
from app.models.candidate import Candidate, ProcessingStatus
from app.models.diagnostics import ProviderResult, ProviderStatusEnum
from app.models.youtube import (
    YouTubeComparisonSignals,
    YouTubeEnrichmentResult,
    YouTubeVideoMetadata,
)
from app.providers.youtube_metrics import (
    classify_short_heuristic,
    compute_comparison_signals,
    parse_iso8601_duration,
)
from app.storage.budget import (
    YOUTUBE_QUOTA_POLICY_VERSION,
    BudgetExceededError,
    BudgetService,
)
from app.storage.cache import CacheService


class YouTubeError(Exception):
    """Base exception for YouTube adapter operations."""

    pass


class YouTubeAuthError(YouTubeError):
    """Raised when YouTube API returns authentication or key errors."""

    pass


class YouTubeQuotaExhaustedError(YouTubeError):
    """Raised when the YouTube API quota is exceeded (HTTP 403 quotaExceeded)."""

    pass


class YouTubeTimeoutError(YouTubeError):
    """Raised when a request to the YouTube API times out."""

    pass


class YouTubeClient:
    """Read-only HTTP client for YouTube Data API v3 endpoints (search.list and videos.list).

    Adheres strictly to the principle of zero credential leakage in logs or exceptions.
    """

    def __init__(
        self,
        api_key: str | None = None,
        base_url: str | None = None,
        http_client: httpx.Client | None = None,
        timeout_seconds: float = 15.0,
        budget_tracker: Any | None = None,
    ) -> None:
        self.api_key = api_key
        self.base_url = (base_url or "https://www.googleapis.com/youtube/v3").rstrip("/")
        self._external_client = http_client
        self.timeout_seconds = timeout_seconds
        self.budget_tracker = budget_tracker

    def _get_client(self) -> httpx.Client:
        if self._external_client is not None:
            return self._external_client
        return httpx.Client(timeout=self.timeout_seconds)

    def check_health(self, live: bool = False) -> dict[str, Any]:
        """Check YouTube API configuration and endpoint reachability."""
        if not self.api_key or not self.api_key.strip():
            return {"status": "disabled", "detail": "Missing or empty YOUTUBE_API_KEY."}
        if not live:
            return {"status": "ok", "detail": "Configuration valid (offline check)."}
        client = self._get_client()
        try:
            resp = client.get(
                f"{self.base_url}/videos",
                params={
                    "part": "id",
                    "chart": "mostPopular",
                    "maxResults": 1,
                    "key": self.api_key,
                },
            )
            if resp.status_code == 200:
                return {"status": "ok", "detail": "YouTube Data API reachable and key accepted."}
            err_data = {}
            try:
                err_data = resp.json().get("error", {})
            except Exception:
                pass
            return {
                "status": "failed",
                "detail": err_data.get("message", f"HTTP {resp.status_code}"),
            }
        except Exception as exc:
            return {"status": "failed", "detail": str(exc)}
        finally:
            if self._external_client is None:
                client.close()

    def search_video_ids(
        self,
        query: str,
        max_results: int = 10,
        published_after: datetime | None = None,
        relevance_language: str = "en",
    ) -> list[str]:
        """Query search.list for public video IDs matching a candidate topic query."""
        if not self.api_key or not self.api_key.strip():
            raise YouTubeAuthError("Cannot query YouTube: missing or empty YOUTUBE_API_KEY.")

        if self.budget_tracker is not None:
            self.budget_tracker.consume_youtube_units(method="search.list", cost=100)

        params: dict[str, Any] = {
            "part": "id",
            "type": "video",
            "q": query,
            "maxResults": max_results,
            "relevanceLanguage": relevance_language,
            "key": self.api_key,
        }
        if published_after:
            params["publishedAfter"] = published_after.strftime("%Y-%m-%dT%H:%M:%SZ")

        client = self._get_client()
        try:
            url = f"{self.base_url}/search"
            response = client.get(url, params=params)
            self._check_response_errors(response)
            data = response.json()
            items = data.get("items", [])
            video_ids = [
                item["id"]["videoId"]
                for item in items
                if isinstance(item.get("id"), dict) and "videoId" in item["id"]
            ]
            return video_ids
        except httpx.TimeoutException as exc:
            raise YouTubeTimeoutError(
                f"YouTube search request timed out for query '{query}'."
            ) from exc
        except (YouTubeAuthError, YouTubeQuotaExhaustedError):
            raise
        except Exception as exc:
            if type(exc).__name__ == "BatchBudgetExhaustedError":
                raise
            raise YouTubeError(f"YouTube search request failed: {type(exc).__name__}") from exc

        finally:
            if self._external_client is None:
                client.close()

    def get_videos_details(self, video_ids: list[str]) -> list[YouTubeVideoMetadata]:
        """Query videos.list for public metadata and statistics, batching up to 50 IDs."""
        if not video_ids:
            return []
        if not self.api_key or not self.api_key.strip():
            raise YouTubeAuthError("Cannot query YouTube: missing or empty YOUTUBE_API_KEY.")

        # Batch in chunks of 50
        all_metadata: list[YouTubeVideoMetadata] = []
        client = self._get_client()
        try:
            for i in range(0, len(video_ids), 50):
                if self.budget_tracker is not None:
                    self.budget_tracker.consume_youtube_units(method="videos.list", cost=1)

                chunk = video_ids[i : i + 50]
                params = {
                    "part": "snippet,contentDetails,statistics",
                    "id": ",".join(chunk),
                    "key": self.api_key,
                }
                url = f"{self.base_url}/videos"
                response = client.get(url, params=params)
                self._check_response_errors(response)
                data = response.json()
                items = data.get("items", [])

                for item in items:
                    vid = item.get("id")
                    if not vid:
                        continue
                    snippet = item.get("snippet", {})
                    content_details = item.get("contentDetails", {})
                    statistics = item.get("statistics", {})

                    pub_str = snippet.get("publishedAt")
                    if pub_str:
                        pub_dt = datetime.fromisoformat(pub_str.replace("Z", "+00:00"))
                    else:
                        pub_dt = utc_now()

                    duration_iso = content_details.get("duration")
                    duration_sec = parse_iso8601_duration(duration_iso)
                    is_short = classify_short_heuristic(duration_sec)

                    # Public statistics (can be hidden or missing)
                    view_count = int(statistics["viewCount"]) if "viewCount" in statistics else None
                    like_count = int(statistics["likeCount"]) if "likeCount" in statistics else None
                    comment_count = (
                        int(statistics["commentCount"]) if "commentCount" in statistics else None
                    )

                    metadata = YouTubeVideoMetadata(
                        video_id=vid,
                        title=snippet.get("title", "Untitled Video"),
                        channel_id=snippet.get("channelId", ""),
                        channel_title=snippet.get("channelTitle", ""),
                        published_at=pub_dt,
                        duration_seconds=duration_sec,
                        duration_iso=duration_iso,
                        is_short_heuristic=is_short,
                        view_count=view_count,
                        like_count=like_count,
                        comment_count=comment_count,
                        url=HttpUrl(f"https://www.youtube.com/watch?v={vid}"),
                    )
                    all_metadata.append(metadata)

            return all_metadata
        except httpx.TimeoutException as exc:
            raise YouTubeTimeoutError("YouTube videos.list request timed out.") from exc
        except (YouTubeAuthError, YouTubeQuotaExhaustedError):
            raise
        except Exception as exc:
            if type(exc).__name__ == "BatchBudgetExhaustedError":
                raise
            raise YouTubeError(f"YouTube videos.list request failed: {type(exc).__name__}") from exc

        finally:
            if self._external_client is None:
                client.close()

    def _check_response_errors(self, response: httpx.Response) -> None:
        """Inspect HTTP response for YouTube-specific error codes while protecting credentials."""
        if response.status_code == 200:
            return

        error_data = {}
        try:
            error_data = response.json().get("error", {})
        except Exception:
            pass

        errors = error_data.get("errors", [])
        reasons = [e.get("reason", "") for e in errors if isinstance(e, dict)]

        if "quotaExceeded" in reasons or response.status_code == 429:
            raise YouTubeQuotaExhaustedError("YouTube Data API quota exceeded (quotaExceeded).")

        if "keyInvalid" in reasons or "badRequest" in reasons or response.status_code in (401, 403):
            if any(r in ("keyInvalid", "forbidden", "accessNotConfigured") for r in reasons):
                raise YouTubeAuthError(f"YouTube authentication failed: {reasons}.")

        raise YouTubeError(
            f"YouTube API returned HTTP {response.status_code}: {error_data.get('message', 'Unknown error')}"
        )


class YouTubeEnrichmentService:
    """Orchestrates public metadata comparison research for the frozen shortlist.

    Constraints strictly enforced:
    - Accepts ONLY the frozen shortlist (default top 5 candidates).
    - Never contacts outside candidates or refilled candidates.
    - Manages two-phase budget reservation for search and details separately.
    - Checks local cache before network requests (cache hits spend 0 quota).
    - Preserves classification as heuristic / unknown. Never fabricates private analytics.
    """

    def __init__(
        self,
        client: YouTubeClient | None = None,
        cache_service: CacheService | None = None,
        budget_service: BudgetService | None = None,
        settings: Settings | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.client = client or (
            YouTubeClient(
                api_key=self.settings.YOUTUBE_API_KEY.get_secret_value()
                if self.settings.YOUTUBE_API_KEY
                else None,
                base_url=self.settings.YOUTUBE_BASE_URL,
            )
            if self.settings.YOUTUBE_ENABLED
            else None
        )
        self.cache_service = cache_service
        self.budget_service = budget_service
        self.clock = clock or utc_now

    def enrich_shortlist(
        self,
        candidates: list[Candidate],
        run_id: str | None = None,
    ) -> tuple[list[Candidate], list[YouTubeEnrichmentResult], ProviderResult]:
        """Enrich the frozen top candidates with YouTube public comparison signals.

        Returns:
            (all_candidates, enrichment_results, overall_provider_result)
        """
        now = self.clock()
        active_run_id = run_id or f"run_{now.strftime('%Y%m%d_%H%M%S')}"
        top_n = self.settings.YOUTUBE_ENRICH_TOP_N

        if not candidates:
            return (
                [],
                [],
                ProviderResult(
                    provider_name="youtube",
                    status=ProviderStatusEnum.EMPTY,
                    items_count=0,
                    metadata={"reason": "empty_candidates_input"},
                ),
            )

        # Separate frozen shortlist from outside candidates
        shortlist = [c.model_copy(deep=True) for c in candidates[:top_n]]
        outside_candidates = [c.model_copy(deep=True) for c in candidates[top_n:]]

        # Check if service is disabled or missing credentials
        if not self.settings.YOUTUBE_ENABLED or not self.client or not self.client.api_key:
            provider_result = ProviderResult(
                provider_name="youtube",
                status=ProviderStatusEnum.DISABLED
                if not self.settings.YOUTUBE_ENABLED
                else ProviderStatusEnum.DEGRADED,
                items_count=0,
                metadata={"reason": "missing_api_key_or_disabled"},
            )
            results = [
                YouTubeEnrichmentResult(
                    candidate_id=c.id,
                    query=c.title,
                    data_completeness="none",
                    preliminary_rank=idx + 1,
                    preliminary_score=c.preliminary_score,
                    provider_result=provider_result,
                )
                for idx, c in enumerate(shortlist)
            ]
            return shortlist + outside_candidates, results, provider_result

        enrichment_results: list[YouTubeEnrichmentResult] = []
        quota_exhausted = False
        total_items_retrieved = 0
        overall_status = ProviderStatusEnum.OK
        lookback_dt = now - timedelta(days=self.settings.YOUTUBE_LOOKBACK_DAYS)

        for idx, candidate in enumerate(shortlist):
            preliminary_rank = idx + 1
            query = candidate.title.strip()
            cache_key, query_hash, identity = CacheService.generate_search_cache_key(
                provider="youtube",
                query=query,
                search_params={
                    "lang": self.settings.YOUTUBE_RELEVANCE_LANGUAGE,
                    "lookback_days": self.settings.YOUTUBE_LOOKBACK_DAYS,
                },
            )

            cached_data = None
            if self.cache_service is not None:
                cached_data = self.cache_service.get(cache_key)

            if cached_data is not None:
                # CACHE HIT: zero quota spent
                raw_videos = cached_data.get("videos", [])
                videos = [YouTubeVideoMetadata.model_validate(v) for v in raw_videos]
                signals = compute_comparison_signals(
                    videos,
                    now,
                    lookback_days=self.settings.YOUTUBE_LOOKBACK_DAYS,
                    min_age_days=self.settings.YOUTUBE_MIN_AGE_DAYS,
                )
                completeness = (
                    "complete"
                    if videos and signals.valid_views_count == len(videos)
                    else ("partial" if videos else "none")
                )
                enriched_score = self._compute_enriched_score(candidate.preliminary_score, signals)

                candidate.enriched_score = enriched_score
                candidate.status = (
                    ProcessingStatus.ENRICHED if enriched_score is not None else candidate.status
                )
                self._update_candidate_score_details(candidate, signals, from_cache=True)

                res = YouTubeEnrichmentResult(
                    candidate_id=candidate.id,
                    query=query,
                    videos=videos,
                    signals=signals,
                    data_completeness=completeness,
                    preliminary_rank=preliminary_rank,
                    preliminary_score=candidate.preliminary_score,
                    enriched_score=enriched_score,
                    from_cache=True,
                    search_attempts_spent=0,
                    details_attempts_spent=0,
                    quota_policy_version=YOUTUBE_QUOTA_POLICY_VERSION,
                )
                enrichment_results.append(res)
                total_items_retrieved += len(videos)
                continue

            # CACHE MISS: check quota exhaustion flag
            if quota_exhausted:
                # Quota already exhausted in earlier candidate: leave unenriched, do not contact
                res = YouTubeEnrichmentResult(
                    candidate_id=candidate.id,
                    query=query,
                    data_completeness="failed",
                    preliminary_rank=preliminary_rank,
                    preliminary_score=candidate.preliminary_score,
                    quota_policy_version=YOUTUBE_QUOTA_POLICY_VERSION,
                )
                enrichment_results.append(res)
                continue

            # 1. Reserve budget for search request
            search_reservation_id = None
            if self.budget_service is not None:
                try:
                    search_reservation_id = self.budget_service.check_and_reserve(
                        run_id=active_run_id,
                        provider="youtube",
                        unit_type="search",
                        estimated_units=1.0,
                    )
                except BudgetExceededError as exc:
                    quota_exhausted = True
                    overall_status = ProviderStatusEnum.DEGRADED
                    res = YouTubeEnrichmentResult(
                        candidate_id=candidate.id,
                        query=query,
                        data_completeness="failed",
                        preliminary_rank=preliminary_rank,
                        preliminary_score=candidate.preliminary_score,
                        provider_result=ProviderResult(
                            provider_name="youtube",
                            status=ProviderStatusEnum.DEGRADED,
                            items_count=0,
                            error_code="BUDGET_EXCEEDED",
                            error_message=str(exc),
                        ),
                        quota_policy_version=YOUTUBE_QUOTA_POLICY_VERSION,
                    )
                    enrichment_results.append(res)
                    continue

            # 2. Execute search API call
            video_ids: list[str] = []
            search_spent = 1
            details_spent = 0
            try:
                video_ids = self.client.search_video_ids(
                    query=query,
                    max_results=self.settings.YOUTUBE_SEARCH_MAX_RESULTS,
                    published_after=lookback_dt,
                    relevance_language=self.settings.YOUTUBE_RELEVANCE_LANGUAGE,
                )
                if self.budget_service and search_reservation_id:
                    self.budget_service.commit_reservation(search_reservation_id, actual_units=1.0)
            except YouTubeQuotaExhaustedError as exc:
                quota_exhausted = True
                overall_status = ProviderStatusEnum.DEGRADED
                if self.budget_service and search_reservation_id:
                    self.budget_service.commit_reservation(search_reservation_id, actual_units=1.0)
                res = YouTubeEnrichmentResult(
                    candidate_id=candidate.id,
                    query=query,
                    data_completeness="failed",
                    preliminary_rank=preliminary_rank,
                    preliminary_score=candidate.preliminary_score,
                    search_attempts_spent=search_spent,
                    provider_result=ProviderResult(
                        provider_name="youtube",
                        status=ProviderStatusEnum.DEGRADED,
                        items_count=0,
                        error_code="QUOTA_EXHAUSTED",
                        error_message=str(exc),
                    ),
                    quota_policy_version=YOUTUBE_QUOTA_POLICY_VERSION,
                )
                enrichment_results.append(res)
                continue
            except Exception as exc:
                if self.budget_service and search_reservation_id:
                    self.budget_service.fail_reservation(
                        search_reservation_id, error_code=type(exc).__name__
                    )
                res = YouTubeEnrichmentResult(
                    candidate_id=candidate.id,
                    query=query,
                    data_completeness="failed",
                    preliminary_rank=preliminary_rank,
                    preliminary_score=candidate.preliminary_score,
                    search_attempts_spent=search_spent,
                    provider_result=ProviderResult(
                        provider_name="youtube",
                        status=ProviderStatusEnum.FAILED,
                        items_count=0,
                        error_code=type(exc).__name__,
                        error_message=str(exc),
                    ),
                    quota_policy_version=YOUTUBE_QUOTA_POLICY_VERSION,
                )
                enrichment_results.append(res)
                continue

            # 3. Reserve budget and fetch details if video IDs found
            videos: list[YouTubeVideoMetadata] = []
            if video_ids:
                details_reservation_id = None
                if self.budget_service is not None:
                    try:
                        details_reservation_id = self.budget_service.check_and_reserve(
                            run_id=active_run_id,
                            provider="youtube",
                            unit_type="details",
                            estimated_units=1.0,
                        )
                    except BudgetExceededError:
                        # Search succeeded but details budget exceeded
                        overall_status = ProviderStatusEnum.DEGRADED
                        details_reservation_id = None

                if self.budget_service is None or details_reservation_id is not None:
                    try:
                        videos = self.client.get_videos_details(video_ids)
                        details_spent = 1
                        if self.budget_service and details_reservation_id:
                            self.budget_service.commit_reservation(
                                details_reservation_id, actual_units=1.0
                            )
                    except Exception as exc:
                        if self.budget_service and details_reservation_id:
                            self.budget_service.fail_reservation(
                                details_reservation_id, error_code=type(exc).__name__
                            )

            # 4. Cache search and details payload
            if self.cache_service is not None:
                cache_payload = {
                    "query": query,
                    "videos": [v.model_dump(mode="json") for v in videos],
                }
                self.cache_service.set(
                    cache_key=cache_key,
                    provider="youtube",
                    query_hash=query_hash,
                    cache_identity=identity,
                    response_data=cache_payload,
                    ttl_seconds=self.settings.YOUTUBE_CACHE_TTL_HOURS * 3600,
                )

            # 5. Compute signals and update scores
            signals = compute_comparison_signals(
                videos,
                now,
                lookback_days=self.settings.YOUTUBE_LOOKBACK_DAYS,
                min_age_days=self.settings.YOUTUBE_MIN_AGE_DAYS,
            )
            completeness = (
                "complete"
                if videos and signals.valid_views_count == len(videos)
                else ("partial" if videos else "none")
            )
            enriched_score = self._compute_enriched_score(candidate.preliminary_score, signals)

            candidate.enriched_score = enriched_score
            if enriched_score is not None:
                candidate.status = ProcessingStatus.ENRICHED
            self._update_candidate_score_details(candidate, signals, from_cache=False)

            total_items_retrieved += len(videos)
            res = YouTubeEnrichmentResult(
                candidate_id=candidate.id,
                query=query,
                videos=videos,
                signals=signals,
                data_completeness=completeness,
                preliminary_rank=preliminary_rank,
                preliminary_score=candidate.preliminary_score,
                enriched_score=enriched_score,
                from_cache=False,
                search_attempts_spent=search_spent,
                details_attempts_spent=details_spent,
                provider_result=ProviderResult(
                    provider_name="youtube",
                    status=ProviderStatusEnum.OK if videos else ProviderStatusEnum.EMPTY,
                    items_count=len(videos),
                ),
                quota_policy_version=YOUTUBE_QUOTA_POLICY_VERSION,
            )
            enrichment_results.append(res)

        # 6. Reorder ONLY the selected subset based on enriched score
        reordered_shortlist = sorted(
            shortlist,
            key=lambda c: (
                c.enriched_score is not None,
                c.enriched_score if c.enriched_score is not None else 0.0,
                c.preliminary_score if c.preliminary_score is not None else 0.0,
            ),
            reverse=True,
        )

        # Map new enriched rank back to candidates and enrichment results
        candidate_to_enriched_rank: dict[str, int] = {}
        for rank_idx, c in enumerate(reordered_shortlist):
            candidate_to_enriched_rank[c.id] = rank_idx + 1

        for r in enrichment_results:
            if r.candidate_id in candidate_to_enriched_rank:
                r.enriched_rank = candidate_to_enriched_rank[r.candidate_id]

        overall_provider_result = ProviderResult(
            provider_name="youtube",
            status=overall_status,
            items_count=total_items_retrieved,
            metadata={
                "top_n_evaluated": len(shortlist),
                "outside_candidates_count": len(outside_candidates),
                "quota_policy_version": YOUTUBE_QUOTA_POLICY_VERSION,
            },
        )

        return reordered_shortlist + outside_candidates, enrichment_results, overall_provider_result

    def _compute_enriched_score(
        self, preliminary_score: float | None, signals: YouTubeComparisonSignals
    ) -> float | None:
        """Combine preliminary triage score with sampled YouTube public signals.

        If comparison signals are unavailable or contain zero valid views, return None
        to preserve the rule that missing observations yield unknown demand rather than
        a fabricated zero score or neutral observation.
        """
        if preliminary_score is None:
            return None
        if signals.valid_views_count == 0 or signals.log10_median_views is None:
            return None

        # Scale log10 views: 0 views -> 0, 100K views (log10=5) -> 75, 1M+ views -> 90+
        # Scaled curiosity score on 0-100 scale: min(100.0, log10_median_views * 15.0)
        curiosity_score = min(100.0, signals.log10_median_views * 15.0)

        # Channel diversity bonus (up to 10 points)
        diversity_bonus = signals.channel_diversity * 10.0

        combined_public_signal = min(100.0, curiosity_score + diversity_bonus)

        # 70% preliminary scientific merit + 30% public comparison signal
        enriched = 0.7 * preliminary_score + 0.3 * combined_public_signal
        return round(max(0.0, min(100.0, enriched)), 2)

    def _update_candidate_score_details(
        self, candidate: Candidate, signals: YouTubeComparisonSignals, from_cache: bool
    ) -> None:
        """Update candidate score explanation with transparent comparison details."""
        if candidate.score_details is None:
            return

        if signals.valid_views_count > 0:
            candidate.score_details.public_curiosity = round(
                min(100.0, (signals.log10_median_views or 0.0) * 15.0), 1
            )
            candidate.score_details.score_explanations["youtube"] = (
                f"Sampled {signals.sample_size} videos (median views: {signals.median_views:,.0f}, "
                f"lifetime views/day: {signals.median_lifetime_views_per_day:,.1f}/day, "
                f"channel diversity: {signals.channel_diversity:.2f}{', from_cache' if from_cache else ''}). "
                f"Represents lifetime-average comparison data; not current velocity or guaranteed Shorts metrics."
            )
        else:
            candidate.score_details.score_explanations["youtube"] = (
                "YouTube enrichment yielded zero comparison videos with valid public views; "
                "demand remains unknown."
            )
