"""Structured error classification and stage-level retry mechanics for Batch Generation V1."""

from __future__ import annotations

import json
import logging
import random
import time
from collections.abc import Callable
from enum import StrEnum
from typing import TypeVar

import httpcore
import httpx
from pydantic import ValidationError

from app.providers.llm import LLMResponseValidationError, LLMTruncationError

logger = logging.getLogger(__name__)

T = TypeVar("T")


class FailureCategory(StrEnum):
    """Categorization of workflow and stage execution failures."""

    TRANSIENT = "TRANSIENT"
    PERMANENT = "PERMANENT"
    UNKNOWN = "UNKNOWN"


class RecoveryCategory(StrEnum):
    """Specific recovery categories for error handling and workflow resilience."""

    TRANSPORT_RETRY = "TRANSPORT_RETRY"
    OUTPUT_REPAIR = "OUTPUT_REPAIR"
    CONTENT_REVISION = "CONTENT_REVISION"
    CANDIDATE_REJECTION = "CANDIDATE_REJECTION"


def classify_recovery_category(error: Exception) -> tuple[RecoveryCategory, str, str]:
    """Classify an exception into explicit recovery categories.

    Returns:
        tuple[RecoveryCategory, error_code, reason]
    """
    # 1. Programming exceptions are permanent candidate rejection
    if isinstance(
        error,
        (
            TypeError,
            KeyError,
            AttributeError,
            IndexError,
            ZeroDivisionError,
            AssertionError,
        ),
    ):
        return (RecoveryCategory.CANDIDATE_REJECTION, "ERR_PROGRAMMING_EXCEPTION", str(error))

    # 2. Timeouts & Connection Interruptions
    if isinstance(
        error, (httpx.TimeoutException, httpx.NetworkError, httpcore.NetworkError, TimeoutError)
    ):
        return (RecoveryCategory.TRANSPORT_RETRY, "ERR_NETWORK_TIMEOUT", str(error))
    if type(error).__name__ in ("APITimeoutError", "APIConnectionError"):
        return (RecoveryCategory.TRANSPORT_RETRY, "ERR_NETWORK_TIMEOUT", str(error))

    # 3. HTTP Status Errors
    if isinstance(error, httpx.HTTPStatusError):
        code = error.response.status_code if error.response else 0
        if code == 429:
            resp_text = getattr(error.response, "text", "") or ""
            err_str = (str(error) + " " + resp_text).lower()
            if any(
                k in err_str
                for k in (
                    "insufficient_quota",
                    "quota_exceeded",
                    "exceeded your current quota",
                    "billing",
                    "credit balance",
                )
            ):
                return (
                    RecoveryCategory.CANDIDATE_REJECTION,
                    "ERR_HTTP_429_QUOTA_EXHAUSTED",
                    str(error),
                )
            return (RecoveryCategory.TRANSPORT_RETRY, "ERR_HTTP_429_RATE_LIMIT", str(error))
        if code in (404, 410):
            return (RecoveryCategory.CANDIDATE_REJECTION, f"ERR_HTTP_{code}", str(error))
        if code in (502, 503, 504) or code >= 500:
            return (RecoveryCategory.TRANSPORT_RETRY, f"ERR_HTTP_{code}", str(error))
        return (RecoveryCategory.CANDIDATE_REJECTION, f"ERR_HTTP_{code}", str(error))

    # 4. OpenAI RateLimitError
    if type(error).__name__ == "RateLimitError":
        err_str = str(error).lower()
        if hasattr(error, "body") and isinstance(error.body, dict):
            body_err = error.body.get("error", {})
            if isinstance(body_err, dict) and body_err.get("code") in (
                "insufficient_quota",
                "quota_exceeded",
            ):
                return (
                    RecoveryCategory.CANDIDATE_REJECTION,
                    "ERR_HTTP_429_QUOTA_EXHAUSTED",
                    str(error),
                )
        if any(
            k in err_str
            for k in (
                "insufficient_quota",
                "quota_exceeded",
                "exceeded your current quota",
                "billing",
                "credit balance",
            )
        ):
            return (
                RecoveryCategory.CANDIDATE_REJECTION,
                "ERR_HTTP_429_QUOTA_EXHAUSTED",
                str(error),
            )
        return (RecoveryCategory.TRANSPORT_RETRY, "ERR_HTTP_429_RATE_LIMIT", str(error))

    # 5. Schema validation errors (repairable)
    if isinstance(error, (json.JSONDecodeError, ValidationError, LLMResponseValidationError)):
        return (RecoveryCategory.OUTPUT_REPAIR, "ERR_SCHEMA_VALIDATION", str(error))

    return (RecoveryCategory.CANDIDATE_REJECTION, type(error).__name__, str(error))


