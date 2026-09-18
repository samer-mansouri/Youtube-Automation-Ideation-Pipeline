"""Redaction utilities for logs, exceptions, URLs, and runtime diagnostics.

Prevents credential leakage by removing API keys, query parameters, authorization headers,
user credentials in URLs, SecretStr representations, and configured secret values.
"""

from __future__ import annotations

import logging
import re
import traceback
from collections.abc import Iterable

# Regex patterns for credential sanitization
_AUTH_HEADER_PATTERN = re.compile(
    r"(?i)(authorization:\s*(?:bearer|basic|token)\s+)[^\s\"',;]+",
)
_BEARER_PATTERN = re.compile(
    r"(?i)\b(bearer\s+)[a-zA-Z0-9_\-\.]{8,}\b",
)
_URL_CREDENTIALS_PATTERN = re.compile(
    r"(?i)(https?://)([^:\s/@]+):([^@\s/]+)@",
)
_QUERY_PARAM_PATTERN = re.compile(
    r"(?i)(?<=[?&])(api[_-]?key|key|token|access[_-]?token|secret|password)=([^&\s\"'>#]+)",
)
_SECRET_STR_PATTERN = re.compile(
    r"SecretStr\(['\"][^'\"]*['\"]\)",
)


class Redactor:
    """Manages sensitive string redaction for logs, diagnostics, and exceptions."""

    def __init__(self, secrets: Iterable[str] | None = None) -> None:
        self._secrets: set[str] = set()
        if secrets:
            for s in secrets:
                self.register_secret(s)

    def register_secret(self, secret: str | None) -> None:
        """Register a known sensitive string to redact.

        Strings shorter than 4 characters or purely whitespace are ignored
        to prevent accidental broad redaction.
        """
        if not secret:
            return
        cleaned = secret.strip()
        if len(cleaned) >= 4:
            self._secrets.add(cleaned)

    def redact(self, text: str) -> str:
        """Sanitize a string, removing all known credentials, headers, and secret patterns."""
        if not text:
            return ""

        # Redact registered secret literals first (sorted longest-first to prevent partial matches)
        result = text
        for secret in sorted(self._secrets, key=len, reverse=True):
            result = result.replace(secret, "[REDACTED]")

        # Redact SecretStr('...') first so its structured representation is preserved safely
        result = _SECRET_STR_PATTERN.sub("SecretStr('**********')", result)

        # Redact headers and tokens
        result = _AUTH_HEADER_PATTERN.sub(r"\1[REDACTED]", result)
        result = _BEARER_PATTERN.sub(r"\1[REDACTED]", result)

        # Redact URL credentials: http://user:pass@host -> http://user:[REDACTED]@host
        result = _URL_CREDENTIALS_PATTERN.sub(r"\1\2:[REDACTED]@", result)

        # Redact sensitive query parameters: ?key=xyz -> ?key=[REDACTED]
        result = _QUERY_PARAM_PATTERN.sub(r"\1=[REDACTED]", result)

        return result


# Global default redactor instance
_GLOBAL_REDACTOR = Redactor()


def register_secret(secret: str | None) -> None:
    """Register a secret with the global default redactor."""
    _GLOBAL_REDACTOR.register_secret(secret)


def redact_text(text: str, extra_secrets: Iterable[str] | None = None) -> str:
    """Redact sensitive patterns and credentials from text using the global redactor."""
    if extra_secrets:
        temp_redactor = Redactor(set(_GLOBAL_REDACTOR._secrets) | set(extra_secrets))
        return temp_redactor.redact(text)
    return _GLOBAL_REDACTOR.redact(text)


def redact_secrets(text: str, extra_secrets: Iterable[str] | None = None) -> str:
    """Alias for redact_text."""
    return redact_text(text, extra_secrets=extra_secrets)


def safe_format_exception(
    exc: BaseException,
    extra_secrets: Iterable[str] | None = None,
) -> str:
    """Format and redact an exception traceback into a safe string representation."""
    formatted = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
    return redact_text(formatted, extra_secrets=extra_secrets)


class RedactingFormatter(logging.Formatter):
    """Logging formatter that automatically sanitizes all emitted log messages and arguments."""

    def __init__(
        self,
        fmt: str | None = None,
        datefmt: str | None = None,
        redactor: Redactor | None = None,
    ) -> None:
        super().__init__(fmt, datefmt)
        self.redactor = redactor or _GLOBAL_REDACTOR

    def format(self, record: logging.LogRecord) -> str:
        formatted = super().format(record)
        return self.redactor.redact(formatted)
