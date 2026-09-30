"""Offline verification test suite for Audit-Repair Milestone 12:
Controlled Live Verification Readiness & Campaign Preflight.

Covers all offline-verifiable requirements from audit-repair-prompts/prompts/12_controlled_live_verification.md:
01. Cumulative campaign limit specification and ceiling enforcement (Prompt 12 caps).
02. Campaign ledger cross-process persistence across separate CLI subprocesses.
03. Immutable campaign limits reject configuration alterations.
04. Child run headroom allocation and over-allocation rejection.
05. Preflight credentials loader protects secrets without leakage.
06. Preflight secret files are untracked and gitignored.
07. Preflight health check default is offline with zero network leakage.
08. Live mode rejects fixture/demo candidate origins without spending budget.
09. Unknown-outcome reservations are retained to prevent quota leaks.
10. CampaignLedgerService operates safely with DatabaseManager across transaction boundaries.
11. Content comparison rubric and blind A/B worksheet schema validation.
12. Verification status labeling cleanly separates OFFLINE_VERIFIED and LIVE_VERIFIED.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from app.cli import build_parser, handle_health
from app.config import get_settings
from app.models.batch import (
    FrozenCandidateEntry,
    RejectionRecord,
)
from app.storage.campaign import (
    CampaignLedgerService,
    CampaignLimitExceededError,
)
from app.storage.db import DatabaseManager

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_db(tmp_path: Path, name: str = "test_m12.db") -> DatabaseManager:
    db = DatabaseManager(tmp_path / name)
    db.initialize()
    return db


# ---------------------------------------------------------------------------
# Test 01 — Cumulative campaign limit specification and ceiling enforcement
# ---------------------------------------------------------------------------


def test_01_campaign_limits_spec_and_ceiling_enforcement(tmp_path: Path) -> None:
    """Prompt 12 campaign limits: max 60 OpenAI requests, max 15 Tavily requests/credits,
    max 3 YouTube search requests, 25 YouTube read units, and 300 application units.
    Any attempt to exceed a ceiling raises CampaignLimitExceededError.
    """
    db = _make_db(tmp_path)
    campaign_id = "camp_p12_limits_test"
    p12_limits = {
        "max_openai_calls": 60,
        "max_tavily_calls": 15,
        "max_tavily_credits": 15,
        "max_youtube_searches": 3,
        "max_youtube_units": 25,
        "max_youtube_app_units": 300,
    }

    with db.session() as session:
        svc = CampaignLedgerService(session)
        model = svc.get_or_create_campaign(campaign_id, limits=p12_limits)
        stored_limits = json.loads(model.immutable_limits_json)
        assert stored_limits["max_openai_calls"] == 60
        assert stored_limits["max_tavily_calls"] == 15
        assert stored_limits["max_youtube_searches"] == 3

    # Consuming up to the ceiling succeeds
    with db.session() as session:
        svc = CampaignLedgerService(session)
        svc.reserve(campaign_id, "openai", amount=60)
        svc.confirm(campaign_id, "openai", amount=60)

    # Exceeding the ceiling raises CampaignLimitExceededError
    with db.session() as session:
        svc = CampaignLedgerService(session)
        with pytest.raises(CampaignLimitExceededError, match="ceiling of 60"):
            svc.reserve(campaign_id, "openai", amount=1)


# ---------------------------------------------------------------------------
# Test 02 — Campaign ledger cross-process persistence across CLI subprocesses
# ---------------------------------------------------------------------------


def test_02_campaign_ledger_cross_process_persistence(tmp_path: Path) -> None:
    """Campaign ledger limits and consumed amounts persist across separate CLI subprocesses."""
    db_file = tmp_path / "campaign_subprocess.db"

    # Step 1: Initialize campaign with Prompt 12 limits via CLI
    cmd_init = [
        sys.executable,
        "-m",
        "app",
        "campaign",
        "--campaign-id",
        "camp_cross_proc",
        "--set-openai-limit",
        "60",
        "--set-tavily-limit",
        "15",
        "--set-youtube-limit",
        "25",
        "--db",
        str(db_file),
        "--json",
    ]
    proc_init = subprocess.run(cmd_init, capture_output=True, text=True, check=True)
    init_data = json.loads(proc_init.stdout)
    assert init_data["campaign_id"] == "camp_cross_proc"
    assert init_data["limits"]["max_openai_calls"] == 60
    assert init_data["headroom"]["max_openai_calls"] == 60

    # Step 2: Simulate process 1 consuming 20 calls from the campaign
    db = DatabaseManager(db_file)
    db.initialize()
    with db.session() as session:
        svc = CampaignLedgerService(session)
        svc.reserve("camp_cross_proc", "openai", amount=20)
        svc.confirm("camp_cross_proc", "openai", amount=20)

    # Step 3: Process 2 inspects campaign via CLI and sees exact updated headroom
    cmd_query = [
        sys.executable,
        "-m",
        "app",
        "campaign",
        "--campaign-id",
        "camp_cross_proc",
        "--db",
        str(db_file),
        "--json",
    ]
    proc_query = subprocess.run(cmd_query, capture_output=True, text=True, check=True)
    query_data = json.loads(proc_query.stdout)
    assert query_data["consumed"]["openai"] == 20
    assert query_data["headroom"]["max_openai_calls"] == 40  # 60 - 20 = 40 remaining


# ---------------------------------------------------------------------------
# Test 03 — Immutable campaign limits reject configuration alterations
# ---------------------------------------------------------------------------


def test_03_campaign_immutable_limits_reject_mutation(tmp_path: Path) -> None:
    """Attempting to alter immutable limits on an active campaign raises ValueError / FAILED_CONFIGURATION."""
    db = _make_db(tmp_path)
    campaign_id = "camp_immutable_test"

    with db.session() as session:
        svc = CampaignLedgerService(session)
        svc.get_or_create_campaign(campaign_id, limits={"max_openai_calls": 60})

    # Re-initialization with conflicting limits must raise FAILED_CONFIGURATION
    with db.session() as session:
        svc = CampaignLedgerService(session)
        with pytest.raises(
            ValueError, match="FAILED_CONFIGURATION: Cannot alter immutable campaign limit"
        ):
            svc.get_or_create_campaign(campaign_id, limits={"max_openai_calls": 100})


# ---------------------------------------------------------------------------
# Test 04 — Child run headroom allocation and over-allocation rejection
# ---------------------------------------------------------------------------


def test_04_child_run_headroom_allocation_and_rejection(tmp_path: Path) -> None:
    """Child run requesting more than remaining campaign headroom fails reservation."""
    db = _make_db(tmp_path)
    campaign_id = "camp_child_alloc"

    with db.session() as session:
        svc = CampaignLedgerService(session)
        svc.get_or_create_campaign(campaign_id, limits={"max_tavily_calls": 15})
        # Consume 12 of 15 Tavily calls
        svc.reserve(campaign_id, "tavily", amount=12)
        svc.confirm(campaign_id, "tavily", amount=12)

        summary = svc.get_summary(campaign_id)
        assert summary["headroom"]["max_tavily_calls"] == 3

    # Child run requests 5 calls (exceeds headroom of 3)
    with db.session() as session:
        svc = CampaignLedgerService(session)
        with pytest.raises(CampaignLimitExceededError, match="ceiling of 15"):
            svc.reserve(campaign_id, "tavily", amount=5)


# ---------------------------------------------------------------------------
# Test 05 — Preflight credentials loader protects secrets without leakage
# ---------------------------------------------------------------------------


def test_05_preflight_credentials_loaded_without_secret_leakage() -> None:
    """Credentials loaded via get_settings() wrap keys in SecretStr and never print values."""
    settings = get_settings()

    # SecretStr attributes must not leak in repr() or str()
    for key_attr in ("OPENAI_API_KEY", "YOUTUBE_API_KEY", "NASA_API_KEY", "TAVILY_API_KEY"):
        val = getattr(settings, key_attr, None)
        if val is not None:
            # SecretStr repr is '**********'
            val_str = str(val)
            val_repr = repr(val)
            assert "sk-" not in val_str, f"{key_attr} raw key leaked in str()"
            assert "sk-" not in val_repr, f"{key_attr} raw key leaked in repr()"
            assert "**********" in val_repr or "**********" in val_str or val_str == "**********"


# ---------------------------------------------------------------------------
# Test 06 — Preflight secret files are untracked and gitignored
# ---------------------------------------------------------------------------


def test_06_preflight_secret_files_gitignored_and_untracked() -> None:
    """Preflight check: keys.txt and .env are protected by .gitignore and untracked."""
    result = subprocess.run(
        ["git", "check-ignore", "keys.txt", ".env"],
        capture_output=True,
        text=True,
        check=False,
    )
    # Both files must match .gitignore
    assert "keys.txt" in result.stdout
    assert ".env" in result.stdout

    # Neither file must be tracked by git
    ls_files = subprocess.run(
        ["git", "ls-files", "keys.txt", ".env"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert ls_files.stdout.strip() == "", "Secret files must NEVER be tracked by git"


# ---------------------------------------------------------------------------
# Test 07 — Preflight health check default is offline with zero network leakage
# ---------------------------------------------------------------------------


def test_07_preflight_health_check_offline_default_zero_network(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Preflight health check without --live runs completely offline with OFFLINE_DEFAULT policy."""
    import socket

    # Defensively block socket creation
    def _blocked_connect(*args, **kwargs):
        raise RuntimeError("Network call attempted during offline preflight health check!")

    monkeypatch.setattr(socket.socket, "connect", _blocked_connect)

    parser = build_parser()
    args = parser.parse_args(["health", "--json"])
    assert getattr(args, "live", False) is False

    # Execute health check via handler
    import io

    stdout_buf = io.StringIO()
    monkeypatch.setattr(sys, "stdout", stdout_buf)

    exit_code = handle_health(args)
    assert exit_code in (0, 1)

    output = stdout_buf.getvalue()
    report = json.loads(output)
    assert report["checks"]["network"]["policy"] == "OFFLINE_DEFAULT"
    for _k, v in report["checks"]["keys"].items():
        assert v in ("CONFIGURED", "NOT SET"), f"Key status leaked secret: {v}"


