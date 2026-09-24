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
    if isinstance(
        error, (httpx.TimeoutException, httpx.NetworkError, httpcore.NetworkError, TimeoutError)
    ):
        return (RecoveryCategory.TRANSPORT_RETRY, "ERR_NETWORK_TIMEOUT", str(error))
    if isinstance(error, httpx.HTTPStatusError):
        code = error.response.status_code if error.response else 0
        if code in (429, 502, 503, 504) or code >= 500:
            return (RecoveryCategory.TRANSPORT_RETRY, f"ERR_HTTP_{code}", str(error))
        return (RecoveryCategory.CANDIDATE_REJECTION, f"ERR_HTTP_{code}", str(error))
    if isinstance(error, (json.JSONDecodeError, ValidationError, LLMResponseValidationError)):
        return (RecoveryCategory.OUTPUT_REPAIR, "ERR_SCHEMA_VALIDATION", str(error))
    return (RecoveryCategory.CANDIDATE_REJECTION, type(error).__name__, str(error))


def classify_stage_error(error: Exception) -> tuple[FailureCategory, str, str]:
    """Classify an exception using typed attributes, HTTP status codes, and error types.

    Returns:
        tuple[FailureCategory, error_code_string, human_readable_reason]
    """
    # 1. HTTP Status Error
    if isinstance(error, httpx.HTTPStatusError):
        status_code = error.response.status_code if error.response else 0
        if status_code == 404:
            return (
                FailureCategory.PERMANENT,
                "ERR_HTTP_404_NOT_FOUND",
                f"Source URL returned HTTP 404 Not Found: {error}",
            )
        elif status_code == 429:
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

    # 2. Timeouts & Connection Interruptions
    if isinstance(
        error, (httpx.TimeoutException, httpx.NetworkError, httpcore.NetworkError, TimeoutError)
    ):
        return (
            FailureCategory.TRANSIENT,
            "ERR_NETWORK_TIMEOUT_OR_CONNECTION",
            f"Transient network timeout or connection interruption: {error}",
        )

    # 3. Model Response JSON / Schema Parsing (repairable)
    if isinstance(error, (json.JSONDecodeError, ValidationError, LLMResponseValidationError)):
        return (
            FailureCategory.TRANSIENT,
            "ERR_MODEL_SCHEMA_PARSING",
            f"Structured output schema validation failure: {error}",
        )

    # 4. Truncation or General LLM Errors
    if isinstance(error, LLMTruncationError):
        return (
            FailureCategory.TRANSIENT,
            "ERR_MODEL_OUTPUT_TRUNCATED",
            f"Model output token limit truncated response: {error}",
        )

    # 5. Fallback Default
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
    on_retry_record: Callable[[str, Exception], None] | None = None,
) -> T:
    """Execute a single stage function with bounded exponential backoff for transient failures.

    Does NOT retry permanent failures or repeat completed previous pipeline stages.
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

            # Bounded exponential backoff with jitter
            sleep_time = (backoff_factor * (2 ** (network_attempts + schema_attempts - 1))) + (
                random.random() * 0.1
            )
            time.sleep(sleep_time)
