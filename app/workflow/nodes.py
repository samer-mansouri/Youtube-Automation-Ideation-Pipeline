"""Thin execution nodes wrapping existing services for LangGraph candidate workflow.

Nodes execute isolated pipeline steps (eligibility, research, hooks, scripts,
storyboards, reviews, revisions, and export) while updating serializable state
and preserving runtime dependency injection.
"""

from __future__ import annotations

import logging
import time
from typing import Any

from langchain_core.runnables import RunnableConfig

from app.discovery.deduplication import DuplicateDetector
from app.generation.hooks import HookGenerationContext, generate_hooks
from app.generation.revision import TargetedRevisionRequest, perform_targeted_revision
from app.generation.scripts import (
    ScriptGenerationContext,
    build_creative_brief,
    generate_script_variants,
)
from app.generation.storyboard import (
    StoryboardGenerationContext,
    generate_storyboard,
)
from app.models.base import utc_now
from app.models.candidate import Candidate
from app.models.coordinator import CoordinatorDecisionTrace
from app.models.diagnostics import ValidationSeverity
from app.models.hook import HookGenerationResult
from app.models.payload import IdeationPayload
from app.models.research import ClaimEvidence, EvidenceStatus, ResearchPacket
from app.models.scene import StoryboardResult
from app.models.script import ScriptSelectionResult
from app.providers.llm import LLMGatewayInterface
from app.research.service import ResearchService
from app.storage.budget import BudgetExceededError
from app.storage.db import DatabaseManager
from app.storage.repository import CandidateRepository
from app.validation.claim_audit import ClaimAuditContext, audit_script_claims
from app.validation.quality import QualityAssessmentContext, assess_editorial_quality
from app.validation.structural import (
    extract_candidate_power_words,
    validate_structural_integrity,
)
from app.workflow.coordinator import (
    CoordinatorPolicyEngine,
    LLMCoordinator,
    compute_action_fingerprint,
)
from app.workflow.lineage import (
    ArtifactDependencyGraph,
    ArtifactLineageTracker,
    compute_artifact_hash,
)
from app.workflow.retry import execute_with_stage_retry
from app.workflow.state import CandidateWorkflowState

logger = logging.getLogger(__name__)


def _get_services(config: RunnableConfig) -> dict[str, Any]:
    """Extract runtime services injected into RunnableConfig."""
    configurable = config.get("configurable", {}) if config else {}
    return configurable


def _collect_usage(services: dict[str, Any], state: CandidateWorkflowState) -> list[dict[str, Any]]:
    """Extract and serialize gateway usage records for checkpoint state persistence."""
    llm_gateway = services.get("llm_gateway")
    run_id = state.get("run_id")
    if hasattr(llm_gateway, "get_usage_records"):
        recs = llm_gateway.get_usage_records(run_id)
        return [r.model_dump(mode="json") if hasattr(r, "model_dump") else r for r in recs]
    elif hasattr(llm_gateway, "usage_records"):
        recs = [
            u for u in llm_gateway.usage_records if getattr(u, "run_id", None) in (None, run_id)
        ]
        return [r.model_dump(mode="json") if hasattr(r, "model_dump") else r for r in recs]
    return list(state.get("usage_records", []))


def _create_trace_entry(
    node_name: str,
    start_time: float,
    status: str,
    artifact_versions: dict[str, int],
    detail: str = "",
) -> dict[str, Any]:
    """Create a structured trace entry for observability."""
    return {
        "node_name": node_name,
        "start_time_iso": utc_now().isoformat(),
        "elapsed_seconds": round(time.time() - start_time, 4),
        "status": status,
        "artifact_versions": dict(artifact_versions),
        "detail": detail,
    }


def eligibility_node(state: CandidateWorkflowState, config: RunnableConfig) -> dict[str, Any]:
    """Node 1: Candidate eligibility and initial concept deduplication."""
    start_time = time.time()
    services = _get_services(config)
    db_mgr: DatabaseManager | None = services.get("db_manager")
    candidate_data = state.get("candidate_data", {})
    candidate_id = state.get("candidate_id", "")

    versions = state.get(
        "artifact_versions",
        {"research_v": 0, "hook_v": 0, "script_v": 0, "storyboard_v": 0, "review_v": 0},
    )
    trace = list(state.get("node_trace", []))

    if not candidate_data or not candidate_data.get("title"):
        trace.append(
            _create_trace_entry(
                "eligibility_node",
                start_time,
                "FAILED",
                versions,
                "Missing or empty candidate data",
            )
        )
        return {
            "is_eligible": False,
            "stage_outcome": "INELIGIBLE",
            "termination_reason": "INVALID_CANDIDATE_DATA",
            "node_trace": trace,
        }

    # Initial Deduplication against DB history
    if db_mgr:
        try:
            with db_mgr.session() as session:
                cand_repo = CandidateRepository(session)
                detector = DuplicateDetector(db_manager=db_mgr)
                existing_candidates = cand_repo.list_recent(limit=100)
                candidate_obj = Candidate.model_validate(candidate_data)
                is_dup = False
                dup_reason = ""
                for existing in existing_candidates:
                    if existing.id != candidate_obj.id:
                        decision = detector.evaluate_candidate_pair(candidate_obj, existing)
                        if decision.decision.value in ("exact_duplicate", "likely_duplicate"):
                            is_dup = True
                            dup_reason = decision.reason
                            break
                if is_dup:
                    trace.append(
                        _create_trace_entry(
                            "eligibility_node",
                            start_time,
                            "REJECTED",
                            versions,
                            f"Duplicate concept: {dup_reason}",
                        )
                    )
                    return {
                        "is_eligible": False,
                        "stage_outcome": "DUPLICATE",
                        "termination_reason": f"DUPLICATE_CONCEPT: {dup_reason}",
                        "node_trace": trace,
                    }
        except Exception as exc:
            logger.warning("Deduplication check failed in eligibility node: %s", exc)

    trace.append(
        _create_trace_entry(
            "eligibility_node",
            start_time,
            "PASSED",
            versions,
            f"Eligible candidate: {candidate_id}",
        )
    )
    return {
        "is_eligible": True,
        "stage_outcome": "ELIGIBLE",
        "node_trace": trace,
    }


