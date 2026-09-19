"""Integration failure regression tests for provider outages and error conditions.

Verifies:
1. RSS feed network failures and malformed XML error handling.
2. NASA APOD 404, rate limit, and timeout handling (no silent fixture fallback in live mode).
3. SearXNG connection refused and malformed response handling.
4. Tavily authentication and rate-limit error handling.
5. YouTube quota exhaustion (quotaExceeded 403) graceful degradation.
6. OpenAI retry exhaustion and timeout handling.
7. Cache service TTL expiry and transition behavior.
8. Interrupted export atomic cleanup (no half-written production bundles).
9. Live provider failures never silently substitute fixture data.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock, patch

import httpx
import openai
import pytest
from pydantic import SecretStr

from app.config import Settings
from app.discovery.feed_client import FeedClient
from app.export.exporter import export_production_package
from app.models.candidate import Candidate, CandidateScore, ProcessingStatus
from app.models.diagnostics import ProviderStatusEnum, RunManifest
from app.models.drafts import ResearchSynthesisDraft
from app.models.research import ClaimEvidence, EvidenceStatus, ResearchPacket
from app.providers.llm import LLMError, OpenAITextGateway, TaskRole
from app.providers.nasa import NasaClient
from app.providers.search_clients import SearxngClient, TavilyClient
from app.providers.youtube import (
    YouTubeClient,
    YouTubeEnrichmentService,
    YouTubeQuotaExhaustedError,
)
from app.storage.budget import BudgetService
from app.storage.cache import CacheService
from app.storage.db import DatabaseManager
from app.storage.models import ProviderCacheModel
from app.workflow.orchestrator import WorkflowResult, WorkflowStatus
from tests.test_exporter import sample_candidate, sample_ready_workflow_result  # noqa: F401


def test_rss_network_and_malformed_xml_failures() -> None:
    """Verify FeedClient handles connection errors and malformed XML safely without crashing."""

    # 1. Network connection error
    def mock_conn_error(request: httpx.Request):
        raise httpx.ConnectError("Connection refused: [Errno 111]", request=request)

    mock_client_err = httpx.Client(transport=httpx.MockTransport(mock_conn_error))
    feed_client_err = FeedClient(client=mock_client_err)
    res_err = feed_client_err.fetch_and_parse("test_feed", "https://example.org/feed.xml")
    assert res_err.status == "error"
    assert res_err.entries == []
    assert res_err.error_message is not None

    # 2. Malformed XML response
    def mock_malformed(request: httpx.Request):
        return httpx.Response(200, text="<<<MALFORMED XML NOT RSS>>>", request=request)

    mock_client_bad = httpx.Client(transport=httpx.MockTransport(mock_malformed))
    feed_client_bad = FeedClient(client=mock_client_bad)
    res_bad = feed_client_bad.fetch_and_parse("bad_feed", "https://example.org/bad.xml")
    assert res_bad.entries == []


def test_nasa_apod_http_and_timeout_failures() -> None:
    """Verify NasaClient handles HTTP 404, 429, and timeouts without crashing."""
    settings = Settings(NASA_API_KEY=SecretStr("mock_nasa_key"))

    # 1. 404 Not Found -> Status FAILED
    def mock_404(request: httpx.Request):
        return httpx.Response(404, text="404 Not Found", request=request)

    client_404 = NasaClient(
        http_client=httpx.Client(transport=httpx.MockTransport(mock_404)),
        settings=settings,
    )
    res_404 = client_404.discover(lookback_days=1, persist=False)
    assert res_404.candidates == []
    assert res_404.provider_result is not None
    assert res_404.provider_result.status == ProviderStatusEnum.FAILED

    # 2. 429 Rate Limited -> Status DEGRADED
    def mock_429(request: httpx.Request):
        return httpx.Response(429, text="429 Too Many Requests", request=request)

    client_429 = NasaClient(
        http_client=httpx.Client(transport=httpx.MockTransport(mock_429)),
        settings=settings,
    )
    res_429 = client_429.discover(lookback_days=1, persist=False)
    assert res_429.candidates == []
    assert res_429.provider_result is not None
    assert res_429.provider_result.status in (
        ProviderStatusEnum.DEGRADED,
        ProviderStatusEnum.FAILED,
    )

    # 3. Request Timeout -> Status FAILED
    def mock_timeout(request: httpx.Request):
        raise httpx.ReadTimeout("Request timed out", request=request)

    client_timeout = NasaClient(
        http_client=httpx.Client(transport=httpx.MockTransport(mock_timeout)),
        settings=settings,
    )
    res_timeout = client_timeout.discover(lookback_days=1, persist=False)
    assert res_timeout.candidates == []
    assert res_timeout.provider_result is not None
    assert res_timeout.provider_result.status == ProviderStatusEnum.FAILED


def test_searxng_connection_refused_and_malformed_json() -> None:
    """Verify SearxngClient handles unavailable server and malformed responses."""

    # 1. Connection Refused -> Status FAILED
    def mock_refused(request: httpx.Request):
        raise httpx.ConnectError("Connection refused: [Errno 111]", request=request)

    client_refused = SearxngClient(
        http_client=httpx.Client(transport=httpx.MockTransport(mock_refused))
    )
    res_refused = client_refused.search("exoplanet atmospheres")
    assert res_refused.results == []
    assert res_refused.provider_result is not None
    assert res_refused.provider_result.status == ProviderStatusEnum.FAILED

    # 2. Malformed non-JSON response -> Status FAILED
    def mock_bad_json(request: httpx.Request):
        return httpx.Response(
            200, text="<html><body>Bad Gateway 502</body></html>", request=request
        )

    client_bad = SearxngClient(
        http_client=httpx.Client(transport=httpx.MockTransport(mock_bad_json))
    )
    res_bad = client_bad.search("exoplanet atmospheres")
    assert res_bad.results == []
    assert res_bad.provider_result is not None
    assert res_bad.provider_result.status == ProviderStatusEnum.FAILED


def test_tavily_auth_and_rate_limit_failures() -> None:
    """Verify TavilyClient handles 401 Unauthorized and 429 Rate Limits."""

    # 1. 401 Unauthorized -> Status FAILED
    def mock_401(request: httpx.Request):
        return httpx.Response(401, json={"error": "Invalid API key"}, request=request)

    client_401 = TavilyClient(
        api_key="invalid_key",
        http_client=httpx.Client(transport=httpx.MockTransport(mock_401)),
    )
    res_401 = client_401.search("exoplanet atmospheres")
    assert res_401.results == []
    assert res_401.provider_result is not None
    assert res_401.provider_result.status == ProviderStatusEnum.FAILED

    # 2. 429 Rate Limit -> Status DEGRADED
    def mock_429(request: httpx.Request):
        return httpx.Response(429, json={"error": "Rate limit exceeded"}, request=request)

    client_429 = TavilyClient(
        api_key="valid_key",
        http_client=httpx.Client(transport=httpx.MockTransport(mock_429)),
    )
    res_429 = client_429.search("exoplanet atmospheres")
    assert res_429.results == []
    assert res_429.provider_result is not None
    assert res_429.provider_result.status in (
        ProviderStatusEnum.DEGRADED,
        ProviderStatusEnum.FAILED,
    )


def test_youtube_quota_exhaustion_handling(tmp_path: Path) -> None:
    """Verify YouTube client and enrichment service degrade gracefully upon quotaExceeded 403."""

    def mock_quota_403(request: httpx.Request):
        return httpx.Response(
            403,
            json={
                "error": {
                    "errors": [
                        {
                            "reason": "quotaExceeded",
                            "message": "The request cannot be completed because you have exceeded your quota.",
                        }
                    ],
                    "code": 403,
                    "message": "Quota exceeded",
                }
            },
            request=request,
        )

    yt_client = YouTubeClient(
        api_key="mock_yt_key",
        http_client=httpx.Client(transport=httpx.MockTransport(mock_quota_403)),
    )

    # 1. Low-level client raises YouTubeQuotaExhaustedError
    with pytest.raises(YouTubeQuotaExhaustedError):
        yt_client.search_video_ids("Gliese 486 b atmosphere")

    # 2. Enrichment service degrades gracefully without aborting the pipeline
    db = DatabaseManager(f"sqlite:///{tmp_path / 'yt_quota.db'}")
    db.initialize()
    with db.session() as session:
        budget = BudgetService(session)
        cache = CacheService(session)
        service = YouTubeEnrichmentService(
            client=yt_client,
            cache_service=cache,
            budget_service=budget,
        )
        cand = Candidate(
            id="cand_yt_quota",
            provider="rss",
            source="Nature",
            canonical_url="https://example.org/sample",
            title="Exoplanet Atmosphere",
            summary="A study of exoplanet atmospheres.",
            preliminary_score=85.0,
            score_details=CandidateScore(novelty=85.0, scientific_depth=85.0, composite_score=85.0),
            status=ProcessingStatus.TRIAGED,
        )
        reordered, results, provider_res = service.enrich_shortlist([cand], run_id="run_quota_test")
        assert len(results) == 1
        assert results[0].data_completeness == "failed"
        assert results[0].provider_result is not None
        assert results[0].provider_result.status == ProviderStatusEnum.DEGRADED
        assert results[0].provider_result.error_code == "QUOTA_EXHAUSTED"


def test_openai_retry_and_timeout_exhaustion() -> None:
    """Verify OpenAITextGateway fails cleanly with LLMError when retries are exhausted."""
    mock_client = MagicMock()
    mock_client.beta.chat.completions.parse.side_effect = openai.APITimeoutError(
        request=MagicMock()
    )

    gateway = OpenAITextGateway(
        client=mock_client,
        settings=Settings(
            OPENAI_API_KEY=SecretStr("sk-test-nonempty"),
            LLM_MAX_RETRIES=1,
        ),
    )

    with pytest.raises(LLMError, match="OpenAI call failed for role 'extraction'"):
        gateway.generate_structured(
            task_role=TaskRole.EXTRACTION,
            response_model=ResearchSynthesisDraft,
            system_prompt="Audit prompt",
            user_prompt="Content",
            run_id="run_retry_test",
        )


def test_cache_transitions_and_ttl(tmp_path: Path) -> None:
    """Verify CacheService respects TTL expiration and correctly identifies misses."""
    db = DatabaseManager(f"sqlite:///{tmp_path / 'cache_test.db'}")
    db.initialize()

    with db.session() as session:
        cache = CacheService(session=session)

        cache.set(
            cache_key="key_1",
            provider="openai",
            query_hash="hash_1",
            cache_identity={"test": "ident_1"},
            response_data={"result": "valid_data"},
            ttl_seconds=1,
        )
        session.commit()

        # Immediately available
        cached = cache.get("key_1")
        assert cached == {"result": "valid_data"}

        # Simulate TTL expiry by backdating expires_at in database
        entry = session.get(ProviderCacheModel, "key_1")
        assert entry is not None
        entry.expires_at = datetime.now(UTC) - timedelta(seconds=10)
        session.commit()

        # Cache should now report miss
        expired_cached = cache.get("key_1")
        assert expired_cached is None


def test_interrupted_export_atomic_cleanup(
    tmp_path: Path,
    sample_ready_workflow_result: WorkflowResult,  # noqa: F811
) -> None:
    """Verify that a failure during package export cleans up partial output without corruption."""
    out_dir = tmp_path / "output_atomic"
    out_dir.mkdir()

    claim = ClaimEvidence(
        claim_id="c1",
        claim_text="Sample scientific claim",
        status=EvidenceStatus.SUPPORTED,
    )
    cand = Candidate(
        id="cand_atomic",
        provider="rss",
        source="Nature",
        canonical_url="https://example.org/sample",
        title="Sample Topic",
        preliminary_score=80.0,
    )
    packet = ResearchPacket(
        candidate_id="cand_atomic",
        central_claim=claim,
        claim_ledger=[claim],
        decision="proceed",
    )

    # 1. Missing required payload: raises ValueError and creates no directories
    broken_result = WorkflowResult(
        status=WorkflowStatus.READY_FOR_REVIEW,
        project_id="proj_atomic_fail",
        candidate=cand,
        research_packet=packet,
        payload=None,
        manifest=RunManifest(project_id="proj_atomic_fail", candidate_id="cand_atomic"),
    )

    with pytest.raises(ValueError, match="payload is None"):
        export_production_package(broken_result, out_dir)

    target = out_dir / "proj_atomic_fail"
    assert not target.exists(), "Target production directory should not exist after failed export"

    # 2. Interrupted export during staging cleans up temporary directory atomically
    with patch(
        "app.export.exporter._validate_temp_files",
        side_effect=RuntimeError("Disk failure during export"),
    ):
        with pytest.raises(RuntimeError, match="Disk failure during export"):
            export_production_package(sample_ready_workflow_result, out_dir)

    final_target = out_dir / sample_ready_workflow_result.project_id
    assert not final_target.exists(), "Target directory must not exist when export was interrupted"
    temp_dirs = list(out_dir.glob(".tmp_*"))
    assert len(temp_dirs) == 0, "Temporary staging directories must be deleted on export failure"


def test_live_provider_failure_never_silently_substitutes_fixtures() -> None:
    """Verify live mode fails explicitly and never secretly returns fixture data."""

    def mock_conn_error(request: httpx.Request):
        raise httpx.ConnectError("Network offline", request=request)

    nasa = NasaClient(
        http_client=httpx.Client(transport=httpx.MockTransport(mock_conn_error)),
        settings=Settings(NASA_API_KEY=SecretStr("mock_key")),
    )
    res = nasa.discover(lookback_days=1, persist=False)

    # In live mode with network failure, candidates must be empty - NOT the sample fixture APOD
    assert len(res.candidates) == 0
    assert res.provider_result is not None
    assert res.provider_result.status == ProviderStatusEnum.FAILED
    assert not any(c.id == "cand_nasa_apod_sample" for c in res.candidates)