def classify_stage_error(error: Exception) -> tuple[FailureCategory, str, str]:
    """Classify an exception using typed attributes, HTTP status codes, and error types.

    Returns:
        tuple[FailureCategory, error_code_string, human_readable_reason]
    """
    # 0. Deterministic programming exceptions (never transient)
    if isinstance(
        error,
        (
            TypeError,
            KeyError,
            AttributeError,
            IndexError,
            ZeroDivisionError,
            AssertionError,
        ),
    ):
        return (
            FailureCategory.PERMANENT,
            "ERR_PROGRAMMING_EXCEPTION",
            f"Deterministic programming exception: {type(error).__name__}: {error}",
        )

    # 1. HTTP Status Error
    if isinstance(error, httpx.HTTPStatusError):
        status_code = error.response.status_code if error.response else 0
        if status_code == 404:
            return (
                FailureCategory.PERMANENT,
                "ERR_HTTP_404_NOT_FOUND",
                f"Source URL returned HTTP 404 Not Found: {error}",
            )
        elif status_code == 410:
            return (
                FailureCategory.PERMANENT,
                "ERR_HTTP_410_GONE",
                f"Source URL returned HTTP 410 Gone: {error}",
            )
        elif status_code in (401, 403):
            return (
                FailureCategory.PERMANENT,
                "ERR_HTTP_AUTH_OR_CONFIG",
                f"HTTP authentication/permission failure ({status_code}): {error}",
            )
        elif status_code == 429:
            resp_text = getattr(error.response, "text", "") or ""
            err_str = (str(error) + " " + resp_text).lower()
            if any(
                k in err_str
                for k in (
                    "insufficient_quota",
                    "quota_exceeded",
                    "exceeded your current quota",
                    "billing",
                    "credit balance",
                )
            ):
                return (
                    FailureCategory.PERMANENT,
                    "ERR_HTTP_429_QUOTA_EXHAUSTED",
                    f"Provider quota or funds exhausted (HTTP 429): {error}",
                )
            return (
                FailureCategory.TRANSIENT,
                "ERR_HTTP_429_RATE_LIMIT",
                f"Provider rate limit exceeded (HTTP 429): {error}",
            )
        elif status_code >= 500:
            return (
                FailureCategory.TRANSIENT,
                f"ERR_HTTP_{status_code}_SERVER_ERROR",
                f"Provider server error (HTTP {status_code}): {error}",
            )
        else:
            return (
                FailureCategory.PERMANENT,
                f"ERR_HTTP_{status_code}",
                f"HTTP request failed with status {status_code}: {error}",
            )

    # 2. OpenAI SDK Specific Errors
    err_type_name = type(error).__name__
    if err_type_name == "RateLimitError":
        err_str = str(error).lower()
        if hasattr(error, "body") and isinstance(error.body, dict):
            body_err = error.body.get("error", {})
            if isinstance(body_err, dict) and body_err.get("code") in (
                "insufficient_quota",
                "quota_exceeded",
            ):
                return (
                    FailureCategory.PERMANENT,
                    "ERR_HTTP_429_QUOTA_EXHAUSTED",
                    f"OpenAI quota exhausted (RateLimitError): {error}",
                )
        if any(
            k in err_str
            for k in (
                "insufficient_quota",
                "quota_exceeded",
                "exceeded your current quota",
                "billing",
                "credit balance",
            )
        ):
            return (
                FailureCategory.PERMANENT,
                "ERR_HTTP_429_QUOTA_EXHAUSTED",
                f"OpenAI quota exhausted (RateLimitError): {error}",
            )
        return (
            FailureCategory.TRANSIENT,
            "ERR_HTTP_429_RATE_LIMIT",
            f"OpenAI rate limit exceeded (RateLimitError): {error}",
        )

    if err_type_name in ("AuthenticationError", "PermissionDeniedError"):
        return (
            FailureCategory.PERMANENT,
            "ERR_AUTH_CONFIGURATION",
            f"OpenAI authentication or permission error: {error}",
        )

    if err_type_name in ("APITimeoutError", "APIConnectionError"):
        return (
            FailureCategory.TRANSIENT,
            "ERR_NETWORK_TIMEOUT_OR_CONNECTION",
            f"Transient OpenAI connection error: {error}",
        )

    if err_type_name == "InternalServerError":
        return (
            FailureCategory.TRANSIENT,
            "ERR_HTTP_500_SERVER_ERROR",
            f"OpenAI internal server error: {error}",
        )

    # 3. Timeouts & Connection Interruptions
    if isinstance(
        error, (httpx.TimeoutException, httpx.NetworkError, httpcore.NetworkError, TimeoutError)
    ):
        return (
            FailureCategory.TRANSIENT,
            "ERR_NETWORK_TIMEOUT_OR_CONNECTION",
            f"Transient network timeout or connection interruption: {error}",
        )

    # 4. Model Response JSON / Schema Parsing (repairable)
    if isinstance(error, (json.JSONDecodeError, ValidationError, LLMResponseValidationError)):
        return (
            FailureCategory.TRANSIENT,
            "ERR_MODEL_SCHEMA_PARSING",
            f"Structured output schema validation failure: {error}",
        )

    # 5. Truncation or General LLM Errors
    if isinstance(error, LLMTruncationError):
        return (
            FailureCategory.TRANSIENT,
            "ERR_MODEL_OUTPUT_TRUNCATED",
            f"Model output token limit truncated response: {error}",
        )

    # 6. Fallback Default
    return (
        FailureCategory.PERMANENT,
        type(error).__name__,
        str(error),
    )