def research_node(state: CandidateWorkflowState, config: RunnableConfig) -> dict[str, Any]:
    """Node 2: Research retrieval and evidence synthesis."""
    start_time = time.time()
    services = _get_services(config)
    research_svc: ResearchService | None = services.get("research_service")
    candidate_data = state.get("candidate_data", {})
    versions = dict(state.get("artifact_versions", {}))
    trace = list(state.get("node_trace", []))

    candidate_obj = Candidate.model_validate(candidate_data)

    if not research_svc:
        existing_packet = state.get("research_packet")
        if existing_packet and existing_packet.get("decision") == "proceed":
            trace.append(
                _create_trace_entry(
                    "research_node",
                    start_time,
                    "PASSED",
                    versions,
                    "Reusing existing research packet",
                )
            )
            return {
                "research_packet": existing_packet,
                "artifact_versions": versions,
                "stage_outcome": "RESEARCHED",
                "node_trace": trace,
            }

        unsupported_central = ClaimEvidence(
            claim_id="claim_central",
            claim_text=candidate_obj.title,
            evidence_references=[],
            status=EvidenceStatus.UNSUPPORTED,
            qualification=None,
            uncertainty_notes="Research service was not configured or available for this run.",
        )
        research_packet = ResearchPacket(
            candidate_id=candidate_obj.id,
            central_claim=unsupported_central,
            claim_ledger=[unsupported_central],
            source_documents=[],
            decision="needs_more_evidence",
            decision_reasons=["Research service missing; no evidence retrieval conducted."],
        )
        trace.append(
            _create_trace_entry(
                "research_node",
                start_time,
                "FAILED",
                versions,
                "Research service missing or unconfigured",
            )
        )
        return {
            "research_packet": research_packet.model_dump(),
            "artifact_versions": versions,
            "stage_outcome": "RESEARCH_FAILED",
            "termination_reason": "RESEARCH_SERVICE_MISSING",
            "node_trace": trace,
        }

    try:
        research_packet, _docs = research_svc.conduct_research(
            candidate_obj, run_id=state.get("run_id", "run_default")
        )
    except Exception as exc:
        logger.exception("Research execution failed for candidate %s", candidate_obj.id)
        unsupported_central = ClaimEvidence(
            claim_id="claim_central",
            claim_text=candidate_obj.title,
            evidence_references=[],
            status=EvidenceStatus.UNSUPPORTED,
            qualification=None,
            uncertainty_notes=f"Research retrieval or extraction failed: {exc}",
        )
        research_packet = ResearchPacket(
            candidate_id=candidate_obj.id,
            central_claim=unsupported_central,
            claim_ledger=[unsupported_central],
            source_documents=[],
            decision="needs_more_evidence",
            decision_reasons=[f"Research exception: {exc}"],
        )

    if not research_packet or getattr(research_packet, "decision", None) != "proceed":
        reason = (
            research_packet.decision_reasons[0]
            if research_packet and research_packet.decision_reasons
            else "Insufficient evidence in research packet"
        )
        trace.append(
            _create_trace_entry(
                "research_node",
                start_time,
                "FAILED",
                versions,
                reason,
            )
        )
        return {
            "research_packet": (research_packet.model_dump() if research_packet else None),
            "artifact_versions": versions,
            "stage_outcome": "RESEARCH_FAILED",
            "termination_reason": "INSUFFICIENT_EVIDENCE",
            "node_trace": trace,
        }

    # Increment version only on successful proceed decision
    versions["research_v"] = versions.get("research_v", 0) + 1

    trace.append(
        _create_trace_entry(
            "research_node",
            start_time,
            "COMPLETED",
            versions,
            f"Research completed with {len(research_packet.claim_ledger)} claims",
        )
    )
    return {
        "research_packet": research_packet.model_dump(),
        "artifact_versions": versions,
        "stage_outcome": "RESEARCHED",
        "node_trace": trace,
    }


def hook_node(state: CandidateWorkflowState, config: RunnableConfig) -> dict[str, Any]:
    """Node 3: Hook candidate generation and winning hook selection."""
    start_time = time.time()
    services = _get_services(config)
    llm_gateway: LLMGatewayInterface = services.get("llm_gateway")
    candidate_obj = Candidate.model_validate(state["candidate_data"])
    research_packet = ResearchPacket.model_validate(state["research_packet"])
    versions = dict(state.get("artifact_versions", {}))
    trace = list(state.get("node_trace", []))

    ctx = HookGenerationContext(
        run_id=state.get("run_id", "run_default"),
        llm_gateway=llm_gateway,
        candidate_title=candidate_obj.title,
        candidate_summary=candidate_obj.summary,
        candidate_category=candidate_obj.category,
    )
    hook_result: HookGenerationResult = generate_hooks(research_packet, ctx)

    versions["hook_v"] = versions.get("hook_v", 0) + 1

    trace.append(
        _create_trace_entry(
            "hook_node",
            start_time,
            "COMPLETED",
            versions,
            f"Selected hook: {hook_result.chosen_hook.id}",
        )
    )
    return {
        "hook_result": hook_result.model_dump(),
        "artifact_versions": versions,
        "stage_outcome": "HOOKS_GENERATED",
        "node_trace": trace,
        "usage_records": _collect_usage(services, state),
    }


