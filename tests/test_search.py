"""Tests for Stage 07: SearXNG metasearch, Tavily fallback, and Docker compose configuration."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
import yaml

from app.config import Settings
from app.models.diagnostics import ProviderStatusEnum
from app.models.search import SearchResult
from app.providers.search_clients import (
    TAVILY_PRICING_2024_08,
    SearxngClient,
    TavilyClient,
    WebSearchService,
    scrub_search_query,
)
from app.storage.budget import BudgetService
from app.storage.cache import CacheService
from app.storage.db import DatabaseManager
from scripts.setup_searxng import (
    extract_existing_secret,
    is_valid_secret,
    setup_searxng_settings,
)

# Synthetic payloads
SYNTHETIC_SEARXNG_RESPONSE: dict[str, Any] = {
    "query": "space solar power megastructure",
    "number_of_results": 2,
    "results": [
        {
            "url": "https://example.com/space-solar-power",
            "title": "Space Solar Power: Megastructures in Orbit",
            "content": "Orbital solar arrays could transmit continuous clean energy to Earth.",
            "engine": "duckduckgo",
            "score": 1.5,
            "publishedDate": "2026-06-15",
        },
        {
            "url": "https://example.com/orbital-energy",
            "title": "Extreme Engineering of Space Energy Grids",
            "content": "Designing gigawatt microwave transmitters for orbital power stations.",
            "engine": "wikipedia",
            "score": 1.2,
            "publishedDate": "2026-05-20T14:30:00Z",
        },
    ],
    "unresponsive_engines": [["google", "rate limit"]],
}

SYNTHETIC_TAVILY_RESPONSE: dict[str, Any] = {
    "query": "space solar power megastructure",
    "results": [
        {
            "title": "Tavily Result: Space Solar Megastructures",
            "url": "https://example.org/tavily-space-solar",
            "content": "High-altitude power stations concept paper.",
            "score": 0.98,
            "published_date": "2026-07-01",
        }
    ],
    "response_time": 0.35,
}


@pytest.fixture
def temp_db(tmp_path: Path) -> DatabaseManager:
    """Temporary SQLite database with schema initialized."""
    db_path = tmp_path / "test_search.db"
    mgr = DatabaseManager(f"sqlite:///{db_path}")
    mgr.initialize()
    return mgr


@pytest.fixture
def fixed_clock():
    """Fixed datetime clock for deterministic testing."""
    dt = datetime(2026, 9, 18, 12, 0, 0, tzinfo=UTC)
    return lambda: dt


# -----------------------------------------------------------------------------
# 1. Setup Script & Secret Key Tests
# -----------------------------------------------------------------------------


def test_setup_searxng_generates_secret_idempotent(tmp_path: Path, capsys) -> None:
    """Verify setup_searxng.py generates a valid 64-hex-char secret and preserves it on repeated runs."""
    template_file = tmp_path / "settings.template.yml"
    template_file.write_text(
        "server:\n  secret_key: '@SEARXNG_SECRET_KEY@'\nsearch:\n  formats:\n    - json\n",
        encoding="utf-8",
    )
    output_file = tmp_path / "settings.yml"

    # Step 1: Initial generation
    code = setup_searxng_settings(template_file, output_file, force=False)
    assert code == 0
    assert output_file.is_file()

    content1 = output_file.read_text(encoding="utf-8")
    secret1 = extract_existing_secret(content1)
    assert secret1 is not None
    assert is_valid_secret(secret1)
    assert len(secret1) == 64  # 32 bytes hex = 64 characters
    assert "@SEARXNG_SECRET_KEY@" not in content1

    # Ensure secret was not printed to stdout or stderr
    captured = capsys.readouterr()
    assert secret1 not in captured.out
    assert secret1 not in captured.err

    # Step 2: Repeated generation without force preserves original secret
    code2 = setup_searxng_settings(template_file, output_file, force=False)
    assert code2 == 0
    content2 = output_file.read_text(encoding="utf-8")
    secret2 = extract_existing_secret(content2)
    assert secret1 == secret2

    # Step 3: Force regeneration produces a new random secret
    code3 = setup_searxng_settings(template_file, output_file, force=True)
    assert code3 == 0
    content3 = output_file.read_text(encoding="utf-8")
    secret3 = extract_existing_secret(content3)
    assert secret3 is not None
    assert secret3 != secret1


# -----------------------------------------------------------------------------
# 2. Docker Compose File Security & Constraint Tests
# -----------------------------------------------------------------------------


def test_compose_file_structure_and_security() -> None:
    """Verify compose.yml satisfies all strict scope and security constraints."""
    compose_path = Path("compose.yml")
    assert compose_path.is_file(), "compose.yml must exist at project root"

    with compose_path.open("r", encoding="utf-8") as f:
        compose_data = yaml.safe_load(f)

    # 1. Exactly one service named searxng
    services = compose_data.get("services", {})
    assert len(services) == 1, f"compose.yml must have exactly one service, found {len(services)}"
    assert "searxng" in services, "The single service must be named 'searxng'"

    searxng = services["searxng"]

    # 2. Image is official SearXNG image
    image = searxng.get("image", "")
    assert image.startswith("searxng/searxng"), f"Image must be official SearXNG, got '{image}'"

    # 3. Port binding is strictly 127.0.0.1:8080:8080 (loopback only)
    ports = searxng.get("ports", [])
    assert len(ports) == 1, "Must expose exactly one port binding"
    port_mapping = str(ports[0])
    assert port_mapping.startswith("127.0.0.1:8080:8080"), (
        f"Port must bind exclusively to 127.0.0.1:8080:8080, got '{port_mapping}'"
    )
    assert "0.0.0.0" not in port_mapping

    # 4. No privileged mode, no docker socket mounts
    assert not searxng.get("privileged", False), (
        "SearXNG container must never run in privileged mode"
    )

    volumes = [str(v) for v in searxng.get("volumes", [])]
    for vol in volumes:
        assert "docker.sock" not in vol, "Docker socket must never be mounted"

    # 5. Environment does not contain API keys or secret variables
    env = searxng.get("environment", [])
    env_str = " ".join(str(e) for e in env)
    for forbidden in ("OPENAI_API_KEY", "YOUTUBE_API_KEY", "NASA_API_KEY", "TAVILY_API_KEY"):
        assert forbidden not in env_str, (
            f"Secret {forbidden} must never be injected into SearXNG container"
        )


# -----------------------------------------------------------------------------
# 3. SearXNG Client Unit Tests
# -----------------------------------------------------------------------------


def test_searxng_client_healthy_results() -> None:
    """Verify SearXNG client parses JSON results and normalizes into SearchResult models."""

    def mock_get(request: httpx.Request):
        assert request.url.params.get("format") == "json"
        assert request.url.params.get("q") == "space solar power"
        return httpx.Response(200, json=SYNTHETIC_SEARXNG_RESPONSE, request=request)

    mock_client = httpx.Client(transport=httpx.MockTransport(mock_get))
    client = SearxngClient(http_client=mock_client)

    res = client.search("space solar power", max_results=5)
    assert res.provider_result is not None
    assert res.provider_result.status == ProviderStatusEnum.OK
    assert len(res.results) == 2

    r1 = res.results[0]
    assert isinstance(r1, SearchResult)
    assert r1.title == "Space Solar Power: Megastructures in Orbit"
    assert str(r1.url) == "https://example.com/space-solar-power"
    assert "Orbital solar arrays" in r1.snippet
    assert r1.provider == "searxng"
    assert r1.engine == "duckduckgo"
    assert r1.published_date == datetime(2026, 6, 15, 0, 0, 0, tzinfo=UTC)

    # Check unresponsive engines captured
    assert "google" in res.unresponsive_engines


def test_searxng_client_empty_results() -> None:
    """Verify SearXNG client handles 0 results as ProviderStatusEnum.EMPTY."""

    def mock_get(request: httpx.Request):
        return httpx.Response(200, json={"query": "obscure query", "results": []}, request=request)

    mock_client = httpx.Client(transport=httpx.MockTransport(mock_get))
    client = SearxngClient(http_client=mock_client)

    res = client.search("obscure query")
    assert res.provider_result is not None
    assert res.provider_result.status == ProviderStatusEnum.EMPTY
    assert len(res.results) == 0


def test_searxng_client_timeout_handling() -> None:
    """Verify SearXNG client returns clean failure on request timeout."""

    def mock_get(request: httpx.Request):
        raise httpx.ReadTimeout("Timeout connecting to SearXNG")

    mock_client = httpx.Client(transport=httpx.MockTransport(mock_get))
    client = SearxngClient(http_client=mock_client)

    res = client.search("test timeout")
    assert res.provider_result is not None
    assert res.provider_result.status == ProviderStatusEnum.FAILED
    assert res.provider_result.error_code == "TIMEOUT"


def test_searxng_client_malformed_json_handling() -> None:
    """Verify SearXNG client returns clean failure on non-JSON response."""

    def mock_get(request: httpx.Request):
        return httpx.Response(200, text="<html><body>Gateway Error</body></html>", request=request)

    mock_client = httpx.Client(transport=httpx.MockTransport(mock_get))
    client = SearxngClient(http_client=mock_client)

    res = client.search("test html error")
    assert res.provider_result is not None
    assert res.provider_result.status == ProviderStatusEnum.FAILED
    assert res.provider_result.error_code == "INVALID_JSON"


def test_searxng_client_403_json_disabled_diagnostic() -> None:
    """Verify SearXNG client provides actionable diagnostic when JSON format is disabled (403)."""

    def mock_get(request: httpx.Request):
        return httpx.Response(403, text="Forbidden", request=request)

    mock_client = httpx.Client(transport=httpx.MockTransport(mock_get))
    client = SearxngClient(http_client=mock_client)

    res = client.search("test forbidden json")
    assert res.provider_result is not None
    assert res.provider_result.status == ProviderStatusEnum.FAILED
    assert res.provider_result.error_code == "JSON_FORMAT_DISABLED"
    assert "searxng/settings.yml" in (res.provider_result.error_message or "")


def test_searxng_client_service_unreachable() -> None:
    """Verify SearXNG client returns clean failure when Docker container is not running."""

    def mock_get(request: httpx.Request):
        raise httpx.ConnectError("Connection refused to 127.0.0.1:8080")

    mock_client = httpx.Client(transport=httpx.MockTransport(mock_get))
    client = SearxngClient(http_client=mock_client)

    res = client.search("test offline container")
    assert res.provider_result is not None
    assert res.provider_result.status == ProviderStatusEnum.FAILED
    assert res.provider_result.error_code == "SERVICE_UNREACHABLE"


# -----------------------------------------------------------------------------
# 4. Tavily Client Unit Tests
# -----------------------------------------------------------------------------


def test_tavily_client_healthy_basic_search() -> None:
    """Verify Tavily client executes search using basic depth and normalizes results."""
    captured_payload = {}

    def mock_post(request: httpx.Request):
        nonlocal captured_payload
        captured_payload = json.loads(request.content)
        return httpx.Response(200, json=SYNTHETIC_TAVILY_RESPONSE, request=request)

    mock_client = httpx.Client(transport=httpx.MockTransport(mock_post))
    client = TavilyClient(api_key="tvly-SYNTHETIC_KEY_123", http_client=mock_client)

    res = client.search("space solar power", max_results=3)
    assert res.provider_result is not None
    assert res.provider_result.status == ProviderStatusEnum.OK
    assert len(res.results) == 1

    r1 = res.results[0]
    assert r1.title == "Tavily Result: Space Solar Megastructures"
    assert r1.provider == "tavily"
    assert captured_payload.get("search_depth") == "basic"
    assert captured_payload.get("max_results") == 3


def test_tavily_client_disabled_when_key_missing() -> None:
    """Tavily client with None key returns disabled ProviderResult without calling network."""
    client = TavilyClient(api_key=None)
    res = client.search("any query")
    assert res.provider_result is not None
    assert res.provider_result.status == ProviderStatusEnum.DISABLED
    assert len(res.results) == 0


def test_tavily_api_key_redacted_on_error() -> None:
    """Tavily API key is strictly redacted from error messages and logs."""
    secret_key = "tvly-TOP_SECRET_CREDENTIAL_XYZ"

    def mock_post(request: httpx.Request):
        return httpx.Response(
            500,
            text=f"Server error: failed for key {secret_key}",
            request=request,
        )

    mock_client = httpx.Client(transport=httpx.MockTransport(mock_post))
    client = TavilyClient(api_key=secret_key, http_client=mock_client)

    res = client.search("test error redaction")
    assert res.provider_result is not None
    assert res.provider_result.status == ProviderStatusEnum.FAILED
    assert secret_key not in (res.provider_result.error_message or "")


# -----------------------------------------------------------------------------
# 5. WebSearchService & Fallback Integration Tests
# -----------------------------------------------------------------------------


def test_web_search_service_cache_hit_avoids_network(temp_db: DatabaseManager, fixed_clock) -> None:
    """Searches already in CacheService return cached SearchResults without making HTTP calls."""
    call_count = 0

    def mock_get(request: httpx.Request):
        nonlocal call_count
        call_count += 1
        return httpx.Response(200, json=SYNTHETIC_SEARXNG_RESPONSE, request=request)

    mock_client = httpx.Client(transport=httpx.MockTransport(mock_get))
    searxng = SearxngClient(http_client=mock_client)

    with temp_db.session() as session:
        cache_service = CacheService(session, clock=fixed_clock)
        service = WebSearchService(
            searxng_client=searxng,
            cache_service=cache_service,
            clock=fixed_clock,
        )

        # Call 1: Misses cache, calls SearXNG, stores in cache
        res1 = service.search("space solar power", run_id="run_1")
        assert not res1.from_cache
        assert call_count == 1
        assert len(res1.results) == 2

        # Call 2: Hits cache, 0 HTTP requests
        res2 = service.search("space solar power", run_id="run_1")
        assert res2.from_cache
        assert call_count == 1  # Still 1!
        assert len(res2.results) == 2
        assert res2.results[0].title == res1.results[0].title


def test_web_search_service_fallback_to_tavily_on_searxng_failure(
    temp_db: DatabaseManager, fixed_clock
) -> None:
    """When SearXNG fails, fallback executes Tavily search and commits budget reservation."""

    def mock_searxng(request: httpx.Request):
        raise httpx.ConnectError("SearXNG container unreachable")

    def mock_tavily(request: httpx.Request):
        return httpx.Response(200, json=SYNTHETIC_TAVILY_RESPONSE, request=request)

    searxng = SearxngClient(http_client=httpx.Client(transport=httpx.MockTransport(mock_searxng)))
    tavily = TavilyClient(
        api_key="tvly-test-123",
        http_client=httpx.Client(transport=httpx.MockTransport(mock_tavily)),
    )

    custom_settings = Settings(
        SEARXNG_ENABLED=True,
        TAVILY_ENABLED=True,
        TAVILY_FALLBACK_ENABLED=True,
        TAVILY_API_KEY="tvly-test-123",
        TAVILY_MAX_CREDITS_PER_RUN=5,
    )

    with temp_db.session() as session:
        budget = BudgetService(session, clock=fixed_clock, settings=custom_settings)
        service = WebSearchService(
            searxng_client=searxng,
            tavily_client=tavily,
            budget_service=budget,
            settings=custom_settings,
            clock=fixed_clock,
        )

        res = service.search("deep space propulsion", run_id="run_fallback_test")
        assert len(res.results) == 1
        assert res.results[0].provider == "tavily"
        assert res.results[0].title == "Tavily Result: Space Solar Megastructures"


def test_web_search_service_denied_fallback_when_disabled(
    temp_db: DatabaseManager, fixed_clock
) -> None:
    """When SearXNG returns empty and TAVILY_FALLBACK_ENABLED=False, Tavily is NOT called."""
    tavily_called = False

    def mock_searxng(request: httpx.Request):
        return httpx.Response(200, json={"results": []}, request=request)

    def mock_tavily(request: httpx.Request):
        nonlocal tavily_called
        tavily_called = True
        return httpx.Response(200, json=SYNTHETIC_TAVILY_RESPONSE, request=request)

    searxng = SearxngClient(http_client=httpx.Client(transport=httpx.MockTransport(mock_searxng)))
    tavily = TavilyClient(
        api_key="tvly-test-123",
        http_client=httpx.Client(transport=httpx.MockTransport(mock_tavily)),
    )

    custom_settings = Settings(
        SEARXNG_ENABLED=True,
        TAVILY_ENABLED=True,
        TAVILY_FALLBACK_ENABLED=False,  # Fallback disabled
        TAVILY_API_KEY="tvly-test-123",
    )

    with temp_db.session() as session:
        budget = BudgetService(session, clock=fixed_clock, settings=custom_settings)
        service = WebSearchService(
            searxng_client=searxng,
            tavily_client=tavily,
            budget_service=budget,
            settings=custom_settings,
            clock=fixed_clock,
        )

        res = service.search("empty topic", run_id="run_denied_fallback")
        assert len(res.results) == 0
        assert not tavily_called, "Tavily should never be called when fallback is disabled"


def test_web_search_service_budget_exhaustion_blocks_tavily(
    temp_db: DatabaseManager, fixed_clock
) -> None:
    """When Tavily credit run limit is reached, fallback is refused with degraded result."""

    def mock_searxng(request: httpx.Request):
        raise httpx.ConnectError("SearXNG unreachable")

    searxng = SearxngClient(http_client=httpx.Client(transport=httpx.MockTransport(mock_searxng)))
    tavily = TavilyClient(api_key="tvly-test-123")

    # Run ceiling of 2 credits
    custom_settings = Settings(
        SEARXNG_ENABLED=True,
        TAVILY_ENABLED=True,
        TAVILY_FALLBACK_ENABLED=True,
        TAVILY_API_KEY="tvly-test-123",
        TAVILY_MAX_CREDITS_PER_RUN=2,
    )

    run_id = "run_budget_exhaust_test"
    with temp_db.session() as session:
        budget = BudgetService(session, clock=fixed_clock, settings=custom_settings)

        # Pre-consume 2 credits
        r1 = budget.check_and_reserve(run_id, "tavily", unit_type="credits", estimated_units=1.0)
        budget.commit_reservation(r1, actual_units=1.0)
        r2 = budget.check_and_reserve(run_id, "tavily", unit_type="credits", estimated_units=1.0)
        budget.commit_reservation(r2, actual_units=1.0)

        service = WebSearchService(
            searxng_client=searxng,
            tavily_client=tavily,
            budget_service=budget,
            settings=custom_settings,
            clock=fixed_clock,
        )

        # Attempt 3: Budget reservation fails
        res = service.search("query needing fallback", run_id=run_id)
        assert res.budget_exhausted
        assert res.provider_result is not None
        assert res.provider_result.status == ProviderStatusEnum.DEGRADED
        assert res.provider_result.error_code == "BUDGET_EXCEEDED"
        assert len(res.results) == 0


def test_web_search_service_query_scrubbing() -> None:
    """Verify scrub_search_query strips file paths and credentials before dispatch."""
    dirty_query = "research C:\\Users\\samer\\SecretDoc.pdf on antimatter propulsion"
    clean = scrub_search_query(dirty_query)
    assert "C:\\Users" not in clean
    assert "SecretDoc" not in clean
    assert "antimatter propulsion" in clean

    posix_query = "analysis of /home/user/code/passwords.txt fusion power"
    clean_posix = scrub_search_query(posix_query)
    assert "/home/user" not in clean_posix
    assert "fusion power" in clean_posix


def test_tavily_pricing_policy_dated_2024_08() -> None:
    """Verify dated 2024-08 credit pricing policy for Tavily search."""
    assert TAVILY_PRICING_2024_08["basic"] == 1.0
    assert TAVILY_PRICING_2024_08["advanced"] == 2.0