def execute_with_stage_retry[T](
    func: Callable[[], T],
    stage_name: str,
    max_network_retries: int = 2,
    max_schema_repair_retries: int = 1,
    backoff_factor: float = 0.5,
    deadline: float | None = None,
    on_retry_record: Callable[[str, Exception], None] | None = None,
) -> T:
    """Execute a single stage function with bounded exponential backoff for transient failures.

    Enforces RETRY_POLICY:
    - 3 total transport attempts (initial + 2 retries)
    - 1 structured output repair per logical output
    - 0 retries for exhausted-quota 429, auth errors, permanent 404/410, or programming exceptions
    - Respects Retry-After headers and run deadlines.
    - Does NOT retry permanent failures or repeat completed previous pipeline stages.
    """
    network_attempts = 0
    schema_attempts = 0

    while True:
        try:
            return func()
        except Exception as exc:
            category, err_code, reason = classify_stage_error(exc)
            if category != FailureCategory.TRANSIENT:
                raise

            # Check transient retry limits based on error type
            if err_code in ("ERR_MODEL_SCHEMA_PARSING", "ERR_MODEL_OUTPUT_TRUNCATED"):
                if schema_attempts >= max_schema_repair_retries:
                    logger.warning(
                        "Exhausted schema repair attempts (%d) for stage '%s': %s",
                        max_schema_repair_retries,
                        stage_name,
                        exc,
                    )
                    raise
                schema_attempts += 1
            else:
                if network_attempts >= max_network_retries:
                    logger.warning(
                        "Exhausted network retries (%d) for stage '%s': %s",
                        max_network_retries,
                        stage_name,
                        exc,
                    )
                    raise
                network_attempts += 1

            if on_retry_record:
                on_retry_record(stage_name, exc)

            # Check for Retry-After header
            retry_after_sec: float | None = None
            if hasattr(exc, "response") and getattr(exc, "response", None) is not None:
                headers = getattr(exc.response, "headers", {})
                ra = headers.get("retry-after") or headers.get("Retry-After")
                if ra:
                    try:
                        retry_after_sec = float(ra)
                    except ValueError:
                        pass
            if hasattr(exc, "retry_after") and getattr(exc, "retry_after", None) is not None:
                try:
                    retry_after_sec = float(exc.retry_after)
                except (ValueError, TypeError):
                    pass

            # Bounded exponential backoff with jitter
            base_sleep = (backoff_factor * (2 ** (network_attempts + schema_attempts - 1))) + (
                random.random() * 0.1
            )
            sleep_time = max(base_sleep, retry_after_sec or 0.0)

            if deadline is not None and (time.time() + sleep_time) > deadline:
                logger.warning(
                    "Retry wait (%0.2fs) for stage '%s' would exceed deadline (%0.2fs). Aborting.",
                    sleep_time,
                    stage_name,
                    deadline,
                )
                raise

            if sleep_time > 0:
                time.sleep(sleep_time)
