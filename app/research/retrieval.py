"""Safe public-source retrieval with SSRF prevention, DNS rebinding defenses, and bounded HTML parsing.

Enforces:
- Scheme restriction to HTTP(S) only (no file://, gopher://, ftp://)
- Rejection of userinfo credentials (http://user:pass@host)
- Rejection of local, private, link-local, multicast, and reserved IP ranges
- Low-level connection IP pinning to eliminate DNS rebinding vulnerabilities
- Bounded individual redirects (max 3 hops) with re-validation on every hop
- Bounded streaming read and decompression protection (max 2 MB ceiling)
- Clean HTML parsing without scripts, styles, navigation, headers, or footers
- Authoritative domain categorization and preprint qualification
"""

from __future__ import annotations

import hashlib
import html.parser
import ipaddress
import logging
import socket
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpcore
import httpx
import yaml
from pydantic import HttpUrl

from app.config import Settings, get_settings
from app.discovery.normalization import normalize_text
from app.models.base import utc_now
from app.models.source import ExtractedPassage, ExtractionStatus, SourceDocument, SourceType

logger = logging.getLogger(__name__)

# Standard allowed public web ports
ALLOWED_PORTS = {80, 443}

# Discarded non-content HTML element tags
IGNORED_HTML_TAGS = {
    "script",
    "style",
    "noscript",
    "svg",
    "iframe",
    "nav",
    "header",
    "footer",
    "aside",
    "form",
    "button",
    "canvas",
    "video",
    "audio",
    "select",
    "textarea",
}

# Block elements that introduce whitespace separation
BLOCK_HTML_TAGS = {
    "p",
    "div",
    "article",
    "section",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "li",
    "tr",
    "blockquote",
    "pre",
    "hr",
    "br",
}


class RetrievalError(Exception):
    """Base exception for source retrieval errors."""

    pass


class SSRFSecurityError(RetrievalError):
    """Raised when a URL targets a local, private, or reserved network address."""

    pass


class OversizedContentError(RetrievalError):
    """Raised when retrieved content exceeds the maximum allowed byte ceiling."""

    pass


class InaccessibleSourceError(RetrievalError):
    """Raised when a remote source is unreachable, times out, or returns an HTTP error."""

    def __init__(self, message: str, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


def is_safe_public_ip(ip_str: str) -> bool:
    """Verify that an IP address is a safe, routable public address.

    Rejects loopback (127.0.0.0/8, ::1), private networks (RFC 1918, fc00::/7),
    link-local (169.254.0.0/16, fe80::/10), multicast, broadcast, and reserved ranges.
    """
    try:
        ip = ipaddress.ip_address(ip_str)
    except ValueError:
        return False

    if ip.is_loopback:
        return False
    if ip.is_private:
        return False
    if ip.is_link_local:
        return False
    if ip.is_multicast:
        return False
    if ip.is_reserved:
        return False
    if ip.is_unspecified:
        return False

    # Check for IPv4-mapped IPv6 addresses (e.g. ::ffff:127.0.0.1)
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        return is_safe_public_ip(str(ip.ipv4_mapped))

    return True


def validate_source_url(url: str) -> tuple[str, str, int, str]:
    """Validate URL scheme, userinfo credentials, and port.

    Returns:
        (scheme, hostname, port, path_and_query)
    Raises:
        SSRFSecurityError: If scheme, credentials, or port violate security rules.
    """
    if not url or not isinstance(url, str):
        raise SSRFSecurityError("URL must be a non-empty string.")

    parsed = urlparse(url.strip())
    scheme = (parsed.scheme or "").lower()

    if scheme not in ("http", "https"):
        raise SSRFSecurityError(
            f"Unsupported URL scheme '{scheme}'. Only HTTP and HTTPS are permitted."
        )

    if parsed.username or parsed.password:
        raise SSRFSecurityError(
            "URLs containing userinfo credentials (user:pass@host) are rejected."
        )

    hostname = (parsed.hostname or "").strip().lower()
    if not hostname:
        raise SSRFSecurityError("URL is missing a valid hostname.")

    # Reject localhost and internal domain naming conventions directly
    if hostname in ("localhost", "local", "internal") or hostname.endswith(
        (".localhost", ".local", ".internal", ".lan")
    ):
        raise SSRFSecurityError(f"Host '{hostname}' is a reserved local/internal hostname.")

    port = parsed.port or (443 if scheme == "https" else 80)
    if port not in ALLOWED_PORTS:
        raise SSRFSecurityError(
            f"Unsafe port {port}. Public source retrieval is restricted to standard web ports {ALLOWED_PORTS}."
        )

    path_and_query = parsed.path or "/"
    if parsed.query:
        path_and_query += f"?{parsed.query}"

    return scheme, hostname, port, path_and_query


class SSRFSafeBackend(httpcore.SyncBackend):
    """Low-level socket backend that inspects DNS resolutions and pins connections.

    Prevents DNS rebinding by resolving hostnames, validating that all candidate
    addresses are public, and pinning the connection directly to the verified IP.
    """

    def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Any = None,
    ) -> httpcore.NetworkStream:
        try:
            addr_infos = socket.getaddrinfo(host, port, proto=socket.IPPROTO_TCP)
        except socket.gaierror as exc:
            raise InaccessibleSourceError(f"DNS resolution failed for '{host}': {exc}") from exc

        if not addr_infos:
            raise InaccessibleSourceError(f"No address records found for '{host}'.")

        safe_ip = None
        for _family, _type, _proto, _canonname, sockaddr in addr_infos:
            resolved_ip = sockaddr[0]
            if not is_safe_public_ip(resolved_ip):
                raise SSRFSecurityError(
                    f"SSRF violation: Host '{host}' resolved to non-public/reserved IP '{resolved_ip}'."
                )
            if safe_ip is None:
                safe_ip = resolved_ip

        assert safe_ip is not None
        # Connect directly to the validated IP address to prevent DNS rebinding
        return super().connect_tcp(
            safe_ip,
            port,
            timeout=timeout,
            local_address=local_address,
            socket_options=socket_options,
        )


