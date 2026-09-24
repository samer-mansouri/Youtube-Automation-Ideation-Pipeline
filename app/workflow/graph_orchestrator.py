"""LangGraph orchestrator adapter executing candidate state machine workflow.

Coordinates LangGraph state machine execution, injects runtime services,
and maps candidate workflow state to WorkflowResult and IdeationPayload.
"""

from __future__ import annotations

import logging

from app.models.candidate import Candidate, OriginMode
from app.models.diagnostics import QualityAssessment
from app.models.hook import HookGenerationResult
from app.models.payload import IdeationPayload
from app.models.research import ResearchPacket
from app.models.scene import StoryboardResult
from app.models.script import ScriptSelectionResult
from app.workflow.graph import build_candidate_graph
from app.workflow.orchestrator import WorkflowContext, WorkflowResult, WorkflowStatus
from app.workflow.state import CandidateWorkflowState

logger = logging.getLogger(__name__)


class LangGraphOrchestrator:
    """Executes candidate workflow via LangGraph state machine graph."""

    def __init__(
        self,
        context: WorkflowContext | None = None,
        routing_mode: str = "fixed",
    ) -> None:
        self.ctx = context or WorkflowContext()
        self.settings = self.ctx.settings
        self.routing_mode = routing_mode
        self.graph = build_candidate_graph()

    def execute(self, candidate: Candidate) -> WorkflowResult:
        """Execute candidate through LangGraph workflow."""
        run_id = self.ctx.run_id
        project_id = self.ctx.project_id

        # 1. Quarantine check
        if candidate.is_quarantined:
            return WorkflowResult(
                status=WorkflowStatus.FAILED,
                project_id=project_id,
                candidate=candidate,
                failure_reason=(
                    f"Candidate {candidate.id} is quarantined: {candidate.quarantine_reason}"
                ),
            )

        # 2. Live origin mode check
        if not self.ctx.is_fixture_demo and candidate.origin_mode != OriginMode.LIVE:
            return WorkflowResult(
                status=WorkflowStatus.FAILED,
                project_id=project_id,
                candidate=candidate,
                failure_reason=(
                    f"Candidate {candidate.id} has origin_mode '{candidate.origin_mode}', "
                    "which is prohibited in live generation. Only OriginMode.LIVE is permitted."
                ),
            )

        # 3. Construct initial candidate state
        initial_state: CandidateWorkflowState = {
            "candidate_id": candidate.id,
            "project_id": project_id,
            "run_id": run_id,
            "budget_ledger_id": run_id,
            "candidate_data": candidate.model_dump(),
            "research_packet": None,
            "hook_result": None,
            "script_result": None,
            "storyboard_result": None,
            "structural_validation": None,
            "claim_audit": None,
            "quality_assessment": None,
            "artifact_versions": {
                "research_v": 0,
                "hook_v": 0,
                "script_v": 0,
                "storyboard_v": 0,
                "review_v": 0,
            },
            "lineage_history": [],
            "revision_counters": {"content_rewrites": 0, "attempts": 0},
            "is_eligible": True,
            "stage_outcome": "INITIALIZED",
            "termination_reason": None,
            "payload": None,
            "node_trace": [],
            "routing_mode": self.routing_mode,
            "coordinator_traces": [],
            "action_history": [],
        }

        # 4. Inject runtime services into RunnableConfig
        config = {
            "configurable": {
                "llm_gateway": self.ctx.llm_gateway,
                "research_service": self.ctx.research_service,
                "db_manager": self.ctx.db_manager,
                "budget_service": self.ctx.budget_service,
                "settings": self.settings,
            }
        }

        # 5. Invoke state graph
        try:
            final_state = self.graph.invoke(initial_state, config=config)
        except Exception as exc:
            logger.exception("LangGraph execution failed for candidate %s", candidate.id)
            return WorkflowResult(
                status=WorkflowStatus.FAILED,
                project_id=project_id,
                candidate=candidate,
                failure_reason=str(exc),
            )

        stage_outcome = final_state.get("stage_outcome")
        payload_data = final_state.get("payload")

        if stage_outcome == "COMPLETED" and payload_data:
            payload = IdeationPayload.model_validate(payload_data)
            res_packet = (
                ResearchPacket.model_validate(final_state["research_packet"])
                if final_state.get("research_packet")
                else None
            )
            hooks_res = (
                HookGenerationResult.model_validate(final_state["hook_result"])
                if final_state.get("hook_result")
                else None
            )
            script_res = (
                ScriptSelectionResult.model_validate(final_state["script_result"])
                if final_state.get("script_result")
                else None
            )
            storyboard_res = (
                StoryboardResult.model_validate(final_state["storyboard_result"])
                if final_state.get("storyboard_result")
                else None
            )
            quality_ass = (
                QualityAssessment.model_validate(final_state["quality_assessment"])
                if final_state.get("quality_assessment")
                else None
            )

            from app.models.base import utc_now
            from app.models.diagnostics import RunManifest

            manifest = RunManifest(
                project_id=project_id,
                candidate_id=candidate.id,
                completed_at=utc_now(),
                validation_issues=[],
                ready_for_review=True,
                is_fixture_demo=self.ctx.is_fixture_demo,
                usage_summary=[],
                rewrite_history=final_state.get("lineage_history", []),
                routing_mode=self.routing_mode,
                coordinator_traces=final_state.get("coordinator_traces", []),
                settings_snapshot={
                    "target_duration": self.settings.TARGET_DURATION_SECONDS,
                    "target_wpm": self.settings.TARGET_WPM,
                    "creative_model": self.settings.CREATIVE_MODEL,
                    "extraction_model": self.settings.EXTRACTION_MODEL,
                },
            )

            wf_result = WorkflowResult(
                status=WorkflowStatus.READY_FOR_REVIEW,
                project_id=project_id,
                candidate=candidate,
                payload=payload,
                research_packet=res_packet,
                hooks_result=hooks_res,
                script_result=script_res,
                storyboard_result=storyboard_res,
                quality_assessment=quality_ass,
                manifest=manifest,
                rewrite_count=final_state.get("revision_counters", {}).get("content_rewrites", 0),
            )

            if self.ctx.output_directory:
                from app.export.exporter import export_production_package

                export_production_package(
                    result=wf_result,
                    base_output_dir=self.ctx.output_directory,
                    is_demo=self.ctx.is_fixture_demo,
                )

            return wf_result

        else:
            return WorkflowResult(
                status=(
                    WorkflowStatus.FAILED
                    if stage_outcome != "DUPLICATE"
                    else WorkflowStatus.REJECTED
                ),
                project_id=project_id,
                candidate=candidate,
                failure_reason=final_state.get(
                    "termination_reason", f"Graph outcome: {stage_outcome}"
                ),
                rewrite_count=final_state.get("revision_counters", {}).get("content_rewrites", 0),
            )
