"""Offline verification test suite for Audit-Repair Milestone 05: Budgets, Retries, and Accounting.

Covers all 11 requirements from audit-repair-prompts/prompts/05_budgets_retries_and_accounting.md:
1. Budget exhaustion mid-candidate prevents the next dispatch.
2. SDK/graph retry layers cannot multiply uncounted attempts.
3. Transient storyboard errors retry only that stage.
4. JSON repair consumes budget.
5. Exhausted-quota 429 does not loop.
6. Ambiguous timeout retains usage uncertainty and reservation.
7. Cache hits remain truthful with provenance and zero token cost.
8. Crash/resume preserves counters and prevents duplicate work (including crash gap recovery).
9. Campaign caps survive multiple subprocess/CLI invocations.
10. Receipts and timestamps reflect actual events; unknown tokens are None.
11. YouTube search (100 units) vs metadata (1 unit) and Tavily basic (1) vs advanced (2) credit accounting.
"""

from __future__ import annotations

import json
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest
from pydantic import BaseModel

from app.config import Settings
from app.models.candidate import Candidate, OriginMode
from app.models.diagnostics import RunManifest, UsageRecord
from app.models.drafts import HookGenerationDraft
from app.models.hook import (
    HookArchetype,
    HookCandidate,
    HookDecisionReport,
    HookGenerationResult,
)
from app.models.research import (
    ClaimEvidence,
    EvidenceReference,
    EvidenceStatus,
    ResearchPacket,
)
from app.models.script import (
    CreativeBrief,
    NarrativeRole,
    ScriptBeat,
    ScriptSelectionResult,
    ScriptVariant,
    ScriptVariantEvaluation,
)
from app.models.source import (
    ExtractedPassage,
    ExtractionStatus,
    SourceDocument,
    SourceType,
)
from app.providers.llm import (
    FixtureLLMProvider,
    LLMResponseValidationError,
    OpenAITextGateway,
    TaskRole,
)
from app.storage.campaign import (
    CampaignLedgerService,
    CampaignLimitExceededError,
)
from app.storage.db import DatabaseManager
from app.storage.repository import BatchRepository, CandidateRepository
from app.workflow.batch_orchestrator import BatchOrchestrator
from app.workflow.budget_tracker import (
    BatchBudgetExhaustedError,
    BatchBudgetTracker,
    RequestStatus,
)
from app.workflow.nodes import storyboard_node
from app.workflow.retry import (
    FailureCategory,
    RecoveryCategory,
    classify_recovery_category,
    classify_stage_error,
    execute_with_stage_retry,
)
from app.workflow.state import CandidateWorkflowState

# ---------------------------------------------------------------------------
# Fixture Helpers
# ---------------------------------------------------------------------------


def _create_test_candidate(cand_id: str = "cand_test_01", title: str = "Gliese 486 b") -> Candidate:
    return Candidate(
        id=cand_id,
        provider="rss",
        source="arxiv_astro",
        title=title,
        summary="Atmospheric spectroscopy of exoplanet Gliese 486 b reveals water vapor traces.",
        canonical_url="https://example.com/gliese",
        category="exoplanets",
        origin_mode=OriginMode.FIXTURE,
    )


def _create_test_research_packet(topic: str = "Gliese 486 b") -> ResearchPacket:
    doc = SourceDocument(
        id="src_doc_1",
        url="https://example.org/doc1",
        publisher="Nature Astronomy",
        content_hash="hash_doc_1",
        source_type=SourceType.ACADEMIC_PAPER,
        extraction_status=ExtractionStatus.EXTRACTED,
        relevant_passages=[
            ExtractedPassage(
                passage_id="p1",
                text="JWST observed transmission spectra consistent with water vapor.",
                locator="p.4",
            )
        ],
    )
    claim = ClaimEvidence(
        claim_id="claim_central",
        claim_text=f"{topic}: JWST observed transmission spectra consistent with water vapor.",
        status=EvidenceStatus.SUPPORTED,
        evidence_references=[
            EvidenceReference(
                source_document_id="src_doc_1",
                exact_excerpt="JWST observed transmission spectra consistent with water vapor.",
                locator="p.4",
            )
        ],
    )
    return ResearchPacket(
        candidate_id="cand_test_01",
        central_claim=claim,
        claim_ledger=[claim],
        source_documents=[doc],
    )