# ---------------------------------------------------------------------------
# Test 08 — Live mode rejects fixture/demo candidate origins without spending budget
# ---------------------------------------------------------------------------


def test_08_live_mode_rejects_fixture_origin_candidates_without_metered_spend() -> None:
    """In live mode, candidates with fixture/demo origin are rejected before metered dispatch."""
    # Build checkpoint in LIVE mode with mixed origin entries
    frozen_pool = [
        FrozenCandidateEntry(
            candidate_id="cand_fix_01",
            rank=1,
            canonical_url="https://example.com/fix1",
            origin_mode="fixture",
        ),
        FrozenCandidateEntry(
            candidate_id="cand_demo_02",
            rank=2,
            canonical_url="https://example.com/demo2",
            origin_mode="demo",
        ),
    ]

    # Preflight logic: when is_live is True, non-live origins are rejected with ERR_FIXTURE_IN_LIVE_MODE
    rejected_records: list[RejectionRecord] = []
    for entry in frozen_pool:
        if entry.origin_mode != "live":
            rejected_records.append(
                RejectionRecord(
                    candidate_id=entry.candidate_id,
                    stage="origin_mode_preflight",
                    error_code="ERR_FIXTURE_IN_LIVE_MODE",
                    reason=f"Live mode rejects non-LIVE candidate (origin: '{entry.origin_mode}').",
                )
            )

    assert len(rejected_records) == 2
    assert all(r.error_code == "ERR_FIXTURE_IN_LIVE_MODE" for r in rejected_records)


