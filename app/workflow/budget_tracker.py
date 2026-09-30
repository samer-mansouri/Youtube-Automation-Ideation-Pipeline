"""Thread-safe budget tracking and pre-request boundary enforcement for Batch & Campaign execution."""

from __future__ import annotations

import logging
import threading
from enum import StrEnum
from typing import Any

logger = logging.getLogger(__name__)


class RequestStatus(StrEnum):
    """Lifecycle statuses for external API request dispatches."""

    RESERVED = "RESERVED"
    DISPATCHED = "DISPATCHED"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    OUTCOME_UNKNOWN = "OUTCOME_UNKNOWN"


class BatchBudgetExhaustedError(ValueError):
    """Raised when a pre-call provider budget limit is reached or exceeded."""

    def __init__(self, provider: str, limit: int, current: int, attempted_units: int = 1) -> None:
        self.provider = provider
        self.limit = limit
        self.current = current
        self.attempted_units = attempted_units
        super().__init__(
            f"Pre-call budget limit exhausted for provider '{provider}': "
            f"current usage {current} + {attempted_units} exceeds limit of {limit}."
        )


class BatchBudgetTracker:
    """Tracks cumulative usage and enforces pre-request budget limits across provider boundaries."""

    def __init__(
        self,
        max_openai_calls: int | None = None,
        max_tavily_calls: int | None = None,
        max_youtube_units: int | None = None,
        max_youtube_searches: int | None = None,
        max_tavily_credits: int | None = None,
        initial_openai_calls: int = 0,
        initial_tavily_calls: int = 0,
        initial_youtube_units: int = 0,
        initial_youtube_searches: int = 0,
        initial_tavily_credits: int = 0,
        parent_tracker: BatchBudgetTracker | None = None,
        campaign_service: Any | None = None,
        campaign_id: str | None = None,
    ) -> None:
        self.max_openai_calls = max_openai_calls
        self.max_tavily_calls = max_tavily_calls
        self.max_youtube_units = max_youtube_units
        self.max_youtube_searches = max_youtube_searches
        self.max_tavily_credits = max_tavily_credits
        self.parent_tracker = parent_tracker
        self.campaign_service = campaign_service
        self.campaign_id = campaign_id

        self._openai_calls = initial_openai_calls
        self._tavily_calls = initial_tavily_calls
        self._tavily_basic_calls = 0
        self._tavily_advanced_calls = 0
        self._tavily_credits = initial_tavily_credits

        self._youtube_units = initial_youtube_units
        self._youtube_search_requests = initial_youtube_searches
        self._youtube_metadata_requests = 0

        # Detailed request ledger tracking
        self._request_outcomes: list[dict[str, Any]] = []

        self._lock = threading.Lock()

    @property
    def openai_calls(self) -> int:
        with self._lock:
            return self._openai_calls

    @property
    def tavily_calls(self) -> int:
        with self._lock:
            return self._tavily_calls

    @property
    def tavily_credits(self) -> int:
        with self._lock:
            return self._tavily_credits

    @property
    def youtube_units(self) -> int:
        with self._lock:
            return self._youtube_units

    @property
    def youtube_search_requests(self) -> int:
        with self._lock:
            return self._youtube_search_requests

    @property
    def youtube_metadata_requests(self) -> int:
        with self._lock:
            return self._youtube_metadata_requests

    def consume_openai_call(self, prompt_tokens: int = 0) -> str:
        """Reserve and count an OpenAI request immediately before execution."""
        with self._lock:
            if self.max_openai_calls is not None and self._openai_calls >= self.max_openai_calls:
                raise BatchBudgetExhaustedError(
                    provider="openai",
                    limit=self.max_openai_calls,
                    current=self._openai_calls,
                    attempted_units=1,
                )
            if self.parent_tracker is not None:
                self.parent_tracker.consume_openai_call(prompt_tokens=prompt_tokens)

            if self.campaign_service is not None and self.campaign_id is not None:
                self.campaign_service.reserve(self.campaign_id, provider="openai", amount=1)

            self._openai_calls += 1
            req_id = f"req_openai_{self._openai_calls}"
            self._request_outcomes.append(
                {
                    "request_id": req_id,
                    "provider": "openai",
                    "status": RequestStatus.RESERVED.value,
                    "attempted_units": 1,
                }
            )
            return req_id

    def consume_tavily_call(self, search_depth: str = "basic") -> str:
        """Reserve and count a Tavily search request immediately before execution."""
        credits_cost = 2 if search_depth == "advanced" else 1
        with self._lock:
            if self.max_tavily_calls is not None and self._tavily_calls >= self.max_tavily_calls:
                raise BatchBudgetExhaustedError(
                    provider="tavily",
                    limit=self.max_tavily_calls,
                    current=self._tavily_calls,
                    attempted_units=1,
                )
            if (
                self.max_tavily_credits is not None
                and (self._tavily_credits + credits_cost) > self.max_tavily_credits
            ):
                raise BatchBudgetExhaustedError(
                    provider="tavily_credits",
                    limit=self.max_tavily_credits,
                    current=self._tavily_credits,
                    attempted_units=credits_cost,
                )
            if self.parent_tracker is not None:
                self.parent_tracker.consume_tavily_call(search_depth=search_depth)

            if self.campaign_service is not None and self.campaign_id is not None:
                self.campaign_service.reserve(self.campaign_id, provider="tavily", amount=1)
                self.campaign_service.reserve(
                    self.campaign_id, provider="tavily_credits", amount=credits_cost
                )

            self._tavily_calls += 1
            if search_depth == "advanced":
                self._tavily_advanced_calls += 1
            else:
                self._tavily_basic_calls += 1
            self._tavily_credits += credits_cost

            req_id = f"req_tavily_{self._tavily_calls}"
            self._request_outcomes.append(
                {
                    "request_id": req_id,
                    "provider": "tavily",
                    "status": RequestStatus.RESERVED.value,
                    "search_depth": search_depth,
                    "credits": credits_cost,
                }
            )
            return req_id

    def consume_youtube_units(
        self,
        cost: int = 100,
        method: str = "search.list",
    ) -> str:
        """Reserve and count YouTube quota units immediately before execution.

        YouTube Search Queries bucket (e.g. search.list = 100 quota units / 1 search request).
        YouTube Video Metadata bucket (e.g. videos.list = 1 quota unit / 1 metadata request).
        """
        is_search = "search" in str(method).lower()
        with self._lock:
            if (
                is_search
                and self.max_youtube_searches is not None
                and self._youtube_search_requests >= self.max_youtube_searches
            ):
                raise BatchBudgetExhaustedError(
                    provider="youtube_searches",
                    limit=self.max_youtube_searches,
                    current=self._youtube_search_requests,
                    attempted_units=1,
                )
            if (
                self.max_youtube_units is not None
                and (self._youtube_units + cost) > self.max_youtube_units
            ):
                raise BatchBudgetExhaustedError(
                    provider="youtube",
                    limit=self.max_youtube_units,
                    current=self._youtube_units,
                    attempted_units=cost,
                )

            if self.parent_tracker is not None:
                self.parent_tracker.consume_youtube_units(cost=cost, method=method)

            if self.campaign_service is not None and self.campaign_id is not None:
                self.campaign_service.reserve(self.campaign_id, provider="youtube", amount=cost)
                if is_search:
                    self.campaign_service.reserve(
                        self.campaign_id, provider="youtube_searches", amount=1
                    )

            self._youtube_units += cost
            if is_search:
                self._youtube_search_requests += 1
            else:
                self._youtube_metadata_requests += 1

            req_id = f"req_yt_{self._youtube_search_requests + self._youtube_metadata_requests}"
            self._request_outcomes.append(
                {
                    "request_id": req_id,
                    "provider": "youtube",
                    "method": method,
                    "status": RequestStatus.RESERVED.value,
                    "cost": cost,
                }
            )
            return req_id

    def update_request_status(self, request_id: str, status: RequestStatus | str) -> None:
        """Update request outcome status (SUCCEEDED, FAILED, OUTCOME_UNKNOWN)."""
        status_val = status.value if isinstance(status, RequestStatus) else status
        with self._lock:
            target_item = None
            for item in self._request_outcomes:
                if item["request_id"] == request_id:
                    item["status"] = status_val
                    target_item = item
                    break

            if target_item and self.campaign_service is not None and self.campaign_id is not None:
                prov = target_item.get("provider", "")
                if status_val == RequestStatus.SUCCEEDED.value:
                    amt = target_item.get("cost", target_item.get("credits", 1))
                    self.campaign_service.confirm(self.campaign_id, provider=prov, amount=amt)
                elif status_val == RequestStatus.OUTCOME_UNKNOWN.value:
                    amt = target_item.get("cost", target_item.get("credits", 1))
                    self.campaign_service.mark_outcome_unknown(
                        self.campaign_id, provider=prov, amount=amt
                    )
                elif status_val == RequestStatus.FAILED.value:
                    amt = target_item.get("cost", target_item.get("credits", 1))
                    if hasattr(self.campaign_service, "release"):
                        self.campaign_service.release(self.campaign_id, provider=prov, amount=amt)

    def get_usage_summary(self) -> dict[str, Any]:
        with self._lock:
            reserved_count = sum(
                1 for r in self._request_outcomes if r.get("status") == RequestStatus.RESERVED.value
            )
            succeeded_count = sum(
                1
                for r in self._request_outcomes
                if r.get("status") == RequestStatus.SUCCEEDED.value
            )
            failed_count = sum(
                1 for r in self._request_outcomes if r.get("status") == RequestStatus.FAILED.value
            )
            unknown_count = sum(
                1
                for r in self._request_outcomes
                if r.get("status") == RequestStatus.OUTCOME_UNKNOWN.value
            )
            return {
                "openai_calls": self._openai_calls,
                "tavily_calls": self._tavily_calls,
                "tavily_basic_calls": self._tavily_basic_calls,
                "tavily_advanced_calls": self._tavily_advanced_calls,
                "tavily_credits": self._tavily_credits,
                "youtube_units": self._youtube_units,
                "youtube_search_requests": self._youtube_search_requests,
                "youtube_metadata_requests": self._youtube_metadata_requests,
                "reserved_dispatches": reserved_count,
                "succeeded_dispatches": succeeded_count,
                "failed_dispatches": failed_count,
                "unknown_outcome_dispatches": unknown_count,
                "request_outcomes": list(self._request_outcomes),
            }

    def restore_usage(self, usage: dict[str, Any]) -> None:
        with self._lock:
            self._openai_calls = usage.get("openai_calls", self._openai_calls)
            self._tavily_calls = usage.get("tavily_calls", self._tavily_calls)
            self._tavily_basic_calls = usage.get("tavily_basic_calls", self._tavily_basic_calls)
            self._tavily_advanced_calls = usage.get(
                "tavily_advanced_calls", self._tavily_advanced_calls
            )
            self._tavily_credits = usage.get("tavily_credits", self._tavily_credits)
            self._youtube_units = usage.get("youtube_units", self._youtube_units)
            self._youtube_search_requests = usage.get(
                "youtube_search_requests", self._youtube_search_requests
            )
            self._youtube_metadata_requests = usage.get(
                "youtube_metadata_requests", self._youtube_metadata_requests
            )
            if "request_outcomes" in usage:
                self._request_outcomes = list(usage["request_outcomes"])


