"""Comprehensive offline tests for Stage 08: YouTube public comparison signals and quota controls."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock

import httpx
import pytest

from app.config import Settings
from app.models.base import normalize_canonical_url
from app.models.candidate import Candidate, CandidateScore, ProcessingStatus
from app.models.diagnostics import ProviderStatusEnum
from app.models.youtube import (
    YouTubeVideoMetadata,
)
from app.providers.youtube import (
    YouTubeAuthError,
    YouTubeClient,
    YouTubeEnrichmentService,
    YouTubeQuotaExhaustedError,
    YouTubeTimeoutError,
)
from app.providers.youtube_metrics import (
    classify_short_heuristic,
    compute_comparison_signals,
    parse_iso8601_duration,
)
from app.storage.budget import (
    YOUTUBE_QUOTA_POLICY_VERSION,
    BudgetService,
)
from app.storage.cache import CacheService
from app.storage.db import DatabaseManager

# -----------------------------------------------------------------------------
# Fixtures
# -----------------------------------------------------------------------------


@pytest.fixture
def mock_clock() -> datetime:
    return datetime(2026, 9, 18, 12, 0, 0, tzinfo=UTC)


@pytest.fixture
def db_session(tmp_path):
    db_file = tmp_path / "test_youtube.db"
    db = DatabaseManager(f"sqlite:///{db_file.as_posix()}")
    db.initialize()
    with db.session() as session:
        yield session
    db.close()


def make_test_candidate(cand_id: str, title: str, prelim_score: float) -> Candidate:
    return Candidate(
        id=cand_id,
        provider="rss",
        source="nasa",
        canonical_url=normalize_canonical_url(f"https://example.com/topic/{cand_id}"),
        title=title,
        summary=f"Summary for {title}",
        preliminary_score=prelim_score,
        score_details=CandidateScore(
            novelty=prelim_score,
            scientific_depth=prelim_score,
            composite_score=prelim_score,
        ),
        status=ProcessingStatus.TRIAGED,
    )


# -----------------------------------------------------------------------------
# 1. Duration Parsing and Shorts Heuristic Tests
# -----------------------------------------------------------------------------


def test_parse_iso8601_duration():
    assert parse_iso8601_duration("PT15S") == 15
    assert parse_iso8601_duration("PT1M") == 60
    assert parse_iso8601_duration("PT1M15S") == 75
    assert parse_iso8601_duration("PT1H2M30S") == 3750
    assert parse_iso8601_duration("P1D") == 86400
    assert parse_iso8601_duration("P1DT2H30M") == 95400
    assert parse_iso8601_duration("") is None
    assert parse_iso8601_duration(None) is None
    assert parse_iso8601_duration("INVALID_DURATION") is None
    assert parse_iso8601_duration("120") is None


def test_classify_short_heuristic():
    # <= 60s is heuristically Short
    assert classify_short_heuristic(15) is True
    assert classify_short_heuristic(60) is True
    # > 60s is not
    assert classify_short_heuristic(61) is False
    assert classify_short_heuristic(3600) is False
    # None is unknown
    assert classify_short_heuristic(None) is None


# -----------------------------------------------------------------------------
# 2. Transparent Comparison Signals Calculation Tests
# -----------------------------------------------------------------------------


def test_comparison_signals_zero_views_and_missing_counts(mock_clock):
    v1 = YouTubeVideoMetadata(
        video_id="vid1",
        title="Zero Views Video",
        channel_id="c1",
        published_at=mock_clock - timedelta(days=10),
        duration_seconds=45,
        view_count=0,  # Zero views is valid data, not missing
        url="https://www.youtube.com/watch?v=vid1",
    )
    v2 = YouTubeVideoMetadata(
        video_id="vid2",
        title="Hidden Views Video",
        channel_id="c2",
        published_at=mock_clock - timedelta(days=10),
        duration_seconds=50,
        view_count=None,  # Missing/hidden views
        url="https://www.youtube.com/watch?v=vid2",
    )
    v3 = YouTubeVideoMetadata(
        video_id="vid3",
        title="Standard Views Video",
        channel_id="c3",
        published_at=mock_clock - timedelta(days=10),
        duration_seconds=55,
        view_count=1000,
        url="https://www.youtube.com/watch?v=vid3",
    )

    signals = compute_comparison_signals([v1, v2, v3], now=mock_clock)
    assert signals.sample_size == 3
    assert signals.valid_views_count == 2
    assert signals.missing_data_count == 1
    # Median of 0 and 1000 is 500
    assert signals.median_views == 500.0
    assert signals.log10_median_views is not None
    assert signals.channel_diversity == 1.0  # 3 distinct channels out of 3


def test_comparison_signals_future_dates_and_tiny_age(mock_clock):
    v_future = YouTubeVideoMetadata(
        video_id="vid_fut",
        title="Future Video",
        channel_id="c1",
        published_at=mock_clock + timedelta(hours=2),  # Future date
        view_count=50,
        url="https://www.youtube.com/watch?v=vid_fut",
    )
    v_young = YouTubeVideoMetadata(
        video_id="vid_young",
        title="1-hour Old Video",
        channel_id="c2",
        published_at=mock_clock - timedelta(hours=1),  # Age ~0.04 days
        view_count=20,
        url="https://www.youtube.com/watch?v=vid_young",
    )

    signals = compute_comparison_signals([v_future, v_young], now=mock_clock, min_age_days=1.0)
    assert signals.tiny_age_count == 2
    # Check that rates used the 1.0 day minimum denominator rather than 0.04 days (which would have yielded 480 views/day)
    # v_young rate: 20 / 1.0 = 20.0 views/day; v_future rate: 50 / 1.0 = 50.0 views/day
    assert signals.median_lifetime_views_per_day == 35.0  # median(20, 50)


def test_comparison_signals_outlier_detection(mock_clock):
    videos = []
    # 5 normal videos with 1,000 views each from same channel
    for i in range(5):
        videos.append(
            YouTubeVideoMetadata(
                video_id=f"v_norm_{i}",
                title=f"Normal Video {i}",
                channel_id="chan_a",
                published_at=mock_clock - timedelta(days=20),
                view_count=1000,
                url=f"https://www.youtube.com/watch?v=v_norm_{i}",
            )
        )
    # 1 viral mega outlier with 10,000,000 views
    videos.append(
        YouTubeVideoMetadata(
            video_id="v_viral",
            title="Viral Video",
            channel_id="chan_b",
            published_at=mock_clock - timedelta(days=20),
            view_count=10000000,
            url="https://www.youtube.com/watch?v=v_viral",
        )
    )

    signals = compute_comparison_signals(videos, now=mock_clock)
    assert signals.sample_size == 6
    assert signals.flagged_outliers_count == 1
    # Median is computed over non-outliers, resisting the 10M viral outlier
    assert signals.median_views == 1000.0


# -----------------------------------------------------------------------------
# 3. YouTubeClient Endpoint Mocking & Error Handling Tests
# -----------------------------------------------------------------------------


def test_youtube_client_search_video_ids():
    mock_search_json = {
        "items": [
            {"id": {"kind": "youtube#video", "videoId": "v123"}},
            {"id": {"kind": "youtube#video", "videoId": "v456"}},
        ]
    }
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json=mock_search_json))
    client = YouTubeClient(api_key="test_key", http_client=httpx.Client(transport=transport))

    ids = client.search_video_ids("quantum propulsion")
    assert ids == ["v123", "v456"]


def test_youtube_client_details_batching():
    # 60 video IDs should batch into 2 requests (50 + 10)
    video_ids = [f"vid_{i:03d}" for i in range(60)]
    request_count = 0

    def mock_handler(request: httpx.Request) -> httpx.Response:
        nonlocal request_count
        request_count += 1
        query_params = httpx.QueryParams(request.url.query)
        ids_param = query_params.get("id", "")
        ids_in_req = ids_param.split(",") if ids_param else []

        items = []
        for vid in ids_in_req:
            items.append(
                {
                    "id": vid,
                    "snippet": {
                        "title": f"Title {vid}",
                        "channelId": "chan1",
                        "channelTitle": "Space Channel",
                        "publishedAt": "2026-06-01T10:00:00Z",
                    },
                    "contentDetails": {"duration": "PT45S"},
                    "statistics": {"viewCount": "5000", "likeCount": "200"},
                }
            )
        return httpx.Response(200, json={"items": items})

    transport = httpx.MockTransport(mock_handler)
    client = YouTubeClient(api_key="test_key", http_client=httpx.Client(transport=transport))

    results = client.get_videos_details(video_ids)
    assert len(results) == 60
    assert request_count == 2
    assert results[0].is_short_heuristic is True
    assert results[0].view_count == 5000


def test_youtube_client_bad_key_error():
    bad_key_json = {
        "error": {
            "code": 400,
            "message": "API key not valid. Please pass a valid API key.",
            "errors": [{"message": "API key not valid.", "reason": "keyInvalid"}],
        }
    }
    transport = httpx.MockTransport(lambda request: httpx.Response(400, json=bad_key_json))
    client = YouTubeClient(
        api_key="secret_bad_key_12345", http_client=httpx.Client(transport=transport)
    )

    with pytest.raises(YouTubeAuthError) as exc_info:
        client.search_video_ids("fusion reactor")

    # Assert the secret key itself is not leaked in the exception message
    assert "secret_bad_key_12345" not in str(exc_info.value)


def test_youtube_client_quota_exhaustion_error():
    quota_json = {
        "error": {
            "code": 403,
            "message": "The request cannot be completed because you have exceeded your quota.",
            "errors": [{"reason": "quotaExceeded"}],
        }
    }
    transport = httpx.MockTransport(lambda request: httpx.Response(403, json=quota_json))
    client = YouTubeClient(api_key="test_key", http_client=httpx.Client(transport=transport))

    with pytest.raises(YouTubeQuotaExhaustedError):
        client.search_video_ids("warp drive")


def test_youtube_client_timeout():
    def mock_timeout(request: httpx.Request):
        raise httpx.ReadTimeout("Connection timed out")

    transport = httpx.MockTransport(mock_timeout)
    client = YouTubeClient(api_key="test_key", http_client=httpx.Client(transport=transport))

    with pytest.raises(YouTubeTimeoutError):
        client.search_video_ids("dyson sphere")


# -----------------------------------------------------------------------------
# 4. YouTubeEnrichmentService Integration & Quota Accounting Tests
# -----------------------------------------------------------------------------


def test_enrichment_service_cache_hit_spends_zero_quota(db_session, mock_clock):
    cache = CacheService(db_session, clock=lambda: mock_clock)
    budget = BudgetService(db_session, clock=lambda: mock_clock)

    cand = make_test_candidate("cand_1", "Room Temperature Superconductors", 85.0)

    # Pre-populate cache
    cached_video = YouTubeVideoMetadata(
        video_id="cached_vid_1",
        title="Superconductor Breakthrough",
        channel_id="c_cached",
        published_at=mock_clock - timedelta(days=5),
        duration_seconds=50,
        view_count=50000,
        url="https://www.youtube.com/watch?v=cached_vid_1",
    )
    cache_key, q_hash, ident = CacheService.generate_search_cache_key(
        provider="youtube",
        query=cand.title,
        search_params={"lang": "en", "lookback_days": 90},
    )
    cache.set(
        cache_key=cache_key,
        provider="youtube",
        query_hash=q_hash,
        cache_identity=ident,
        response_data={"query": cand.title, "videos": [cached_video.model_dump(mode="json")]},
        ttl_seconds=3600,
    )

    mock_client = MagicMock(spec=YouTubeClient)
    mock_client.api_key = "dummy_key"

    service = YouTubeEnrichmentService(
        client=mock_client,
        cache_service=cache,
        budget_service=budget,
        clock=lambda: mock_clock,
    )

    reordered, results, provider_res = service.enrich_shortlist([cand], run_id="run_cache_test")

    assert len(results) == 1
    assert results[0].from_cache is True
    assert results[0].search_attempts_spent == 0
    assert results[0].details_attempts_spent == 0
    # Client was never called on network
    mock_client.search_video_ids.assert_not_called()
    mock_client.get_videos_details.assert_not_called()

    # Budget spent is 0
    quota_status = budget.get_youtube_quota_status("run_cache_test", now=mock_clock)
    assert quota_status["search_attempts_spent_run"] == 0
    assert quota_status["details_attempts_spent_run"] == 0


def test_enrichment_service_separate_search_and_details_budget(db_session, mock_clock):
    budget = BudgetService(db_session, clock=lambda: mock_clock)

    mock_client = MagicMock(spec=YouTubeClient)
    mock_client.api_key = "valid_key"
    mock_client.search_video_ids.return_value = ["vid1", "vid2"]
    mock_client.get_videos_details.return_value = [
        YouTubeVideoMetadata(
            video_id="vid1",
            title="Video 1",
            channel_id="c1",
            published_at=mock_clock - timedelta(days=2),
            view_count=10000,
            url="https://www.youtube.com/watch?v=vid1",
        )
    ]

    cand = make_test_candidate("cand_1", "Atmospheric Water Harvester", 80.0)

    service = YouTubeEnrichmentService(
        client=mock_client,
        budget_service=budget,
        clock=lambda: mock_clock,
    )

    reordered, results, provider_res = service.enrich_shortlist([cand], run_id="run_budget_test")

    assert len(results) == 1
    assert results[0].from_cache is False
    assert results[0].search_attempts_spent == 1
    assert results[0].details_attempts_spent == 1

    quota_status = budget.get_youtube_quota_status("run_budget_test", now=mock_clock)
    assert quota_status["search_attempts_spent_run"] == 1
    assert quota_status["details_attempts_spent_run"] == 1
    assert quota_status["quota_policy_version"] == YOUTUBE_QUOTA_POLICY_VERSION


def test_enrichment_service_quota_exhaustion_degrades_gracefully(db_session, mock_clock):
    budget = BudgetService(db_session, clock=lambda: mock_clock)

    mock_client = MagicMock(spec=YouTubeClient)
    mock_client.api_key = "valid_key"
    # First search succeeds, second search raises quota exhaustion
    mock_client.search_video_ids.side_effect = [
        ["vid_ok"],
        YouTubeQuotaExhaustedError("YouTube quota exceeded"),
    ]
    mock_client.get_videos_details.return_value = [
        YouTubeVideoMetadata(
            video_id="vid_ok",
            title="Working video",
            channel_id="c1",
            published_at=mock_clock - timedelta(days=5),
            view_count=20000,
            url="https://www.youtube.com/watch?v=vid_ok",
        )
    ]

    candidates = [
        make_test_candidate("c1", "Solid State Batteries", 90.0),
        make_test_candidate("c2", "Fusion Propulsion", 88.0),
        make_test_candidate("c3", "Orbital Solar", 85.0),
    ]

    service = YouTubeEnrichmentService(
        client=mock_client,
        budget_service=budget,
        clock=lambda: mock_clock,
    )

    reordered, results, overall_res = service.enrich_shortlist(
        candidates, run_id="run_exhaust_test"
    )

    assert len(results) == 3
    # Candidate 1 succeeded
    assert results[0].data_completeness == "complete"
    assert results[0].enriched_score is not None

    # Candidate 2 failed due to quota
    assert results[1].data_completeness == "failed"
    assert results[1].enriched_score is None  # Unknown demand, not zero demand!

    # Candidate 3 was NOT contacted because quota is already exhausted
    assert results[2].data_completeness == "failed"
    assert results[2].enriched_score is None

    # Verify search_video_ids was called exactly twice (c1 and c2), never for c3
    assert mock_client.search_video_ids.call_count == 2
    assert overall_res.status == ProviderStatusEnum.DEGRADED


def test_enrichment_service_multiple_runs_share_daily_budget(db_session, mock_clock):
    custom_settings = Settings(
        YOUTUBE_SEARCH_CALLS_PER_DAY=2,
        YOUTUBE_SEARCH_ATTEMPTS_PER_RUN=5,
    )
    budget = BudgetService(db_session, settings=custom_settings, clock=lambda: mock_clock)

    mock_client = MagicMock(spec=YouTubeClient)
    mock_client.api_key = "valid_key"
    mock_client.search_video_ids.return_value = []

    c1 = make_test_candidate("c1", "Topic 1", 70.0)
    c2 = make_test_candidate("c2", "Topic 2", 70.0)
    c3 = make_test_candidate("c3", "Topic 3", 70.0)

    service = YouTubeEnrichmentService(
        client=mock_client,
        budget_service=budget,
        settings=custom_settings,
        clock=lambda: mock_clock,
    )

    # Run 1 uses 2 search calls (reaching the daily ceiling of 2)
    _, res1, _ = service.enrich_shortlist([c1, c2], run_id="run_day_1")
    assert res1[0].search_attempts_spent == 1
    assert res1[1].search_attempts_spent == 1

    # Run 2 attempts enrichment on c3 -> daily ceiling exceeded!
    _, res2, overall2 = service.enrich_shortlist([c3], run_id="run_day_2")
    assert res2[0].data_completeness == "failed"
    assert res2[0].provider_result.error_code == "BUDGET_EXCEEDED"
    assert overall2.status == ProviderStatusEnum.DEGRADED


# -----------------------------------------------------------------------------
# 5. Integration Acceptance Test: 50 Synthetic Candidates
# -----------------------------------------------------------------------------


def test_integration_acceptance_50_synthetic_candidates(db_session, mock_clock):
    """Integration acceptance:

    1. Ingest 50 synthetic candidates.
    2. Assert 0 YouTube requests during normalization and preliminary ranking.
    3. Exactly 5 search attempts for frozen top-five set.
    4. Assert no 6th candidate is contacted.
    5. Detail requests separately counted.
    6. Reorder only the top-5 subset; outside candidates retain preliminary score.
    7. No fabricated private analytics or guaranteed Shorts label.
    """
    budget = BudgetService(db_session, clock=lambda: mock_clock)

    # Ingest 50 synthetic candidates with descending preliminary scores
    all_50_candidates = [
        make_test_candidate(f"cand_{i:02d}", f"Advanced Science Topic {i:02d}", 100.0 - i * 1.5)
        for i in range(50)
    ]

    # Verify candidates are initialized with preliminary score and NO YouTube requests
    assert len(all_50_candidates) == 50
    for c in all_50_candidates:
        assert c.preliminary_score is not None
        assert c.enriched_score is None
        assert c.status == ProcessingStatus.TRIAGED

    mock_client = MagicMock(spec=YouTubeClient)
    mock_client.api_key = "valid_key"

    def mock_search(query: str, **kwargs):
        # Return 3 video IDs per candidate
        cand_num = query.split()[-1]
        return [f"vid_{cand_num}_1", f"vid_{cand_num}_2", f"vid_{cand_num}_3"]

    def mock_details(video_ids: list[str]):
        # Mock public details
        metas = []
        for vid in video_ids:
            metas.append(
                YouTubeVideoMetadata(
                    video_id=vid,
                    title=f"Video for {vid}",
                    channel_id="chan_science",
                    channel_title="Science Lab",
                    published_at=mock_clock - timedelta(days=15),
                    duration_seconds=55,
                    duration_iso="PT55S",
                    is_short_heuristic=True,
                    view_count=25000,
                    like_count=1200,
                    comment_count=150,
                    url=f"https://www.youtube.com/watch?v={vid}",
                )
            )
        return metas

    mock_client.search_video_ids.side_effect = mock_search
    mock_client.get_videos_details.side_effect = mock_details

    service = YouTubeEnrichmentService(
        client=mock_client,
        budget_service=budget,
        clock=lambda: mock_clock,
    )

    # Enrich shortlist
    reordered_all, enrichment_results, provider_res = service.enrich_shortlist(
        all_50_candidates, run_id="acceptance_run"
    )

    # 1. Assert exactly 5 search attempts made
    assert mock_client.search_video_ids.call_count == 5

    # 2. Assert exactly 5 details attempts made
    assert mock_client.get_videos_details.call_count == 5

    # 3. Assert no 6th candidate was contacted
    assert len(enrichment_results) == 5

    # 4. Assert outside candidates (5..49) are completely untouched
    assert len(reordered_all) == 50
    for outside_c in reordered_all[5:]:
        assert outside_c.enriched_score is None
        assert outside_c.status == ProcessingStatus.TRIAGED

    # 5. Assert top 5 candidates have enriched_score and status ENRICHED
    for top_c in reordered_all[:5]:
        assert top_c.enriched_score is not None
        assert top_c.status == ProcessingStatus.ENRICHED
        assert "youtube" in top_c.score_details.score_explanations

    # 6. Assert no fabricated private analytics
    for r in enrichment_results:
        assert r.signals is not None
        # Verify limitations explicitly state the boundaries
        lim_text = " ".join(r.signals.limitations)
        assert "not current velocity" in lim_text
        assert "private YouTube analytics" in lim_text
        assert "not verify 9:16 vertical ratio" in lim_text


def test_integration_acceptance_retry_does_not_contact_sixth_candidate(db_session, mock_clock):
    """When a candidate fails, retrying does NOT contact a 6th candidate or refill the subset."""
    budget = BudgetService(db_session, clock=lambda: mock_clock)

    candidates = [make_test_candidate(f"c{i}", f"Topic {i}", 90.0 - i) for i in range(10)]

    mock_client = MagicMock(spec=YouTubeClient)
    mock_client.api_key = "valid_key"

    # Candidate 0 ok, Candidate 1 fails with transient error, Candidates 2-4 ok
    mock_client.search_video_ids.side_effect = [
        ["v0"],
        YouTubeTimeoutError("Search timed out"),
        ["v2"],
        ["v3"],
        ["v4"],
    ]
    mock_client.get_videos_details.return_value = [
        YouTubeVideoMetadata(
            video_id="v_ok",
            title="Video",
            published_at=mock_clock - timedelta(days=10),
            view_count=5000,
            url="https://www.youtube.com/watch?v=v_ok",
        )
    ]

    service = YouTubeEnrichmentService(
        client=mock_client,
        budget_service=budget,
        clock=lambda: mock_clock,
    )

    reordered, results, _ = service.enrich_shortlist(candidates, run_id="retry_acceptance")

    # Exactly 5 calls were made for candidates c0..c4
    assert mock_client.search_video_ids.call_count == 5
    # c1 failed
    assert results[1].data_completeness == "failed"
    assert results[1].candidate_id == "c1"
    assert results[1].enriched_score is None

    # Outside candidates (c5..c9) were NEVER touched
    for c in reordered[5:]:
        assert c.enriched_score is None
        assert c.id in ("c5", "c6", "c7", "c8", "c9")
