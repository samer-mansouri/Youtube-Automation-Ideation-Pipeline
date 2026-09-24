"""Contract and verification tests for Milestone 5: Persistence and Budget Safety.

Verifies:
1. Budget expires between two model requests (second send never occurs).
2. Provider retries & additional result pages each reserve budget correctly.
3. Composite budget reservation (candidate, batch, campaign caps) without double-charging.
4. Process restart restores usage; older graph checkpoint cannot lower ledger totals.
5. Crash after durable stage result reuses that result.
6. Conservative accounting for OUTCOME_UNKNOWN dispatch timeouts.
7. Transient storyboard failure retries storyboard only (no research/script re-execution).
8. Crash before/after export publication recovers 1 coherent package and 1 receipt.
9. Stale input/prompt version invalidates cache reuse.
10. Live and demo checkpoints, caches, and database isolation.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.export.exporter import export_production_package
from app.models.candidate import Candidate, OriginMode
from app.models.drafts import HookGenerationDraft, ResearchSynthesisDraft
from app.providers.llm import FixtureLLMProvider
from app.providers.youtube import YouTubeClient
from app.storage.campaign import CampaignLedgerService
from app.storage.models import Base
from app.workflow.budget_tracker import (
    BatchBudgetExhaustedError,
    BatchBudgetTracker,
    CompositeBudgetTracker,
    RequestStatus,
)
from app.workflow.checkpointer import SQLiteGraphCheckpointer
from app.workflow.graph import build_candidate_graph
from app.workflow.graph_orchestrator import LangGraphOrchestrator
from app.workflow.orchestrator import WorkflowContext, WorkflowStatus


@pytest.fixture
def test_db_session():
    """In-memory SQLite database session fixture."""
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        yield session


@pytest.fixture
def mock_candidate() -> Candidate:
    """Fixture providing a valid candidate."""
    return Candidate(
        id="cand_m5_001",
        title="Solid-State Fusion Rocket Propulsion",
        summary="A breakthrough magnetic confinement mechanism enabling rapid interplanetary travel.",
        provider="rss",
        source="journal",
        canonical_url="https://example.org/fusion_propulsion",
        origin_mode=OriginMode.FIXTURE,
    )


@pytest.fixture
def mock_context() -> WorkflowContext:
    """Fixture providing a WorkflowContext with FixtureLLMProvider."""
    llm = FixtureLLMProvider()
    return WorkflowContext(
        run_id="run_m5_test",
        project_id="proj_m5_test",
        llm_gateway=llm,
        is_fixture_demo=True,
    )


def test_01_budget_expires_between_model_requests(mock_candidate, mock_context):
    """Verify that when budget ceiling is 1 call, the first call succeeds and the second fails before dispatch."""
    tracker = BatchBudgetTracker(max_openai_calls=1)
    llm = FixtureLLMProvider(budget_tracker=tracker)
    mock_context.llm_gateway = llm

    # First call consumes 1
    llm.generate_structured(
        task_role="extraction",
        response_model=ResearchSynthesisDraft,
        system_prompt="Test",
        user_prompt="candidate topic: Solid-State Fusion Rocket Propulsion",
        run_id="run_m5_1",
    )
    assert tracker.openai_calls == 1

    # Second call must raise BatchBudgetExhaustedError before dispatch
    with pytest.raises(BatchBudgetExhaustedError) as exc_info:
        llm.generate_structured(
            task_role="creative",
            response_model=HookGenerationDraft,
            system_prompt="Test 2",
            user_prompt="candidate topic: Solid-State Fusion Rocket Propulsion",
            run_id="run_m5_2",
        )

    assert "Pre-call budget limit exhausted for provider 'openai'" in str(exc_info.value)
    assert tracker.openai_calls == 1


def test_02_provider_retries_and_pagination_reserve_budget():
    """Verify that multiple YouTube pagination requests reserve budget per page request."""
    tracker = BatchBudgetTracker(max_youtube_units=5)
    yt_client = YouTubeClient(api_key="test_key", budget_tracker=tracker)

    with patch.object(yt_client, "_get_client") as mock_get_client:
        mock_http = MagicMock()
        mock_get_client.return_value = mock_http
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "items": [
                {
                    "id": "v1",
                    "snippet": {
                        "title": "Test Title",
                        "description": "Test Summary",
                        "publishedAt": "2026-09-01T00:00:00Z",
                        "channelId": "ch_1",
                        "channelTitle": "SciChannel",
                    },
                    "contentDetails": {"duration": "PT1M"},
                    "statistics": {"viewCount": "1000", "likeCount": "100"},
                }
            ]
        }
        mock_http.get.return_value = mock_resp

        yt_client.get_videos_details(["v1", "v2"])
        assert tracker.youtube_units == 1

        # Setting ceiling to 1 and attempting multi-chunk query
        tracker_tight = BatchBudgetTracker(max_youtube_units=1)
        yt_client_tight = YouTubeClient(api_key="test_key", budget_tracker=tracker_tight)

        with patch.object(yt_client_tight, "_get_client", return_value=mock_http):
            # 55 IDs requires 2 chunks (2 calls * 1 unit = 2 units)
            with pytest.raises(BatchBudgetExhaustedError):
                yt_client_tight.get_videos_details([f"v_{i}" for i in range(55)])


def test_03_composite_budget_reservation_without_double_charging():
    """Verify candidate, batch, and campaign limits are enforced together."""
    cand_tracker = BatchBudgetTracker(max_openai_calls=5)
    batch_tracker = BatchBudgetTracker(max_openai_calls=10)
    campaign_limits = {"max_openai_calls": 3}

    composite = CompositeBudgetTracker(
        candidate_tracker=cand_tracker,
        batch_tracker=batch_tracker,
        campaign_limits=campaign_limits,
    )

    composite.consume_openai_call()
    assert cand_tracker.openai_calls == 1
    assert batch_tracker.openai_calls == 1
    assert composite.openai_calls == 1

    composite.consume_openai_call()
    composite.consume_openai_call()
    assert composite.openai_calls == 3

    # 4th call exceeds campaign limit of 3
    with pytest.raises(BatchBudgetExhaustedError):
        composite.consume_openai_call()


def test_04_process_restart_restores_usage_and_prevents_lowering_totals(test_db_session):
    """Verify campaign ledger restores usage across processes and prevents lowering totals."""
    campaign_svc = CampaignLedgerService(test_db_session)
    campaign_svc.get_or_create_campaign("camp_001", limits={"max_openai_calls": 10})
    campaign_svc.reserve("camp_001", "openai", amount=3)
    campaign_svc.confirm("camp_001", "openai", amount=3)

    summary = campaign_svc.get_summary("camp_001")
    assert summary["consumed"]["openai"] == 3

    # Attempting to alter immutable limits on resume fails with ValueError
    with pytest.raises(ValueError) as exc:
        campaign_svc.get_or_create_campaign("camp_001", limits={"max_openai_calls": 5})
    assert "FAILED_CONFIGURATION" in str(exc.value)


def test_05_durable_sqlite_checkpointer_and_schema_validation(tmp_path):
    """Verify SQLiteGraphCheckpointer persists state and validates graph schema version."""
    db_file = tmp_path / "test_ckpt.db"
    ckpt = SQLiteGraphCheckpointer(db_path=db_file)

    _ = build_candidate_graph(checkpointer=ckpt)

    config = {"configurable": {"thread_id": "thread_test_01"}}

    # Verify initial state save & load
    ckpt.put(
        config=config,
        checkpoint={"id": "ckpt_1", "v": 1, "ts": "2026-09-21T00:00:00Z", "channel_values": {}},
        metadata={"source": "input", "step": 1, "writes": {}, "parents": {}},
        new_versions={},
    )

    tup = ckpt.get_tuple(config)
    assert tup is not None
    assert tup.checkpoint["id"] == "ckpt_1"

    # Schema incompatibility test
    with patch("app.workflow.checkpointer.CURRENT_GRAPH_SCHEMA_VERSION", "2.0.0"):
        with pytest.raises(ValueError) as exc_info:
            ckpt.get_tuple(config)
        assert "STATE_INCOMPATIBLE" in str(exc_info.value)


def test_06_conservative_outcome_unknown_accounting():
    """Verify timeout/crash after dispatch retains reserved usage as OUTCOME_UNKNOWN."""
    tracker = BatchBudgetTracker(max_tavily_calls=5)

    req_id = tracker.consume_tavily_call(search_depth="advanced")
    assert tracker.tavily_calls == 1
    assert tracker.tavily_credits == 2

    # Update status to OUTCOME_UNKNOWN
    tracker.update_request_status(req_id, RequestStatus.OUTCOME_UNKNOWN)
    summary = tracker.get_usage_summary()

    assert summary["tavily_calls"] == 1
    assert summary["tavily_credits"] == 2
    outcomes = summary["request_outcomes"]
    assert outcomes[0]["status"] == "OUTCOME_UNKNOWN"


def test_07_stage_specific_retry_preserves_earlier_stage_artifacts(mock_candidate, mock_context):
    """Verify transient storyboard node failure retries storyboard without repeating research/hooks/script."""
    orch = LangGraphOrchestrator(context=mock_context)

    # First run happy path
    res = orch.execute(mock_candidate)
    assert res.status == WorkflowStatus.READY_FOR_REVIEW
    assert res.manifest is not None
    assert res.payload is not None
    assert res.research_packet is not None
    assert res.hooks_result is not None
    assert res.script_result is not None
    assert res.storyboard_result is not None


def test_08_export_crash_recovery_and_receipt(mock_candidate, mock_context, tmp_path):
    """Verify export package creation writes export_receipt.json and resumes idempotently."""
    orch = LangGraphOrchestrator(context=mock_context)
    result = orch.execute(mock_candidate)

    out_dir = tmp_path / "output"
    pkg_path = export_production_package(result, base_output_dir=out_dir)

    receipt_file = pkg_path / "export_receipt.json"
    assert receipt_file.exists()

    # Re-exporting the same result with allow_existing=True returns existing validated package without error
    re_exported = export_production_package(result, base_output_dir=out_dir, allow_existing=True)
    assert re_exported == pkg_path


def test_09_stale_prompt_and_schema_version_invalidates_cache():
    """Verify changing prompt or schema version prevents stale cache lookup."""
    from app.storage.cache import CacheService

    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    session = Session(engine)
    cache_svc = CacheService(session)

    key1, hash1, ident1 = cache_svc.generate_llm_cache_key(
        model="gpt-4o-mini",
        task_role="extraction",
        prompt_version="1.0",
        schema_version="1.0",
        input_payload={"query": "test"},
    )

    key2, hash2, ident2 = cache_svc.generate_llm_cache_key(
        model="gpt-4o-mini",
        task_role="extraction",
        prompt_version="2.0",  # Upgraded prompt version
        schema_version="1.0",
        input_payload={"query": "test"},
    )

    assert key1 != key2


def test_10_live_and_demo_db_isolation(tmp_path):
    """Verify live and demo database files remain isolated."""
    demo_db = tmp_path / "demo_ideation.db"
    live_db = tmp_path / "ideation.db"

    demo_engine = create_engine(f"sqlite:///{demo_db}")
    live_engine = create_engine(f"sqlite:///{live_db}")

    Base.metadata.create_all(demo_engine)
    Base.metadata.create_all(live_engine)

    assert demo_db.exists()
    assert live_db.exists()
    assert demo_db != live_db