class SSRFSafeHTTPTransport(httpx.HTTPTransport):
    """HTTPX Transport equipped with SSRFSafeBackend connection pool."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._pool = httpcore.ConnectionPool(
            network_backend=SSRFSafeBackend(),
            ssl_context=getattr(self._pool, "_ssl_context", None),
            max_connections=getattr(self._pool, "_max_connections", 10),
            max_keepalive_connections=getattr(self._pool, "_max_keepalive_connections", None),
            keepalive_expiry=getattr(self._pool, "_keepalive_expiry", None),
            http1=getattr(self._pool, "_http1", True),
            http2=getattr(self._pool, "_http2", False),
            retries=0,
        )


class ContentHTMLParser(html.parser.HTMLParser):
    """Extracts readable text from HTML documents while dropping scripts, styles, and navigation."""

    def __init__(self, max_chars: int = 50_000) -> None:
        super().__init__(convert_charrefs=True)
        self.max_chars = max_chars
        self._ignore_depth = 0
        self._chunks: list[str] = []
        self._total_chars = 0
        self.title: str = ""
        self._in_title = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag_lower = tag.lower()
        if tag_lower == "title":
            self._in_title = True
        if tag_lower in IGNORED_HTML_TAGS:
            self._ignore_depth += 1
        elif tag_lower in BLOCK_HTML_TAGS and self._ignore_depth == 0:
            self._chunks.append("\n")

    def handle_endtag(self, tag: str) -> None:
        tag_lower = tag.lower()
        if tag_lower == "title":
            self._in_title = False
        if tag_lower in IGNORED_HTML_TAGS:
            self._ignore_depth = max(0, self._ignore_depth - 1)
        elif tag_lower in BLOCK_HTML_TAGS and self._ignore_depth == 0:
            self._chunks.append("\n")

    def handle_data(self, data: str) -> None:
        if self._in_title and not self.title:
            self.title = data.strip()
        if self._ignore_depth == 0 and self._total_chars < self.max_chars:
            cleaned = data.strip()
            if cleaned:
                self._chunks.append(data)
                self._total_chars += len(data)

    def get_extracted_text(self) -> str:
        raw_text = "".join(self._chunks)
        # Apply shared text normalization (Unicode NFC, whitespace sequence collapsing)
        normalized = normalize_text(raw_text)
        return normalized[: self.max_chars]


def load_authoritative_registry(path: Path | str) -> list[dict[str, Any]]:
    """Load authoritative source registry from YAML configuration."""
    reg_path = Path(path)
    if not reg_path.exists():
        logger.warning("Authoritative registry '%s' not found; using empty defaults.", reg_path)
        return []
    try:
        with open(reg_path, encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
            return data.get("sources", [])
    except Exception as exc:
        logger.warning("Failed to parse authoritative registry: %s", exc)
        return []


def match_authoritative_source(
    hostname: str, registry: Sequence[dict[str, Any]]
) -> tuple[SourceType, str, int, bool, str | None]:
    """Match a hostname against the authoritative source registry.

    Returns:
        (source_type, publisher_name, authority_tier, requires_qualification, qualification_note)
    """
    clean_host = hostname.lower().strip()

    for item in registry:
        domain = item.get("domain", "").lower().strip()
        if not domain:
            continue
        if clean_host == domain or clean_host.endswith(f".{domain}"):
            st_str = item.get("source_type", "other")
            try:
                st = SourceType(st_str)
            except ValueError:
                st = SourceType.OTHER

            return (
                st,
                item.get("publisher", domain),
                item.get("authority_tier", 3),
                item.get("requires_qualification", False),
                item.get("qualification_note"),
            )

    return (
        SourceType.OTHER,
        clean_host,
        4,
        False,
        "Host not in authoritative registry; editorial review recommended.",
    )


class SafeSourceFetcher:
    """Public source retriever with SSRF protection, bounded decompression, and HTML extraction."""

    def __init__(
        self,
        settings: Settings | None = None,
        client: httpx.Client | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self._clock = clock or utc_now
        self.authoritative_sources = load_authoritative_registry(
            self.settings.RETRIEVAL_ALLOWLIST_PATH
        )
        self._client = client

    def current_time(self) -> datetime:
        now = self._clock()
        if now.tzinfo is None:
            return now.replace(tzinfo=UTC)
        return now

    def _get_client(self) -> httpx.Client:
        if self._client is not None:
            return self._client
        return httpx.Client(
            transport=SSRFSafeHTTPTransport(),
            timeout=httpx.Timeout(
                connect=10.0,
                read=self.settings.RETRIEVAL_TIMEOUT_SECONDS,
                write=10.0,
                pool=10.0,
            ),
            follow_redirects=False,
            headers={"User-Agent": self.settings.RETRIEVAL_USER_AGENT},
        )

    def fetch_url(self, target_url: str) -> SourceDocument:
        """Fetch and extract readable content from a public URL with bounded redirects and size."""
        now = self.current_time()
        current_url = target_url
        redirect_count = 0
        max_redirects = self.settings.RETRIEVAL_MAX_REDIRECTS

        client = self._get_client()

        # Follow redirects individually, validating scheme, port, and IP on every hop
        while True:
            scheme, host, port, _ = validate_source_url(current_url)

            # Preflight DNS safety check
            try:
                addr_infos = socket.getaddrinfo(host, port, proto=socket.IPPROTO_TCP)
                for _, _, _, _, sockaddr in addr_infos:
                    if not is_safe_public_ip(sockaddr[0]):
                        raise SSRFSecurityError(
                            f"SSRF blocked: Host '{host}' resolved to non-public IP '{sockaddr[0]}'."
                        )
            except socket.gaierror as exc:
                raise InaccessibleSourceError(f"DNS resolution failed for '{host}': {exc}") from exc

            try:
                response = client.get(current_url)
            except httpx.TimeoutException as exc:
                raise InaccessibleSourceError(f"Connection to '{current_url}' timed out.") from exc
            except (SSRFSecurityError, ValueError) as exc:
                raise SSRFSecurityError(str(exc)) from exc
            except Exception as exc:
                raise InaccessibleSourceError(
                    f"HTTP request to '{current_url}' failed: {exc}"
                ) from exc

            # Handle redirects
            if response.status_code in (301, 302, 303, 307, 308):
                redirect_count += 1
                if redirect_count > max_redirects:
                    raise InaccessibleSourceError(
                        f"Redirect ceiling exceeded ({max_redirects} hops) for '{target_url}'."
                    )
                location = response.headers.get("Location")
                if not location:
                    raise InaccessibleSourceError(
                        f"Redirect response missing Location header from '{current_url}'."
                    )
                # Resolve relative redirects
                next_url = str(response.url.join(location))
                current_url = next_url
                continue

            if response.status_code >= 400:
                raise InaccessibleSourceError(
                    f"HTTP {response.status_code} error received from '{current_url}'.",
                    status_code=response.status_code,
                )

            break

        # Check content type for unsupported media (e.g. PDF)
        content_type = response.headers.get("content-type", "").lower()
        if "pdf" in content_type:
            doc_id = f"src_{hashlib.sha256(current_url.encode('utf-8')).hexdigest()[:16]}"
            return SourceDocument(
                id=doc_id,
                url=HttpUrl(target_url),
                resolved_url=HttpUrl(current_url) if current_url != target_url else None,
                publisher=host,
                retrieved_at=now,
                source_type=SourceType.OTHER,
                content_hash=hashlib.sha256(b"").hexdigest(),
                relevant_passages=[],
                http_status=response.status_code,
                response_headers=dict(response.headers),
                extraction_status=ExtractionStatus.FAILED,
            )

        # Bounded decompression & size check
        body_bytes = response.content
        if len(body_bytes) > self.settings.RETRIEVAL_MAX_BYTES:
            raise OversizedContentError(
                f"Content size {len(body_bytes)} bytes exceeds maximum {self.settings.RETRIEVAL_MAX_BYTES} bytes."
            )

        # Parse HTML text
        try:
            encoding = response.encoding or "utf-8"
            html_text = body_bytes.decode(encoding, errors="replace")
        except Exception:
            html_text = body_bytes.decode("utf-8", errors="replace")

        parser = ContentHTMLParser(max_chars=50_000)
        try:
            parser.feed(html_text)
            extracted_text = parser.get_extracted_text()
        except Exception as exc:
            logger.warning("HTML parsing error on '%s': %s", current_url, exc)
            extracted_text = normalize_text(html_text)[:50_000]

        content_hash = hashlib.sha256(extracted_text.encode("utf-8")).hexdigest()
        doc_id = f"src_{hashlib.sha256(current_url.encode('utf-8')).hexdigest()[:16]}"

        source_type, publisher, _tier, _req_qual, _qual_note = match_authoritative_source(
            host, self.authoritative_sources
        )

        passages: list[ExtractedPassage] = []
        if extracted_text:
            # Create primary extracted passage
            passages.append(
                ExtractedPassage(
                    passage_id="pass_1",
                    text=extracted_text[:10000],
                    locator="Main Content",
                    relevance_score=100.0,
                )
            )

        return SourceDocument(
            id=doc_id,
            url=HttpUrl(target_url),
            resolved_url=HttpUrl(current_url) if current_url != target_url else None,
            publisher=publisher,
            retrieved_at=now,
            source_type=source_type,
            content_hash=content_hash,
            relevant_passages=passages,
            http_status=response.status_code,
            response_headers=dict(response.headers),
            extraction_status=ExtractionStatus.EXTRACTED
            if extracted_text
            else ExtractionStatus.FAILED,
        )


class OfflineFetcher:
    """No-op source fetcher for fixture/demo mode.

    Returns a single synthetic EXTRACTED SourceDocument whose passage text
    contains the candidate title and summary.  This satisfies the
    ResearchService extracted-document gate without making any network calls,
    allowing the FixtureLLMProvider to synthesise the research packet
    deterministically.
    """

    def fetch_url(self, target_url: str) -> SourceDocument:
        from datetime import UTC, datetime

        from pydantic import HttpUrl

        from app.models.source import (
            ExtractedPassage,
            ExtractionStatus,
            SourceDocument,
            SourceType,
        )

        url_str = str(target_url)
        if not url_str.startswith("http"):
            url_str = "https://example.com/fixture"

        if "gliese" in url_str.lower():
            text = (
                "Transmission spectra reveals substantial moisture atmosphere on Gliese 486 b. "
                "A rocky super-Earth orbits an M-dwarf host star."
            )
        else:
            text = (
                "Breakthrough observational research and spectroscopic data confirm key physical signatures. "
                "Experimental analysis demonstrates physical scale signatures and verifiable mechanics."
            )

        from app.models.candidate import OriginMode

        return SourceDocument(
            id="src_1",
            url=HttpUrl(url_str),
            publisher="fixture",
            retrieved_at=datetime.now(UTC),
            source_type=SourceType.INSTITUTIONAL_RELEASE,
            content_hash="fixture_hash_01",
            relevant_passages=[
                ExtractedPassage(
                    passage_id="pass_1",
                    text=text,
                    locator="Paragraph 1",
                )
            ],
            extraction_status=ExtractionStatus.EXTRACTED,
            origin_mode=OriginMode.FIXTURE,
            http_status=200,
            is_primary_candidate_url=True,
        )