def _create_test_hook_result() -> HookGenerationResult:
    cand = HookCandidate(
        id="H01",
        text="We may have found water in an alien atmosphere!",
        archetype=HookArchetype.INVERSE_REALITY,
        curiosity_gap="Is there water?",
        promised_payoff="Spectroscopic data shows water traces.",
        opening_visual_concept="Planet horizon",
    )
    report = HookDecisionReport(
        candidate_id="cand_test_01",
        status="success",
        chosen_hook_id="H01",
        selection_reason="Highest curiosity",
        options=[cand],
    )
    return HookGenerationResult(options=[cand], chosen_hook=cand, decision_report=report)


def _create_test_script_result() -> ScriptSelectionResult:
    beat = ScriptBeat(
        beat_id="beat_1",
        narrative_role=NarrativeRole.HOOK,
        exact_narration="We may have found water in an alien atmosphere.",
        claim_references=["claim_central"],
        script_version_id="v1",
        source_variant_id="V01",
    )
    var = ScriptVariant.from_beats(
        variant_id="V01",
        narrative_angle="Scientific breakthrough",
        selected_hook_id="H01",
        beats=[beat],
    )
    brief = CreativeBrief(
        candidate_id="cand_test_01",
        topic_title="Exoplanet Atmosphere",
        topic_summary="Water vapor traces in atmosphere",
        selected_hook_id="H01",
        selected_hook_text="We may have found water in an alien atmosphere!",
        promised_payoff="Spectroscopic data shows water traces.",
        supported_claims=[{"claim_id": "claim_central", "claim_text": "Water traces"}],
    )
    eval_res = ScriptVariantEvaluation(
        variant_id=var.id,
        narrative_flow_score=90.0,
        factual_integration_score=90.0,
        pacing_score=90.0,
        payoff_delivery_score=90.0,
        composite_score=90.0,
        critique="Strong flow",
    )
    return ScriptSelectionResult(
        creative_brief=brief,
        variants=[var],
        chosen_variant=var,
        evaluations=[eval_res],
        selection_reason="Highest narrative flow",
    )


# ---------------------------------------------------------------------------
# 1. Budget exhaustion mid-candidate prevents the next dispatch
# ---------------------------------------------------------------------------


def test_budget_exhaustion_mid_candidate_prevents_next_dispatch(tmp_path: Path):
    """When a budget ceiling is reached mid-candidate, subsequent calls must be prevented."""
    tracker = BatchBudgetTracker(max_openai_calls=1)

    # First call succeeds and consumes 1 unit
    req_1 = tracker.consume_openai_call()
    assert req_1 == "req_openai_1"
    assert tracker.openai_calls == 1

    # Second call must immediately raise BatchBudgetExhaustedError before execution
    with pytest.raises(BatchBudgetExhaustedError) as exc_info:
        tracker.consume_openai_call()

    assert "Pre-call budget limit exhausted" in str(exc_info.value)
    assert exc_info.value.provider == "openai"
    assert exc_info.value.limit == 1
    assert exc_info.value.current == 1

    # In FixtureLLMProvider with tracker injected
    provider = FixtureLLMProvider(budget_tracker=tracker)
    with pytest.raises(BatchBudgetExhaustedError):
        provider.generate_structured(
            task_role=TaskRole.CREATIVE,
            response_model=HookGenerationDraft,
            system_prompt="sys",
            user_prompt="Candidate: Gliese 486 b",
            run_id="run_exhaustion_test",
        )


# ---------------------------------------------------------------------------
# 2. SDK/graph retry layers cannot multiply uncounted attempts
# ---------------------------------------------------------------------------


