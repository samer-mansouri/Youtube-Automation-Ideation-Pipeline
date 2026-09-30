"""Bounded local service workflow orchestrator for Shorts ideation.

Coordinates the complete pipeline:
1. Candidate Selection / Rank Resolution
2. Initial Concept Deduplication
3. Research Retrieval & Evidence Synthesis
4. Hook Generation & Selection
5. Script Variants Generation & Winning Beat Selection
6. Dynamic Storyboard Generation & Trigger Re-anchoring
7. Deterministic Structural & Timing Validation
8. Source-Grounded Semantic Claim Audit (EXTRACTION_MODEL)
9. Editorial Quality Assessment (CREATIVE_MODEL)
10. Final Concept Deduplication Against History
11. Atomic Export & Persistence (IdeationPayload with requires_human_review=True)

Enforces:
- Ordinary Python service orchestration; zero LangGraph, Celery, or background workers.
- Bounded content rewrite loop (at most 2 attempts; total max 3 generation passes).
- Punctuation-only fixes do not consume content rewrite attempts.
- Shared run budget across all model roles.
- Strict early stopping on insufficient evidence, budget exhaustion, or duplicates.
- Pre-audio review enforcement: output readiness is never human approval or publication.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any

from app.config import Settings, get_settings
from app.discovery.deduplication import DuplicateDetector
from app.generation.hooks import HookGenerationContext, generate_hooks
from app.generation.scripts import (
    ScriptGenerationContext,
    build_creative_brief,
    generate_script_variants,
)
from app.generation.storyboard import (
    StoryboardGenerationContext,
    generate_storyboard,
    resolve_and_reanchor_triggers,
)
from app.models.base import utc_now
from app.models.candidate import Candidate, OriginMode
from app.models.diagnostics import (
    QualityAssessment,
    RunManifest,
    UsageRecord,
    ValidationIssue,
    ValidationSeverity,
)
from app.models.drafts import SceneDraftItem, ScriptClaimAuditDraft, ScriptGenerationDraft
from app.models.duplicate import ConceptComparisonInput, DuplicateDecision, DuplicateDecisionType
from app.models.hook import HookGenerationResult
from app.models.payload import IdeationPayload
from app.models.research import EvidenceStatus, ResearchPacket
from app.models.scene import SceneDraft, StoryboardResult
from app.models.script import (
    CreativeBrief,
    NarrativeRole,
    ScriptBeat,
    ScriptSelectionResult,
    ScriptVariant,
)
from app.providers.llm import (
    FixtureLLMProvider,
    LLMGatewayInterface,
    TaskRole,
)
from app.research.service import ResearchService
from app.storage.budget import BudgetExceededError, BudgetService
from app.storage.cache import CacheService
from app.storage.db import DatabaseManager
from app.storage.repository import (
    CandidateRepository,
    ProjectRepository,
    RunRepository,
)
from app.validation.claim_audit import ClaimAuditContext, audit_script_claims
from app.validation.quality import QualityAssessmentContext, assess_editorial_quality
from app.validation.structural import (
    extract_candidate_power_words,
    repair_formatting_only_triggers,
    validate_structural_integrity,
)

logger = logging.getLogger(__name__)


class WorkflowStatus(StrEnum):
    """Lifecycle states of a pipeline execution run."""

    INITIALIZED = "initialized"
    RESEARCHED = "researched"
    DRAFTING = "drafting"
    VALIDATING = "validating"
    READY_FOR_REVIEW = "ready_for_review"
    NEEDS_REVIEW = "needs_review"
    REJECTED = "rejected"
    FAILED = "failed"


class WorkflowEngine(StrEnum):
    """Execution engine implementation options for workflow orchestration."""

    LEGACY = "legacy"
    LANGGRAPH = "langgraph"


@dataclass
class WorkflowContext:
    """Execution context and dependency container for the bounded workflow."""

    run_id: str = "run_default"
    project_id: str = "proj_default"
    llm_gateway: LLMGatewayInterface | None = None
    db_manager: DatabaseManager | None = None
    budget_service: BudgetService | None = None
    cache_service: CacheService | None = None
    research_service: ResearchService | None = None
    settings: Settings = field(default_factory=get_settings)
    output_directory: Path | None = None
    is_fixture_demo: bool = True
    max_rewrites: int | None = None


@dataclass
class WorkflowResult:
    """Container for the complete execution outcome of a workflow run."""

    status: WorkflowStatus
    project_id: str
    candidate: Candidate
    payload: IdeationPayload | None = None
    research_packet: ResearchPacket | None = None
    hooks_result: HookGenerationResult | None = None
    script_result: ScriptSelectionResult | None = None
    storyboard_result: StoryboardResult | None = None
    validation_issues: list[ValidationIssue] = field(default_factory=list)
    quality_assessment: QualityAssessment | None = None
    claim_audit_draft: ScriptClaimAuditDraft | None = None
    duplicate_decisions: list[DuplicateDecision] = field(default_factory=list)
    manifest: RunManifest | None = None
    rewrite_count: int = 0
    failure_reason: str | None = None


class WorkflowOrchestrator:
    """Coordinates the full Shorts ideation lifecycle from candidate to export package."""

    def __init__(
        self,
        context: WorkflowContext | None = None,
        engine: WorkflowEngine | str = WorkflowEngine.LEGACY,
    ) -> None:
        self.ctx = context or WorkflowContext()
        self.settings = self.ctx.settings
        self.engine = WorkflowEngine(engine)

        if self.ctx.llm_gateway is None:
            if not self.ctx.is_fixture_demo:
                raise ValueError(
                    "Missing live LLM gateway in live execution mode; fixture gateway cannot be instantiated."
                )
            self.llm_gateway = FixtureLLMProvider(
                budget_service=self.ctx.budget_service,
                cache_service=self.ctx.cache_service,
                settings=self.settings,
            )
        else:
            self.llm_gateway = self.ctx.llm_gateway

    def execute(self, candidate: Candidate) -> WorkflowResult:
        """Execute the end-to-end bounded workflow for a selected candidate topic."""
        if self.engine == WorkflowEngine.LANGGRAPH:
            from app.workflow.graph_orchestrator import LangGraphOrchestrator

            return LangGraphOrchestrator(self.ctx).execute(candidate)
        """Execute the end-to-end bounded workflow for a selected candidate topic."""
        run_id = self.ctx.run_id
        project_id = self.ctx.project_id
        max_rewrites = (
            self.ctx.max_rewrites
            if self.ctx.max_rewrites is not None
            else self.settings.MAX_REWRITE_ATTEMPTS
        )

        all_validation_issues: list[ValidationIssue] = []
        duplicate_decisions: list[DuplicateDecision] = []
        rewrite_history: list[dict[str, Any]] = []
        current_status = WorkflowStatus.INITIALIZED
        rewrite_attempts = 0
        last_audit_draft = None

        # Check quarantine and origin mode constraints
        if candidate.is_quarantined:
            logger.error(
                "Cannot execute workflow for quarantined candidate %s: %s",
                candidate.id,
                candidate.quarantine_reason,
            )
            manifest = self._build_manifest(
                project_id=project_id,
                candidate_id=candidate.id,
                validation_issues=[],
                ready_for_review=False,
                rewrite_history=rewrite_history,
            )
            self._record_run_stage(run_id, stage="init", status="failed", candidate_id=candidate.id)
            return self._export_diagnostics_if_configured(
                WorkflowResult(
                    status=WorkflowStatus.FAILED,
                    project_id=project_id,
                    candidate=candidate,
                    manifest=manifest,
                    failure_reason=f"Candidate {candidate.id} is quarantined: {candidate.quarantine_reason}",
                )
            )

        if not self.ctx.is_fixture_demo and candidate.origin_mode != OriginMode.LIVE:
            logger.error(
                "Live generation rejected for candidate %s with non-live origin_mode '%s'",
                candidate.id,
                candidate.origin_mode,
            )
            manifest = self._build_manifest(
                project_id=project_id,
                candidate_id=candidate.id,
                validation_issues=[],
                ready_for_review=False,
                rewrite_history=rewrite_history,
            )
            self._record_run_stage(run_id, stage="init", status="failed", candidate_id=candidate.id)
            return self._export_diagnostics_if_configured(
                WorkflowResult(
                    status=WorkflowStatus.FAILED,
                    project_id=project_id,
                    candidate=candidate,
                    manifest=manifest,
                    failure_reason=(
                        f"Candidate {candidate.id} has origin_mode '{candidate.origin_mode}', "
                        "which is prohibited in live generation. Only OriginMode.LIVE is permitted."
                    ),
                )
            )

        # Record initial run in database
        self._record_run_stage(
            run_id, stage="init", status="running", candidate_id=candidate.id, project_id=project_id
        )

        # ---------------------------------------------------------------------
        # 1. Early Concept Deduplication Check
        # ---------------------------------------------------------------------
        if self.ctx.db_manager:
            try:
                detector = DuplicateDetector(
                    db_manager=self.ctx.db_manager,
                    settings=self.settings,
                )
                early_dups = detector.check_against_history(candidate)
                duplicate_decisions.extend(early_dups)

                for dup in early_dups:
                    if dup.decision in (
                        DuplicateDecisionType.EXACT_DUPLICATE,
                        DuplicateDecisionType.LIKELY_DUPLICATE,
                    ):
                        logger.info(
                            "Candidate %s is an exact/likely duplicate of %s",
                            candidate.id,
                            dup.matched_id,
                        )
                        manifest = self._build_manifest(
                            project_id=project_id,
                            candidate_id=candidate.id,
                            validation_issues=[],
                            ready_for_review=False,
                        )
                        self._record_run_stage(
                            run_id, stage="dedup", status="needs_review", candidate_id=candidate.id
                        )
                        return self._export_diagnostics_if_configured(
                            WorkflowResult(
                                status=WorkflowStatus.NEEDS_REVIEW,
                                project_id=project_id,
                                candidate=candidate,
                                duplicate_decisions=duplicate_decisions,
                                manifest=manifest,
                                failure_reason=f"Early deduplication match: {dup.reason}",
                            )
                        )
            except Exception as e:
                logger.warning("Early deduplication check failed or skipped: %s", e)

        # ---------------------------------------------------------------------
        # 2. Research Retrieval & Factual Claim Synthesis
        # ---------------------------------------------------------------------
        if self.ctx.is_fixture_demo:
            from app.research.retrieval import OfflineFetcher

            research_svc = self.ctx.research_service or ResearchService(
                fetcher=OfflineFetcher(),  # type: ignore[arg-type]
                llm_gateway=self.llm_gateway,
                db_manager=self.ctx.db_manager,
                settings=self.settings,
            )
        else:
            search_svc = None
            if self.settings.SEARXNG_ENABLED:
                from app.providers.search_clients import WebSearchService

                search_svc = WebSearchService(
                    cache_service=self.ctx.cache_service,
                    budget_service=self.ctx.budget_service,
                    settings=self.settings,
                )

            research_svc = self.ctx.research_service or ResearchService(
                llm_gateway=self.llm_gateway,
                search_service=search_svc,
                db_manager=self.ctx.db_manager,
                settings=self.settings,
            )

        try:
            if hasattr(research_svc, "conduct_research"):
                res = research_svc.conduct_research(candidate, run_id=run_id)
                if isinstance(res, tuple):
                    research_packet = res[0]
                    if (
                        not getattr(research_packet, "source_documents", None)
                        and len(res) > 1
                        and res[1]
                    ):
                        research_packet.source_documents = list(res[1])
                else:
                    research_packet = res
            elif hasattr(research_svc, "research_topic"):
                research_packet = research_svc.research_topic(candidate, run_id=run_id)
            else:
                raise AttributeError(
                    "ResearchService provides neither conduct_research nor research_topic."
                )
        except BudgetExceededError as e:
            return self._handle_budget_exhaustion(candidate, project_id, "research", str(e))
        except Exception as e:
            logger.error("Research stage failed for candidate %s: %s", candidate.id, e)
            manifest = self._build_manifest(project_id, candidate.id, [], False)
            self._record_run_stage(
                run_id, stage="research", status="failed", candidate_id=candidate.id
            )
            return self._export_diagnostics_if_configured(
                WorkflowResult(
                    status=WorkflowStatus.FAILED,
                    project_id=project_id,
                    candidate=candidate,
                    manifest=manifest,
                    failure_reason=f"Research stage exception: {e}",
                )
            )

        # Gate on research decision: reject if central claim unsupported or packet says reject
        if research_packet.decision.lower() == "reject" or (
            research_packet.central_claim
            and research_packet.central_claim.status
            in (EvidenceStatus.UNSUPPORTED, EvidenceStatus.CONTRADICTED)
        ):
            logger.info(
                "Research packet rejected for candidate %s: %s",
                candidate.id,
                research_packet.decision_reasons,
            )
            manifest = self._build_manifest(project_id, candidate.id, [], False)
            self._record_run_stage(
                run_id, stage="research", status="rejected", candidate_id=candidate.id
            )
            return self._export_diagnostics_if_configured(
                WorkflowResult(
                    status=WorkflowStatus.REJECTED,
                    project_id=project_id,
                    candidate=candidate,
                    research_packet=research_packet,
                    manifest=manifest,
                    failure_reason=f"Research rejected: {'; '.join(research_packet.decision_reasons)}",
                )
            )

        # Gate on entity consistency: candidate topic vs research packet.
        # Only enforced during live generation.  Demo/fixture runs use static
        # test fixtures which are not expected to be fully consistent with
        # the candidate entity classification and should not be blocked here.
        from app.research.reconciliation import reconcile_candidate_and_research

        recon_ok, recon_errors = True, []
        if not self.ctx.is_fixture_demo:
            recon_ok, recon_errors = reconcile_candidate_and_research(candidate, research_packet)
        if not recon_ok:
            recon_issues = [
                ValidationIssue(
                    code="ERR_CANDIDATE_ENTITY_DRIFT",
                    field_path="candidate.title",
                    severity=ValidationSeverity.ERROR,
                    message=msg,
                    repair_hint="Align candidate topic with research entity before generating.",
                )
                for msg in recon_errors
            ]
            logger.warning(
                "Candidate and research entity reconciliation issues detected for %s: %s",
                candidate.id,
                recon_errors,
            )
            all_validation_issues.extend(recon_issues)
            manifest = self._build_manifest(
                project_id, candidate.id, all_validation_issues, False, rewrite_history
            )
            self._record_run_stage(
                run_id, stage="research", status="needs_review", candidate_id=candidate.id
            )
            return self._export_diagnostics_if_configured(
                WorkflowResult(
                    status=WorkflowStatus.NEEDS_REVIEW,
                    project_id=project_id,
                    candidate=candidate,
                    research_packet=research_packet,
                    validation_issues=all_validation_issues,
                    manifest=manifest,
                    failure_reason=f"Entity reconciliation failed: {recon_errors[0]}",
                )
            )

        current_status = WorkflowStatus.RESEARCHED
        self._record_run_stage(
            run_id, stage="research", status="researched", candidate_id=candidate.id
        )

        # ---------------------------------------------------------------------
        # 3. Hook Generation & Selection
        # ---------------------------------------------------------------------
        hook_ctx = HookGenerationContext(
            run_id=run_id,
            llm_gateway=self.llm_gateway,
            db_manager=self.ctx.db_manager,
            budget_service=self.ctx.budget_service,
            cache_service=self.ctx.cache_service,
            settings=self.settings,
            candidate_title=candidate.title,
            candidate_summary=candidate.summary,
            candidate_category=candidate.category,
        )

        try:
            hooks_result = generate_hooks(research_packet, hook_ctx)
        except BudgetExceededError as e:
            return self._handle_budget_exhaustion(
                candidate, project_id, "hooks", str(e), research_packet
            )

        if hooks_result.decision_report.status == "failed" or not hooks_result.chosen_hook:
            logger.warning("Hook generation failed or all hooks rejected for %s", candidate.id)
            manifest = self._build_manifest(project_id, candidate.id, [], False)
            self._record_run_stage(
                run_id, stage="hooks", status="needs_review", candidate_id=candidate.id
            )
            return WorkflowResult(
                status=WorkflowStatus.NEEDS_REVIEW,
                project_id=project_id,
                candidate=candidate,
                research_packet=research_packet,
                hooks_result=hooks_result,
                manifest=manifest,
                failure_reason="No viable hook candidate passed editorial and factual gates.",
            )

        chosen_hook = hooks_result.chosen_hook

        # ---------------------------------------------------------------------
        # 4. Script Variants & Storyboard Initial Drafting
        # ---------------------------------------------------------------------
        brief = build_creative_brief(
            research_packet=research_packet,
            chosen_hook=chosen_hook,
            candidate=candidate,
            settings=self.settings,
        )

        current_status = WorkflowStatus.DRAFTING
        self._record_run_stage(
            run_id, stage="drafting", status="drafting", candidate_id=candidate.id
        )

        script_ctx = ScriptGenerationContext(
            run_id=run_id,
            llm_gateway=self.llm_gateway,
            db_manager=self.ctx.db_manager,
            budget_service=self.ctx.budget_service,
            cache_service=self.ctx.cache_service,
            settings=self.settings,
        )

        try:
            script_result = generate_script_variants(brief, script_ctx)
        except BudgetExceededError as e:
            return self._handle_budget_exhaustion(
                candidate, project_id, "scripts", str(e), research_packet, hooks_result
            )

        chosen_variant = script_result.chosen_variant
        if not chosen_variant:
            if script_result.variants and self.settings.MAX_REWRITE_ATTEMPTS > 0:
                chosen_variant = script_result.variants[0]
            else:
                manifest = self._build_manifest(project_id, candidate.id, [], False)
                self._record_run_stage(
                    run_id, stage="scripts", status="failed", candidate_id=candidate.id
                )
                return self._export_diagnostics_if_configured(
                    WorkflowResult(
                        status=WorkflowStatus.FAILED,
                        project_id=project_id,
                        candidate=candidate,
                        research_packet=research_packet,
                        hooks_result=hooks_result,
                        script_result=script_result,
                        manifest=manifest,
                        failure_reason=script_result.selection_reason
                        or "Script generation failed to produce a valid variant.",
                    )
                )

        storyboard_ctx = StoryboardGenerationContext(
            run_id=run_id,
            llm_gateway=self.llm_gateway,
            db_manager=self.ctx.db_manager,
            budget_service=self.ctx.budget_service,
            cache_service=self.ctx.cache_service,
            settings=self.settings,
            candidate_id=candidate.id,
        )

        try:
            storyboard_result = generate_storyboard(chosen_variant, brief, storyboard_ctx)
        except BudgetExceededError as e:
            return self._handle_budget_exhaustion(
                candidate,
                project_id,
                "storyboard",
                str(e),
                research_packet,
                hooks_result,
                script_result,
            )
        except Exception as e:
            logger.error("Storyboard generation failed for candidate %s: %s", candidate.id, e)
            manifest = self._build_manifest(project_id, candidate.id, [], False)
            self._record_run_stage(
                run_id, stage="storyboard", status="failed", candidate_id=candidate.id
            )
            return self._export_diagnostics_if_configured(
                WorkflowResult(
                    status=WorkflowStatus.FAILED,
                    project_id=project_id,
                    candidate=candidate,
                    research_packet=research_packet,
                    hooks_result=hooks_result,
                    script_result=script_result,
                    manifest=manifest,
                    failure_reason=f"Storyboard generation failed: {e}",
                )
            )

        active_scenes = storyboard_result.scenes

        # ---------------------------------------------------------------------
        # 5. Bounded Validation & Repair Loop (At most MAX_REWRITE_ATTEMPTS)
        # ---------------------------------------------------------------------
        provisional_payload: IdeationPayload | None = None

        while True:
            current_status = WorkflowStatus.VALIDATING
            self._record_run_stage(
                run_id, stage="validation", status="validating", candidate_id=candidate.id
            )

            # Step 5a: Punctuation-only trigger re-anchoring (Zero LLM cost)
            repaired, new_scenes = repair_formatting_only_triggers(
                chosen_variant.full_script_continuous, active_scenes
            )
            if repaired:
                active_scenes = new_scenes

            # Ensure active_scenes share chosen_variant's script_version_id
            for s in active_scenes:
                s.script_version_id = chosen_variant.script_version_id

            # Step 5b: Extract candidate power words
            power_words = extract_candidate_power_words(chosen_variant.full_script_continuous)

            # Step 5c: Assemble provisional payload
            provisional_payload = IdeationPayload(
                project_id=project_id,
                candidate_id=candidate.id,
                script_version_id=chosen_variant.script_version_id,
                central_claim=research_packet.central_claim.claim_text,
                chosen_hook=chosen_hook,
                narration=chosen_variant.full_script_continuous,
                word_count=chosen_variant.word_count,
                estimated_duration_seconds=chosen_variant.estimated_duration_seconds,
                target_duration_seconds=brief.target_duration_seconds,
                power_words=power_words,
                visual_motifs=[m for s in active_scenes for m in s.motif_ids],
                scenes=active_scenes,
                evidence=list(research_packet.claim_ledger),
                quality_assessment=None,
                notes=list(research_packet.uncertainties),
                requires_human_review=True,
            )

            # Step 5d: Run deterministic structural validation
            structural_issues = validate_structural_integrity(
                payload=provisional_payload,
                brief=brief,
                variant=chosen_variant,
                storyboard=active_scenes,
                research_packet=research_packet,
                settings=self.settings,
            )

            # Step 5e: Run storyboard factual and visual prompt audit
            from app.validation.storyboard_audit import audit_storyboard_facts

            storyboard_issues = audit_storyboard_facts(active_scenes, research_packet)
            all_validation_issues = structural_issues + storyboard_issues

            structural_errors = [
                i
                for i in structural_issues
                if i.severity in (ValidationSeverity.ERROR, ValidationSeverity.CRITICAL)
            ]
            storyboard_errors = [
                i
                for i in storyboard_issues
                if i.severity in (ValidationSeverity.ERROR, ValidationSeverity.CRITICAL)
            ]
            generation_errors = structural_errors + storyboard_errors

            if generation_errors:
                logger.warning(
                    "Deterministic structural and storyboard validation failed (%d errors): %s",
                    len(generation_errors),
                    [e.code for e in generation_errors],
                )
                if rewrite_attempts < max_rewrites:
                    rewrite_attempts += 1
                    logger.info(
                        "Initiating content repair pass %d of %d", rewrite_attempts, max_rewrites
                    )
                    prev_var_id = chosen_variant.id
                    try:
                        chosen_variant, active_scenes = self._attempt_content_rewrite(
                            brief=brief,
                            variant=chosen_variant,
                            scenes=active_scenes,
                            issues=generation_errors,
                            run_id=run_id,
                            rewrite_attempt=rewrite_attempts,
                        )
                        if script_result:
                            script_result.chosen_variant = chosen_variant
                            script_result.variants = [
                                chosen_variant
                                if (v.id == prev_var_id or v.id == chosen_variant.id)
                                else v
                                for v in script_result.variants
                            ]
                            if chosen_variant not in script_result.variants:
                                script_result.variants.append(chosen_variant)
                        if storyboard_result:
                            storyboard_result.scenes = active_scenes

                        rewrite_history.append(
                            {
                                "attempt": rewrite_attempts,
                                "error_codes": [e.code for e in generation_errors],
                                "previous_variant_id": prev_var_id,
                                "new_variant_id": chosen_variant.id,
                                "word_count": chosen_variant.word_count,
                            }
                        )
                        continue
                    except BudgetExceededError as e:
                        return self._handle_budget_exhaustion(
                            candidate,
                            project_id,
                            "rewrite",
                            str(e),
                            research_packet,
                            hooks_result,
                            script_result,
                        )
                    except Exception as e:
                        logger.error("Rewrite pass failed with exception: %s", e)
                        manifest = self._build_manifest(
                            project_id, candidate.id, all_validation_issues, False, rewrite_history
                        )
                        return WorkflowResult(
                            status=WorkflowStatus.FAILED,
                            project_id=project_id,
                            candidate=candidate,
                            research_packet=research_packet,
                            hooks_result=hooks_result,
                            script_result=script_result,
                            storyboard_result=storyboard_result,
                            validation_issues=all_validation_issues,
                            manifest=manifest,
                            rewrite_count=rewrite_attempts,
                            failure_reason=f"Content rewrite attempt failed: {e}",
                        )
                else:
                    # Rewrite attempts exhausted
                    logger.warning(
                        "Rewrite attempts capped at %d. Stopping with needs_review.", max_rewrites
                    )
                    manifest = self._build_manifest(
                        project_id, candidate.id, all_validation_issues, False, rewrite_history
                    )
                    self._record_run_stage(
                        run_id, stage="validation", status="needs_review", candidate_id=candidate.id
                    )
                    return self._export_diagnostics_if_configured(
                        WorkflowResult(
                            status=WorkflowStatus.NEEDS_REVIEW,
                            project_id=project_id,
                            candidate=candidate,
                            research_packet=research_packet,
                            hooks_result=hooks_result,
                            script_result=script_result,
                            storyboard_result=storyboard_result,
                            validation_issues=all_validation_issues,
                            manifest=manifest,
                            rewrite_count=rewrite_attempts,
                            failure_reason=f"Structural validation errors could not be resolved after {max_rewrites} rewrites.",
                        )
                    )

            # Step 5f: Source-grounded semantic claim audit (EXTRACTION_MODEL)
            claim_audit_ctx = ClaimAuditContext(
                run_id=run_id,
                llm_gateway=self.llm_gateway,
                budget_service=self.ctx.budget_service,
                cache_service=self.ctx.cache_service,
                settings=self.settings,
            )

            try:
                audit_passed, audit_issues, audit_draft = audit_script_claims(
                    script=chosen_variant,
                    hook=chosen_hook,
                    research_packet=research_packet,
                    context=claim_audit_ctx,
                )
                last_audit_draft = audit_draft
                all_validation_issues.extend(audit_issues)
            except BudgetExceededError as e:
                return self._handle_budget_exhaustion(
                    candidate,
                    project_id,
                    "claim_audit",
                    str(e),
                    research_packet,
                    hooks_result,
                    script_result,
                )

            if not audit_passed:
                logger.warning(
                    "Source-grounded claim audit failed: %s", [i.code for i in audit_issues]
                )
                if rewrite_attempts < max_rewrites:
                    rewrite_attempts += 1
                    logger.info(
                        "Initiating content repair pass %d of %d for claim audit failure",
                        rewrite_attempts,
                        max_rewrites,
                    )
                    prev_var_id = chosen_variant.id
                    try:
                        chosen_variant, active_scenes = self._attempt_content_rewrite(
                            brief=brief,
                            variant=chosen_variant,
                            scenes=active_scenes,
                            issues=audit_issues,
                            run_id=run_id,
                            rewrite_attempt=rewrite_attempts,
                        )
                        if script_result:
                            script_result.chosen_variant = chosen_variant
                            script_result.variants = [
                                chosen_variant
                                if (v.id == prev_var_id or v.id == chosen_variant.id)
                                else v
                                for v in script_result.variants
                            ]
                            if chosen_variant not in script_result.variants:
                                script_result.variants.append(chosen_variant)
                        if storyboard_result:
                            storyboard_result.scenes = active_scenes

                        rewrite_history.append(
                            {
                                "attempt": rewrite_attempts,
                                "error_codes": [i.code for i in audit_issues],
                                "previous_variant_id": prev_var_id,
                                "new_variant_id": chosen_variant.id,
                                "word_count": chosen_variant.word_count,
                            }
                        )
                        continue
                    except BudgetExceededError as e:
                        return self._handle_budget_exhaustion(
                            candidate,
                            project_id,
                            "rewrite",
                            str(e),
                            research_packet,
                            hooks_result,
                            script_result,
                        )
                else:
                    logger.warning(
                        "Claim audit failures could not be resolved within %d rewrites.",
                        max_rewrites,
                    )
                    manifest = self._build_manifest(
                        project_id, candidate.id, all_validation_issues, False, rewrite_history
                    )
                    self._record_run_stage(
                        run_id, stage="audit", status="needs_review", candidate_id=candidate.id
                    )
                    return self._export_diagnostics_if_configured(
                        WorkflowResult(
                            status=WorkflowStatus.NEEDS_REVIEW,
                            project_id=project_id,
                            candidate=candidate,
                            research_packet=research_packet,
                            hooks_result=hooks_result,
                            script_result=script_result,
                            storyboard_result=storyboard_result,
                            validation_issues=all_validation_issues,
                            manifest=manifest,
                            rewrite_count=rewrite_attempts,
                            failure_reason=f"Claim audit issues remained unresolved after {max_rewrites} rewrites.",
                        )
                    )

            # Both structural validation and claim audit passed!
            break

        # ---------------------------------------------------------------------
        # 6. Editorial Quality Assessment (CREATIVE_MODEL)
        # ---------------------------------------------------------------------
        quality_ctx = QualityAssessmentContext(
            run_id=run_id,
            llm_gateway=self.llm_gateway,
            budget_service=self.ctx.budget_service,
            cache_service=self.ctx.cache_service,
            settings=self.settings,
            quality_threshold=70.0,
        )

        try:
            quality_assessment = assess_editorial_quality(provisional_payload, quality_ctx)
            provisional_payload.quality_assessment = quality_assessment
        except BudgetExceededError as e:
            return self._handle_budget_exhaustion(
                candidate,
                project_id,
                "quality",
                str(e),
                research_packet,
                hooks_result,
                script_result,
                provisional_payload,
            )

        # ---------------------------------------------------------------------
        # 7. Final Concept Deduplication Against History
        # ---------------------------------------------------------------------
        if self.ctx.db_manager:
            try:
                detector = DuplicateDetector(
                    db_manager=self.ctx.db_manager,
                    settings=self.settings,
                )
                comp_input = ConceptComparisonInput(
                    topic=candidate.title,
                    central_claim=research_packet.central_claim.claim_text,
                    angle=chosen_variant.narrative_angle,
                    payoff=chosen_hook.promised_payoff,
                    visual_motifs=provisional_payload.visual_motifs,
                )
                with self.ctx.db_manager.session() as session:
                    # Check against existing projects
                    from app.storage.models import ProjectModel

                    cand_repo = CandidateRepository(session)
                    hist_projects = (
                        session.query(ProjectModel)
                        .filter(ProjectModel.project_id != project_id)
                        .all()
                    )
                    for hp in hist_projects:
                        if hp.payload_json:
                            try:
                                h_data = json.loads(hp.payload_json)
                                hist_cand_title = ""
                                if hp.candidate_id:
                                    c_row = cand_repo.get_by_id(hp.candidate_id)
                                    if c_row:
                                        hist_cand_title = c_row.title
                                hist_input = ConceptComparisonInput(
                                    topic=hist_cand_title or h_data.get("candidate_id", ""),
                                    central_claim=h_data.get("central_claim", ""),
                                    angle=h_data.get("narration", "")[:50],
                                    payoff="",
                                    visual_motifs=h_data.get("visual_motifs", []),
                                )
                                dec = detector.evaluate_concept_pair(
                                    comp_input, hist_input, matched_id=hp.project_id
                                )
                                if dec.decision != DuplicateDecisionType.NOVEL:
                                    duplicate_decisions.append(dec)
                                    if dec.decision in (
                                        DuplicateDecisionType.EXACT_DUPLICATE,
                                        DuplicateDecisionType.LIKELY_DUPLICATE,
                                    ):
                                        manifest = self._build_manifest(
                                            project_id,
                                            candidate.id,
                                            all_validation_issues,
                                            False,
                                            rewrite_history,
                                        )
                                        self._record_run_stage(
                                            run_id,
                                            stage="final_dedup",
                                            status="needs_review",
                                            candidate_id=candidate.id,
                                        )
                                        return self._export_diagnostics_if_configured(
                                            WorkflowResult(
                                                status=WorkflowStatus.NEEDS_REVIEW,
                                                project_id=project_id,
                                                candidate=candidate,
                                                payload=provisional_payload,
                                                research_packet=research_packet,
                                                hooks_result=hooks_result,
                                                script_result=script_result,
                                                storyboard_result=storyboard_result,
                                                validation_issues=all_validation_issues,
                                                quality_assessment=quality_assessment,
                                                duplicate_decisions=duplicate_decisions,
                                                manifest=manifest,
                                                rewrite_count=rewrite_attempts,
                                                failure_reason=f"Concept duplicate overlap against project {hp.project_id}: {dec.reason}",
                                            )
                                        )
                            except Exception:
                                pass
            except Exception as e:
                logger.warning("Final concept deduplication check failed: %s", e)

        # ---------------------------------------------------------------------
        # 8. Packaging, Export, and Persistence
        # ---------------------------------------------------------------------
        current_status = WorkflowStatus.READY_FOR_REVIEW
        manifest = self._build_manifest(
            project_id=project_id,
            candidate_id=candidate.id,
            validation_issues=all_validation_issues,
            ready_for_review=True,
            rewrite_history=rewrite_history,
        )

        wf_result = WorkflowResult(
            status=current_status,
            project_id=project_id,
            candidate=candidate,
            payload=provisional_payload,
            research_packet=research_packet,
            hooks_result=hooks_result,
            script_result=script_result,
            storyboard_result=storyboard_result,
            validation_issues=all_validation_issues,
            quality_assessment=quality_assessment,
            claim_audit_draft=last_audit_draft,
            duplicate_decisions=duplicate_decisions,
            manifest=manifest,
            rewrite_count=rewrite_attempts,
        )

        # Export to filesystem if output_directory is configured
        if self.ctx.output_directory:
            from app.export.exporter import export_production_package

            export_production_package(
                result=wf_result,
                base_output_dir=self.ctx.output_directory,
                is_demo=self.ctx.is_fixture_demo,
            )

        # Persist project and run in SQLite only AFTER filesystem export succeeds
        if self.ctx.db_manager:
            try:
                with self.ctx.db_manager.session() as session:
                    proj_repo = ProjectRepository(session)
                    proj = proj_repo.get_project(project_id)
                    payload_raw = provisional_payload.model_dump_json()
                    if not proj:
                        proj_repo.create_project(
                            project_id=project_id,
                            candidate_id=candidate.id,
                            payload_json=payload_raw,
                        )
                    else:
                        proj.payload_json = payload_raw
                    proj_repo.update_status(project_id=project_id, status="ready_for_review")

                    run_repo = RunRepository(session)
                    run_repo.update_run(
                        run_id=run_id,
                        status="completed",
                        manifest=manifest,
                    )
            except Exception as e:
                logger.warning("Failed to persist final project/run to database: %s", e)

        return wf_result

    def _attempt_content_rewrite(
        self,
        brief: CreativeBrief,
        variant: ScriptVariant,
        scenes: list[SceneDraft],
        issues: list[ValidationIssue],
        run_id: str,
        rewrite_attempt: int = 1,
    ) -> tuple[ScriptVariant, list[SceneDraft]]:
        """Perform a targeted content rewrite pass using TaskRole.CREATIVE.

        Sends specific validation failure messages and repair hints back to the model.
        Rebuilds continuous narration, timing metrics, and storyboard spans.
        """
        issues_summary = "\n".join(
            f"- [{i.code}] ({i.field_path}): {i.message} (Hint: {i.repair_hint})" for i in issues
        )

        valid_claim_ids = [c["claim_id"] for c in brief.supported_claims]
        valid_ids_str = ", ".join(valid_claim_ids) if valid_claim_ids else "None"

        claims_text = "\n".join(
            f"- [{c['claim_id']}] {c['claim_text']}"
            + (f" (Caution: {c['qualification']})" if c.get("qualification") else "")
            for c in brief.supported_claims
        )
        uncertainties_text = "\n".join(f"- {u}" for u in brief.uncertainties) or "- None stated"

        qualifier_guidance = ""
        if any(i.code == "ERR_MISSING_QUALIFIER" for i in issues):
            qualifier_guidance = (
                "QUALIFICATION RULE: If a beat cites a qualified claim with a required caveat/qualification "
                "(e.g. preprint, preliminary, simulation), the spoken narration of THAT specific beat must "
                "explicitly mention the caveat words. If the beat does not state the caveat, DO NOT cite "
                "that qualified claim on that beat (leave claim_references empty or cite an unqualified claim).\n\n"
            )

        repair_prompt = (
            f"The previous script draft for '{brief.topic_title}' failed editorial validation:\n"
            f"{issues_summary}\n\n"
            f"{qualifier_guidance}"
            f'Opening Hook (Beat 1 MUST match verbatim):\n"{brief.selected_hook_text}"\n\n'
            f'Previous Narration:\n"{variant.full_script_continuous}"\n\n'
            f"Supported Scientific Claims:\n{claims_text}\n\n"
            f"Scientific Uncertainties & Caveats (must NOT be erased):\n{uncertainties_text}\n\n"
            f"Allowed Claim IDs to cite: [{valid_ids_str}]\n"
            f"STRICT REQUIREMENT: Only cite claim IDs from the allowed list [{valid_ids_str}]. "
            f"Do NOT invent new claim IDs.\n\n"
            f"Please provide a revised 5-beat script that strictly resolves all issues above, "
            f"keeping total duration between 20 and 45s (~65-90 words at 155 WPM), maintaining the verbatim hook, "
            f"and citing ONLY valid claim IDs from [{valid_ids_str}].\n"
        )

        response: ScriptGenerationDraft = self.llm_gateway.generate_structured(
            task_role=TaskRole.CREATIVE,
            response_model=ScriptGenerationDraft,
            system_prompt="You are an expert science documentary script doctor. Revise the provided script to fix all stated validation errors.",
            user_prompt=repair_prompt,
            run_id=run_id,
            prompt_version="1.0",
            schema_version="1.0",
            temperature=0.5,
        )

        if not response.variants:
            raise ValueError("Script repair pass returned zero variants.")

        new_draft = response.variants[0]
        from app.generation.scripts import _convert_role
        from app.models.script import ScriptBeat

        new_beats: list[ScriptBeat] = []
        for idx, b in enumerate(new_draft.beats):
            role = NarrativeRole.HOOK if idx == 0 else _convert_role(b.narrative_role)
            text = brief.selected_hook_text if idx == 0 else b.exact_narration.strip()
            new_beats.append(
                ScriptBeat(
                    beat_id=b.beat_id or f"beat_{idx + 1}",
                    narrative_role=role,
                    exact_narration=text,
                    claim_references=b.claim_references or [],
                )
            )

        versioned_id = (
            f"{variant.id}_v{rewrite_attempt}"
            if not variant.id.endswith(f"_v{rewrite_attempt}")
            else variant.id
        )
        new_variant = ScriptVariant.from_beats(
            variant_id=versioned_id,
            script_version_id=versioned_id,
            narrative_angle=new_draft.narrative_angle or variant.narrative_angle,
            selected_hook_id=brief.selected_hook_id,
            beats=new_beats,
            target_wpm=brief.target_wpm,
        )

        # Regenerate or reanchor storyboard against the new narration
        try:
            storyboard_ctx = StoryboardGenerationContext(
                run_id=run_id,
                llm_gateway=self.llm_gateway,
                db_manager=self.ctx.db_manager,
                budget_service=self.ctx.budget_service,
                cache_service=self.ctx.cache_service,
                settings=self.settings,
            )
            new_storyboard = generate_storyboard(new_variant, brief, storyboard_ctx)
            new_scenes = new_storyboard.scenes
        except Exception:
            # Reanchor existing scene drafts if possible
            draft_items = [
                SceneDraftItem(
                    scene_id=s.scene_id,
                    spoken_phrase_trigger=s.spoken_phrase_trigger,
                    visual_role=s.visual_role.value,
                    focus_point=s.focus_point.value,
                    image_prompt=s.image_prompt,
                    depiction_type=s.depiction_type.value,
                    claim_references=s.claim_references or [],
                )
                for s in scenes
            ]
            new_scenes = resolve_and_reanchor_triggers(
                new_variant.full_script_continuous, draft_items, auto_repair=True
            )

        return new_variant, new_scenes

    def _handle_budget_exhaustion(
        self,
        candidate: Candidate,
        project_id: str,
        stage: str,
        error_msg: str,
        research_packet: ResearchPacket | None = None,
        hooks_result: HookGenerationResult | None = None,
        script_result: ScriptSelectionResult | None = None,
        payload: IdeationPayload | None = None,
    ) -> WorkflowResult:
        """Handle budget exhaustion mid-workflow gracefully without uncaught crashing."""
        logger.warning("Budget exhausted at stage '%s': %s", stage, error_msg)
        manifest = self._build_manifest(project_id, candidate.id, [], False)
        self._record_run_stage(
            self.ctx.run_id, stage=stage, status="failed", candidate_id=candidate.id
        )
        res = WorkflowResult(
            status=WorkflowStatus.FAILED,
            project_id=project_id,
            candidate=candidate,
            payload=payload,
            research_packet=research_packet,
            hooks_result=hooks_result,
            script_result=script_result,
            manifest=manifest,
            failure_reason=f"Budget exceeded at stage '{stage}': {error_msg}",
        )
        return self._export_diagnostics_if_configured(res)

    def _export_diagnostics_if_configured(self, result: WorkflowResult) -> WorkflowResult:
        """Export diagnostics to disk if output_directory is configured."""
        if self.ctx.output_directory:
            try:
                from app.export.exporter import export_failure_diagnostics

                export_failure_diagnostics(
                    result=result,
                    base_output_dir=self.ctx.output_directory,
                    is_demo=self.ctx.is_fixture_demo,
                )
            except Exception as e:
                logger.warning("Failed to export failure diagnostics: %s", e)
        return result

    def _record_run_stage(
        self,
        run_id: str,
        stage: str,
        status: str,
        candidate_id: str | None = None,
        project_id: str | None = None,
    ) -> None:
        if self.ctx.db_manager:
            try:
                with self.ctx.db_manager.session() as session:
                    repo = RunRepository(session)
                    existing = repo.get_run(run_id)
                    if not existing:
                        repo.create_run(
                            run_id=run_id,
                            stage=stage,
                            candidate_id=candidate_id,
                            project_id=project_id,
                        )
                    else:
                        existing.stage = stage
                        repo.update_run(run_id=run_id, status=status)
            except Exception as e:
                logger.debug("Run stage tracking skipped: %s", e)

    def _build_manifest(
        self,
        project_id: str,
        candidate_id: str,
        validation_issues: list[ValidationIssue],
        ready_for_review: bool,
        rewrite_history: list[dict[str, Any]] | None = None,
    ) -> RunManifest:
        usage_records: list[UsageRecord] = []
        if hasattr(self.llm_gateway, "usage_records"):
            usage_records = list(self.llm_gateway.usage_records)

        return RunManifest(
            project_id=project_id,
            candidate_id=candidate_id,
            completed_at=utc_now(),
            validation_issues=validation_issues,
            ready_for_review=ready_for_review,
            is_fixture_demo=self.ctx.is_fixture_demo,
            usage_summary=usage_records,
            rewrite_history=rewrite_history or [],
            settings_snapshot={
                "target_duration": self.settings.TARGET_DURATION_SECONDS,
                "target_wpm": self.settings.TARGET_WPM,
                "creative_model": self.settings.CREATIVE_MODEL,
                "extraction_model": self.settings.EXTRACTION_MODEL,
            },
        )
