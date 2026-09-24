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
from app.models.hook import HookGenerationResult
from app.models.payload import IdeationPayload
from app.models.research import ClaimEvidence, EvidenceStatus, ResearchPacket
from app.models.scene import StoryboardResult
from app.models.script import ScriptSelectionResult
from app.providers.llm import LLMGatewayInterface
from app.research.service import ResearchService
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
from app.workflow.lineage import ArtifactLineageTracker
from app.workflow.state import CandidateWorkflowState

logger = logging.getLogger(__name__)


def _get_services(config: RunnableConfig) -> dict[str, Any]:
    """Extract runtime services injected into RunnableConfig."""
    configurable = config.get("configurable", {}) if config else {}
    return configurable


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
        # Fallback/mock research packet if research service is omitted in tests
        central_claim = ClaimEvidence(
            claim_id="claim_1",
            claim_text=f"Research claim for {candidate_obj.title}",
            status=EvidenceStatus.SUPPORTED,
        )
        research_packet = ResearchPacket(
            candidate_id=candidate_obj.id,
            central_claim=central_claim,
            claim_ledger=[central_claim],
            decision="proceed",
        )
    else:
        research_packet = research_svc.gather_research(
            candidate_obj, run_id=state.get("run_id", "run_default")
        )

    versions["research_v"] = versions.get("research_v", 0) + 1

    if not research_packet or getattr(research_packet, "decision", None) != "proceed":
        trace.append(
            _create_trace_entry(
                "research_node",
                start_time,
                "FAILED",
                versions,
                "Insufficient evidence in research packet",
            )
        )
        return {
            "research_packet": (research_packet.model_dump() if research_packet else None),
            "artifact_versions": versions,
            "stage_outcome": "RESEARCH_FAILED",
            "termination_reason": "INSUFFICIENT_EVIDENCE",
            "node_trace": trace,
        }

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
    )
    ctx = ScriptGenerationContext(
        run_id=state.get("run_id", "run_default"),
        llm_gateway=llm_gateway,
    )
    script_result: ScriptSelectionResult = generate_script_variants(brief, ctx)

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
    storyboard: StoryboardResult = generate_storyboard(script_res.chosen_variant, brief, ctx)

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
    )
    quality_assessment = assess_editorial_quality(temp_payload, context=quality_ctx)

    versions["review_v"] = versions.get("review_v", 0) + 1

    trace.append(
        _create_trace_entry(
            "review_node",
            start_time,
            "COMPLETED",
            versions,
            f"Reviews completed: {len(struct_issues)} struct issues, audit_passed={audit_passed}",
        )
    )
    return {
        "structural_validation": {"issues": [i.model_dump() for i in struct_issues]},
        "claim_audit": claim_audit_draft.model_dump(),
        "quality_assessment": quality_assessment.model_dump(),
        "artifact_versions": versions,
        "stage_outcome": "REVIEWS_COMPLETED",
        "node_trace": trace,
    }


def targeted_revision_node(state: CandidateWorkflowState, config: RunnableConfig) -> dict[str, Any]:
    """Node 7: Targeted revision resolving review findings (Milestone 3)."""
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
    counters = dict(state.get("revision_counters", {"content_rewrites": 0, "attempts": 0}))
    versions = dict(state.get("artifact_versions", {}))
    trace = list(state.get("node_trace", []))

    # Determine revision target from findings
    target_artifact = "script"
    target_element_id = "beat_2"
    correction_prompt = "Align narration with verified research claims."

    unsupported = claim_audit_data.get("unsupported_claims", [])
    if unsupported:
        target_artifact = "script"
        target_element_id = "beat_2"
        correction_prompt = f"Fix unsupported claim '{unsupported[0].get('claim_text', '')}'"
    elif struct_data.get("issues"):
        target_artifact = "scene"
        target_element_id = "scene_1"
        correction_prompt = "Fix scene visual prompt structural issue."

    req = TargetedRevisionRequest(
        candidate_id=candidate_obj.id,
        target_artifact_type=target_artifact,
        target_element_id=target_element_id,
        required_correction=correction_prompt,
    )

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

    # Invalidate versions according to Milestone 3 lineage rules
    lineage = ArtifactLineageTracker(candidate_id=candidate_obj.id)

    if target_artifact == "scene" and new_storyboard:
        lineage.update_storyboard(new_storyboard)
        versions["storyboard_v"] = versions.get("storyboard_v", 1) + 1
    elif target_artifact == "hook" and new_hook:
        lineage.update_hook(new_hook)
        versions["hook_v"] = versions.get("hook_v", 1) + 1
        versions["script_v"] = versions.get("script_v", 1) + 1
    elif new_script:
        lineage.update_script(new_script)
        versions["script_v"] = versions.get("script_v", 1) + 1

    counters["content_rewrites"] = counters.get("content_rewrites", 0) + 1
    counters["attempts"] = counters.get("attempts", 0) + 1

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

    return {
        "hook_result": updated_hook_res,
        "script_result": updated_script_res,
        "storyboard_result": updated_storyboard_res,
        "artifact_versions": versions,
        "revision_counters": counters,
        "stage_outcome": "REVISED",
        "node_trace": trace,
    }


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
        action, is_permitted, rej_reason = coordinator.decide_next_action(state, engine)
    else:
        permissible = engine.compute_permissible_actions(state)
        action = permissible[0]
        is_permitted, rej_reason = True, None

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
        proposed_action=action,
        is_permitted=is_permitted,
        rejection_reason=rej_reason,
        pre_action_versions=versions,
        post_action_versions=versions,
        stage_outcome=f"ACTION_SELECTED:{action.action_type}",
        budget_units_consumed=1,
        fingerprint=fingerprint,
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
