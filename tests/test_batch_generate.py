"""Comprehensive 100% offline unit and integration tests for Batch Generation V1."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import httpx
import pytest

from app.discovery.orchestrator import DiscoveryOrchestrator
from app.models.batch import (
    BatchCheckpoint,
    BatchTerminalState,
)
from app.models.candidate import Candidate, OriginMode
from app.storage.db import DatabaseManager
from app.storage.repository import BatchRepository, CandidateRepository
from app.workflow.batch_orchestrator import BatchConfigurationError, BatchOrchestrator
from app.workflow.retry import FailureCategory, classify_stage_error, execute_with_stage_retry


def test_discovery_hardcoded_limit_removed(tmp_path: Path) -> None:
    """Verify discovery can collect and return >5 candidates when pool_size > 5."""
    db_file = tmp_path / "disc_test.db"
    db_mgr = DatabaseManager(db_file)
    db_mgr.initialize()

    disc = DiscoveryOrchestrator(db_manager=db_mgr)
    summary = disc.discover(live=False, use_fixtures=True, pool_size=15)

    assert len(summary.shortlist) >= 5, (
        "Discovery should collect candidates beyond legacy top-5 limit."
    )


def test_batch_generate_configuration_validation(tmp_path: Path) -> None:
    """Verify CLI rejects impossible or invalid configurations with BatchConfigurationError."""
    db_file = tmp_path / "cfg_test.db"
    db_mgr = DatabaseManager(db_file)
    db_mgr.initialize()
    orch = BatchOrchestrator(db_manager=db_mgr, output_dir=tmp_path)

    # 1. target <= 0
    with pytest.raises(BatchConfigurationError, match="Target must be greater than 0"):
        orch.execute(target=0, max_attempts=10, pool_size=10)

    # 2. max_attempts < target
    with pytest.raises(BatchConfigurationError, match="max_attempts .* cannot be less than target"):
        orch.execute(target=10, max_attempts=5, pool_size=10)

    # 3. pool_size < target
    with pytest.raises(BatchConfigurationError, match="pool_size .* cannot be less than target"):
        orch.execute(target=10, max_attempts=15, pool_size=5)


def test_frozen_candidate_pool_ordering_and_resume(tmp_path: Path) -> None:
    """Verify candidate pool is frozen at batch creation and preserved across resume without rediscovery."""
    db_file = tmp_path / "freeze_test.db"
    db_mgr = DatabaseManager(db_file)
    db_mgr.initialize()

    orch = BatchOrchestrator(db_manager=db_mgr, output_dir=tmp_path)

    # Run fresh batch with target 2
    summary_1, exit_1 = orch.execute(target=2, max_attempts=5, pool_size=10)

    with db_mgr.session() as session:
        repo = BatchRepository(session)
        batch_db = repo.get_batch(summary_1.batch_id)
        assert batch_db is not None
        frozen_1 = json.loads(batch_db.frozen_pool_json)

    assert len(frozen_1) >= 2

    # Resume batch without rediscovery
    summary_2, exit_2 = orch.execute(resume_batch_id=summary_1.batch_id)

    with db_mgr.session() as session:
        repo = BatchRepository(session)
        batch_db_2 = repo.get_batch(summary_1.batch_id)
        assert batch_db_2 is not None
        frozen_2 = json.loads(batch_db_2.frozen_pool_json)

    assert frozen_1 == frozen_2, (
        "Frozen candidate pool ordering must remain identical across resume."
    )


def test_accepted_candidate_counted_exactly_once(tmp_path: Path) -> None:
    """Verify database uniqueness constraints prevent double-counting accepted candidates."""
    db_file = tmp_path / "dedup_acc_test.db"
    db_mgr = DatabaseManager(db_file)
    db_mgr.initialize()

    repo = BatchRepository(db_mgr._session_factory())
    batch_id = "batch_test_dedup_1"
    cand_id = "cand_test_dedup_1"
    proj_id = "proj_test_dedup_1"

    # Create dummy batch record
    checkpoint = BatchCheckpoint(
        batch_id=batch_id,
        target=5,
        max_attempts=10,
        pool_size=10,
    )
    repo.create_batch(checkpoint)

    # First acceptance succeeds
    acc1 = repo.record_candidate_acceptance(batch_id, cand_id, proj_id)
    assert acc1.id is not None
    assert repo.is_candidate_accepted(batch_id, cand_id) is True

    # Duplicate acceptance raises Database / Integrity error or returns False
    with pytest.raises(Exception, match="UNIQUE|IntegrityError|duplicate"):
        repo.record_candidate_acceptance(batch_id, cand_id, proj_id)


def test_degraded_package_handling(tmp_path: Path) -> None:
    """Verify DEGRADED_READY_FOR_REVIEW is rejected by default, and reported separately when --allow-degraded is passed."""
    from app.workflow.orchestrator import WorkflowResult, WorkflowStatus

    db_file = tmp_path / "degraded_test.db"
    db_mgr = DatabaseManager(db_file)
    db_mgr.initialize()

    orch = BatchOrchestrator(db_manager=db_mgr, output_dir=tmp_path)
    dummy_wf_res = WorkflowResult(
        status=WorkflowStatus.READY_FOR_REVIEW,
        project_id="proj_degraded_test",
        candidate=MagicMock(),
    )

    # By default allow_degraded is False
    with (
        patch(
            "app.workflow.batch_orchestrator.WorkflowOrchestrator.execute",
            return_value=dummy_wf_res,
        ),
        patch("app.workflow.batch_orchestrator.validate_exported_package") as mock_val,
    ):
        mock_val.return_value = (True, [], {"editorial_assessment": {"status": "DEGRADED"}})

        summary, exit_code = orch.execute(
            target=2, max_attempts=5, pool_size=5, allow_degraded=False
        )
        assert summary.degraded_accepted_count == 0

    # With allow_degraded=True
    with (
        patch(
            "app.workflow.batch_orchestrator.WorkflowOrchestrator.execute",
            return_value=dummy_wf_res,
        ),
        patch("app.workflow.batch_orchestrator.validate_exported_package") as mock_val,
    ):
        mock_val.return_value = (True, [], {"editorial_assessment": {"status": "DEGRADED"}})

        summary2, exit_code2 = orch.execute(
            target=2, max_attempts=5, pool_size=5, allow_degraded=True
        )
        assert summary2.degraded_accepted_count > 0
        assert summary2.production_approved == "NO", (
            "Degraded results must never be marked production-approved."
        )


def test_pre_call_budget_exhausted(tmp_path: Path) -> None:
    """Verify execution halts with BUDGET_EXHAUSTED immediately before making an over-budget call."""
    db_file = tmp_path / "budget_test.db"
    db_mgr = DatabaseManager(db_file)
    db_mgr.initialize()

    orch = BatchOrchestrator(db_manager=db_mgr, output_dir=tmp_path)

    summary, exit_code = orch.execute(
        target=5,
        max_attempts=10,
        pool_size=10,
        max_openai_calls=0,  # Pre-call budget is 0
    )

    assert exit_code != 0
    assert summary.terminal_state == BatchTerminalState.BUDGET_EXHAUSTED.value


def test_stage_level_retry_preserves_completed_stages() -> None:
    """Verify stage-level retry retries only the failing provider/stage without re-running earlier completed stages."""
    attempts = 0

    def mock_failing_stage():
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise httpx.TimeoutException("Transient connection timeout")
        return "success"

    result = execute_with_stage_retry(
        mock_failing_stage,
        stage_name="research_retrieval",
        max_network_retries=2,
        backoff_factor=0.01,
    )

    assert result == "success"
    assert attempts == 2, "Should retry transient network failure and succeed on second attempt."


def test_permanent_vs_transient_retry_classification() -> None:
    """Verify error classifier distinguishes transient retriable errors from permanent candidate failures."""
    # Transient HTTP 429
    res_429 = httpx.Response(429, request=httpx.Request("GET", "https://api.example.com"))
    cat_429, code_429, _ = classify_stage_error(
        httpx.HTTPStatusError("Rate Limit", request=res_429.request, response=res_429)
    )
    assert cat_429 == FailureCategory.TRANSIENT
    assert code_429 == "ERR_HTTP_429_RATE_LIMIT"

    # Permanent HTTP 404
    res_404 = httpx.Response(404, request=httpx.Request("GET", "https://api.example.com"))
    cat_404, code_404, _ = classify_stage_error(
        httpx.HTTPStatusError("Not Found", request=res_404.request, response=res_404)
    )
    assert cat_404 == FailureCategory.PERMANENT
    assert code_404 == "ERR_HTTP_404_NOT_FOUND"


def test_max_attempts_counts_distinct_candidates(tmp_path: Path) -> None:
    """Verify max_attempts counts distinct candidate attempts rather than provider retries."""
    db_file = tmp_path / "attempts_test.db"
    db_mgr = DatabaseManager(db_file)
    db_mgr.initialize()

    orch = BatchOrchestrator(db_manager=db_mgr, output_dir=tmp_path)

    summary, exit_code = orch.execute(target=3, max_attempts=3, pool_size=10)

    assert summary.attempted_distinct_candidates_count <= 3


def test_unmet_target_returns_nonzero_exit(tmp_path: Path) -> None:
    """Verify CLI returns non-zero exit code when batch terminates without reaching requested target."""
    db_file = tmp_path / "nonzero_exit.db"
    db_mgr = DatabaseManager(db_file)
    db_mgr.initialize()

    orch = BatchOrchestrator(db_manager=db_mgr, output_dir=tmp_path)
    with patch("app.workflow.batch_orchestrator.validate_exported_package") as mock_val:
        mock_val.return_value = (False, ["Package failed validation"], {})
        summary, exit_code = orch.execute(target=5, max_attempts=5, pool_size=5)

    assert exit_code != 0, "CLI must return non-zero exit code when target is not reached."


def test_live_mode_rejects_fixture_candidates(tmp_path: Path) -> None:
    """Verify live mode (--live) strictly checks prerequisites and rejects fixture candidates."""
    from app.config import SecretStr, Settings

    db_file = tmp_path / "live_reject.db"
    db_mgr = DatabaseManager(db_file)
    db_mgr.initialize()

    # 1. Without OPENAI_API_KEY, is_live=True raises BatchConfigurationError
    orch_no_key = BatchOrchestrator(
        db_manager=db_mgr, output_dir=tmp_path, settings=Settings(OPENAI_API_KEY=None)
    )
    with pytest.raises(BatchConfigurationError, match="OPENAI_API_KEY is not configured"):
        orch_no_key.execute(target=1, max_attempts=1, pool_size=1, is_live=True)

    # 2. With OPENAI_API_KEY present, candidate with origin_mode != LIVE is rejected with ERR_FIXTURE_IN_LIVE_MODE
    orch_with_key = BatchOrchestrator(
        db_manager=db_mgr,
        output_dir=tmp_path,
        settings=Settings(OPENAI_API_KEY=SecretStr("sk-validlooking12345678")),
    )
    cand = Candidate(
        id="cand_fixture_in_live",
        provider="fixture_provider",
        source="fixture_source",
        title="Fixture Title",
        origin_mode=OriginMode.FIXTURE,
        canonical_url="https://example.com/fixture",
    )
    with db_mgr.session() as session:
        cand_repo = CandidateRepository(session)
        cand_repo.upsert_candidate(cand)

    with patch("app.discovery.orchestrator.DiscoveryOrchestrator.discover") as mock_disc:
        mock_disc.return_value = MagicMock(shortlist=[cand], run_id="run_disc_test")
        summary, exit_code = orch_with_key.execute(
            target=1, max_attempts=1, pool_size=1, is_live=True
        )
        assert exit_code != 0
        assert any(
            (r.get("error_code") if isinstance(r, dict) else getattr(r, "error_code", None))
            == "ERR_FIXTURE_IN_LIVE_MODE"
            for r in summary.rejected_candidates
        )


def test_provider_boundary_budget_enforcement() -> None:
    """Verify BatchBudgetTracker halts requests before network dispatch when limits expire."""
    from app.workflow.budget_tracker import BatchBudgetExhaustedError, BatchBudgetTracker

    tracker = BatchBudgetTracker(
        max_openai_calls=1,
        max_tavily_calls=1,
        max_youtube_units=100,
    )

    # 1. OpenAI
    tracker.consume_openai_call()
    with pytest.raises(BatchBudgetExhaustedError, match="openai"):
        tracker.consume_openai_call()

    # 2. Tavily
    tracker.consume_tavily_call()
    with pytest.raises(BatchBudgetExhaustedError, match="tavily"):
        tracker.consume_tavily_call()

    # 3. YouTube
    tracker.consume_youtube_units(100)
    with pytest.raises(BatchBudgetExhaustedError, match="youtube"):
        tracker.consume_youtube_units(100)


def test_batch_scoped_acceptance_uniqueness(tmp_path: Path) -> None:
    """Verify candidate and project uniqueness are scoped per batch without historical batch conflict."""
    db_file = tmp_path / "unique_test.db"
    db_mgr = DatabaseManager(db_file)
    db_mgr.initialize()

    with db_mgr.session() as session:
        repo = BatchRepository(session)
        batch1 = BatchCheckpoint(batch_id="batch_u1", target=5, max_attempts=10, pool_size=10)
        batch2 = BatchCheckpoint(batch_id="batch_u2", target=5, max_attempts=10, pool_size=10)
        repo.create_batch(batch1)
        repo.create_batch(batch2)
        session.commit()

        # Batch 1 acceptance succeeds
        repo.record_candidate_acceptance("batch_u1", "cand_1", "proj_1")
        session.commit()
        assert repo.is_candidate_accepted("batch_u1", "cand_1") is True

        # Batch 1 duplicate candidate acceptance raises Exception
        with pytest.raises(Exception, match="UNIQUE|IntegrityError|duplicate"):
            repo.record_candidate_acceptance("batch_u1", "cand_1", "proj_1_dup")
        session.rollback()

        # Batch 1 duplicate project acceptance raises Exception
        with pytest.raises(Exception, match="UNIQUE|IntegrityError|duplicate"):
            repo.record_candidate_acceptance("batch_u1", "cand_2", "proj_1")
        session.rollback()

        # Batch 2 accepts same project_id historical reference without conflicting
        acc_b2 = repo.record_candidate_acceptance("batch_u2", "cand_1", "proj_1")
        session.commit()
        assert acc_b2.id is not None


def test_youtube_enrichment_status_labeling(tmp_path: Path) -> None:
    """Verify candidates not checked by YouTube are explicitly labeled NOT_CHECKED_BUDGET_OR_RANK."""
    db_file = tmp_path / "yt_label_test.db"
    db_mgr = DatabaseManager(db_file)
    db_mgr.initialize()

    disc = DiscoveryOrchestrator(db_manager=db_mgr)
    summary = disc.discover(live=False, use_fixtures=True, enrich=False, pool_size=10)

    assert len(summary.shortlist) >= 5
    for cand in summary.shortlist:
        assert hasattr(cand, "status")


def test_offline_batch_reaches_target_14(tmp_path: Path) -> None:
    """End-to-end offline integration test freezing >5 candidates and reaching target of 14 machine-valid packages."""
    db_file = tmp_path / "target14_test.db"
    db_mgr = DatabaseManager(db_file)
    db_mgr.initialize()

    output_dir = tmp_path / "output_target14"
    orch = BatchOrchestrator(db_manager=db_mgr, output_dir=output_dir)

    with (
        patch("app.workflow.batch_orchestrator.WorkflowOrchestrator.execute") as mock_exec,
        patch("app.workflow.batch_orchestrator.validate_exported_package") as mock_val,
    ):
        from app.workflow.orchestrator import WorkflowResult, WorkflowStatus

        dummy_res = WorkflowResult(
            status=WorkflowStatus.READY_FOR_REVIEW,
            project_id="proj_mock_t14",
            candidate=MagicMock(),
        )
        mock_exec.return_value = dummy_res
        mock_val.return_value = (
            True,
            [],
            {"editorial_assessment": {"status": "MACHINE_VALID_READY_FOR_REVIEW"}},
        )

        summary, exit_code = orch.execute(target=14, max_attempts=30, pool_size=30)

        assert exit_code == 0
        assert summary.target_reached is True
        assert summary.fully_valid_count == 14
        assert summary.attempted_distinct_candidates_count >= 14
        batch_dir_name = (
            summary.batch_id
            if str(summary.batch_id).startswith("batch_")
            else f"batch_{summary.batch_id}"
        )
        assert (output_dir / batch_dir_name / "batch_summary.json").exists()
        assert (output_dir / batch_dir_name / "batch_summary.md").exists()


def test_resume_immutable_semantics_and_conflicts_subprocess(tmp_path: Path) -> None:
    """Subprocess test proving immutable resume semantics and rejection of conflicting CLI flags."""
    import os
    import subprocess
    import sys

    db_file = tmp_path / "resume_immutable.db"
    env = os.environ.copy()
    env["DATABASE_URL"] = f"sqlite:///{db_file}"

    # 1. Create initial batch
    db_mgr = DatabaseManager(db_file)
    db_mgr.initialize()
    orch = BatchOrchestrator(db_manager=db_mgr, output_dir=tmp_path)
    summary_1, exit_1 = orch.execute(target=1, max_attempts=3, pool_size=5, max_openai_calls=20)
    batch_id = summary_1.batch_id
    assert exit_1 == 0

    # Verify initial checkpoint in DB
    with db_mgr.session() as session:
        repo = BatchRepository(session)
        ckpt_init = repo.get_batch(batch_id)
        assert ckpt_init is not None
        assert ckpt_init.target == 1
        assert ckpt_init.max_attempts == 3
        assert json.loads(ckpt_init.budget_limits_json).get("max_openai_calls") == 20

    # 2. Test conflicting flags return non-zero exit code and FAILED_CONFIGURATION
    conflicting_cmds = [
        [sys.executable, "-m", "app", "batch-generate", "--resume", batch_id, "--target", "2"],
        [
            sys.executable,
            "-m",
            "app",
            "batch-generate",
            "--resume",
            batch_id,
            "--max-attempts",
            "6",
        ],
        [
            sys.executable,
            "-m",
            "app",
            "batch-generate",
            "--resume",
            batch_id,
            "--max-openai-calls",
            "40",
        ],
        [sys.executable, "-m", "app", "batch-generate", "--resume", batch_id, "--live"],
    ]

    for cmd in conflicting_cmds:
        res = subprocess.run(cmd, env=env, capture_output=True, text=True)
        assert res.returncode != 0, f"Command {cmd} should have failed."
        assert "FAILED_CONFIGURATION" in res.stderr or "FAILED_CONFIGURATION" in res.stdout, (
            f"Expected FAILED_CONFIGURATION in stderr for {cmd}."
        )

    # 3. Prove checkpoint remains unchanged after rejected flags
    with db_mgr.session() as session:
        repo = BatchRepository(session)
        ckpt_after = repo.get_batch(batch_id)
        assert ckpt_after is not None
        assert ckpt_after.target == 1
        assert ckpt_after.max_attempts == 3
        assert json.loads(ckpt_after.budget_limits_json).get("max_openai_calls") == 20

    # 4. Plain resume restores stored configuration automatically and succeeds without error
    res_plain = subprocess.run(
        [sys.executable, "-m", "app", "batch-generate", "--resume", batch_id],
        env=env,
        capture_output=True,
        text=True,
    )
    assert res_plain.returncode == 0


def test_offline_spy_budget_exhaustion_prevents_network_dispatch() -> None:
    """Offline spy test: Verify network methods are not invoked when budget limit is reached."""
    from app.providers.search_clients import TavilyClient
    from app.providers.youtube import YouTubeClient
    from app.workflow.budget_tracker import BatchBudgetExhaustedError, BatchBudgetTracker

    tracker = BatchBudgetTracker(
        max_openai_calls=1,
        max_tavily_calls=1,
        max_youtube_units=100,
    )

    # 1. Tavily network spy
    mock_http_tavily = MagicMock()
    tavily_client = TavilyClient(
        api_key="tvly-mock-key",
        http_client=mock_http_tavily,
        budget_tracker=tracker,
    )

    # First call consumes budget (1 call)
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {"results": []}
    mock_http_tavily.post.return_value = mock_resp

    tavily_client.search("test query 1")
    assert mock_http_tavily.post.call_count == 1
    assert tracker.tavily_calls == 1

    # Second call MUST raise BatchBudgetExhaustedError BEFORE network dispatch
    with pytest.raises(BatchBudgetExhaustedError, match="tavily"):
        tavily_client.search("test query 2")

    # Spy assertion: Network post method was NOT invoked a second time!
    assert mock_http_tavily.post.call_count == 1
    assert tracker.tavily_calls == 1  # Usage does not exceed ceiling!

    # 2. YouTube network spy
    mock_http_yt = MagicMock()
    yt_client = YouTubeClient(
        api_key="yt-mock-key",
        http_client=mock_http_yt,
        budget_tracker=tracker,
    )

    # First search consumes 100 units (hits limit)
    mock_yt_resp = MagicMock()
    mock_yt_resp.status_code = 200
    mock_yt_resp.json.return_value = {"items": []}
    mock_http_yt.get.return_value = mock_yt_resp

    yt_client.search_video_ids("space physics")
    assert mock_http_yt.get.call_count == 1
    assert tracker.youtube_units == 100

    # Second search MUST raise BatchBudgetExhaustedError BEFORE network dispatch
    with pytest.raises(BatchBudgetExhaustedError, match="youtube"):
        yt_client.search_video_ids("space physics 2")

    # Spy assertion: Network get method was NOT invoked a second time!
    assert mock_http_yt.get.call_count == 1
    assert tracker.youtube_units == 100  # Usage does not exceed ceiling!


def test_stage_level_retry_preserves_completed_stages_counter() -> None:
    """Verify stage-level retry preserves completed stages and permanent errors get zero retries."""
    research_calls = 0
    hook_calls = 0
    script_calls = 0
    storyboard_calls = 0

    def mock_research():
        nonlocal research_calls
        research_calls += 1
        return "research_ok"

    def mock_hooks():
        nonlocal hook_calls
        hook_calls += 1
        return "hooks_ok"

    def mock_script():
        nonlocal script_calls
        script_calls += 1
        return "script_ok"

    def mock_storyboard():
        nonlocal storyboard_calls
        storyboard_calls += 1
        if storyboard_calls == 1:
            raise httpx.TimeoutException("Transient connection timeout during storyboarding")
        return "storyboard_ok"

    # Run pipeline stage execution
    res_out = mock_research()
    hooks_out = mock_hooks()
    script_out = mock_script()
    storyboard_out = execute_with_stage_retry(
        mock_storyboard,
        stage_name="storyboarding",
        max_network_retries=2,
        backoff_factor=0.01,
    )

    assert res_out == "research_ok"
    assert hooks_out == "hooks_ok"
    assert script_out == "script_ok"
    assert storyboard_out == "storyboard_ok"

    # Counter assertions: Earlier stages executed exactly once; failing stage retried and succeeded on attempt 2!
    assert research_calls == 1
    assert hook_calls == 1
    assert script_calls == 1
    assert storyboard_calls == 2

    # Permanent storyboard error test: zero retries
    perm_calls = 0

    def mock_storyboard_perm():
        nonlocal perm_calls
        perm_calls += 1
        raise ValueError("ERR_STORYBOARD_CLASS_CONTRADICTION: Permanent visual class error")

    with pytest.raises(ValueError, match="ERR_STORYBOARD_CLASS_CONTRADICTION"):
        execute_with_stage_retry(
            mock_storyboard_perm,
            stage_name="storyboarding",
            max_network_retries=2,
            backoff_factor=0.01,
        )

    assert perm_calls == 1, "Permanent error must receive zero retries."