def script_node(state: CandidateWorkflowState, config: RunnableConfig) -> dict[str, Any]:
    """Node 4: Script variants generation and narrative beat selection."""
    start_time = time.time()
    services = _get_services(config)
    llm_gateway: LLMGatewayInterface = services.get("llm_gateway")
    candidate_obj = Candidate.model_validate(state["candidate_data"])
    research_packet = ResearchPacket.model_validate(state["research_packet"])
    hook_res = HookGenerationResult.model_validate(state["hook_result"])
    versions = dict(state.get("artifact_versions", {}))
    trace = list(state.get("node_trace", []))

    brief = build_creative_brief(
        research_packet=research_packet,
        chosen_hook=hook_res.chosen_hook,
        candidate=candidate_obj,
        alternative_hooks=hook_res.options,
    )
    ctx = ScriptGenerationContext(
        run_id=state.get("run_id", "run_default"),
        llm_gateway=llm_gateway,
    )
    script_result: ScriptSelectionResult = generate_script_variants(
        brief=brief,
        context=ctx,
        research_packet=research_packet,
    )

    if not script_result.chosen_variant or script_result.status == "failed":
        trace.append(
            _create_trace_entry(
                "script_node",
                start_time,
                "FAILED",
                versions,
                f"Script generation failed: {script_result.selection_reason}",
            )
        )
        return {
            "script_result": script_result.model_dump(),
            "artifact_versions": versions,
            "stage_outcome": "SCRIPT_FAILED",
            "node_trace": trace,
            "usage_records": _collect_usage(services, state),
        }

    if script_result.chosen_variant:
        if not getattr(script_result.chosen_variant, "source_variant_id", None):
            script_result.chosen_variant.source_variant_id = script_result.chosen_variant.id
        for beat in script_result.chosen_variant.beats:
            if not getattr(beat, "source_variant_id", None):
                beat.source_variant_id = script_result.chosen_variant.id

    versions["script_v"] = versions.get("script_v", 0) + 1

    trace.append(
        _create_trace_entry(
            "script_node",
            start_time,
            "COMPLETED",
            versions,
            f"Script variant selected: {script_result.chosen_variant.id}",
        )
    )
    return {
        "script_result": script_result.model_dump(),
        "artifact_versions": versions,
        "stage_outcome": "SCRIPT_GENERATED",
        "node_trace": trace,
        "usage_records": _collect_usage(services, state),
    }


def storyboard_node(state: CandidateWorkflowState, config: RunnableConfig) -> dict[str, Any]:
    """Node 5: Dynamic storyboard generation and phrase trigger re-anchoring."""
    start_time = time.time()
    services = _get_services(config)
    llm_gateway: LLMGatewayInterface = services.get("llm_gateway")
    candidate_obj = Candidate.model_validate(state["candidate_data"])
    research_packet = ResearchPacket.model_validate(state["research_packet"])
    hook_res = HookGenerationResult.model_validate(state["hook_result"])
    script_res = ScriptSelectionResult.model_validate(state["script_result"])
    versions = dict(state.get("artifact_versions", {}))
    trace = list(state.get("node_trace", []))

    brief = build_creative_brief(
        research_packet=research_packet,
        chosen_hook=hook_res.chosen_hook,
        candidate=candidate_obj,
    )
    ctx = StoryboardGenerationContext(
        run_id=state.get("run_id", "run_default"),
        llm_gateway=llm_gateway,
    )

    def _generate() -> StoryboardResult:
        return generate_storyboard(script_res.chosen_variant, brief, ctx)

    storyboard: StoryboardResult = execute_with_stage_retry(
        _generate,
        stage_name="storyboard_generation",
        max_network_retries=2,
        max_schema_repair_retries=1,
    )

    source_vid = (
        getattr(script_res.chosen_variant, "source_variant_id", None)
        if script_res.chosen_variant
        else None
    ) or (script_res.chosen_variant.id if script_res.chosen_variant else None)
    if source_vid:
        for s in storyboard.scenes:
            if not getattr(s, "source_variant_id", None):
                s.source_variant_id = source_vid

    versions["storyboard_v"] = versions.get("storyboard_v", 0) + 1

    trace.append(
        _create_trace_entry(
            "storyboard_node",
            start_time,
            "COMPLETED",
            versions,
            f"Storyboard generated with {storyboard.scene_count} scenes",
        )
    )
    return {
        "storyboard_result": storyboard.model_dump(),
        "artifact_versions": versions,
        "stage_outcome": "STORYBOARD_GENERATED",
        "node_trace": trace,
        "usage_records": _collect_usage(services, state),
    }