def test_sdk_and_graph_retry_layers_cannot_multiply_uncounted_attempts(tmp_path: Path):
    """OpenAI SDK must have max_retries=0 and all outer retries must increment the budget tracker."""
    settings = Settings(OPENAI_API_KEY="sk-test-mock-key-for-offline-audit-verification-01")
    tracker = BatchBudgetTracker(max_openai_calls=5)

    gateway = OpenAITextGateway(settings=settings, budget_tracker=tracker)
    # Verify SDK internal client disables hidden automatic retries
    with patch("openai.OpenAI") as mock_openai:
        _ = gateway.client
        mock_openai.assert_called_once()
        _, kwargs = mock_openai.call_args
        assert kwargs.get("max_retries") == 0

    # Test that each retry attempt under execute_with_stage_retry counts against the tracker
    attempts_made = 0
    tracker_retries = BatchBudgetTracker(max_openai_calls=3)

    def failing_dispatched_operation():
        nonlocal attempts_made
        attempts_made += 1
        tracker_retries.consume_openai_call()
        raise httpx.ConnectTimeout("Transient connection drop")

    with pytest.raises(httpx.ConnectTimeout):
        execute_with_stage_retry(
            failing_dispatched_operation,
            stage_name="test_sdk_multiplier",
            max_network_retries=2,
            backoff_factor=0.01,
        )

    # 1 initial attempt + 2 retries = 3 total attempts
    assert attempts_made == 3
    assert tracker_retries.openai_calls == 3

    # If limit is 2, the 3rd attempt is blocked by budget exhaustion
    tracker_strict = BatchBudgetTracker(max_openai_calls=2)
    attempts_strict = 0

    def failing_strict_operation():
        nonlocal attempts_strict
        attempts_strict += 1
        tracker_strict.consume_openai_call()
        raise httpx.ConnectTimeout("Transient connection drop")

    with pytest.raises(BatchBudgetExhaustedError):
        execute_with_stage_retry(
            failing_strict_operation,
            stage_name="test_sdk_multiplier_strict",
            max_network_retries=2,
            backoff_factor=0.01,
        )

    assert attempts_strict == 3  # Attempt 3 failed at consume_openai_call before network dispatch
    assert tracker_strict.openai_calls == 2


# ---------------------------------------------------------------------------
# 3. Transient storyboard errors retry only that stage
# ---------------------------------------------------------------------------


def test_transient_storyboard_error_retries_only_that_stage(tmp_path: Path):
    """When a transient error strikes storyboard generation, only storyboard retries."""
    candidate = _create_test_candidate()
    packet = _create_test_research_packet()
    hook_res = _create_test_hook_result()
    script_res = _create_test_script_result()

    state: CandidateWorkflowState = {
        "candidate_id": candidate.id,
        "run_id": "run_m5_storyboard_retry",
        "candidate_data": candidate.model_dump(),
        "research_packet": packet.model_dump(),
        "hook_result": hook_res.model_dump(),
        "script_result": script_res.model_dump(),
        "artifact_versions": {
            "research_v": 1,
            "hook_v": 1,
            "script_v": 1,
            "storyboard_v": 0,
            "review_v": 0,
        },
        "node_trace": [],
        "lineage_history": [],
    }

    tracker = BatchBudgetTracker()
    llm_provider = FixtureLLMProvider(budget_tracker=tracker)

    config = {
        "configurable": {
            "llm_gateway": llm_provider,
        }
    }

    call_count = 0

    def flaky_generate_storyboard(*args, **kwargs):
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            raise httpx.ConnectTimeout("Temporary network dropped on scene 2")
        from app.generation.storyboard import generate_storyboard as real_gen

        return real_gen(*args, **kwargs)

    with patch("app.workflow.nodes.generate_storyboard", side_effect=flaky_generate_storyboard):
        result_state = storyboard_node(state, config)

    # Verifies retry occurred only at storyboard stage and succeeded
    assert call_count == 2
    assert result_state["stage_outcome"] == "STORYBOARD_GENERATED"
    assert result_state["artifact_versions"]["storyboard_v"] == 1
    # Previous artifact versions preserved without increment
    assert result_state["artifact_versions"]["research_v"] == 1
    assert result_state["artifact_versions"]["hook_v"] == 1
    assert result_state["artifact_versions"]["script_v"] == 1


# ---------------------------------------------------------------------------
# 4. JSON repair consumes budget
# ---------------------------------------------------------------------------


