"""Tests for credential and URL redaction utilities."""

from __future__ import annotations

import logging
from io import StringIO

from app.redaction import (
    RedactingFormatter,
    Redactor,
    redact_text,
    safe_format_exception,
)

SYNTHETIC_KEY = "sk-proj-TESTING_SYNTHETIC_SECRET_ABC123XYZ"


def test_redact_registered_secret() -> None:
    """Verify registered secret string is replaced with [REDACTED]."""
    redactor = Redactor([SYNTHETIC_KEY])
    text = f"Connection error using key: {SYNTHETIC_KEY} on endpoint."
    sanitized = redactor.redact(text)
    assert SYNTHETIC_KEY not in sanitized
    assert "[REDACTED]" in sanitized


def test_redact_auth_header() -> None:
    """Verify Authorization headers with Bearer tokens are sanitized."""
    text = f"Headers: {{'Authorization': 'Bearer {SYNTHETIC_KEY}'}}"
    sanitized = redact_text(text)
    assert SYNTHETIC_KEY not in sanitized
    assert (
        "Authorization: Bearer [REDACTED]" in sanitized
        or "Authorization': 'Bearer [REDACTED]" in sanitized
    )


def test_redact_query_parameters() -> None:
    """Verify API keys in query parameters are stripped."""
    urls = [
        f"https://api.nasa.gov/planetary/apod?api_key={SYNTHETIC_KEY}",
        f"https://youtube.googleapis.com/v3/search?part=snippet&key={SYNTHETIC_KEY}&q=space",
        f"https://api.tavily.com/search?token={SYNTHETIC_KEY}",
    ]
    for u in urls:
        sanitized = redact_text(u)
        assert SYNTHETIC_KEY not in sanitized
        assert "=[REDACTED]" in sanitized


def test_redact_url_credentials() -> None:
    """Verify embedded credentials in URLs are stripped."""
    url = f"https://myuser:{SYNTHETIC_KEY}@internal.example.com/data"
    sanitized = redact_text(url)
    assert SYNTHETIC_KEY not in sanitized
    assert "myuser:[REDACTED]@" in sanitized


def test_redact_secret_str_repr() -> None:
    """Verify Pydantic SecretStr raw values are sanitized if accidentally displayed."""
    text = f"Config dumped: apiKey=SecretStr('{SYNTHETIC_KEY}')"
    sanitized = redact_text(text)
    assert SYNTHETIC_KEY not in sanitized
    assert "SecretStr('**********')" in sanitized


def test_safe_format_exception_redaction() -> None:
    """Verify exceptions containing credentials in their message or traceback are sanitized."""
    try:
        raise ValueError(f"Failed to authenticate with token {SYNTHETIC_KEY}")
    except ValueError as exc:
        formatted = safe_format_exception(exc, extra_secrets=[SYNTHETIC_KEY])

    assert SYNTHETIC_KEY not in formatted
    assert "[REDACTED]" in formatted
    assert "ValueError" in formatted


def test_redacting_formatter_logs() -> None:
    """Verify RedactingFormatter sanitizes log handler output."""
    redactor = Redactor([SYNTHETIC_KEY])
    stream = StringIO()
    handler = logging.StreamHandler(stream)
    formatter = RedactingFormatter(
        fmt="%(levelname)s: %(message)s",
        redactor=redactor,
    )
    handler.setFormatter(formatter)

    logger = logging.getLogger("test_redaction_logger")
    logger.setLevel(logging.DEBUG)
    logger.addHandler(handler)
    try:
        logger.error("Request failed with key: %s", SYNTHETIC_KEY)
        output = stream.getvalue()
        assert SYNTHETIC_KEY not in output
        assert "[REDACTED]" in output
    finally:
        logger.removeHandler(handler)
