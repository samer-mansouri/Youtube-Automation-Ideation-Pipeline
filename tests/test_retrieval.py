"""Unit tests for public source retrieval safety, SSRF defenses, and HTML parsing."""

from __future__ import annotations

from unittest.mock import MagicMock

import httpx
import pytest

from app.models.source import ExtractionStatus, SourceType
from app.research.retrieval import (
    ContentHTMLParser,
    InaccessibleSourceError,
    OversizedContentError,
    SafeSourceFetcher,
    SSRFSecurityError,
    is_safe_public_ip,
    load_authoritative_registry,
    match_authoritative_source,
    validate_source_url,
)


def test_validate_source_url_schemes_and_ports() -> None:
    """Only HTTP and HTTPS on standard web ports (80, 443) are accepted."""
    # Valid URLs
    s, h, p, path = validate_source_url("https://www.nasa.gov/news/article-1")
    assert s == "https"
    assert h == "www.nasa.gov"
    assert p == 443
    assert path == "/news/article-1"

    s2, h2, p2, _ = validate_source_url("http://example.com")
    assert s2 == "http"
    assert h2 == "example.com"
    assert p2 == 80

    # Rejected non-HTTP schemes
    with pytest.raises(SSRFSecurityError, match="Unsupported URL scheme 'file'"):
        validate_source_url("file:///etc/passwd")

    with pytest.raises(SSRFSecurityError, match="Unsupported URL scheme 'ftp'"):
        validate_source_url("ftp://ftp.example.com/data.txt")

    with pytest.raises(SSRFSecurityError, match="Unsupported URL scheme 'gopher'"):
        validate_source_url("gopher://gopher.floodgap.com")


def test_validate_source_url_rejects_userinfo_credentials() -> None:
    """URLs containing embedded userinfo credentials are rejected."""
    with pytest.raises(SSRFSecurityError, match="userinfo credentials"):
        validate_source_url("http://admin:secret123@example.com/page")

    with pytest.raises(SSRFSecurityError, match="userinfo credentials"):
        validate_source_url("https://user@example.com/path")


def test_validate_source_url_rejects_unsafe_ports() -> None:
    """Non-standard ports (e.g. 22, 6379, 8080) are blocked."""
    with pytest.raises(SSRFSecurityError, match="Unsafe port 22"):
        validate_source_url("https://example.com:22/ssh")

    with pytest.raises(SSRFSecurityError, match="Unsafe port 6379"):
        validate_source_url("http://example.com:6379/redis")

    # Public fetcher must NOT reach port 8080 (only internal SearXNG client may)
    with pytest.raises(SSRFSecurityError, match="Unsafe port 8080"):
        validate_source_url("http://example.com:8080/search")


def test_validate_source_url_rejects_reserved_local_hostnames() -> None:
    """Reserved local hostnames are blocked prior to DNS resolution."""
    with pytest.raises(SSRFSecurityError, match="reserved local/internal"):
        validate_source_url("http://localhost/admin")

    with pytest.raises(SSRFSecurityError, match="reserved local/internal"):
        validate_source_url("http://service.local/status")

    with pytest.raises(SSRFSecurityError, match="reserved local/internal"):
        validate_source_url("http://router.internal/config")


def test_is_safe_public_ip_classification() -> None:
    """Verifies strict IP filtering against loopback, private, link-local, and multicast ranges."""
    # Safe public IPs
    assert is_safe_public_ip("8.8.8.8") is True
    assert is_safe_public_ip("1.1.1.1") is True
    assert is_safe_public_ip("140.82.121.4") is True
    assert is_safe_public_ip("2606:4700:4700::1111") is True

    # Loopback
    assert is_safe_public_ip("127.0.0.1") is False
    assert is_safe_public_ip("127.0.0.2") is False
    assert is_safe_public_ip("::1") is False

    # RFC 1918 Private
    assert is_safe_public_ip("10.0.0.1") is False
    assert is_safe_public_ip("172.16.0.1") is False
    assert is_safe_public_ip("192.168.1.1") is False

    # Cloud metadata / Link-local
    assert is_safe_public_ip("169.254.169.254") is False
    assert is_safe_public_ip("fe80::1") is False

    # Multicast / Broadcast / Reserved
    assert is_safe_public_ip("224.0.0.1") is False
    assert is_safe_public_ip("255.255.255.255") is False
    assert is_safe_public_ip("0.0.0.0") is False

    # IPv4-mapped IPv6 loopback
    assert is_safe_public_ip("::ffff:127.0.0.1") is False


def test_content_html_parser_strips_scripts_nav_and_styles() -> None:
    """HTML parser extracts main text while discarding scripts, styles, forms, and navigation."""
    sample_html = """
    <!DOCTYPE html>
    <html>
    <head>
        <title>NASA Webb Telescope Atmosphere Discovery</title>
        <style>body { font-family: sans-serif; }</style>
        <script>console.log("Tracking script");</script>
    </head>
    <body>
        <nav><a href="/home">Home</a> <a href="/about">About</a></nav>
        <header><h1>Header Banner</h1></header>
        <main>
            <h1>Atmospheric Water Vapor Detected</h1>
            <p>Spectroscopic transmission data confirms <b>moisture</b> in the upper atmosphere of Gliese 486 b.</p>
            <p>The rocky planet orbits its red dwarf host star every 1.5 Earth days.</p>
        </main>
        <aside><p>Sponsored scientific equipment</p></aside>
        <form><input type="text" name="search"></form>
        <footer><p>Copyright 2026 NASA Science Mission Directorate</p></footer>
    </body>
    </html>
    """
    parser = ContentHTMLParser(max_chars=50_000)
    parser.feed(sample_html)
    text = parser.get_extracted_text()

    assert parser.title == "NASA Webb Telescope Atmosphere Discovery"
    assert "Atmospheric Water Vapor Detected" in text
    assert "Spectroscopic transmission data confirms moisture" in text
    assert "The rocky planet orbits its red dwarf host star" in text

    # Discarded elements must NOT appear in extracted content
    assert "Tracking script" not in text
    assert "Home" not in text
    assert "Sponsored scientific equipment" not in text
    assert "Header Banner" not in text
    assert "Copyright 2026" not in text