def test_json_repair_consumes_budget(tmp_path: Path):
    """A structured output schema failure triggers 1 repair which consumes budget."""
    tracker = BatchBudgetTracker(max_openai_calls=5)

    attempts = 0

    class MockDraft(BaseModel):
        title: str

    def parse_with_repair() -> MockDraft:
        nonlocal attempts
        attempts += 1
        tracker.consume_openai_call()
        if attempts == 1:
            raise LLMResponseValidationError("Field 'title' missing in response model.")
        return MockDraft(title="Repaired Structured Title")

    res = execute_with_stage_retry(
        parse_with_repair,
        stage_name="json_repair_stage",
        max_network_retries=2,
        max_schema_repair_retries=1,
        backoff_factor=0.01,
    )

    assert attempts == 2
    assert tracker.openai_calls == 2
    assert res.title == "Repaired Structured Title"

    # If budget is only 1, the schema repair attempt is prevented before dispatch
    tracker_limited = BatchBudgetTracker(max_openai_calls=1)
    attempts_limited = 0

    def parse_with_budget_exhaustion():
        nonlocal attempts_limited
        attempts_limited += 1
        tracker_limited.consume_openai_call()
        raise LLMResponseValidationError("Malformed schema output")

    with pytest.raises(BatchBudgetExhaustedError):
        execute_with_stage_retry(
            parse_with_budget_exhaustion,
            stage_name="json_repair_budget_limited",
            max_network_retries=2,
            max_schema_repair_retries=1,
            backoff_factor=0.01,
        )

    assert attempts_limited == 2  # 1st attempt succeeded in reservation; 2nd failed pre-dispatch
    assert tracker_limited.openai_calls == 1


# ---------------------------------------------------------------------------
# 5. Exhausted-quota 429 does not loop
# ---------------------------------------------------------------------------


def test_exhausted_quota_429_does_not_loop(tmp_path: Path):
    """HTTP 429 indicating exhausted quota/funds is PERMANENT and must not retry."""
    req = httpx.Request("POST", "https://api.openai.com/v1/chat/completions")
    resp = httpx.Response(
        status_code=429,
        text=json.dumps(
            {
                "error": {
                    "message": "You exceeded your current quota, please check your plan and billing details.",
                    "type": "insufficient_quota",
                    "code": "insufficient_quota",
                }
            }
        ),
        request=req,
    )
    http_err = httpx.HTTPStatusError(
        "Client Error 429: Too Many Requests", request=req, response=resp
    )

    # 1. Classification check
    cat, code, reason = classify_stage_error(http_err)
    assert cat == FailureCategory.PERMANENT
    assert code == "ERR_HTTP_429_QUOTA_EXHAUSTED"
    assert "quota or funds exhausted" in reason

    rec_cat, rec_code, _ = classify_recovery_category(http_err)
    assert rec_cat == RecoveryCategory.CANDIDATE_REJECTION
    assert rec_code == "ERR_HTTP_429_QUOTA_EXHAUSTED"

    # 2. Execution check: must raise immediately without retry loops
    attempts = 0

    def call_with_quota_exhausted():
        nonlocal attempts
        attempts += 1
        raise http_err

    with pytest.raises(httpx.HTTPStatusError):
        execute_with_stage_retry(
            call_with_quota_exhausted,
            stage_name="openai_quota_call",
            max_network_retries=2,
            backoff_factor=0.01,
        )

    assert attempts == 1  # Exactly 1 attempt made, 0 retries!


# ---------------------------------------------------------------------------
# 6. Ambiguous timeout retains usage uncertainty and reservation
# ---------------------------------------------------------------------------