def review_node(state: CandidateWorkflowState, config: RunnableConfig) -> dict[str, Any]:
    """Node 6: Multi-stage review (structural, factual claim audit, quality assessment)."""
    start_time = time.time()
    services = _get_services(config)
    llm_gateway: LLMGatewayInterface = services.get("llm_gateway")
    candidate_obj = Candidate.model_validate(state["candidate_data"])
    research_packet = ResearchPacket.model_validate(state["research_packet"])
    hook_res = HookGenerationResult.model_validate(state["hook_result"])
    script_res = ScriptSelectionResult.model_validate(state["script_result"])
    storyboard = StoryboardResult.model_validate(state["storyboard_result"])
    versions = dict(state.get("artifact_versions", {}))
    trace = list(state.get("node_trace", []))

    # 1. Structural Validation
    power_words = extract_candidate_power_words(script_res.chosen_variant.full_script_continuous)
    struct_issues = validate_structural_integrity(
        variant=script_res.chosen_variant,
        storyboard=storyboard.scenes,
    )

    # 2. Factual Claim Audit
    audit_ctx = ClaimAuditContext(
        run_id=state.get("run_id", "run_default"),
        llm_gateway=llm_gateway,
    )
    audit_passed, audit_issues, claim_audit_draft = audit_script_claims(
        script=script_res.chosen_variant,
        hook=hook_res.chosen_hook,
        research_packet=research_packet,
        context=audit_ctx,
    )

    # 3. Editorial Quality Assessment
    temp_payload = IdeationPayload(
        project_id=state.get("project_id", "proj_default"),
        candidate_id=candidate_obj.id,
        script_version_id=script_res.chosen_variant.script_version_id,
        source_variant_id=getattr(script_res.chosen_variant, "source_variant_id", None)
        or script_res.chosen_variant.id,
        central_claim=research_packet.central_claim.claim_text,
        chosen_hook=hook_res.chosen_hook,
        narration=script_res.chosen_variant.full_script_continuous,
        word_count=script_res.chosen_variant.word_count,
        estimated_duration_seconds=script_res.chosen_variant.estimated_duration_seconds,
        power_words=power_words,
        scenes=storyboard.scenes,
        evidence=list(research_packet.claim_ledger),
        notes=list(research_packet.uncertainties),
        requires_human_review=True,
    )
    quality_ctx = QualityAssessmentContext(
        run_id=state.get("run_id", "run_default"),
        llm_gateway=llm_gateway,
        research_packet=research_packet,
        creative_brief=getattr(script_res, "creative_brief", None),
    )
    quality_assessment = assess_editorial_quality(temp_payload, context=quality_ctx)

    max_content_v = max(
        versions.get("research_v", 0),
        versions.get("hook_v", 0),
        versions.get("script_v", 0),
        versions.get("storyboard_v", 0),
    )
    versions["review_v"] = max(versions.get("review_v", 0) + 1, max_content_v)
    curr_struct_errors = [
        iss
        for iss in struct_issues
        if (
            getattr(iss, "severity", None)
            in (ValidationSeverity.ERROR, ValidationSeverity.CRITICAL)
            or str(getattr(iss, "severity", "")).lower() in ("error", "critical")
        )
    ]
    curr_claim_errors = [
        f
        for f in getattr(claim_audit_draft, "findings", [])
        if str(getattr(f, "severity", "")).lower() in ("error", "critical")
    ]
    unsupported_cnt = len(getattr(claim_audit_draft, "unsupported_claims", []))
    claim_failed_bonus = (
        1 if (not audit_passed and not curr_claim_errors and not unsupported_cnt) else 0
    )
    quality_failed_bonus = 1 if not getattr(quality_assessment, "passed", True) else 0
    curr_blocking_count = (
        len(curr_struct_errors)
        + len(curr_claim_errors)
        + unsupported_cnt
        + claim_failed_bonus
        + quality_failed_bonus
    )

    rewrite_history = list(state.get("rewrite_history", []))
    counters = dict(
        state.get(
            "revision_counters", {"content_rewrites": 0, "attempts": 0, "no_progress_rounds": 0}
        )
    )
    best_snap = state.get("best_eligible_snapshot")
    rollback_applied = False

    # Check if a revision just preceded this review pass
    if rewrite_history and rewrite_history[-1].get("after_review_outcome") is None:
        last_entry = rewrite_history[-1]
        prev_blocking_count = last_entry["before_review_outcome"].get("blocking_findings_count", 0)

        if curr_blocking_count > prev_blocking_count:
            # Worsening revision! Roll back active content to best_eligible_snapshot
            last_entry["is_adopted"] = False
            last_entry["rejection_reason"] = (
                f"Worsening revision: blocking findings increased from {prev_blocking_count} to {curr_blocking_count}"
            )
            last_entry["substantive_progress"] = False
            counters["no_progress_rounds"] = counters.get("no_progress_rounds", 0) + 1
            rollback_applied = True
            logger.warning("Worsening revision rejected: %s", last_entry["rejection_reason"])
        elif curr_blocking_count == prev_blocking_count:
            # No substantive progress
            last_entry["is_adopted"] = False
            last_entry["rejection_reason"] = (
                "No substantive progress: blocking findings count unchanged"
            )
            last_entry["substantive_progress"] = False
            counters["no_progress_rounds"] = counters.get("no_progress_rounds", 0) + 1
            logger.info(
                "Revision produced no progress: round %d of 2", counters["no_progress_rounds"]
            )
        else:
            # Substantive progress achieved
            last_entry["is_adopted"] = True
            last_entry["substantive_progress"] = True
            counters["no_progress_rounds"] = 0
            logger.info(
                "Substantive progress achieved: blocking findings reduced from %d to %d",
                prev_blocking_count,
                curr_blocking_count,
            )

        last_entry["after_review_outcome"] = {
            "blocking_findings_count": curr_blocking_count,
            "passed": curr_blocking_count == 0,
        }

    # Snapshot management
    current_snapshot = {
        "hook_result": hook_res.model_dump(),
        "script_result": script_res.model_dump(),
        "storyboard_result": storyboard.model_dump(),
        "structural_validation": {"issues": [i.model_dump() for i in struct_issues]},
        "claim_audit": claim_audit_draft.model_dump(),
        "quality_assessment": quality_assessment.model_dump(),
        "artifact_versions": dict(versions),
        "blocking_findings_count": curr_blocking_count,
    }

    if best_snap is None or (
        curr_blocking_count < best_snap.get("blocking_findings_count", 999) and not rollback_applied
    ):
        best_snap = current_snapshot

    trace.append(
        _create_trace_entry(
            "review_node",
            start_time,
            "COMPLETED",
            versions,
            f"Reviews completed: {len(struct_issues)} struct issues, audit_passed={audit_passed}, blocking_count={curr_blocking_count}",
        )
    )

    ret_state: dict[str, Any] = {
        "structural_validation": {"issues": [i.model_dump() for i in struct_issues]},
        "claim_audit": claim_audit_draft.model_dump(),
        "quality_assessment": quality_assessment.model_dump(),
        "artifact_versions": versions,
        "revision_counters": counters,
        "rewrite_history": rewrite_history,
        "best_eligible_snapshot": best_snap,
        "stage_outcome": "REVIEWS_COMPLETED" if curr_blocking_count == 0 else "REVIEWS_FAILED",
        "node_trace": trace,
    }

    if rollback_applied and best_snap:
        # Revert active artifacts back to prior best eligible version
        ret_state["hook_result"] = best_snap["hook_result"]
        ret_state["script_result"] = best_snap["script_result"]
        ret_state["storyboard_result"] = best_snap["storyboard_result"]
        ret_state["structural_validation"] = best_snap["structural_validation"]
        ret_state["claim_audit"] = best_snap["claim_audit"]
        ret_state["quality_assessment"] = best_snap["quality_assessment"]
        ret_state["artifact_versions"] = best_snap["artifact_versions"]

    return ret_state


