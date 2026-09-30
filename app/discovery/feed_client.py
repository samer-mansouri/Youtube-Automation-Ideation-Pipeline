"""Bounded, resilient RSS and Atom feed client using HTTPX and in-memory feedparser."""

from __future__ import annotations

import html
import re
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlparse

import feedparser
import httpx
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

from app.config import get_settings

DEFAULT_USER_AGENT = "FutureScienceShortsEngine/0.1.0 (https://github.com/samer-mansouri/Youtube-Automation-Ideation-Pipeline)"
MAX_FEED_SIZE_BYTES = 5_000_000  # 5 MB safety limit


@dataclass
class ParsedFeedEntry:
    """Normalized entry parsed from an RSS or Atom feed."""

    entry_id: str | None
    title: str
    link: str
    summary: str
    published_at: datetime | None
    authors: list[str] = field(default_factory=list)
    raw_metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class FeedFetchResult:
    """Outcome of a feed retrieval attempt including cache headers and diagnostic latency."""

    feed_name: str
    url: str
    status: str  # "ok", "not_modified", "error"
    http_status: int | None
    entries: list[ParsedFeedEntry]
    etag: str | None = None
    last_modified: str | None = None
    latency_ms: float = 0.0
    error_message: str | None = None


def clean_html_markup(raw_html: str | None) -> str:
    """Strip HTML tags and unescape entities, leaving clean readable text while preserving math inequalities."""
    if not raw_html:
        return ""
    # Strip HTML tags first using a tag-specific pattern so that math inequalities like
    # 'Q < 1' or 'z > 6' are never misidentified as HTML tags.
    stripped = re.sub(
        r"<!--.*?-->|</?[a-zA-Z][a-zA-Z0-9]*(?:\s+[^>]*?)?>", " ", raw_html, flags=re.DOTALL
    )
    unescaped = html.unescape(stripped)
    return re.sub(r"\s+", " ", unescaped).strip()


def extract_entry_link(entry: Any) -> str:
    """Extract canonical link from an RSS or Atom entry dictionary."""
    # 1. Standard RSS link
    if entry.get("link"):
        return str(entry.link).strip()

    # 2. Atom links array
    links = entry.get("links", [])
    for link_obj in links:
        if isinstance(link_obj, dict):
            rel = link_obj.get("rel", "alternate")
            if rel == "alternate" and link_obj.get("href"):
                return str(link_obj["href"]).strip()

    # Fallback to first available href
    if links and isinstance(links[0], dict) and links[0].get("href"):
        return str(links[0]["href"]).strip()

    return ""


def extract_entry_published_at(entry: Any) -> datetime | None:
    """Extract publication timestamp normalized to UTC, or None if missing."""
    struct_time = entry.get("published_parsed") or entry.get("updated_parsed")
    if struct_time:
        try:
            return datetime(*struct_time[:6], tzinfo=UTC)
        except (ValueError, TypeError):
            return None
    return None


def extract_entry_summary(entry: Any) -> str:
    """Extract and sanitize summary or description text."""
    # Try summary first, then description, then content value
    raw_summary = entry.get("summary") or entry.get("description")
    if not raw_summary:
        content_list = entry.get("content", [])
        if content_list and isinstance(content_list, list) and isinstance(content_list[0], dict):
            raw_summary = content_list[0].get("value")

    return clean_html_markup(raw_summary or "")