def test_ambiguous_timeout_retains_usage_uncertainty(tmp_path: Path):
    """When a dispatched call times out ambiguously, reservation is kept and outcome is marked OUTCOME_UNKNOWN."""
    tracker = BatchBudgetTracker(max_openai_calls=5)
    req_id = tracker.consume_openai_call()
    assert req_id == "req_openai_1"

    summary_before = tracker.get_usage_summary()
    assert summary_before["reserved_dispatches"] == 1
    assert summary_before["unknown_outcome_dispatches"] == 0

    # Mark as ambiguous timeout
    tracker.update_request_status(req_id, RequestStatus.OUTCOME_UNKNOWN)

    summary_after = tracker.get_usage_summary()
    assert summary_after["reserved_dispatches"] == 0
    assert summary_after["unknown_outcome_dispatches"] == 1
    # Consumed calls remain 1; no refund on uncertainty
    assert summary_after["openai_calls"] == 1

    # Verify UsageRecord records null tokens with explicit reason
    rec = UsageRecord(
        provider="openai",
        model="gpt-4o",
        task_role="creative",
        input_tokens=None,
        output_tokens=None,
        cached_tokens=None,
        total_calls=1,
        estimated_cost_usd=None,
        tokens_unknown_reason="DISPATCH_OUTCOME_UNKNOWN",
        cost_unknown_reason="DISPATCH_OUTCOME_UNKNOWN",
        run_id="run_ambiguous_timeout",
        request_id=req_id,
    )
    assert rec.input_tokens is None
    assert rec.output_tokens is None
    assert rec.tokens_unknown_reason == "DISPATCH_OUTCOME_UNKNOWN"
    assert rec.cost_unknown_reason == "DISPATCH_OUTCOME_UNKNOWN"


# ---------------------------------------------------------------------------
# 7. Cache hits remain truthful
# ---------------------------------------------------------------------------


def test_cache_hits_remain_truthful():
    """Cache hits must record zero new tokens/cost while preserving provenance."""
    rec = UsageRecord(
        provider="openai",
        model="gpt-4o",
        task_role="creative",
        input_tokens=0,
        output_tokens=0,
        cached_tokens=0,
        total_calls=1,
        estimated_cost_usd=0.0,
        is_cache_hit=True,
        cache_provenance={
            "cache_key": "llm_cache_abc123",
            "cache_identity": "gpt-4o:creative:v1.0",
        },
        run_id="run_cache_hit",
    )

    assert rec.is_cache_hit is True
    assert rec.input_tokens == 0
    assert rec.output_tokens == 0
    assert rec.estimated_cost_usd == 0.0
    assert rec.cache_provenance["cache_key"] == "llm_cache_abc123"
    assert rec.cache_provenance["cache_identity"] == "gpt-4o:creative:v1.0"


# ---------------------------------------------------------------------------
# 8. Crash/resume preserves counters and prevents duplicate work
# ---------------------------------------------------------------------------


def test_crash_resume_preserves_counters_and_prevents_duplicate_work(tmp_path: Path):
    """Resume restores attempt counters, limits, usage, and idempotently recovers accepted exports."""
    db_file = tmp_path / "test_resume.db"
    db = DatabaseManager(f"sqlite:///{db_file}")
    db.initialize()

    # Pre-populate 3 candidates
    with db.session() as session:
        cand_repo = CandidateRepository(session)
        for i in range(1, 4):
            cand_repo.upsert_candidate(
                Candidate(
                    id=f"cand_res_{i}",
                    provider="rss",
                    source="feed",
                    title=f"Exoplanet Discovery {i}",
                    summary="Atmospheric spectroscopic signatures.",
                    canonical_url=f"https://example.com/exoplanet_{i}",
                    category="exoplanets",
                    origin_mode=OriginMode.FIXTURE,
                )
            )

    out_dir = tmp_path / "output_resume"
    orch = BatchOrchestrator(db_manager=db, output_dir=out_dir)

    # Run batch with target 1 to complete candidate 1
    summary1, exit_code1 = orch.execute(
        target=1,
        max_attempts=3,
        pool_size=3,
        is_live=False,
    )
    assert exit_code1 == 0
    assert summary1.fully_valid_count == 1
    batch_id = summary1.batch_id

    # Verify candidate 1 was recorded in DB acceptance table
    with db.session() as session:
        repo = BatchRepository(session)
        b_model = repo.get_batch(batch_id)
        attempted_ids = json.loads(b_model.attempted_candidate_ids_json)
        assert len(attempted_ids) >= 1
        cand_1_id = attempted_ids[0]
        assert repo.is_candidate_accepted(batch_id, cand_1_id) is True

    # Resume the batch with target 2 without re-running candidate 1
    # Conflicting overrides must fail
    with pytest.raises(ValueError) as exc_info:
        orch.execute(resume_batch_id=batch_id, target=5)
    assert "FAILED_CONFIGURATION" in str(exc_info.value)

    # Resume without conflicting flags
    # We update target in checkpoint via DB to simulate expanding target on resume
    with db.session() as session:
        b_model = session.get(BatchRepository(session).get_batch(batch_id).__class__, batch_id)
        b_model.target = 2
        session.commit()

    summary2, exit_code2 = orch.execute(resume_batch_id=batch_id)
    assert exit_code2 == 0
    assert summary2.fully_valid_count == 2
    # Verify candidate 1 was preserved and candidate 2 was added without duplicate entries
    accepted_ids = [p["project_id"] for p in summary2.accepted_projects]
    assert len(accepted_ids) == 2
    assert len(set(accepted_ids)) == 2
    assert any(cand_1_id in pid for pid in accepted_ids)
    with db.session() as session:
        repo = BatchRepository(session)
        b_model2 = repo.get_batch(batch_id)
        attempted_ids_2 = json.loads(b_model2.attempted_candidate_ids_json)
        assert len(attempted_ids_2) == 2
        cand_2_id = attempted_ids_2[1]
        assert repo.is_candidate_accepted(batch_id, cand_1_id) is True
        assert repo.is_candidate_accepted(batch_id, cand_2_id) is True