class CompositeBudgetTracker(BatchBudgetTracker):
    """Composite budget tracker enforcing candidate, batch, and campaign limits simultaneously."""

    def __init__(
        self,
        candidate_tracker: BatchBudgetTracker | None = None,
        batch_tracker: BatchBudgetTracker | None = None,
        campaign_limits: dict[str, int] | None = None,
    ) -> None:
        super().__init__(
            max_openai_calls=campaign_limits.get("max_openai_calls") if campaign_limits else None,
            max_tavily_calls=campaign_limits.get("max_tavily_calls") if campaign_limits else None,
            max_youtube_units=campaign_limits.get("max_youtube_units") if campaign_limits else None,
            max_youtube_searches=campaign_limits.get("max_youtube_searches")
            if campaign_limits
            else None,
            max_tavily_credits=campaign_limits.get("max_tavily_credits")
            if campaign_limits
            else None,
        )
        self.candidate_tracker = candidate_tracker
        self.batch_tracker = batch_tracker

    def consume_openai_call(self, prompt_tokens: int = 0) -> str:
        # Check candidate, batch, and campaign limits
        if self.candidate_tracker:
            self.candidate_tracker.consume_openai_call(prompt_tokens=prompt_tokens)
        if self.batch_tracker:
            self.batch_tracker.consume_openai_call(prompt_tokens=prompt_tokens)
        return super().consume_openai_call(prompt_tokens=prompt_tokens)

    def consume_tavily_call(self, search_depth: str = "basic") -> str:
        if self.candidate_tracker:
            self.candidate_tracker.consume_tavily_call(search_depth=search_depth)
        if self.batch_tracker:
            self.batch_tracker.consume_tavily_call(search_depth=search_depth)
        return super().consume_tavily_call(search_depth=search_depth)

    def consume_youtube_units(self, cost: int = 100, method: str = "search.list") -> str:
        if self.candidate_tracker:
            self.candidate_tracker.consume_youtube_units(cost=cost, method=method)
        if self.batch_tracker:
            self.batch_tracker.consume_youtube_units(cost=cost, method=method)
        return super().consume_youtube_units(cost=cost, method=method)