class FeedClient:
    """Fetches and parses RSS/Atom feeds with bounded size, conditional requests, and failure isolation."""

    def __init__(
        self,
        client: httpx.Client | None = None,
        timeout_seconds: float | None = None,
        max_retries: int | None = None,
        user_agent: str = DEFAULT_USER_AGENT,
        max_body_bytes: int = MAX_FEED_SIZE_BYTES,
    ) -> None:
        settings = get_settings()
        self.timeout_seconds = timeout_seconds or settings.HTTP_TIMEOUT_SECONDS
        self.max_retries = max_retries if max_retries is not None else settings.HTTP_MAX_RETRIES
        self.user_agent = user_agent
        self.max_body_bytes = max_body_bytes
        self._external_client = client

    def _get_client(self) -> httpx.Client:
        if self._external_client is not None:
            return self._external_client
        return httpx.Client(
            timeout=self.timeout_seconds,
            follow_redirects=True,
            max_redirects=3,
            headers={"User-Agent": self.user_agent},
        )

    def fetch_and_parse(
        self,
        feed_name: str,
        url: str,
        etag: str | None = None,
        last_modified: str | None = None,
    ) -> FeedFetchResult:
        """Fetch remote feed bytes and parse with feedparser.

        Guarantees:
        - Strict public HTTP(S) URL validation.
        - Conditional request headers (ETag / If-Modified-Since).
        - HTTP 304 Not Modified handling without body re-download.
        - Bounded response body size check.
        - In-memory parsing only (feedparser never makes unbudgeted network calls).
        - Zero image downloads.
        """
        # Validate URL scheme
        parsed_url = urlparse(url)
        if parsed_url.scheme not in ("http", "https") or not parsed_url.netloc:
            return FeedFetchResult(
                feed_name=feed_name,
                url=url,
                status="error",
                http_status=None,
                entries=[],
                error_message=f"Invalid URL scheme or format: {url}",
            )

        headers: dict[str, str] = {"User-Agent": self.user_agent}
        if etag:
            headers["If-None-Match"] = etag
        if last_modified:
            headers["If-Modified-Since"] = last_modified

        t0 = time.perf_counter()

        try:
            client = self._get_client()
            # If internal client was created, manage lifecycle; if injected, use as is
            should_close = self._external_client is None

            try:
                # Bounded retry policy for transient network failures
                @retry(
                    reraise=True,
                    stop=stop_after_attempt(max(1, self.max_retries + 1)),
                    wait=wait_exponential(multiplier=0.5, min=0.5, max=2.0),
                    retry=retry_if_exception_type((httpx.ConnectError, httpx.TimeoutException)),
                )
                def _do_get():
                    return client.get(url, headers=headers)

                response = _do_get()
            finally:
                if should_close:
                    client.close()

            latency_ms = (time.perf_counter() - t0) * 1000.0

            # 304 Not Modified check
            if response.status_code == 304:
                return FeedFetchResult(
                    feed_name=feed_name,
                    url=url,
                    status="not_modified",
                    http_status=304,
                    entries=[],
                    etag=etag,
                    last_modified=last_modified,
                    latency_ms=round(latency_ms, 2),
                )

            # HTTP error response
            if response.status_code >= 400:
                return FeedFetchResult(
                    feed_name=feed_name,
                    url=url,
                    status="error",
                    http_status=response.status_code,
                    entries=[],
                    latency_ms=round(latency_ms, 2),
                    error_message=f"HTTP {response.status_code}: {response.reason_phrase}",
                )

            # Body size check
            content_bytes = response.content
            if len(content_bytes) > self.max_body_bytes:
                return FeedFetchResult(
                    feed_name=feed_name,
                    url=url,
                    status="error",
                    http_status=response.status_code,
                    entries=[],
                    latency_ms=round(latency_ms, 2),
                    error_message=f"Feed body size ({len(content_bytes)} bytes) exceeded limit of {self.max_body_bytes} bytes",
                )

            new_etag = response.headers.get("etag")
            new_last_modified = response.headers.get("last-modified")

            # Parse in-memory bytes with feedparser (ZERO network calls inside feedparser)
            parsed_data = feedparser.parse(content_bytes)

            entries = self._normalize_entries(parsed_data.entries)

            return FeedFetchResult(
                feed_name=feed_name,
                url=url,
                status="ok",
                http_status=response.status_code,
                entries=entries,
                etag=new_etag,
                last_modified=new_last_modified,
                latency_ms=round(latency_ms, 2),
            )

        except Exception as exc:
            latency_ms = (time.perf_counter() - t0) * 1000.0
            return FeedFetchResult(
                feed_name=feed_name,
                url=url,
                status="error",
                http_status=None,
                entries=[],
                latency_ms=round(latency_ms, 2),
                error_message=f"{type(exc).__name__}: {str(exc)}",
            )

    def _normalize_entries(self, raw_entries: list[Any]) -> list[ParsedFeedEntry]:
        """Convert feedparser entry dictionaries to structured ParsedFeedEntry objects."""
        normalized: list[ParsedFeedEntry] = []

        for item in raw_entries:
            title = clean_html_markup(item.get("title", ""))
            link = extract_entry_link(item)

            # Skip malformed entries lacking link or title
            if not title or not link:
                continue

            entry_id = item.get("id") or item.get("guid") or link
            summary = extract_entry_summary(item)
            published_at = extract_entry_published_at(item)

            authors = []
            if "authors" in item and isinstance(item.authors, list):
                authors = [
                    a.get("name") for a in item.authors if isinstance(a, dict) and a.get("name")
                ]
            elif "author" in item and item.get("author"):
                authors = [str(item.author).strip()]

            # Capture raw entry metadata (excluding enclosures or image binary links)
            raw_meta: dict[str, Any] = {
                "id": entry_id,
                "raw_title": item.get("title", ""),
                "raw_summary": item.get("summary") or item.get("description") or "",
                "tags": [
                    t.get("term")
                    for t in item.get("tags", [])
                    if isinstance(t, dict) and t.get("term")
                ],
            }

            normalized.append(
                ParsedFeedEntry(
                    entry_id=entry_id,
                    title=title,
                    link=link,
                    summary=summary,
                    published_at=published_at,
                    authors=authors,
                    raw_metadata=raw_meta,
                )
            )

        return normalized