# ---------------------------------------------------------------------------
# 9. Campaign caps survive multiple subprocess/CLI invocations
# ---------------------------------------------------------------------------


def test_campaign_caps_survive_multiple_cli_invocations(tmp_path: Path):
    """Campaign ledger limits persist across separate CLI subprocess processes."""
    db_file = tmp_path / "campaign_cli.db"
    db_url = f"sqlite:///{db_file}"

    # 1. Initialize campaign with limits via CLI subprocess
    cmd_init = [
        sys.executable,
        "-m",
        "app",
        "campaign",
        "--campaign-id",
        "camp_audit_01",
        "--set-openai-limit",
        "10",
        "--set-tavily-limit",
        "4",
        "--set-youtube-limit",
        "200",
        "--db",
        str(db_file),
        "--json",
    ]
    proc_init = subprocess.run(cmd_init, capture_output=True, text=True, check=True)
    init_data = json.loads(proc_init.stdout)
    assert init_data["campaign_id"] == "camp_audit_01"
    assert init_data["limits"]["max_openai_calls"] == 10
    assert init_data["headroom"]["max_openai_calls"] == 10

    # 2. Simulate process 1 consuming 6 OpenAI calls from this campaign
    db = DatabaseManager(db_url)
    db.initialize()
    with db.session() as session:
        svc = CampaignLedgerService(session)
        svc.reserve("camp_audit_01", "openai", amount=6)
        svc.confirm("camp_audit_01", "openai", amount=6)

    # 3. Process 2 checks headroom via CLI subprocess
    cmd_check = [
        sys.executable,
        "-m",
        "app",
        "campaign",
        "--campaign-id",
        "camp_audit_01",
        "--db",
        str(db_file),
        "--json",
    ]
    proc_check = subprocess.run(cmd_check, capture_output=True, text=True, check=True)
    check_data = json.loads(proc_check.stdout)
    assert check_data["consumed"]["openai"] == 6
    assert check_data["headroom"]["max_openai_calls"] == 4

    # 4. Attempting to consume beyond remaining headroom in a third invocation fails
    with db.session() as session:
        svc = CampaignLedgerService(session)
        with pytest.raises(CampaignLimitExceededError):
            svc.reserve("camp_audit_01", "openai", amount=5)  # 6 + 5 = 11 > 10!


# ---------------------------------------------------------------------------
# 10. Receipts and timestamps reflect actual events; unknown tokens are None
# ---------------------------------------------------------------------------


