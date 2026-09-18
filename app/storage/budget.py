"""Budget reservation, daily quota tracking, pricing table, and audit ledger."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.models.diagnostics import UsageRecord
from app.storage.models import BudgetReservationModel, DailyUsageModel


class BudgetExceededError(Exception):
    """Raised when a requested API or LLM call would exceed run ceilings or daily quotas."""

    pass


# Dated 2024-08 pricing table (cost in USD per 1,000,000 tokens)
OPENAI_PRICING_2024_08 = {
    "gpt-4o-mini": {
        "input_per_million": 0.15,
        "cached_input_per_million": 0.075,
        "output_per_million": 0.60,
    },
    "gpt-4o": {
        "input_per_million": 2.50,
        "cached_input_per_million": 1.25,
        "output_per_million": 10.00,
    },
}

YOUTUBE_QUOTA_POLICY_VERSION = "2026-09-18"


def calculate_openai_cost(
    model: str,
    input_tokens: int,
    output_tokens: int,
    cached_tokens: int = 0,
) -> float:
    """Calculate estimated USD cost for OpenAI tokens based on the dated 2024-08 pricing table.

    Cached input tokens receive the discounted cache-read rate.
    """
    norm_model = (model or "").strip().lower()
    if "mini" in norm_model:
        rates = OPENAI_PRICING_2024_08["gpt-4o-mini"]
    else:
        rates = OPENAI_PRICING_2024_08["gpt-4o"]

    # In OpenAI API usage responses, total prompt tokens includes cached tokens.
    # Non-cached prompt tokens are charged at standard input rate.
    uncached_input = max(0, input_tokens - cached_tokens)

    cost = (
        (uncached_input * rates["input_per_million"])
        + (cached_tokens * rates["cached_input_per_million"])
        + (output_tokens * rates["output_per_million"])
    ) / 1_000_000.0

    return round(cost, 6)


def estimate_package_cost(usage_records: list[UsageRecord]) -> float:
    """Sum estimated package cost across usage records.

    Per specification: Never estimate total package cost from final script words,
    and never promise less than $0.01 per package when LLM calls were made.
    """
    total = sum(rec.estimated_cost_usd or 0.0 for rec in usage_records)
    if total <= 0.0:
        return 0.0
    return max(0.01, round(total, 4))


def get_quota_date(provider: str, dt: datetime | None = None) -> str:
    """Return the YYYY-MM-DD quota date string for the provider.

    YouTube daily quota resets at midnight US Pacific Time (America/Los_Angeles), not UTC midnight.
    All other providers use UTC midnight.
    """
    if dt is None:
        dt = datetime.now(UTC)
    elif dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)

    if provider.strip().lower() == "youtube":
        try:
            from zoneinfo import ZoneInfo

            tz = ZoneInfo("America/Los_Angeles")
        except Exception:
            # Fallback if tzdata is missing on older runtimes
            from datetime import timedelta

            tz = timezone(timedelta(hours=-8))
        return dt.astimezone(tz).strftime("%Y-%m-%d")

    return dt.astimezone(UTC).strftime("%Y-%m-%d")


def _default_clock() -> datetime:
    return datetime.now(UTC)


class BudgetService:
    """Manages pre-dispatch reservations, post-execution reconciliation, and daily quota checks."""

    def __init__(
        self,
        session: Session,
        clock: Callable[[], datetime] | None = None,
        daily_openai_calls_ceiling: int | None = None,
        settings: Settings | None = None,
    ) -> None:
        self.session = session
        self._clock = clock or _default_clock
        self.daily_openai_calls_ceiling = daily_openai_calls_ceiling
        self._settings = settings

    def get_settings(self) -> Settings:
        if self._settings is not None:
            return self._settings
        return get_settings()

    def current_time(self) -> datetime:
        now = self._clock()
        if now.tzinfo is None:
            return now.replace(tzinfo=UTC)
        return now

    def check_and_reserve(
        self,
        run_id: str,
        provider: str,
        task_role: str | None = None,
        model: str | None = None,
        unit_type: str = "calls",
        estimated_units: float = 1.0,
        estimated_input_tokens: int = 0,
        estimated_output_tokens: int = 0,
        attempt_number: int = 1,
    ) -> str:
        """Transactionally verify budget ceilings and create a pre-dispatch reservation.

        Raises BudgetExceededError if ceilings or quotas would be exceeded.
        Returns the unique reservation_id.
        """
        prov = provider.strip().lower()
        settings = self.get_settings()
        now = self.current_time()

        if prov == "openai":
            # 1. Check shared OpenAI run ceiling (across extraction and creative roles)
            active_calls_stmt = select(func.count(BudgetReservationModel.reservation_id)).where(
                BudgetReservationModel.run_id == run_id,
                BudgetReservationModel.provider == "openai",
                BudgetReservationModel.status.in_(["reserved", "committed", "uncertain"]),
            )
            current_run_calls = self.session.scalar(active_calls_stmt) or 0
            if current_run_calls + 1 > settings.OPENAI_MAX_CALLS_PER_RUN:
                raise BudgetExceededError(
                    f"OpenAI run ceiling exceeded: {current_run_calls + 1} calls would exceed "
                    f"limit of {settings.OPENAI_MAX_CALLS_PER_RUN} calls per run."
                )

            # Check optional daily OpenAI calls ceiling
            if self.daily_openai_calls_ceiling is not None:
                quota_date = get_quota_date("openai", now)
                daily_calls = self._get_daily_units("openai", quota_date, "calls")
                # Add active uncommitted reservations today
                pending_today = self._count_active_reservations_today("openai", quota_date)
                if daily_calls + pending_today + 1 > self.daily_openai_calls_ceiling:
                    raise BudgetExceededError(
                        f"OpenAI daily ceiling exceeded: {daily_calls + pending_today + 1} calls "
                        f"would exceed daily ceiling of {self.daily_openai_calls_ceiling}."
                    )

            # Check input token run ceiling if estimated tokens provided
            if estimated_input_tokens > 0:
                input_tokens_stmt = select(
                    func.coalesce(func.sum(BudgetReservationModel.confirmed_amount), 0.0)
                ).where(
                    BudgetReservationModel.run_id == run_id,
                    BudgetReservationModel.provider == "openai",
                    BudgetReservationModel.unit_type == "input_tokens",
                    BudgetReservationModel.status.in_(["committed", "uncertain"]),
                )
                current_input_tokens = float(self.session.scalar(input_tokens_stmt) or 0.0)
                if (
                    current_input_tokens + estimated_input_tokens
                    > settings.OPENAI_MAX_INPUT_TOKENS_PER_RUN
                ):
                    raise BudgetExceededError(
                        f"OpenAI input tokens run ceiling exceeded: {current_input_tokens + estimated_input_tokens} "
                        f"> {settings.OPENAI_MAX_INPUT_TOKENS_PER_RUN}."
                    )

            # Check output token run ceiling if estimated tokens provided
            if estimated_output_tokens > 0:
                output_tokens_stmt = select(
                    func.coalesce(func.sum(BudgetReservationModel.confirmed_amount), 0.0)
                ).where(
                    BudgetReservationModel.run_id == run_id,
                    BudgetReservationModel.provider == "openai",
                    BudgetReservationModel.unit_type == "output_tokens",
                    BudgetReservationModel.status.in_(["committed", "uncertain"]),
                )
                current_output_tokens = float(self.session.scalar(output_tokens_stmt) or 0.0)
                if (
                    current_output_tokens + estimated_output_tokens
                    > settings.OPENAI_MAX_OUTPUT_TOKENS_PER_RUN
                ):
                    raise BudgetExceededError(
                        f"OpenAI output tokens run ceiling exceeded: {current_output_tokens + estimated_output_tokens} "
                        f"> {settings.OPENAI_MAX_OUTPUT_TOKENS_PER_RUN}."
                    )

        elif prov == "youtube":
            is_details = unit_type == "details"
            if is_details:
                active_details_stmt = select(
                    func.count(BudgetReservationModel.reservation_id)
                ).where(
                    BudgetReservationModel.run_id == run_id,
                    BudgetReservationModel.provider == "youtube",
                    BudgetReservationModel.unit_type == "details",
                    BudgetReservationModel.status.in_(["reserved", "committed", "uncertain"]),
                )
                current_run_details = self.session.scalar(active_details_stmt) or 0
                if current_run_details + 1 > settings.YOUTUBE_DETAILS_ATTEMPTS_PER_RUN:
                    raise BudgetExceededError(
                        f"YouTube details attempts per run exceeded: {current_run_details + 1} "
                        f"> limit of {settings.YOUTUBE_DETAILS_ATTEMPTS_PER_RUN}."
                    )

                quota_date = get_quota_date("youtube", now)
                daily_used = self._get_daily_units("youtube", quota_date, "details")
                pending_today = self._count_active_reservations_today(
                    "youtube", quota_date, "details"
                )
                if daily_used + pending_today + 1 > settings.YOUTUBE_DETAILS_CALLS_PER_DAY:
                    raise BudgetExceededError(
                        f"YouTube daily details ceiling exceeded: {daily_used + pending_today + 1} "
                        f"> {settings.YOUTUBE_DETAILS_CALLS_PER_DAY} for date {quota_date} (US Pacific)."
                    )
            else:
                active_calls_stmt = select(func.count(BudgetReservationModel.reservation_id)).where(
                    BudgetReservationModel.run_id == run_id,
                    BudgetReservationModel.provider == "youtube",
                    BudgetReservationModel.unit_type.in_(["search", "calls"]),
                    BudgetReservationModel.status.in_(["reserved", "committed", "uncertain"]),
                )
                current_run_attempts = self.session.scalar(active_calls_stmt) or 0
                if current_run_attempts + 1 > settings.YOUTUBE_SEARCH_ATTEMPTS_PER_RUN:
                    raise BudgetExceededError(
                        f"YouTube search attempts per run exceeded: {current_run_attempts + 1} "
                        f"> limit of {settings.YOUTUBE_SEARCH_ATTEMPTS_PER_RUN}."
                    )

                quota_date = get_quota_date("youtube", now)
                daily_used = self._get_daily_units(
                    "youtube", quota_date, "calls"
                ) + self._get_daily_units("youtube", quota_date, "search")
                pending_today = self._count_active_reservations_today(
                    "youtube", quota_date, "search"
                )
                if daily_used + pending_today + 1 > settings.YOUTUBE_SEARCH_CALLS_PER_DAY:
                    raise BudgetExceededError(
                        f"YouTube daily search ceiling exceeded: {daily_used + pending_today + 1} "
                        f"> {settings.YOUTUBE_SEARCH_CALLS_PER_DAY} for date {quota_date} (US Pacific)."
                    )

        elif prov == "tavily":
            # 1. Check Tavily credits per run ceiling
            active_credits_stmt = select(
                func.coalesce(func.sum(BudgetReservationModel.reserved_amount), 0.0)
            ).where(
                BudgetReservationModel.run_id == run_id,
                BudgetReservationModel.provider == "tavily",
                BudgetReservationModel.status.in_(["reserved", "committed", "uncertain"]),
            )
            current_run_credits = float(self.session.scalar(active_credits_stmt) or 0.0)
            if current_run_credits + estimated_units > settings.TAVILY_MAX_CREDITS_PER_RUN:
                raise BudgetExceededError(
                    f"Tavily credits per run exceeded: {current_run_credits + estimated_units} "
                    f"> limit of {settings.TAVILY_MAX_CREDITS_PER_RUN}."
                )

            # 2. Check Tavily daily credits ceiling
            quota_date = get_quota_date("tavily", now)
            daily_used = self._get_daily_units("tavily", quota_date, "credits")
            pending_today = self._count_active_reservations_today("tavily", quota_date)
            if daily_used + pending_today + estimated_units > settings.TAVILY_MAX_CREDITS_PER_DAY:
                raise BudgetExceededError(
                    f"Tavily daily credit ceiling exceeded: {daily_used + pending_today + estimated_units} "
                    f"> {settings.TAVILY_MAX_CREDITS_PER_DAY} for date {quota_date}."
                )

        # Create reservation
        reservation_id = f"res_{uuid.uuid4().hex[:16]}"
        model_name = model or (
            settings.CREATIVE_MODEL if task_role == "creative" else settings.EXTRACTION_MODEL
        )

        reservation = BudgetReservationModel(
            reservation_id=reservation_id,
            run_id=run_id,
            provider=prov,
            unit_type=unit_type,
            task_role=task_role,
            model=model_name if prov == "openai" else None,
            reserved_amount=estimated_units,
            confirmed_amount=None,
            status="reserved",
            attempt_number=attempt_number,
            reserved_at=now,
            resolved_at=None,
            error_code=None,
        )
        self.session.add(reservation)
        self.session.flush()
        return reservation_id

    def commit_reservation(
        self,
        reservation_id: str,
        actual_units: float = 1.0,
        input_tokens: int = 0,
        output_tokens: int = 0,
        cached_tokens: int = 0,
    ) -> UsageRecord:
        """Reconcile and commit confirmed usage for a reservation.

        Updates daily aggregates and returns a formal UsageRecord.
        """
        reservation = self.session.get(BudgetReservationModel, reservation_id)
        if not reservation:
            raise KeyError(f"Reservation '{reservation_id}' not found")
        if reservation.status != "reserved":
            raise ValueError(
                f"Cannot commit reservation '{reservation_id}' in status '{reservation.status}'"
            )

        now = self.current_time()
        reservation.status = "committed"
        reservation.confirmed_amount = actual_units
        reservation.resolved_at = now

        quota_date = get_quota_date(reservation.provider, now)

        # Update daily usage ledger
        if reservation.provider == "youtube" and reservation.unit_type == "details":
            self._increment_daily_usage(reservation.provider, quota_date, "details", actual_units)
        else:
            self._increment_daily_usage(reservation.provider, quota_date, "calls", actual_units)

        if reservation.provider == "openai":
            if input_tokens > 0:
                self._increment_daily_usage(
                    reservation.provider, quota_date, "input_tokens", float(input_tokens)
                )
            if output_tokens > 0:
                self._increment_daily_usage(
                    reservation.provider, quota_date, "output_tokens", float(output_tokens)
                )
            if cached_tokens > 0:
                self._increment_daily_usage(
                    reservation.provider, quota_date, "cached_tokens", float(cached_tokens)
                )

        elif reservation.provider == "tavily":
            self._increment_daily_usage(reservation.provider, quota_date, "credits", actual_units)

        self.session.flush()

        # Calculate estimated cost if OpenAI
        cost = None
        if reservation.provider == "openai":
            cost = calculate_openai_cost(
                model=reservation.model or "gpt-4o-mini",
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                cached_tokens=cached_tokens,
            )

        return UsageRecord(
            provider=reservation.provider,
            model=reservation.model,
            task_role=reservation.task_role,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cached_tokens=cached_tokens,
            total_calls=int(actual_units),
            estimated_cost_usd=cost,
            timestamp=now,
        )

    def fail_reservation(
        self,
        reservation_id: str,
        error_code: str | None = None,
        is_uncertain: bool = False,
    ) -> None:
        """Resolve a failed reservation.

        If is_uncertain=True (e.g. network timeout or mid-stream disconnect),
        the reserved unit is committed to the usage ledger as 'uncertain' so
        the pipeline cannot leak quotas or exceed upstream limits on retries.
        If is_uncertain=False, the reservation is cancelled and released.
        """
        reservation = self.session.get(BudgetReservationModel, reservation_id)
        if not reservation:
            raise KeyError(f"Reservation '{reservation_id}' not found")
        if reservation.status != "reserved":
            raise ValueError(
                f"Cannot fail reservation '{reservation_id}' in status '{reservation.status}'"
            )

        now = self.current_time()
        reservation.resolved_at = now
        reservation.error_code = error_code

        if is_uncertain:
            reservation.status = "uncertain"
            reservation.confirmed_amount = reservation.reserved_amount
            quota_date = get_quota_date(reservation.provider, now)
            self._increment_daily_usage(
                reservation.provider, quota_date, "calls", reservation.reserved_amount
            )
        else:
            reservation.status = "cancelled"
            reservation.confirmed_amount = 0.0

        self.session.flush()

    def get_run_usage_records(self, run_id: str) -> list[UsageRecord]:
        """Aggregate all committed usage records for a run manifest."""
        stmt = (
            select(BudgetReservationModel)
            .where(
                BudgetReservationModel.run_id == run_id,
                BudgetReservationModel.status == "committed",
            )
            .order_by(BudgetReservationModel.reserved_at)
        )
        reservations = list(self.session.scalars(stmt).all())

        records: list[UsageRecord] = []
        for r in reservations:
            cost = None
            if r.provider == "openai":
                cost = calculate_openai_cost(
                    model=r.model or "gpt-4o-mini",
                    input_tokens=0,
                    output_tokens=0,
                    cached_tokens=0,
                )
            records.append(
                UsageRecord(
                    provider=r.provider,
                    model=r.model,
                    task_role=r.task_role,
                    input_tokens=0,
                    output_tokens=0,
                    cached_tokens=0,
                    total_calls=int(r.confirmed_amount or 1),
                    estimated_cost_usd=cost,
                    timestamp=r.resolved_at or r.reserved_at,
                )
            )
        return records

    def _get_daily_units(self, provider: str, usage_date: str, bucket_name: str) -> float:
        stmt = select(DailyUsageModel.units_used).where(
            DailyUsageModel.provider == provider,
            DailyUsageModel.usage_date == usage_date,
            DailyUsageModel.bucket_name == bucket_name,
        )
        return float(self.session.scalar(stmt) or 0.0)

    def _increment_daily_usage(
        self,
        provider: str,
        usage_date: str,
        bucket_name: str,
        amount: float,
    ) -> None:
        stmt = select(DailyUsageModel).where(
            DailyUsageModel.provider == provider,
            DailyUsageModel.usage_date == usage_date,
            DailyUsageModel.bucket_name == bucket_name,
        )
        record = self.session.scalars(stmt).first()
        if record:
            record.units_used += amount
        else:
            record = DailyUsageModel(
                provider=provider,
                usage_date=usage_date,
                bucket_name=bucket_name,
                units_used=amount,
            )
            self.session.add(record)

    def _count_active_reservations_today(
        self, provider: str, quota_date: str, unit_type: str | None = None
    ) -> int:
        stmt = select(func.count(BudgetReservationModel.reservation_id)).where(
            BudgetReservationModel.provider == provider,
            BudgetReservationModel.status == "reserved",
        )
        if unit_type is not None:
            if unit_type in ("search", "calls"):
                stmt = stmt.where(BudgetReservationModel.unit_type.in_(["search", "calls"]))
            else:
                stmt = stmt.where(BudgetReservationModel.unit_type == unit_type)
        return int(self.session.scalar(stmt) or 0)

    def get_youtube_quota_status(self, run_id: str, now: datetime | None = None) -> dict[str, Any]:
        """Returns a snapshot of YouTube quota consumption for a run and current day."""
        current_dt = now or self.current_time()
        quota_date = get_quota_date("youtube", current_dt)
        settings = self.get_settings()

        active_search_stmt = select(func.count(BudgetReservationModel.reservation_id)).where(
            BudgetReservationModel.run_id == run_id,
            BudgetReservationModel.provider == "youtube",
            BudgetReservationModel.unit_type.in_(["search", "calls"]),
            BudgetReservationModel.status.in_(["reserved", "committed", "uncertain"]),
        )
        run_search_attempts = int(self.session.scalar(active_search_stmt) or 0)

        active_details_stmt = select(func.count(BudgetReservationModel.reservation_id)).where(
            BudgetReservationModel.run_id == run_id,
            BudgetReservationModel.provider == "youtube",
            BudgetReservationModel.unit_type == "details",
            BudgetReservationModel.status.in_(["reserved", "committed", "uncertain"]),
        )
        run_details_attempts = int(self.session.scalar(active_details_stmt) or 0)

        daily_search_used = self._get_daily_units(
            "youtube", quota_date, "calls"
        ) + self._get_daily_units("youtube", quota_date, "search")
        daily_details_used = self._get_daily_units("youtube", quota_date, "details")

        return {
            "run_id": run_id,
            "quota_date_us_pacific": quota_date,
            "search_attempts_spent_run": run_search_attempts,
            "search_attempts_limit_run": settings.YOUTUBE_SEARCH_ATTEMPTS_PER_RUN,
            "search_calls_spent_today": daily_search_used,
            "search_calls_limit_today": settings.YOUTUBE_SEARCH_CALLS_PER_DAY,
            "details_attempts_spent_run": run_details_attempts,
            "details_attempts_limit_run": settings.YOUTUBE_DETAILS_ATTEMPTS_PER_RUN,
            "details_calls_spent_today": daily_details_used,
            "details_calls_limit_today": settings.YOUTUBE_DETAILS_CALLS_PER_DAY,
            "quota_policy_version": YOUTUBE_QUOTA_POLICY_VERSION,
        }