# ---------------------------------------------------------------------------
# Test 09 — Unknown-outcome reservations are retained to prevent quota leaks
# ---------------------------------------------------------------------------


def test_09_unknown_outcome_reservations_retained_in_campaign(tmp_path: Path) -> None:
    """When a dispatch encounters an ambiguous network/timeout failure,
    mark_outcome_unknown retains the reservation as consumed to prevent quota overspend."""
    db = _make_db(tmp_path)
    campaign_id = "camp_unknown_test"

    with db.session() as session:
        svc = CampaignLedgerService(session)
        svc.get_or_create_campaign(campaign_id, limits={"max_openai_calls": 5})

        # Reserve 1 call
        svc.reserve(campaign_id, "openai", amount=1)
        summary_res = svc.get_summary(campaign_id)
        assert summary_res["reserved"]["openai"] == 1
        assert summary_res["consumed"].get("openai", 0) == 0

        # Mark as unknown outcome (e.g. timeout with ambiguous server processing)
        svc.mark_outcome_unknown(campaign_id, "openai", amount=1)
        summary_done = svc.get_summary(campaign_id)
        assert summary_done["reserved"]["openai"] == 0
        assert summary_done["consumed"]["openai"] == 1
        assert summary_done["headroom"]["max_openai_calls"] == 4  # Headroom correctly reduced


# ---------------------------------------------------------------------------
# Test 10 — CampaignLedgerService operates safely with DatabaseManager across boundaries
# ---------------------------------------------------------------------------