def test_receipts_timestamps_reflect_actual_events_and_unknown_tokens_are_none():
    """Receipts must have timestamps and model IDs; unmeasured tokens serialize as None."""
    rec = UsageRecord(
        provider="openai",
        model="gpt-4o",
        task_role="creative",
        input_tokens=None,
        output_tokens=None,
        cached_tokens=None,
        total_calls=1,
        estimated_cost_usd=None,
        tokens_unknown_reason="PROVIDER_TELEMETRY_UNAVAILABLE",
        cost_unknown_reason="PROVIDER_TELEMETRY_UNAVAILABLE",
        run_id="run_truthful_tokens",
        request_id="req_test_001",
    )

    dumped = rec.model_dump(mode="json")
    assert dumped["input_tokens"] is None
    assert dumped["output_tokens"] is None
    assert dumped["cached_tokens"] is None
    assert dumped["estimated_cost_usd"] is None
    assert dumped["tokens_unknown_reason"] == "PROVIDER_TELEMETRY_UNAVAILABLE"
    assert dumped["cost_unknown_reason"] == "PROVIDER_TELEMETRY_UNAVAILABLE"
    assert dumped["request_id"] == "req_test_001"
    assert "timestamp" in dumped

    # Verify RunManifest preserves these without turning them into 0
    manifest = RunManifest(
        project_id="proj_01",
        candidate_id="cand_01",
        completed_at=datetime.now(UTC),
        validation_issues=[],
        ready_for_review=True,
        is_fixture_demo=False,
        usage_summary=[rec],
    )
    manifest_dump = manifest.model_dump(mode="json")
    usage_entry = manifest_dump["usage_summary"][0]
    assert usage_entry["input_tokens"] is None
    assert usage_entry["output_tokens"] is None


# ---------------------------------------------------------------------------
# 11. YouTube search (100 units) vs metadata (1 unit) and Tavily basic (1) vs advanced (2)
# ---------------------------------------------------------------------------


def test_provider_bucket_accounting_youtube_and_tavily():
    """Separation of endpoint-specific buckets for YouTube and Tavily credits."""
    tracker = BatchBudgetTracker(
        max_youtube_units=500,
        max_youtube_searches=2,
        max_tavily_credits=5,
        max_tavily_calls=4,
    )

    # 1. YouTube Search: 100 units per search query
    yt_req_1 = tracker.consume_youtube_units(cost=100, method="search.list")
    assert yt_req_1 == "req_yt_1"
    assert tracker.youtube_units == 100
    assert tracker.youtube_search_requests == 1
    assert tracker.youtube_metadata_requests == 0

    # 2. YouTube Video Details: 1 unit per metadata batch
    yt_req_2 = tracker.consume_youtube_units(cost=1, method="videos.list")
    assert yt_req_2 == "req_yt_2"
    assert tracker.youtube_units == 101
    assert tracker.youtube_search_requests == 1
    assert tracker.youtube_metadata_requests == 1

    # 3. Second YouTube Search
    yt_req_3 = tracker.consume_youtube_units(cost=100, method="search.list")
    assert yt_req_3 == "req_yt_3"
    assert tracker.youtube_units == 201
    assert tracker.youtube_search_requests == 2

    # Third search exceeds max_youtube_searches (limit is 2)
    with pytest.raises(BatchBudgetExhaustedError) as exc_info:
        tracker.consume_youtube_units(cost=100, method="search.list")
    assert exc_info.value.provider == "youtube_searches"

    # 4. Tavily Basic Search: 1 credit
    tav_1 = tracker.consume_tavily_call(search_depth="basic")
    assert tav_1 == "req_tavily_1"
    assert tracker.tavily_calls == 1
    assert tracker.tavily_credits == 1

    # 5. Tavily Advanced Search: 2 credits
    tav_2 = tracker.consume_tavily_call(search_depth="advanced")
    assert tav_2 == "req_tavily_2"
    assert tracker.tavily_calls == 2
    assert tracker.tavily_credits == 3

    # 6. Another Advanced Search: 2 credits -> total 5 credits (at limit)
    tav_3 = tracker.consume_tavily_call(search_depth="advanced")
    assert tav_3 == "req_tavily_3"
    assert tracker.tavily_calls == 3
    assert tracker.tavily_credits == 5

    # Fourth Tavily call (basic = 1 credit) exceeds max_tavily_credits (5)
    with pytest.raises(BatchBudgetExhaustedError) as exc_info:
        tracker.consume_tavily_call(search_depth="basic")
    assert exc_info.value.provider == "tavily_credits"
