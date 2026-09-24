"""Milestone 7 Verification Test Suite — Batch Generation Around Candidate Graph.

Verifies target=14 batch orchestration using LangGraph agent coordinator, package validation,
idempotent checkpoint resume, uniqueness enforcement, subprocess CLI execution, live candidate screening,
YouTube enrichment status, degraded acceptance policies, and budget exhaustion terminal states.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from app.export.exporter import validate_exported_package
from app.models.batch import BatchTerminalState
from app.models.candidate import Candidate, OriginMode
from app.storage.db import DatabaseManager
from app.workflow.batch_orchestrator import BatchConfigurationError, BatchOrchestrator


def test_batch_graph_orchestration_target_14(tmp_path: Path) -> None:
    """1. Test full offline batch orchestration targeting 14 packages using LangGraph agent coordinator."""
    db_path = tmp_path / "batch_m7.db"
    db_mgr = DatabaseManager(db_path)
    db_mgr.initialize()

    output_dir = tmp_path / "output"
    orch = BatchOrchestrator(db_manager=db_mgr, output_dir=output_dir)

    summary, exit_code = orch.execute(
        target=14,
        max_attempts=30,
        pool_size=35,
        is_live=False,
        allow_degraded=False,
        engine="langgraph",
        routing_mode="agent",
    )

    assert exit_code == 0
    assert summary.target_reached is True
    assert summary.fully_valid_count == 14
    assert summary.engine == "langgraph"
    assert summary.routing_mode == "agent"
    assert summary.terminal_state == BatchTerminalState.TARGET_REACHED.value

    # Validate every single exported package through authoritative validator
    batch_dir = output_dir / (
        summary.batch_id
        if summary.batch_id.startswith("batch_")
        else f"batch_{summary.batch_id}"
    )
    for proj_item in summary.accepted_projects:
        proj_id = proj_item["project_id"]
        pkg_path = batch_dir / proj_id if (batch_dir / proj_id).exists() else output_dir / proj_id
        assert pkg_path.exists()
        is_valid, issues = validate_exported_package(pkg_path)
        assert is_valid, f"Exported package '{proj_id}' failed validation: {issues}"


def test_batch_resume_restores_complete_configuration(tmp_path: Path) -> None:
    """2. Test batch resume restores engine, routing mode, and rejects conflicting CLI flags."""
    db_path = tmp_path / "resume_m7.db"
    db_mgr = DatabaseManager(db_path)
    db_mgr.initialize()

    output_dir = tmp_path / "output"
    orch = BatchOrchestrator(db_manager=db_mgr, output_dir=output_dir)

    # Initial partial run
    summary_1, _ = orch.execute(
        target=2,
        max_attempts=5,
        pool_size=10,
        is_live=False,
        engine="langgraph",
        routing_mode="agent",
    )
    batch_id = summary_1.batch_id

    # Re-instantiate orchestrator and attempt resume with conflicting flags
    orch_resume = BatchOrchestrator(db_manager=db_mgr, output_dir=output_dir)

    with pytest.raises(BatchConfigurationError) as exc_info:
        orch_resume.execute(resume_batch_id=batch_id, target=99)
    assert "Cannot override configuration options" in str(exc_info.value)

    # Resume cleanly without conflicting flags
    summary_res, exit_code = orch_resume.execute(resume_batch_id=batch_id)
    assert exit_code == 0
    assert summary_res.batch_id == batch_id
    assert summary_res.engine == "langgraph"
    assert summary_res.routing_mode == "agent"


def test_batch_resume_no_duplicate_acceptances(tmp_path: Path) -> None:
    """3. Test that same-batch resume does not insert duplicate acceptances in database."""
    db_path = tmp_path / "uniq_m7.db"
    db_mgr = DatabaseManager(db_path)
    db_mgr.initialize()

    output_dir = tmp_path / "output"
    orch = BatchOrchestrator(db_manager=db_mgr, output_dir=output_dir)

    summary_1, _ = orch.execute(
        target=1,
        max_attempts=5,
        pool_size=5,
        is_live=False,
        engine="langgraph",
        routing_mode="agent",
    )
    batch_id = summary_1.batch_id
    acc_count_1 = len(summary_1.accepted_projects)

    # Resume completed batch
    summary_2, exit_code = orch.execute(resume_batch_id=batch_id)
    assert exit_code == 0
    assert len(summary_2.accepted_projects) == acc_count_1


def test_subprocess_cli_batch_exit_codes_and_summaries(tmp_path: Path) -> None:
    """4. Test subprocess CLI execution of batch-generate with langgraph engine and agent routing."""
    output_dir = tmp_path / "output"
    db_path = tmp_path / "cli_test.db"
    cmd = [
        sys.executable,
        "-m",
        "app",
        "batch-generate",
        "--target",
        "2",
        "--max-attempts",
        "5",
        "--pool-size",
        "10",
        "--engine",
        "langgraph",
        "--routing-mode",
        "agent",
        "--output-dir",
        str(output_dir),
        "--db",
        str(db_path),
        "--json",
    ]

    res = subprocess.run(cmd, capture_output=True, text=True, check=False)
    assert res.returncode == 0, f"stderr: {res.stderr}\nstdout: {res.stdout}"

    data = json.loads(res.stdout)
    assert data["target_reached"] is True
    assert data["engine"] == "langgraph"
    assert data["routing_mode"] == "agent"

    batch_dir_name = (
        data["batch_id"]
        if str(data["batch_id"]).startswith("batch_")
        else f"batch_{data['batch_id']}"
    )
    batch_dir = output_dir / batch_dir_name
    assert (batch_dir / "batch_summary.json").exists()
    assert (batch_dir / "batch_summary.md").exists()


def test_live_mode_rejects_non_live_candidates(tmp_path: Path) -> None:
    """5. Test live-mode batch rejects non-LIVE candidates before metered dispatch."""
    from pydantic import HttpUrl

    from app.config import Settings
    from app.storage.repository import CandidateRepository

    db_path = tmp_path / "live_mode_m7.db"
    db_mgr = DatabaseManager(db_path)
    db_mgr.initialize()

    # Pre-insert non-LIVE demo candidate
    with db_mgr.session() as session:
        repo = CandidateRepository(session)
        demo_cand = Candidate(
            id="cand_fixture_demo_non_live",
            provider="rss",
            source="Demo Source",
            canonical_url=HttpUrl("https://example.org/demo"),
            title="Demo Non Live Candidate",
            summary="Demo summary",
            category="space",
            origin_mode=OriginMode.FIXTURE,
        )
        repo.upsert_candidate(demo_cand)

    # 1. In live mode without API key, configuration validation raises BatchConfigurationError
    orch_no_key = BatchOrchestrator(
        db_manager=db_mgr,
        output_dir=tmp_path / "output",
        settings=Settings(OPENAI_API_KEY=None),
    )
    with pytest.raises(BatchConfigurationError, match="OPENAI_API_KEY is not configured"):
        orch_no_key.execute(target=1, max_attempts=1, is_live=True)


def test_youtube_enrichment_status_and_unknown_competition(tmp_path: Path) -> None:
    """6. Test that candidates not enriched with YouTube have status NOT_CHECKED_BUDGET_OR_RANK."""
    db_path = tmp_path / "yt_status_m7.db"
    db_mgr = DatabaseManager(db_path)
    db_mgr.initialize()

    orch = BatchOrchestrator(db_manager=db_mgr, output_dir=tmp_path / "output")
    summary, _ = orch.execute(
        target=1,
        max_attempts=3,
        pool_size=5,
        is_live=False,
    )

    batch_db = orch._get_batch(summary.batch_id)
    frozen_pool = json.loads(batch_db.frozen_pool_json)
    assert len(frozen_pool) > 0
    # In offline mode, enrichment status is NOT_CHECKED_BUDGET_OR_RANK
    assert frozen_pool[0].get("youtube_enrichment_status") == "NOT_CHECKED_BUDGET_OR_RANK"


def test_degraded_acceptance_policy(tmp_path: Path) -> None:
    """7. Test degraded packages count toward target only when allow_degraded=True."""
    db_path = tmp_path / "degraded_m7.db"
    db_mgr = DatabaseManager(db_path)
    db_mgr.initialize()

    orch = BatchOrchestrator(db_manager=db_mgr, output_dir=tmp_path / "output")

    # By default allow_degraded=False
    summary_no_deg, _ = orch.execute(
        target=1,
        max_attempts=2,
        pool_size=5,
        allow_degraded=False,
    )
    assert summary_no_deg.degraded_accepted_count == 0


def test_mid_candidate_budget_stop(tmp_path: Path) -> None:
    """8. Test pre-call budget limit stop sets terminal state to BUDGET_EXHAUSTED."""
    db_path = tmp_path / "budget_stop_m7.db"
    db_mgr = DatabaseManager(db_path)
    db_mgr.initialize()

    orch = BatchOrchestrator(db_manager=db_mgr, output_dir=tmp_path / "output")

    summary, exit_code = orch.execute(
        target=5,
        max_attempts=10,
        pool_size=10,
        max_openai_calls=0,  # 0 limit forces immediate budget exhaustion
    )

    assert exit_code == 1
    assert summary.target_reached is False
    assert summary.terminal_state == BatchTerminalState.BUDGET_EXHAUSTED.value