def test_fetch_url_successful_extraction() -> None:
    """SafeSourceFetcher successfully fetches and extracts text from a valid public source."""
    mock_client = MagicMock()
    mock_response = MagicMock()
    mock_response.status_code = 200
    mock_response.encoding = "utf-8"
    mock_response.headers = {"content-type": "text/html; charset=utf-8"}
    mock_response.content = b"<html><title>ESA Mission</title><body><p>Solar Orbiter detects plasma waves.</p></body></html>"
    mock_client.get.return_value = mock_response

    fetcher = SafeSourceFetcher(client=mock_client)
    doc = fetcher.fetch_url("https://www.esa.int/science/solar-orbiter")

    assert doc.extraction_status == ExtractionStatus.EXTRACTED
    assert doc.publisher == "European Space Agency"
    assert doc.source_type == SourceType.INSTITUTIONAL_RELEASE
    assert len(doc.relevant_passages) == 1
    assert "Solar Orbiter detects plasma waves" in doc.relevant_passages[0].text


def test_fetch_url_redirect_limit_and_localhost_defense() -> None:
    """Redirects to private IP / localhost are blocked; exceeding max redirects raises error."""
    mock_client = MagicMock()

    # Case A: Redirect to localhost
    mock_resp_redir = MagicMock()
    mock_resp_redir.status_code = 302
    mock_resp_redir.headers = {"Location": "http://127.0.0.1/admin"}
    mock_resp_redir.url = httpx.URL("https://example.com/initial")
    mock_client.get.return_value = mock_resp_redir

    fetcher = SafeSourceFetcher(client=mock_client)
    with pytest.raises(SSRFSecurityError, match="SSRF blocked: Host '127.0.0.1'"):
        fetcher.fetch_url("https://example.com/initial")

    # Case B: Exceeding max redirects (3)
    mock_resp_loop = MagicMock()
    mock_resp_loop.status_code = 301
    mock_resp_loop.headers = {"Location": "https://example.com/hop"}
    mock_resp_loop.url = httpx.URL("https://example.com/hop")
    mock_client.get.return_value = mock_resp_loop

    with pytest.raises(InaccessibleSourceError, match="Redirect ceiling exceeded"):
        fetcher.fetch_url("https://example.com/start")


def test_fetch_url_oversized_content_protection() -> None:
    """Content exceeding RETRIEVAL_MAX_BYTES raises OversizedContentError."""
    mock_client = MagicMock()
    mock_response = MagicMock()
    mock_response.status_code = 200
    mock_response.headers = {"content-type": "text/html"}
    # 3 MB content (ceiling is 2 MB)
    mock_response.content = b"A" * (3 * 1024 * 1024)
    mock_client.get.return_value = mock_response

    fetcher = SafeSourceFetcher(client=mock_client)
    with pytest.raises(OversizedContentError, match="exceeds maximum"):
        fetcher.fetch_url("https://example.com/huge-file.html")


def test_fetch_url_unsupported_pdf_status() -> None:
    """PDF content produces a failed extraction status without crashing."""
    mock_client = MagicMock()
    mock_response = MagicMock()
    mock_response.status_code = 200
    mock_response.headers = {"content-type": "application/pdf"}
    mock_response.content = b"%PDF-1.4 dummy pdf bytes"
    mock_client.get.return_value = mock_response

    fetcher = SafeSourceFetcher(client=mock_client)
    doc = fetcher.fetch_url("https://arxiv.org/pdf/2609.12345.pdf")

    assert doc.extraction_status == ExtractionStatus.FAILED
    assert len(doc.relevant_passages) == 0


def test_authoritative_registry_matching() -> None:
    """Authoritative source registry maps domains to source types and qualification requirements."""
    registry = load_authoritative_registry("config/authoritative_sources.yml")
    assert len(registry) >= 8

    # NASA
    st_nasa, pub_nasa, tier_nasa, req_nasa, _ = match_authoritative_source(
        "science.nasa.gov", registry
    )
    assert st_nasa == SourceType.INSTITUTIONAL_RELEASE
    assert pub_nasa == "NASA"
    assert tier_nasa == 1
    assert req_nasa is False

    # arXiv (preprint requires qualification)
    st_arxiv, pub_arxiv, tier_arxiv, req_arxiv, note_arxiv = match_authoritative_source(
        "arxiv.org", registry
    )
    assert st_arxiv == SourceType.PREPRINT
    assert pub_arxiv == "arXiv"
    assert tier_arxiv == 2
    assert req_arxiv is True
    assert "Preprint publication" in (note_arxiv or "")

    # Unknown host
    st_unk, pub_unk, tier_unk, req_unk, note_unk = match_authoritative_source(
        "randomblog.net", registry
    )
    assert st_unk == SourceType.OTHER
    assert pub_unk == "randomblog.net"
    assert tier_unk == 4
    assert req_unk is False
    assert "editorial review" in (note_unk or "")
