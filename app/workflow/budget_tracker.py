"""Thread-safe budget tracking and pre-request boundary enforcement for Batch Generation V1."""

from __future__ import annotations

import threading
from typing import Any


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
        initial_openai_calls: int = 0,
        initial_tavily_calls: int = 0,
        initial_youtube_units: int = 0,
    ) -> None:
        self.max_openai_calls = max_openai_calls
        self.max_tavily_calls = max_tavily_calls
        self.max_youtube_units = max_youtube_units

        self._openai_calls = initial_openai_calls
        self._tavily_calls = initial_tavily_calls
        self._youtube_units = initial_youtube_units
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
    def youtube_units(self) -> int:
        with self._lock:
            return self._youtube_units

    def consume_openai_call(self) -> None:
        """Reserve and count an OpenAI request immediately before execution."""
        with self._lock:
            if self.max_openai_calls is not None and self._openai_calls >= self.max_openai_calls:
                raise BatchBudgetExhaustedError(
                    provider="openai",
                    limit=self.max_openai_calls,
                    current=self._openai_calls,
                    attempted_units=1,
                )
            self._openai_calls += 1

    def consume_tavily_call(self) -> None:
        """Reserve and count a Tavily search request immediately before execution."""
        with self._lock:
            if self.max_tavily_calls is not None and self._tavily_calls >= self.max_tavily_calls:
                raise BatchBudgetExhaustedError(
                    provider="tavily",
                    limit=self.max_tavily_calls,
                    current=self._tavily_calls,
                    attempted_units=1,
                )
            self._tavily_calls += 1

    def consume_youtube_units(self, cost: int = 100) -> None:
        """Reserve and count YouTube quota units immediately before execution."""
        with self._lock:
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
            self._youtube_units += cost

    def get_usage_summary(self) -> dict[str, int]:
        with self._lock:
            return {
                "openai_calls": self._openai_calls,
                "tavily_calls": self._tavily_calls,
                "youtube_units": self._youtube_units,
            }

    def restore_usage(self, usage: dict[str, Any]) -> None:
        with self._lock:
            self._openai_calls = usage.get("openai_calls", self._openai_calls)
            self._tavily_calls = usage.get("tavily_calls", self._tavily_calls)
            self._youtube_units = usage.get("youtube_units", self._youtube_units)
