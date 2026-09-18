"""Tests for Stage 06: NASA topic discovery adapter (APOD metadata)."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.cli import main
from app.config import Settings
from app.models.base import generate_candidate_id
from app.models.candidate import Candidate
from app.models.diagnostics import ProviderStatusEnum
from app.providers.nasa import (
    NasaClient,
)
from app.storage.cache import CacheService
from app.storage.db import DatabaseManager
from app.storage.repository import CandidateRepository

# Synthetic sample payload matching NASA APOD API specification
SYNTHETIC_IMAGE_APOD: dict[str, Any] = {
    "copyright": "Dr. Synthetic Observer",
    "date": "2026-09-15",
    "explanation": "A massive stellar collision in the Carina nebula reveals extreme radiation pressure.",
    "hdurl": "https://apod.nasa.gov/apod/image/2609/carina_hd.jpg",
    "media_type": "image",
    "service_version": "v1",
    "title": "Stellar Collision in Carina",
    "url": "https://apod.nasa.gov/apod/image/2609/carina_std.jpg",
}

SYNTHETIC_VIDEO_APOD: dict[str, Any] = {
    "date": "2026-09-16",
    "explanation": "Coronal mass ejection timelapse captured by Solar Dynamics Observatory.",
    "media_type": "video",
    "service_version": "v1",
    "title": "Solar Dynamics Observatory Coronal Loop",
    "url": "https://www.youtube.com/embed/synthetic_sdo_123",
}

SYNTHETIC_EMPTY_EXPLANATION_APOD: dict[str, Any] = {
    "copyright": "NASA / JPL",
    "date": "2026-09-17",
    "explanation": "",
    "media_type": "image",
    "service_version": "v1",
    "title": "Enceladus Plumes",
    "url": "https://apod.nasa.gov/apod/image/2609/enceladus.jpg",
}


@pytest.fixture
def temp_db(tmp_path: Path) -> DatabaseManager:
    """Provide a temporary SQLite database initialized with schema."""
    db_path = tmp_path / "test_nasa.db"
    mgr = DatabaseManager(f"sqlite:///{db_path}")
    mgr.initialize()
    return mgr


@pytest.fixture
def fixed_clock():
    """Fixed datetime clock for deterministic testing."""
    dt = datetime(2026, 9, 18, 12, 0, 0, tzinfo=UTC)
    return lambda: dt


def test_apod_image_entry_normalization(fixed_clock):
    """Normalize image APOD entry: title, date, canonical URL, media_type, and copyright."""
    client = NasaClient(clock=fixed_clock)
    candidate = client.normalize_entry(SYNTHETIC_IMAGE_APOD)

    assert isinstance(candidate, Candidate)
    assert candidate.title == "Stellar Collision in Carina"
    assert (
        candidate.summary
        == "A massive stellar collision in the Carina nebula reveals extreme radiation pressure."
    )
    assert str(candidate.canonical_url) == "https://apod.nasa.gov/apod/ap260915.html"
    assert candidate.published_at == datetime(2026, 9, 15, 0, 0, 0, tzinfo=UTC)
    assert candidate.category == "space"
    assert candidate.provider == "nasa"
    assert candidate.source == "nasa_apod"

    # Check provenance and metadata
    assert len(candidate.provenance) == 1
    prov = candidate.provenance[0]
    assert prov.provider_name == "nasa"
    assert prov.provider_item_id == "apod:2026-09-15"
    assert prov.raw_metadata["media_type"] == "image"
    assert prov.raw_metadata["media_url"] == "https://apod.nasa.gov/apod/image/2609/carina_std.jpg"
    assert (
        prov.raw_metadata["hd_media_url"] == "https://apod.nasa.gov/apod/image/2609/carina_hd.jpg"
    )
    assert prov.raw_metadata["copyright"] == "Dr. Synthetic Observer"
    assert "curation_notice" in prov.raw_metadata


def test_apod_video_entry_normalization(fixed_clock):
    """Normalize video APOD entry: media_type='video' and absent copyright handled cleanly."""
    client = NasaClient(clock=fixed_clock)
    candidate = client.normalize_entry(SYNTHETIC_VIDEO_APOD)

    assert candidate.title == "Solar Dynamics Observatory Coronal Loop"
    assert str(candidate.canonical_url) == "https://apod.nasa.gov/apod/ap260916.html"
    assert candidate.provenance[0].raw_metadata["media_type"] == "video"
    assert candidate.provenance[0].raw_metadata["copyright"] is None
    assert (
        candidate.provenance[0].raw_metadata["media_url"]
        == "https://www.youtube.com/embed/synthetic_sdo_123"
    )


def test_apod_missing_explanation(fixed_clock):
    """Missing or empty explanation produces empty string without crashing."""
    client = NasaClient(clock=fixed_clock)
    candidate = client.normalize_entry(SYNTHETIC_EMPTY_EXPLANATION_APOD)

    assert candidate.title == "Enceladus Plumes"
    assert candidate.summary == ""
    assert str(candidate.canonical_url) == "https://apod.nasa.gov/apod/ap260917.html"


def test_apod_date_semantics_publication_vs_curation(fixed_clock):
    """Verify APOD selection date is explicit curation date and retrieved_at is discovery time."""
    client = NasaClient(clock=fixed_clock)
    candidate = client.normalize_entry(SYNTHETIC_IMAGE_APOD)

    # published_at is APOD selection date
    assert candidate.published_at == datetime(2026, 9, 15, 0, 0, 0, tzinfo=UTC)
    # retrieved_at is clock now (2026-09-18)
    assert candidate.retrieved_at == datetime(2026, 9, 18, 12, 0, 0, tzinfo=UTC)
    assert candidate.published_at != candidate.retrieved_at
    # Curation notice explicitly recorded
    notice = candidate.provenance[0].raw_metadata["curation_notice"]
    assert "curation" in notice.lower()


def test_zero_image_or_video_bytes_downloaded(fixed_clock, monkeypatch):
    """Verify that normalizing or discovering candidates never downloads image or video files."""
    # Track any potential binary downloads
    download_occurred = False

    def mock_get(url, *args, **kwargs):
        nonlocal download_occurred
        if any(ext in str(url).lower() for ext in (".jpg", ".jpeg", ".png", ".mp4", "youtube")):
            download_occurred = True
        return httpx.Response(200, json=[SYNTHETIC_IMAGE_APOD])

    mock_client = httpx.Client(transport=httpx.MockTransport(mock_get))
    client = NasaClient(
        http_client=mock_client,
        settings=Settings(NASA_API_KEY="secret_key_123"),
        clock=fixed_clock,
    )

    res = client.discover(lookback_days=3, persist=False)
    assert len(res.candidates) == 1
    assert not download_occurred, "No media assets should ever be downloaded"


def test_api_key_redacted_from_diagnostics_and_exceptions(fixed_clock):
    """Ensure NASA_API_KEY is redacted from logs, error messages, and ProviderResult metadata."""
    secret_key = "MY_SUPER_SECRET_NASA_API_KEY_XYZ"

    def mock_get(request: httpx.Request):
        # Assert key was sent ONLY to official NASA endpoint
        assert request.url.host == "api.nasa.gov"
        assert request.url.path == "/planetary/apod"
        # Return error that reflects back query params
        return httpx.Response(
            403,
            text=f"Forbidden: api_key={secret_key} was rejected.",
            request=request,
        )

    mock_client = httpx.Client(transport=httpx.MockTransport(mock_get))
    client = NasaClient(
        http_client=mock_client,
        settings=Settings(NASA_API_KEY=secret_key),
        clock=fixed_clock,
    )

    res = client.discover(lookback_days=3, persist=False)
    assert res.provider_result is not None
    assert res.provider_result.status == ProviderStatusEnum.FAILED

    # Error message and metadata must never leak the secret key
    assert secret_key not in (res.provider_result.error_message or "")
    assert secret_key not in json.dumps(res.provider_result.metadata)


def test_missing_key_disables_adapter_by_default(fixed_clock):
    """When NASA_API_KEY is not configured and demo mode is False, adapter cleanly disables."""
    client = NasaClient(
        settings=Settings(NASA_API_KEY=None, NASA_ALLOW_DEMO_KEY=False),
        clock=fixed_clock,
    )

    assert not client.is_available()
    res = client.discover(lookback_days=7, persist=False)
    assert res.disabled
    assert len(res.candidates) == 0
    assert res.provider_result is not None
    assert res.provider_result.status == ProviderStatusEnum.DISABLED


def test_explicit_demo_key_mode(fixed_clock):
    """When NASA_ALLOW_DEMO_KEY=True, DEMO_KEY is explicitly used with demo flag set."""
    captured_key = None

    def mock_get(request: httpx.Request):
        nonlocal captured_key
        captured_key = request.url.params.get("api_key")
        return httpx.Response(200, json=[SYNTHETIC_IMAGE_APOD], request=request)

    mock_client = httpx.Client(transport=httpx.MockTransport(mock_get))
    client = NasaClient(
        http_client=mock_client,
        settings=Settings(NASA_API_KEY=None, NASA_ALLOW_DEMO_KEY=True),
        clock=fixed_clock,
    )

    assert client.is_available()
    res = client.discover(lookback_days=7, persist=False)
    assert not res.disabled
    assert res.is_demo_key
    assert captured_key == "DEMO_KEY"
    assert len(res.candidates) == 1
    assert res.provider_result.metadata["is_demo_key"] is True


def test_caching_stores_and_reuses_response(temp_db: DatabaseManager, fixed_clock):
    """First call stores APOD response in cache, second call retrieves from cache without HTTP request."""
    http_call_count = 0

    def mock_get(request: httpx.Request):
        nonlocal http_call_count
        http_call_count += 1
        return httpx.Response(200, json=[SYNTHETIC_IMAGE_APOD], request=request)

    mock_client = httpx.Client(transport=httpx.MockTransport(mock_get))

    with temp_db.session() as session:
        cache_service = CacheService(session, clock=fixed_clock)
        client = NasaClient(
            http_client=mock_client,
            cache_service=cache_service,
            settings=Settings(NASA_API_KEY="test_key_123"),
            clock=fixed_clock,
            db_manager=temp_db,
        )

        # Call 1: Fetches from network, populates cache
        res1 = client.discover(lookback_days=3, persist=True)
        assert not res1.from_cache
        assert http_call_count == 1
        assert len(res1.candidates) == 1

        # Call 2: Hits cache, 0 HTTP calls
        res2 = client.discover(lookback_days=3, persist=True)
        assert res2.from_cache
        assert http_call_count == 1  # Still 1!
        assert len(res2.candidates) == 1
        assert res2.candidates[0].id == res1.candidates[0].id


def test_rate_limit_429_handling(fixed_clock):
    """HTTP 429 returns degraded ProviderResult with RATE_LIMITED error code."""

    def mock_get(request: httpx.Request):
        return httpx.Response(429, json={"error": "Too Many Requests"}, request=request)

    mock_client = httpx.Client(transport=httpx.MockTransport(mock_get))
    client = NasaClient(
        http_client=mock_client,
        settings=Settings(NASA_API_KEY="test_key"),
        clock=fixed_clock,
    )

    res = client.discover(lookback_days=3, persist=False)
    assert res.provider_result is not None
    assert res.provider_result.status == ProviderStatusEnum.DEGRADED
    assert res.provider_result.error_code == "RATE_LIMITED"
    assert len(res.candidates) == 0


def test_over_rate_limit_403_handling(fixed_clock):
    """HTTP 403 with OVER_RATE_LIMIT error code is treated as rate limiting."""

    def mock_get(request: httpx.Request):
        return httpx.Response(
            403,
            json={"error": {"code": "OVER_RATE_LIMIT", "message": "Exceeded rate limit"}},
            request=request,
        )

    mock_client = httpx.Client(transport=httpx.MockTransport(mock_get))
    client = NasaClient(
        http_client=mock_client,
        settings=Settings(NASA_API_KEY="test_key"),
        clock=fixed_clock,
    )

    res = client.discover(lookback_days=3, persist=False)
    assert res.provider_result is not None
    assert res.provider_result.status == ProviderStatusEnum.DEGRADED
    assert res.provider_result.error_code == "RATE_LIMITED"


def test_upstream_500_error_handling(fixed_clock):
    """HTTP 500 returns clean failure ProviderResult."""

    def mock_get(request: httpx.Request):
        return httpx.Response(500, text="Internal Server Error", request=request)

    mock_client = httpx.Client(transport=httpx.MockTransport(mock_get))
    client = NasaClient(
        http_client=mock_client,
        settings=Settings(NASA_API_KEY="test_key"),
        clock=fixed_clock,
    )

    res = client.discover(lookback_days=3, persist=False)
    assert res.provider_result is not None
    assert res.provider_result.status == ProviderStatusEnum.FAILED
    assert res.provider_result.error_code == "HTTP_500"


def test_timeout_handling(fixed_clock):
    """Network timeout returns clean failure ProviderResult with TIMEOUT code."""

    def mock_get(request: httpx.Request):
        raise httpx.ReadTimeout("Read timed out after 15s")

    mock_client = httpx.Client(transport=httpx.MockTransport(mock_get))
    client = NasaClient(
        http_client=mock_client,
        settings=Settings(NASA_API_KEY="test_key"),
        clock=fixed_clock,
    )

    res = client.discover(lookback_days=3, persist=False)
    assert res.provider_result is not None
    assert res.provider_result.status == ProviderStatusEnum.FAILED
    assert res.provider_result.error_code == "TIMEOUT"


def test_malformed_json_handling(fixed_clock):
    """Malformed non-JSON payload returns failure ProviderResult with INVALID_JSON code."""

    def mock_get(request: httpx.Request):
        return httpx.Response(200, text="<html><body>Gateway Error</body></html>", request=request)

    mock_client = httpx.Client(transport=httpx.MockTransport(mock_get))
    client = NasaClient(
        http_client=mock_client,
        settings=Settings(NASA_API_KEY="test_key"),
        clock=fixed_clock,
    )

    res = client.discover(lookback_days=3, persist=False)
    assert res.provider_result is not None
    assert res.provider_result.status == ProviderStatusEnum.FAILED
    assert res.provider_result.error_code == "INVALID_JSON"


def test_response_size_limit(fixed_clock):
    """Response body exceeding 5MB is rejected with failure ProviderResult."""
    huge_body = b"[" + b'{"date": "2026-09-15"},' * 300000 + b'{"date": "2026-09-15"}]'

    def mock_get(request: httpx.Request):
        return httpx.Response(
            200,
            content=huge_body,
            headers={"content-length": str(len(huge_body))},
            request=request,
        )

    mock_client = httpx.Client(transport=httpx.MockTransport(mock_get))
    client = NasaClient(
        http_client=mock_client,
        settings=Settings(NASA_API_KEY="test_key"),
        clock=fixed_clock,
    )

    res = client.discover(lookback_days=3, persist=False)
    assert res.provider_result is not None
    assert res.provider_result.status == ProviderStatusEnum.FAILED
    assert "exceeds ceiling" in (res.provider_result.error_message or "")


def test_load_from_fixture(temp_db: DatabaseManager, fixed_clock):
    """Load candidates directly from synthetic offline JSON fixture."""
    fixture_path = Path("tests/fixtures/nasa/apod_sample.json")
    client = NasaClient(clock=fixed_clock, db_manager=temp_db)

    res = client.load_from_fixture(fixture_path, persist=True)
    assert len(res.candidates) == 3
    assert res.provider_result is not None
    assert res.provider_result.status == ProviderStatusEnum.OK

    # Check candidates persisted in database
    with temp_db.session() as session:
        repo = CandidateRepository(session)
        cand1 = repo.get_by_id(res.candidates[0].id)
        assert cand1 is not None
        assert cand1.title == "Stellar Collision in Carina"
        assert len(cand1.sightings) == 1
        assert cand1.sightings[0].provider_name == "nasa"


def test_deduplicate_nasa_and_rss_sightings(temp_db: DatabaseManager, fixed_clock):
    """NASA API and RSS sightings for the same canonical URL merge under one Candidate with multiple sightings."""
    with temp_db.session() as session:
        repo = CandidateRepository(session)

        # Step 1: Candidate discovered via NASA RSS feed
        url_str = "https://apod.nasa.gov/apod/ap260915.html"
        cand_id = generate_candidate_id(url_str)
        rss_cand = Candidate(
            id=cand_id,
            provider="rss",
            source="nasa_rss",
            canonical_url=url_str,
            title="Stellar Collision in Carina (RSS Feed)",
            summary="Original RSS summary snippet",
            published_at=datetime(2026, 9, 15, 0, 0, 0, tzinfo=UTC),
            retrieved_at=datetime(2026, 9, 15, 8, 0, 0, tzinfo=UTC),
            category="space",
        )
        repo.upsert_candidate(rss_cand, raw_sighting={"feed": "nasa_rss"})
        session.commit()

        # Step 2: Same topic sighted via NASA APOD API adapter
        client = NasaClient(clock=fixed_clock, db_manager=temp_db)
        nasa_cand = client.normalize_entry(SYNTHETIC_IMAGE_APOD)

        # Both have the identical canonical URL and candidate ID
        assert str(nasa_cand.canonical_url) == url_str
        assert nasa_cand.id == cand_id

        # Upsert the APOD candidate
        repo.upsert_candidate(
            nasa_cand,
            raw_sighting=nasa_cand.provenance[0].raw_metadata,
        )
        session.commit()

        # Step 3: Verify single candidate with 2 sightings
        persisted = repo.get_by_id(cand_id)
        assert persisted is not None
        assert persisted.id == cand_id
        # Updated title from richer APOD metadata
        assert persisted.title == "Stellar Collision in Carina"
        # 2 sightings recorded: 1 from RSS, 1 from NASA API
        assert len(persisted.sightings) == 2
        provider_names = {s.provider_name for s in persisted.sightings}
        assert "rss" in provider_names
        assert "nasa" in provider_names


def test_offline_health_check(fixed_clock):
    """Offline health check validates configuration without network calls."""
    # Disabled case
    client_disabled = NasaClient(
        settings=Settings(NASA_API_KEY=None, NASA_ALLOW_DEMO_KEY=False),
        clock=fixed_clock,
    )
    h1 = client_disabled.check_health(live=False)
    assert h1["status"] == "disabled"

    # Demo key case
    client_demo = NasaClient(
        settings=Settings(NASA_API_KEY=None, NASA_ALLOW_DEMO_KEY=True),
        clock=fixed_clock,
    )
    h2 = client_demo.check_health(live=False)
    assert h2["status"] == "ok"
    assert h2["is_demo_key"] is True

    # Real key case
    client_ready = NasaClient(
        settings=Settings(NASA_API_KEY="my_registered_key"),
        clock=fixed_clock,
    )
    h3 = client_ready.check_health(live=False)
    assert h3["status"] == "ok"
    assert h3["is_demo_key"] is False


def test_cli_discover_nasa_fixtures(capsys):
    """CLI discover --fixtures --nasa successfully loads candidates offline."""
    exit_code = main(["discover", "--fixtures", "--nasa"])
    assert exit_code == 0
    captured = capsys.readouterr()
    assert "Discovered 3 NASA APOD candidates from fixture." in captured.out


def test_cli_discover_health_reports_nasa(capsys):
    """CLI discover --health includes NASA APOD health status."""
    exit_code = main(["discover", "--health"])
    assert exit_code == 0
    captured = capsys.readouterr()
    assert "nasa_apod" in captured.out