def targeted_revision_node(state: CandidateWorkflowState, config: RunnableConfig) -> dict[str, Any]:
    """Node 7: Targeted revision resolving review findings (Prompt 10)."""
    start_time = time.time()
    services = _get_services(config)
    llm_gateway: LLMGatewayInterface = services.get("llm_gateway")
    candidate_obj = Candidate.model_validate(state["candidate_data"])
    research_packet = ResearchPacket.model_validate(state["research_packet"])
    hook_res = HookGenerationResult.model_validate(state["hook_result"])
    script_res = ScriptSelectionResult.model_validate(state["script_result"])
    storyboard = StoryboardResult.model_validate(state["storyboard_result"])

    claim_audit_data = state.get("claim_audit", {})
    struct_data = state.get("structural_validation", {})
    counters = dict(
        state.get(
            "revision_counters", {"content_rewrites": 0, "attempts": 0, "no_progress_rounds": 0}
        )
    )
    versions = dict(state.get("artifact_versions", {}))
    trace = list(state.get("node_trace", []))
    rewrite_history = list(state.get("rewrite_history", []))

    # Pre-dispatch budget check
    if hasattr(llm_gateway, "budget_service") and llm_gateway.budget_service:
        try:
            llm_gateway.budget_service.check_and_reserve(
                run_id=state.get("run_id", "run_default"),
                provider="openai",
                task_role="creative",
                model="gpt-4o",
                unit_type="calls",
                estimated_units=1.0,
            )
        except BudgetExceededError as e:
            return {
                "stage_outcome": "TERMINATED",
                "termination_reason": "BUDGET_EXHAUSTED",
                "node_trace": trace
                + [
                    _create_trace_entry(
                        "targeted_revision_node", start_time, "FAILED", versions, str(e)
                    )
                ],
            }

    # Determine revision target from actual findings
    target_artifact = "script"
    target_element_id = "beat_2"
    correction_prompt = "Align narration with verified research claims."
    affected_text = ""
    finding_ids: list[str] = []

    # Check coordinator traces first if coordinator selected an action
    coord_traces = state.get("coordinator_traces", [])
    coord_targeted = False
    if coord_traces:
        last_trace = coord_traces[-1]
        exec_act = last_trace.get("executed_action") or {}
        if isinstance(exec_act, dict) and exec_act.get("action_type") == "TARGETED_REVISION":
            target_artifact = exec_act.get("target_artifact_type", "script")
            coord_targeted = True
            if exec_act.get("relevant_finding_ids"):
                finding_ids = list(exec_act["relevant_finding_ids"])
            if exec_act.get("focused_instruction"):
                correction_prompt = exec_act["focused_instruction"]

    unsupported = claim_audit_data.get("unsupported_claims", [])
    audit_findings = claim_audit_data.get("findings", [])
    raw_struct_issues = struct_data.get("issues", [])
    struct_errors = [
        iss
        for iss in raw_struct_issues
        if (
            (isinstance(iss, dict) and "error" in str(iss.get("severity", "")).lower())
            or (hasattr(iss, "severity") and "error" in str(getattr(iss, "severity", "")).lower())
        )
    ]
    scene_struct_errors = [
        iss for iss in struct_errors if "scenes[" in str(iss.get("field_path", ""))
    ]
    script_struct_errors = [
        iss for iss in struct_errors if "scenes[" not in str(iss.get("field_path", ""))
    ]

    # Map target element to exact beat/scene
    if coord_targeted and target_artifact == "hook":
        target_element_id = "beat_1"
        affected_text = (
            script_res.chosen_variant.beats[0].exact_narration
            if script_res.chosen_variant.beats
            else ""
        )
    elif coord_targeted and target_artifact == "scene":
        target_element_id = "scene_1"
        for s in storyboard.scenes:
            if s.scene_id == 1:
                affected_text = s.image_prompt
                break
    elif coord_targeted and target_artifact == "script":
        target_element_id = "beat_2"
        if len(script_res.chosen_variant.beats) >= 2:
            affected_text = script_res.chosen_variant.beats[1].exact_narration
    elif scene_struct_errors or target_artifact == "scene":
        target_artifact = "scene"
        target_element_id = "scene_1"
        if scene_struct_errors:
            correction_prompt = scene_struct_errors[0].get(
                "message", "Fix scene visual prompt structural issue."
            )
            field_path = str(scene_struct_errors[0].get("field_path", ""))
            import re

            sm = re.search(r"scenes\[(\d+)\]", field_path)
            if sm:
                target_element_id = f"scene_{int(sm.group(1)) + 1}"
        target_sid = (
            int(target_element_id.replace("scene_", "")) if "scene_" in target_element_id else 1
        )
        for s in storyboard.scenes:
            if s.scene_id == target_sid:
                affected_text = s.image_prompt
                break
    elif unsupported:
        unsupported_cid = unsupported[0].get("claim_id", "")
        finding_ids.append(unsupported_cid or "unsupported_claim_1")
        correction_prompt = "Fix unsupported claim: ground in verified research claims."
        found_beat = False
        for b in script_res.chosen_variant.beats:
            if unsupported_cid and unsupported_cid in b.claim_references:
                target_element_id = (
                    b.beat_id.value if hasattr(b.beat_id, "value") else str(b.beat_id)
                )
                affected_text = b.exact_narration
                found_beat = True
                break
        if not found_beat:
            target_element_id = "beat_2"
            if len(script_res.chosen_variant.beats) >= 2:
                affected_text = script_res.chosen_variant.beats[1].exact_narration
        if target_element_id in ("beat_1", "hook"):
            target_artifact = "hook"
        else:
            target_artifact = "script"
    elif audit_findings:
        first_f = audit_findings[0]
        finding_ids.append(first_f.get("finding_id", "finding_1"))
        correction_prompt = first_f.get("requested_correction") or first_f.get(
            "explanation", "Align with verified claims."
        )
        loc = str(first_f.get("artifact_location", "")).lower()
        if "beat_1" in loc or "hook" in loc:
            target_artifact = "hook"
            target_element_id = "beat_1"
            affected_text = (
                script_res.chosen_variant.beats[0].exact_narration
                if script_res.chosen_variant.beats
                else ""
            )
        else:
            target_artifact = "script"
            target_element_id = "beat_2"
            for b in script_res.chosen_variant.beats:
                bid = b.beat_id.value if hasattr(b.beat_id, "value") else str(b.beat_id)
                if bid in loc:
                    target_element_id = bid
                    affected_text = b.exact_narration
                    break
    elif script_struct_errors:
        target_artifact = "script"
        target_element_id = "beat_2"
        correction_prompt = script_struct_errors[0].get("message", "Fix script structural issue.")
        if len(script_res.chosen_variant.beats) >= 2:
            affected_text = script_res.chosen_variant.beats[1].exact_narration

    # Build parent hash and version
    if target_artifact in ("hook", "script"):
        parent_hash = compute_artifact_hash(script_res.chosen_variant.full_script_continuous)
        parent_v = versions.get("script_v", 1)
    else:
        scene_prompts = "".join(s.image_prompt for s in storyboard.scenes)
        parent_hash = compute_artifact_hash(scene_prompts)
        parent_v = versions.get("storyboard_v", 1)

    # Calculate previous blocking findings count
    prev_struct_errors = [
        iss
        for iss in struct_data.get("issues", [])
        if "error" in str(iss.get("severity", "")).lower()
    ]
    prev_claim_errors = [
        f
        for f in claim_audit_data.get("findings", [])
        if "error" in str(f.get("severity", "")).lower()
    ]
    prev_blocking_count = len(prev_struct_errors) + len(prev_claim_errors) + len(unsupported)
    if not claim_audit_data.get("passed", True) and not prev_blocking_count:
        prev_blocking_count = 1

    req = TargetedRevisionRequest(
        candidate_id=candidate_obj.id,
        target_artifact_type=target_artifact,
        target_element_id=target_element_id,
        finding_ids=finding_ids or ["finding_1"],
        required_correction=correction_prompt,
        affected_text=affected_text,
        allowed_claim_ids=[c.claim_id for c in research_packet.claim_ledger],
        allowed_passages=[
            p.text for doc in research_packet.source_documents for p in doc.relevant_passages
        ][:3],
        preserved_content={
            (b.beat_id.value if hasattr(b.beat_id, "value") else str(b.beat_id)): b.exact_narration
            for b in script_res.chosen_variant.beats
            if (b.beat_id.value if hasattr(b.beat_id, "value") else str(b.beat_id))
            != target_element_id
        }
        if target_artifact in ("script", "hook")
        else {},
        preservation_constraints="Preserve unaffected narrative structure, verified claims, and physical mechanism clarity.",
        current_versions=versions,
        remaining_rounds=max(0, 3 - counters.get("content_rewrites", 0)),
    )

    try:
        new_hook, new_script, new_storyboard = perform_targeted_revision(
            request=req,
            llm_gateway=llm_gateway,
            candidate=candidate_obj,
            research_packet=research_packet,
            chosen_hook=hook_res.chosen_hook,
            script_variant=script_res.chosen_variant,
            storyboard=storyboard,
            run_id=state.get("run_id", "run_default"),
        )
    except BudgetExceededError as e:
        return {
            "stage_outcome": "TERMINATED",
            "termination_reason": "BUDGET_EXHAUSTED",
            "node_trace": trace
            + [
                _create_trace_entry(
                    "targeted_revision_node", start_time, "FAILED", versions, str(e)
                )
            ],
        }

    # Invalidate versions according to Milestone 3/4/10 lineage rules
    lineage = ArtifactLineageTracker(candidate_id=candidate_obj.id)
    _, closure = ArtifactDependencyGraph.invalidate_state(state, target_artifact)

    if target_artifact == "scene" and new_storyboard:
        lineage.update_storyboard(new_storyboard)
        versions["storyboard_v"] = versions.get("storyboard_v", 1) + 1
        current_hash = compute_artifact_hash("".join(s.image_prompt for s in new_storyboard.scenes))
        current_v = versions["storyboard_v"]
    elif target_artifact == "hook" and new_hook:
        lineage.update_hook(new_hook)
        versions["hook_v"] = versions.get("hook_v", 1) + 1
        versions["script_v"] = versions.get("script_v", 1) + 1
        current_hash = compute_artifact_hash(
            new_script.full_script_continuous if new_script else new_hook.text
        )
        current_v = versions["script_v"]
    elif new_script:
        lineage.update_script(new_script)
        versions["script_v"] = versions.get("script_v", 1) + 1
        current_hash = compute_artifact_hash(new_script.full_script_continuous)
        current_v = versions["script_v"]
    else:
        current_hash = parent_hash
        current_v = parent_v

    counters["content_rewrites"] = counters.get("content_rewrites", 0) + 1
    counters["attempts"] = counters.get("attempts", 0) + 1

    # Record immutable rewrite history entry
    rewrite_entry = {
        "revision_round": counters["content_rewrites"],
        "target_artifact_type": target_artifact,
        "target_element_id": target_element_id,
        "reason": correction_prompt,
        "targeted_finding_ids": req.finding_ids,
        "parent_artifact_hash": parent_hash,
        "current_artifact_hash": current_hash,
        "parent_artifact_version": parent_v,
        "current_artifact_version": current_v,
        "changed_spans_or_scenes": [target_element_id],
        "before_review_outcome": {
            "blocking_findings_count": prev_blocking_count,
            "passed": False,
        },
        "after_review_outcome": None,  # populated on following review pass
        "is_adopted": True,
        "rejection_reason": None,
        "substantive_progress": True,
        "remaining_limits": {
            "revisions_remaining": max(0, 3 - counters["content_rewrites"]),
        },
        "usage_event_id": state.get("run_id"),
        "stop_reason": None,
    }
    rewrite_history.append(rewrite_entry)

    # Update state containers
    updated_hook_res = hook_res.model_dump()
    if new_hook:
        updated_hook_res["chosen_hook"] = new_hook.model_dump()

    updated_script_res = script_res.model_dump()
    if new_script:
        updated_script_res["chosen_variant"] = new_script.model_dump()

    updated_storyboard_res = (
        new_storyboard.model_dump() if new_storyboard else state["storyboard_result"]
    )

    trace.append(
        _create_trace_entry(
            "targeted_revision_node",
            start_time,
            "COMPLETED",
            versions,
            f"Revised {target_artifact} ({target_element_id}), total rewrites: {counters['content_rewrites']}",
        )
    )

    revision_result: dict[str, Any] = {
        "hook_result": updated_hook_res,
        "script_result": updated_script_res,
        "storyboard_result": updated_storyboard_res,
        "artifact_versions": versions,
        "revision_counters": counters,
        "rewrite_history": rewrite_history,
        "stage_outcome": "REVISED",
        "node_trace": trace,
    }
    if "review" in closure:
        revision_result["structural_validation"] = None
        revision_result["claim_audit"] = None
        revision_result["quality_assessment"] = None

    return revision_result