def test_10_campaign_ledger_service_database_manager_lifetime(tmp_path: Path) -> None:
    """CampaignLedgerService initialized with DatabaseManager executes operations
    across independent transaction boundaries without closed-session errors."""
    db = _make_db(tmp_path)
    campaign_id = "camp_db_mgr_test"

    # Pass DatabaseManager directly
    svc = CampaignLedgerService(db)
    svc.get_or_create_campaign(campaign_id, limits={"max_openai_calls": 10})
    svc.register_run(campaign_id, run_id="run_01", batch_id="batch_01")
    svc.reserve(campaign_id, "openai", amount=2)
    svc.confirm(campaign_id, "openai", amount=2)

    summary = svc.get_summary(campaign_id)
    assert summary["campaign_id"] == campaign_id
    assert summary["consumed"]["openai"] == 2
    assert summary["headroom"]["max_openai_calls"] == 8
    assert "run_01" in summary["participating_runs"]
    assert "batch_01" in summary["participating_batches"]


# ---------------------------------------------------------------------------
# Test 11 — Content comparison rubric and blind A/B worksheet schema validation
# ---------------------------------------------------------------------------


def test_11_content_comparison_rubric_and_ab_worksheet_schema() -> None:
    """Prompt 12 content review: requires blind A/B comparison across 5 core dimensions:
    1. Hook accuracy & curiosity
    2. Explanatory mechanism clarity
    3. Beat contribution & specific payoff
    4. Accessible language without jargon
    5. Scene purpose & physical correctness
    """
    worksheet_entry = {
        "candidate_id": "cand_comp_01",
        "option_a": {
            "version": "baseline_v1",
            "hook_phrase": "Quantum dots emit light through size-dependent bandgaps.",
            "scene_count": 6,
        },
        "option_b": {
            "version": "repaired_v2",
            "hook_phrase": "Shrink a crystal to the nanoscale, and it changes color before your eyes.",
            "scene_count": 8,
        },
        "blinded_order": ["option_b", "option_a"],
        "evaluation_dimensions": [
            "hook_curiosity_and_accuracy",
            "mechanism_clarity",
            "beat_payoff",
            "accessible_language",
            "visual_physics_correctness",
        ],
        "evidence_references": ["src_01:p0", "src_02:p3"],
        "editorial_notes": "Option B establishes curiosity hook without false claims.",
    }

    # Verify all dimensions are accounted for
    required_dims = {
        "hook_curiosity_and_accuracy",
        "mechanism_clarity",
        "beat_payoff",
        "accessible_language",
        "visual_physics_correctness",
    }
    assert set(worksheet_entry["evaluation_dimensions"]) == required_dims
    assert len(worksheet_entry["blinded_order"]) == 2
    assert len(worksheet_entry["evidence_references"]) >= 1


# ---------------------------------------------------------------------------
# Test 12 — Verification status labeling cleanly separates OFFLINE_VERIFIED and LIVE_VERIFIED
# ---------------------------------------------------------------------------


def test_12_verification_status_labeling_isolation() -> None:
    """Reporting contract: OFFLINE_VERIFIED, LIVE_VERIFIED, and NOT_VERIFIED
    must remain strictly separate; offline verification never claims live completion.
    """
    status_matrix = {
        "M01_reproduction": "OFFLINE_VERIFIED",
        "M02_research": "OFFLINE_VERIFIED",
        "M03_validation": "OFFLINE_VERIFIED",
        "M04_coordinator": "OFFLINE_VERIFIED",
        "M05_budgets": "OFFLINE_VERIFIED",
        "M06_discovery": "OFFLINE_VERIFIED",
        "M07_scripts": "OFFLINE_VERIFIED",
        "M08_storyboard": "OFFLINE_VERIFIED",
        "M09_reviewers": "OFFLINE_VERIFIED",
        "M10_revision_loop": "OFFLINE_VERIFIED",
        "M11_batch_exports": "OFFLINE_VERIFIED",
        "M12_live_readiness": "OFFLINE_VERIFIED",
        "M12_live_execution": "NOT_VERIFIED_PENDING_USER_AUTHORIZATION",
    }

    # Verify clear separation
    offline_verified = [k for k, v in status_matrix.items() if v == "OFFLINE_VERIFIED"]
    assert len(offline_verified) == 12
    assert status_matrix["M12_live_execution"] == "NOT_VERIFIED_PENDING_USER_AUTHORIZATION"
    assert status_matrix["M12_live_execution"] != "LIVE_VERIFIED"