def final_validation_export_node(
    state: CandidateWorkflowState, config: RunnableConfig
) -> dict[str, Any]:
    """Node 8: Final deduplication check, package validation, and atomic payload export."""
    start_time = time.time()
    services = _get_services(config)
    db_mgr: DatabaseManager | None = services.get("db_manager")
    candidate_obj = Candidate.model_validate(state["candidate_data"])
    research_packet = ResearchPacket.model_validate(state["research_packet"])
    hook_res = HookGenerationResult.model_validate(state["hook_result"])
    script_res = ScriptSelectionResult.model_validate(state["script_result"])
    storyboard = StoryboardResult.model_validate(state["storyboard_result"])
    versions = dict(state.get("artifact_versions", {}))
    trace = list(state.get("node_trace", []))

    # Extract power words for export payload
    power_words = extract_candidate_power_words(script_res.chosen_variant.full_script_continuous)

    # Assemble IdeationPayload
    payload = IdeationPayload(
        project_id=state.get("project_id", "proj_default"),
        candidate_id=candidate_obj.id,
        script_version_id=script_res.chosen_variant.script_version_id,
        source_variant_id=getattr(script_res.chosen_variant, "source_variant_id", None)
        or script_res.chosen_variant.id,
        central_claim=research_packet.central_claim.claim_text,
        chosen_hook=hook_res.chosen_hook,
        narration=script_res.chosen_variant.full_script_continuous,
        word_count=script_res.chosen_variant.word_count,
        estimated_duration_seconds=script_res.chosen_variant.estimated_duration_seconds,
        power_words=power_words,
        scenes=storyboard.scenes,
        evidence=list(research_packet.claim_ledger),
        notes=list(research_packet.uncertainties),
        requires_human_review=True,
    )

    # Persist run/candidate if DB manager available
    if db_mgr:
        try:
            with db_mgr.session() as session:
                cand_repo = CandidateRepository(session)
                cand_repo.upsert_candidate(candidate_obj)
        except Exception as exc:
            logger.warning("Database persistence error in export node: %s", exc)

    trace.append(
        _create_trace_entry(
            "final_validation_export_node",
            start_time,
            "COMPLETED",
            versions,
            f"Exported package {payload.candidate_id} (requires_human_review=True)",
        )
    )

    return {
        "payload": payload.model_dump(),
        "stage_outcome": "COMPLETED",
        "termination_reason": None,
        "node_trace": trace,
    }


def diagnostic_termination_node(
    state: CandidateWorkflowState, config: RunnableConfig
) -> dict[str, Any]:
    """Node 9: Terminal diagnostic state recording failure reason."""
    start_time = time.time()
    versions = dict(state.get("artifact_versions", {}))
    trace = list(state.get("node_trace", []))
    reason = state.get("termination_reason", "UNKNOWN_TERMINATION")

    trace.append(
        _create_trace_entry(
            "diagnostic_termination_node",
            start_time,
            "TERMINATED",
            versions,
            f"Terminated with reason: {reason}",
        )
    )

    return {
        "stage_outcome": "TERMINATED",
        "termination_reason": reason,
        "node_trace": trace,
    }


def coordinator_node(state: CandidateWorkflowState, config: RunnableConfig) -> dict[str, Any]:
    """Node 10: Bounded coordinating agent node selecting valid next actions."""
    start_time = time.time()
    services = _get_services(config)
    llm_gateway: LLMGatewayInterface = services.get("llm_gateway")
    versions = dict(state.get("artifact_versions", {}))
    trace = list(state.get("node_trace", []))
    coord_traces = list(state.get("coordinator_traces", []))
    history = list(state.get("action_history", []))

    engine = CoordinatorPolicyEngine()
    coordinator = LLMCoordinator(llm_gateway=llm_gateway) if llm_gateway else None

    # Determine action
    if coordinator:
        result = coordinator.decide_next_action(state, engine)
        raw_action = result.raw_proposed_action
        action = result.executed_action
        is_permitted = result.is_permitted
        rej_reason = result.rejection_reason
        is_fallback = result.is_fallback
        fallback_reason = result.fallback_reason
    else:
        permissible = engine.compute_permissible_actions(state)
        action = permissible[0]
        raw_action = action
        is_permitted, rej_reason = True, None
        is_fallback, fallback_reason = False, None

    fingerprint = compute_action_fingerprint(action, state)

    # Cycle Detection
    past_fps = [h.get("fingerprint") for h in history]
    if past_fps.count(fingerprint) >= 2:
        reason = f"COORDINATOR_CYCLE_DETECTED: Action fingerprint {fingerprint} repeated without state improvement."
        trace.append(
            _create_trace_entry(
                "coordinator_node",
                start_time,
                "TERMINATED",
                versions,
                reason,
            )
        )
        return {
            "stage_outcome": "TERMINATED",
            "termination_reason": reason,
            "node_trace": trace,
            "coordinator_traces": coord_traces,
            "action_history": history,
        }

    # Record trace
    step_idx = len(coord_traces) + 1
    decision_trace = CoordinatorDecisionTrace(
        step_index=step_idx,
        raw_proposed_action=raw_action,
        executed_action=action,
        is_permitted=is_permitted,
        rejection_reason=rej_reason,
        is_fallback=is_fallback,
        fallback_reason=fallback_reason,
        pre_action_versions=versions,
        post_action_versions=versions,
        stage_outcome=f"ACTION_SELECTED:{action.action_type}",
        budget_units_consumed=1,
        fingerprint=fingerprint,
        execution_start=str(start_time),
        execution_end=str(time.time()),
    )
    coord_traces.append(decision_trace.model_dump())
    history.append(
        {
            "step_index": step_idx,
            "fingerprint": fingerprint,
            "action_type": action.action_type,
            "target_artifact_type": action.target_artifact_type,
        }
    )

    trace.append(
        _create_trace_entry(
            "coordinator_node",
            start_time,
            "COMPLETED",
            versions,
            f"Selected action: {action.action_type} ({action.target_artifact_type})",
        )
    )

    return {
        "stage_outcome": f"ACTION_SELECTED:{action.action_type}",
        "coordinator_traces": coord_traces,
        "action_history": history,
        "node_trace": trace,
    }
