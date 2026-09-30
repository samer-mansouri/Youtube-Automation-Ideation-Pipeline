"""Batch Generation V1 orchestrator managing candidate pool freezing, sequential workflow execution, pre-call budget checks, and checkpoint persistence."""

from __future__ import annotations

import json
import logging
import signal
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.config import Settings, get_settings
from app.discovery.orchestrator import DiscoveryOrchestrator
from app.export.exporter import validate_exported_package
from app.models.batch import (
    BatchBudgetLimits,
    BatchCheckpoint,
    BatchSummary,
    BatchTerminalState,
    FrozenCandidateEntry,
    RejectionRecord,
)
from app.models.candidate import OriginMode
from app.providers.llm import FixtureLLMProvider, OpenAITextGateway
from app.storage.db import DatabaseManager
from app.storage.repository import BatchRepository, CandidateRepository
from app.workflow.budget_tracker import BatchBudgetExhaustedError, BatchBudgetTracker
from app.workflow.orchestrator import WorkflowContext, WorkflowOrchestrator, WorkflowStatus
from app.workflow.retry import classify_stage_error

logger = logging.getLogger(__name__)


def _utcnow() -> datetime:
    return datetime.now(UTC)


class BatchConfigurationError(ValueError):
    """Raised when batch configuration arguments are invalid or impossible."""

    pass


class BatchOrchestrator:
    """Coordinates end-to-end Batch Generation V1 execution."""

    def __init__(
        self,
        db_manager: DatabaseManager | None = None,
        settings: Settings | None = None,
        output_dir: Path | str | None = None,
    ) -> None:
        self.db_manager = db_manager or DatabaseManager()
        self.db_manager.initialize()
        self.settings = settings or get_settings()
        self.output_dir = Path(output_dir or self.settings.OUTPUT_DIRECTORY)

    def _get_batch(self, batch_id: str) -> Any:
        with self.db_manager.session() as session:
            repo = BatchRepository(session)
            return repo.get_batch(batch_id)

    def _create_batch(self, checkpoint: BatchCheckpoint) -> None:
        with self.db_manager.session() as session:
            repo = BatchRepository(session)
            repo.create_batch(checkpoint)

    def _save_checkpoint(self, checkpoint: BatchCheckpoint) -> None:
        with self.db_manager.session() as session:
            repo = BatchRepository(session)
            repo.save_checkpoint(checkpoint)

    def _record_candidate_acceptance(
        self, batch_id: str, candidate_id: str, project_id: str
    ) -> None:
        with self.db_manager.session() as session:
            repo = BatchRepository(session)
            repo.record_candidate_acceptance(batch_id, candidate_id, project_id)

    def execute(
        self,
        target: int | None = None,
        max_attempts: int | None = None,
        pool_size: int | None = None,
        is_live: bool | None = None,
        resume_batch_id: str | None = None,
        allow_degraded: bool | None = None,
        max_openai_calls: int | None = None,
        max_tavily_calls: int | None = None,
        max_youtube_units: int | None = None,
        engine: str | None = None,
        routing_mode: str | None = None,
        campaign_id: str | None = None,
    ) -> tuple[BatchSummary, int]:
        """Execute or resume a batch generation run.

        Returns:
            tuple[BatchSummary, exit_code]
        """
        checkpoint: BatchCheckpoint
        batch_folder: Path
        effective_campaign_id = campaign_id

        # 1. Resume or Initialize Checkpoint
        if resume_batch_id:
            # Reject conflicting configuration overrides on resume
            conflicts = []
            if target is not None:
                conflicts.append(f"target={target}")
            if max_attempts is not None:
                conflicts.append(f"max_attempts={max_attempts}")
            if pool_size is not None:
                conflicts.append(f"pool_size={pool_size}")
            if is_live is not None:
                conflicts.append(f"is_live={is_live}")
            if allow_degraded is not None:
                conflicts.append(f"allow_degraded={allow_degraded}")
            if engine is not None:
                conflicts.append(f"engine={engine}")
            if routing_mode is not None:
                conflicts.append(f"routing_mode={routing_mode}")
            if max_openai_calls is not None:
                conflicts.append(f"max_openai_calls={max_openai_calls}")
            if max_tavily_calls is not None:
                conflicts.append(f"max_tavily_calls={max_tavily_calls}")
            if max_youtube_units is not None:
                conflicts.append(f"max_youtube_units={max_youtube_units}")

            db_model = self._get_batch(resume_batch_id)
            if not db_model:
                raise BatchConfigurationError(
                    f"FAILED_CONFIGURATION: Batch checkpoint '{resume_batch_id}' not found."
                )

            stored_limits_dict = json.loads(db_model.budget_limits_json)
            stored_campaign_id = getattr(db_model, "campaign_id", None) or stored_limits_dict.get(
                "campaign_id"
            )
            if campaign_id is not None and stored_campaign_id and campaign_id != stored_campaign_id:
                conflicts.append(f"campaign_id={campaign_id}")

            if conflicts:
                raise BatchConfigurationError(
                    f"FAILED_CONFIGURATION: Cannot override configuration options when resuming batch '{resume_batch_id}'. "
                    f"Conflicting CLI flags: {', '.join(conflicts)}. "
                    f"Resume restores stored configuration automatically. Omit configuration flags when resuming."
                )

            effective_campaign_id = stored_campaign_id or campaign_id

            # Reconstruct checkpoint strictly from stored database model
            frozen_list = [FrozenCandidateEntry(**f) for f in json.loads(db_model.frozen_pool_json)]
            rejection_list = [
                RejectionRecord(**r) for r in json.loads(db_model.rejected_records_json)
            ]
            checkpoint = BatchCheckpoint(
                batch_id=db_model.batch_id,
                target=db_model.target,
                max_attempts=db_model.max_attempts,
                pool_size=db_model.pool_size,
                allow_degraded=db_model.allow_degraded,
                is_live=db_model.is_live,
                engine=getattr(db_model, "engine", "legacy"),
                routing_mode=getattr(db_model, "routing_mode", "fixed"),
                campaign_id=effective_campaign_id,
                frozen_pool=frozen_list,
                attempted_candidate_ids=json.loads(db_model.attempted_candidate_ids_json),
                accepted_project_ids=json.loads(db_model.accepted_project_ids_json),
                degraded_project_ids=json.loads(db_model.degraded_project_ids_json),
                rejected_records=rejection_list,
                provider_retries=json.loads(db_model.provider_retries_json),
                usage_summary=json.loads(db_model.usage_summary_json),
                budget_limits=BatchBudgetLimits(**json.loads(db_model.budget_limits_json)),
                terminal_state=BatchTerminalState(db_model.terminal_state)
                if db_model.terminal_state
                else None,
                created_at=db_model.created_at,
                updated_at=db_model.updated_at,
            )
            logger.info(
                "Resuming batch '%s' with %d attempted candidates.",
                checkpoint.batch_id,
                len(checkpoint.attempted_candidate_ids),
            )
        else:
            # Fresh Batch Creation Configuration Defaults & Validation
            target = target if target is not None else 14
            max_attempts = max_attempts if max_attempts is not None else 30
            is_live = is_live if is_live is not None else False
            allow_degraded = allow_degraded if allow_degraded is not None else False

            if target <= 0:
                raise BatchConfigurationError(f"Target must be greater than 0, got {target}.")
            if max_attempts < target:
                raise BatchConfigurationError(
                    f"max_attempts ({max_attempts}) cannot be less than target ({target})."
                )

            calc_pool_size = pool_size if pool_size is not None else max(target * 2, max_attempts)
            if calc_pool_size < target:
                raise BatchConfigurationError(
                    f"pool_size ({calc_pool_size}) cannot be less than target ({target})."
                )

            if is_live:
                key_val = (
                    self.settings.OPENAI_API_KEY.get_secret_value().strip()
                    if self.settings.OPENAI_API_KEY
                    else ""
                )
                if (
                    not key_val
                    or "dummy" in key_val.lower()
                    or "mock" in key_val.lower()
                    or "test" in key_val.lower()
                    or "example" in key_val.lower()
                ):
                    raise BatchConfigurationError(
                        "OPENAI_API_KEY is not configured with a valid live API key for live mode execution."
                    )

            budget_limits = BatchBudgetLimits(
                max_openai_calls=max_openai_calls,
                max_tavily_calls=max_tavily_calls,
                max_youtube_units=max_youtube_units,
            )

            batch_id = f"batch_{_utcnow().strftime('%Y%m%d_%H%M%S_%f')}"
            checkpoint = BatchCheckpoint(
                batch_id=batch_id,
                target=target,
                max_attempts=max_attempts,
                pool_size=calc_pool_size,
                allow_degraded=allow_degraded,
                is_live=is_live,
                engine=engine if engine is not None else "legacy",
                routing_mode=routing_mode if routing_mode is not None else "fixed",
                campaign_id=effective_campaign_id,
                budget_limits=budget_limits,
            )
            # Discover and freeze candidate pool
            disc = DiscoveryOrchestrator(db_manager=self.db_manager, settings=self.settings)
            summary = disc.discover(
                live=is_live,
                use_fixtures=not is_live,
                enrich=is_live,
                max_results=calc_pool_size,
                pool_size=calc_pool_size,
            )

            # Build frozen candidate pool
            frozen_entries: list[FrozenCandidateEntry] = []
            for rank_idx, cand in enumerate(summary.shortlist, 1):
                frozen_entries.append(
                    FrozenCandidateEntry(
                        candidate_id=cand.id,
                        rank=rank_idx,
                        discovery_run_id=summary.run_id,
                        score=cand.enriched_score or cand.preliminary_score,
                        canonical_url=str(cand.canonical_url),
                        origin_mode=cand.origin_mode.value
                        if hasattr(cand.origin_mode, "value")
                        else str(cand.origin_mode),
                        eligibility_status="eligible",
                    )
                )

            checkpoint.frozen_pool = frozen_entries
            self._create_batch(checkpoint)

        batch_folder_name = (
            checkpoint.batch_id
            if checkpoint.batch_id.startswith("batch_")
            else f"batch_{checkpoint.batch_id}"
        )
        batch_folder = self.output_dir / batch_folder_name
        batch_folder.mkdir(parents=True, exist_ok=True)

        # Signal handler for atomic Ctrl+C recovery
        def _handle_signal(sig: int, frame: Any) -> None:
            logger.warning("Batch run interrupted by signal %d. Saving atomic checkpoint...", sig)
            checkpoint.terminal_state = BatchTerminalState.INTERRUPTED
            checkpoint.updated_at = _utcnow()
            self._save_checkpoint(checkpoint)
            self._export_summaries(checkpoint, batch_folder)
            sys.exit(130 if sig == signal.SIGINT else 1)

        old_sigint = signal.signal(signal.SIGINT, _handle_signal)
        old_sigterm = signal.signal(signal.SIGTERM, _handle_signal)

        try:
            # Instantiate budget tracker and restore consumed usage
            limits = checkpoint.budget_limits
            campaign_svc = None
            if effective_campaign_id:
                from app.storage.campaign import CampaignLedgerService

                campaign_svc = CampaignLedgerService(self.db_manager)
                camp_limits = {}
                if limits and limits.max_openai_calls is not None:
                    camp_limits["max_openai_calls"] = limits.max_openai_calls
                if limits and limits.max_tavily_calls is not None:
                    camp_limits["max_tavily_calls"] = limits.max_tavily_calls
                if limits and limits.max_youtube_units is not None:
                    camp_limits["max_youtube_units"] = limits.max_youtube_units
                campaign_svc.get_or_create_campaign(
                    effective_campaign_id, limits=camp_limits or None
                )
                campaign_svc.register_run(
                    effective_campaign_id,
                    run_id=checkpoint.batch_id,
                    batch_id=checkpoint.batch_id,
                )

            tracker = BatchBudgetTracker(
                max_openai_calls=limits.max_openai_calls if limits else None,
                max_tavily_calls=limits.max_tavily_calls if limits else None,
                max_youtube_units=limits.max_youtube_units if limits else None,
                campaign_service=campaign_svc,
                campaign_id=effective_campaign_id,
            )
            tracker.restore_usage(checkpoint.usage_summary)

            # LLM Gateway resolution with injected budget tracker
            if checkpoint.is_live:
                if not self.settings.OPENAI_API_KEY:
                    raise BatchConfigurationError(
                        "Live mode requested (--live) but OPENAI_API_KEY is not configured."
                    )
                llm_gateway = OpenAITextGateway(settings=self.settings, budget_tracker=tracker)
            else:
                llm_gateway = FixtureLLMProvider(settings=self.settings, budget_tracker=tracker)

            # 3. Main Sequential Execution Loop
            for entry in checkpoint.frozen_pool:
                # Live-mode rejects non-LIVE candidates before candidate-specific metered dispatch
                if checkpoint.is_live and entry.origin_mode != "live":
                    checkpoint.rejected_records.append(
                        RejectionRecord(
                            candidate_id=entry.candidate_id,
                            stage="origin_mode_preflight",
                            error_code="ERR_FIXTURE_IN_LIVE_MODE",
                            reason=f"Live-mode batch rejects non-LIVE origin candidate '{entry.candidate_id}' (origin: '{entry.origin_mode}').",
                        )
                    )
                    self._save_checkpoint(checkpoint)
                    continue

                # Target completion check
                total_accepted = len(checkpoint.accepted_project_ids) + (
                    len(checkpoint.degraded_project_ids) if checkpoint.allow_degraded else 0
                )
                if total_accepted >= checkpoint.target:
                    checkpoint.terminal_state = BatchTerminalState.TARGET_REACHED
                    break

                # Attempt limit check (counts distinct candidates)
                if len(checkpoint.attempted_candidate_ids) >= checkpoint.max_attempts:
                    checkpoint.terminal_state = BatchTerminalState.MAX_ATTEMPTS_REACHED
                    break

                # Skip candidate if already attempted in checkpoint
                if entry.candidate_id in checkpoint.attempted_candidate_ids:
                    continue

                # Idempotent crash-gap check: verify if candidate was already accepted in database or cleanly exported on disk
                with self.db_manager.session() as session:
                    repo = BatchRepository(session)
                    if repo.is_candidate_accepted(checkpoint.batch_id, entry.candidate_id):
                        if entry.candidate_id not in checkpoint.attempted_candidate_ids:
                            checkpoint.attempted_candidate_ids.append(entry.candidate_id)
                        continue

                existing_packages = list(batch_folder.glob(f"proj_{entry.candidate_id}_*"))
                if existing_packages:
                    candidate_recovered = False
                    for exp_pkg in existing_packages:
                        if exp_pkg.is_dir() and (exp_pkg / "manifest.json").exists():
                            is_val, _, _ = validate_exported_package(exp_pkg, return_layers=True)
                            if is_val:
                                proj_id = exp_pkg.name
                                if proj_id not in checkpoint.accepted_project_ids:
                                    checkpoint.accepted_project_ids.append(proj_id)
                                if entry.candidate_id not in checkpoint.attempted_candidate_ids:
                                    checkpoint.attempted_candidate_ids.append(entry.candidate_id)
                                try:
                                    self._record_candidate_acceptance(
                                        checkpoint.batch_id, entry.candidate_id, proj_id
                                    )
                                except Exception:
                                    pass
                                self._save_checkpoint(checkpoint)
                                candidate_recovered = True
                                break
                    if candidate_recovered:
                        continue

                # Pre-call Budget Verification (Requirement 7)
                if self._is_budget_exhausted(checkpoint):
                    checkpoint.terminal_state = BatchTerminalState.BUDGET_EXHAUSTED
                    logger.warning("Batch terminated: pre-call budget ceiling exceeded.")
                    break

                # Mark candidate as attempted and save checkpoint
                checkpoint.attempted_candidate_ids.append(entry.candidate_id)
                checkpoint.updated_at = _utcnow()
                self._save_checkpoint(checkpoint)

                # Fetch Candidate from DB
                cand_model = None
                with self.db_manager.session() as session:
                    cand_repo = CandidateRepository(session)
                    cand_model = cand_repo.get_by_id(entry.candidate_id)
                    if cand_model:
                        candidate_obj = cand_repo.to_domain(cand_model)
                    else:
                        candidate_obj = None

                if not candidate_obj:
                    checkpoint.rejected_records.append(
                        RejectionRecord(
                            candidate_id=entry.candidate_id,
                            stage="discovery",
                            error_code="ERR_CANDIDATE_NOT_FOUND",
                            reason=f"Candidate '{entry.candidate_id}' not found in database.",
                        )
                    )
                    self._save_checkpoint(checkpoint)
                    continue

                if candidate_obj.is_quarantined:
                    checkpoint.rejected_records.append(
                        RejectionRecord(
                            candidate_id=entry.candidate_id,
                            stage="quarantine",
                            error_code="ERR_CANDIDATE_QUARANTINED",
                            reason=f"Candidate '{entry.candidate_id}' is quarantined: {candidate_obj.quarantine_reason}.",
                        )
                    )
                    self._save_checkpoint(checkpoint)
                    continue

                if checkpoint.is_live and candidate_obj.origin_mode != OriginMode.LIVE:
                    checkpoint.rejected_records.append(
                        RejectionRecord(
                            candidate_id=entry.candidate_id,
                            stage="origin_mode",
                            error_code="ERR_FIXTURE_IN_LIVE_MODE",
                            reason=f"Candidate '{entry.candidate_id}' has origin mode '{candidate_obj.origin_mode.value}'. Live mode strictly requires OriginMode.LIVE.",
                        )
                    )
                    self._save_checkpoint(checkpoint)
                    continue

                # Run Single Candidate Workflow
                project_id = f"proj_{entry.candidate_id}_{_utcnow().strftime('%Y%m%d_%H%M%S')}"

                from app.research.retrieval import OfflineFetcher, SafeSourceFetcher
                from app.research.service import ResearchService

                fetcher = (
                    SafeSourceFetcher(settings=self.settings)
                    if checkpoint.is_live
                    else OfflineFetcher()
                )
                research_svc = ResearchService(
                    fetcher=fetcher,
                    llm_gateway=llm_gateway,
                    db_manager=self.db_manager,
                    settings=self.settings,
                )

                ctx = WorkflowContext(
                    run_id=f"run_{project_id}",
                    project_id=project_id,
                    llm_gateway=llm_gateway,
                    db_manager=self.db_manager,
                    research_service=research_svc,
                    output_directory=batch_folder,
                    is_fixture_demo=not checkpoint.is_live,
                )

                if checkpoint.engine == "langgraph":
                    from app.workflow.graph_orchestrator import LangGraphOrchestrator

                    orchestrator = LangGraphOrchestrator(
                        context=ctx, routing_mode=checkpoint.routing_mode
                    )
                else:
                    orchestrator = WorkflowOrchestrator(context=ctx)

                try:
                    wf_result = orchestrator.execute(candidate_obj)
                except BatchBudgetExhaustedError as exc:
                    logger.warning(
                        "Pre-call budget limit reached during candidate %s execution: %s",
                        entry.candidate_id,
                        exc,
                    )
                    checkpoint.usage_summary = tracker.get_usage_summary()
                    checkpoint.terminal_state = BatchTerminalState.BUDGET_EXHAUSTED
                    checkpoint.rejected_records.append(
                        RejectionRecord(
                            candidate_id=entry.candidate_id,
                            stage="budget_enforcement",
                            error_code="ERR_BUDGET_EXHAUSTED",
                            reason=str(exc),
                        )
                    )
                    checkpoint.updated_at = _utcnow()
                    self._save_checkpoint(checkpoint)
                    break
                except Exception as exc:
                    category, err_code, reason = classify_stage_error(exc)
                    checkpoint.rejected_records.append(
                        RejectionRecord(
                            candidate_id=entry.candidate_id,
                            stage="workflow_execution",
                            error_code=err_code,
                            reason=f"Workflow execution exception: {reason}",
                        )
                    )
                    checkpoint.usage_summary = tracker.get_usage_summary()
                    self._save_checkpoint(checkpoint)
                    continue

                checkpoint.usage_summary = tracker.get_usage_summary()

                package_path = batch_folder / project_id
                if wf_result.status != WorkflowStatus.READY_FOR_REVIEW:
                    checkpoint.rejected_records.append(
                        RejectionRecord(
                            candidate_id=entry.candidate_id,
                            stage=wf_result.status.value,
                            error_code=f"ERR_WORKFLOW_{wf_result.status.value.upper()}",
                            reason=wf_result.failure_reason
                            or f"Workflow ended with status {wf_result.status.value}",
                        )
                    )
                    self._save_checkpoint(checkpoint)
                    continue

                # Package Validation & Acceptance Evaluation
                is_valid, issues, layers = validate_exported_package(
                    package_path, return_layers=True
                )
                is_degraded = layers.get("editorial_assessment", {}).get(
                    "status"
                ) == "DEGRADED" or any(
                    getattr(i, "severity", "") == "warning" for i in wf_result.validation_issues
                )

                if not is_valid:
                    checkpoint.rejected_records.append(
                        RejectionRecord(
                            candidate_id=entry.candidate_id,
                            stage="package_validation",
                            error_code="ERR_PACKAGE_INVALID",
                            reason=f"Package validation failed: {[i.get('message') if isinstance(i, dict) else str(i) for i in issues]}",
                        )
                    )
                    self._save_checkpoint(checkpoint)
                    continue

                # Check Degraded Policy
                if is_degraded and not checkpoint.allow_degraded:
                    checkpoint.rejected_records.append(
                        RejectionRecord(
                            candidate_id=entry.candidate_id,
                            stage="editorial_assessment",
                            error_code="ERR_DEGRADED_REJECTED",
                            reason="Package status is DEGRADED_READY_FOR_REVIEW and --allow-degraded was not specified.",
                        )
                    )
                    self._save_checkpoint(checkpoint)
                    continue

                # Database Acceptance & Uniqueness Enforcement (Requirement 8)
                try:
                    self._record_candidate_acceptance(
                        checkpoint.batch_id, entry.candidate_id, project_id
                    )
                except Exception as exc:
                    logger.warning(
                        "Candidate '%s' already accepted in database for batch '%s': %s",
                        entry.candidate_id,
                        checkpoint.batch_id,
                        exc,
                    )
                    checkpoint.rejected_records.append(
                        RejectionRecord(
                            candidate_id=entry.candidate_id,
                            stage="database_acceptance",
                            error_code="ERR_DUPLICATE_BATCH_ACCEPTANCE",
                            reason=f"Database uniqueness constraint prevented re-accepting candidate: {exc}",
                        )
                    )
                    self._save_checkpoint(checkpoint)
                    continue

                # Record Acceptance
                if is_degraded:
                    checkpoint.degraded_project_ids.append(project_id)
                else:
                    checkpoint.accepted_project_ids.append(project_id)

                checkpoint.updated_at = _utcnow()
                self._save_checkpoint(checkpoint)

            # Loop End Terminal State Check
            if not checkpoint.terminal_state:
                total_accepted = len(checkpoint.accepted_project_ids) + (
                    len(checkpoint.degraded_project_ids) if checkpoint.allow_degraded else 0
                )
                if total_accepted >= checkpoint.target:
                    checkpoint.terminal_state = BatchTerminalState.TARGET_REACHED
                elif len(checkpoint.attempted_candidate_ids) >= checkpoint.max_attempts:
                    checkpoint.terminal_state = BatchTerminalState.MAX_ATTEMPTS_REACHED
                else:
                    checkpoint.terminal_state = BatchTerminalState.CANDIDATE_POOL_EXHAUSTED

            self._save_checkpoint(checkpoint)
            summary = self._export_summaries(checkpoint, batch_folder)

            if checkpoint.terminal_state == BatchTerminalState.TARGET_REACHED:
                exit_code = 0
            elif checkpoint.terminal_state == BatchTerminalState.INTERRUPTED:
                exit_code = 130
            else:
                exit_code = 1
            return summary, exit_code

        finally:
            signal.signal(signal.SIGINT, old_sigint)
            signal.signal(signal.SIGTERM, old_sigterm)

    def _is_budget_exhausted(self, checkpoint: BatchCheckpoint) -> bool:
        """Verify whether pre-call budget limits have been exceeded."""
        limits = checkpoint.budget_limits
        if not limits:
            return False

        usage = checkpoint.usage_summary
        openai_calls = usage.get("openai_calls", 0)
        tavily_calls = usage.get("tavily_calls", 0)
        yt_units = usage.get("youtube_units", 0)

        if limits.max_openai_calls is not None and openai_calls >= limits.max_openai_calls:
            return True
        if limits.max_tavily_calls is not None and tavily_calls >= limits.max_tavily_calls:
            return True
        if limits.max_youtube_units is not None and yt_units >= limits.max_youtube_units:
            return True

        return False

    def _export_summaries(self, checkpoint: BatchCheckpoint, batch_folder: Path) -> BatchSummary:
        """Export batch_summary.json and batch_summary.md atomically."""
        accepted_proj_info = [
            {"project_id": pid, "status": "MACHINE_VALID_READY_FOR_REVIEW"}
            for pid in checkpoint.accepted_project_ids
        ]
        degraded_proj_info = [
            {"project_id": pid, "status": "DEGRADED_READY_FOR_REVIEW"}
            for pid in checkpoint.degraded_project_ids
        ]
        rejected_info = [
            r.model_dump(mode="json") if hasattr(r, "model_dump") else r
            for r in checkpoint.rejected_records
        ]

        tot_accepted = len(checkpoint.accepted_project_ids) + (
            len(checkpoint.degraded_project_ids) if checkpoint.allow_degraded else 0
        )
        target_reached = tot_accepted >= checkpoint.target

        # Derive self-describing fields
        rejected_cand_ids = list(dict.fromkeys(r.candidate_id for r in checkpoint.rejected_records))
        all_accepted_pids = list(checkpoint.accepted_project_ids) + list(
            checkpoint.degraded_project_ids
        )
        accepted_pkg_paths = [str(batch_folder / pid) for pid in all_accepted_pids]

        # Determine stop state reason from terminal_state
        _stop_reason_map = {
            "TARGET_REACHED": "Target count of accepted candidates reached.",
            "CANDIDATE_POOL_EXHAUSTED": "All frozen pool candidates attempted; target not met.",
            "MAX_ATTEMPTS_REACHED": "Maximum attempt limit reached before target met.",
            "BUDGET_EXHAUSTED": "Provider budget ceiling exhausted before target met.",
            "INTERRUPTED": "Batch was interrupted (SIGINT/SIGTERM); checkpoint saved.",
            "FAILED_CONFIGURATION": "Batch terminated due to invalid configuration.",
        }
        ts_val = (
            checkpoint.terminal_state.value
            if hasattr(checkpoint.terminal_state, "value")
            else str(checkpoint.terminal_state)
        )
        stop_state_reason = _stop_reason_map.get(ts_val)

        summary = BatchSummary(
            batch_id=checkpoint.batch_id,
            target=checkpoint.target,
            fully_valid_count=len(checkpoint.accepted_project_ids),
            degraded_accepted_count=len(checkpoint.degraded_project_ids),
            attempted_distinct_candidates_count=len(checkpoint.attempted_candidate_ids),
            provider_retry_count=sum(checkpoint.provider_retries.values()),
            engine=checkpoint.engine,
            routing_mode=checkpoint.routing_mode,
            campaign_id=checkpoint.campaign_id,
            accepted_projects=accepted_proj_info,
            degraded_accepted_projects=degraded_proj_info,
            rejected_candidates=rejected_info,
            remaining_candidates_count=max(
                0, len(checkpoint.frozen_pool) - len(checkpoint.attempted_candidate_ids)
            ),
            usage_summary=checkpoint.usage_summary,
            terminal_state=ts_val,
            target_reached=target_reached,
            requires_human_review=True,
            production_approved="NO",
            # M11 self-describing fields
            frozen_pool_size=len(checkpoint.frozen_pool),
            attempted_candidate_ids=list(checkpoint.attempted_candidate_ids),
            rejected_candidate_ids=rejected_cand_ids,
            accepted_package_paths=accepted_pkg_paths,
            stop_state_reason=stop_state_reason,
        )

        # Atomic file writing
        json_path = batch_folder / "batch_summary.json"
        tmp_json = batch_folder / "batch_summary.json.tmp"
        with open(tmp_json, "w", encoding="utf-8") as f:
            f.write(summary.model_dump_json(indent=2))
        tmp_json.replace(json_path)

        md_path = batch_folder / "batch_summary.md"
        tmp_md = batch_folder / "batch_summary.md.tmp"
        md_content = self._render_summary_markdown(summary)
        with open(tmp_md, "w", encoding="utf-8") as f:
            f.write(md_content)
        tmp_md.replace(md_path)

        return summary

    def _render_summary_markdown(self, summary: BatchSummary) -> str:
        lines = [
            f"# Batch Generation Summary — {summary.batch_id}",
            "",
            f"- **Requested Target**: {summary.target}",
            f"- **Fully Valid Accepted Packages**: {summary.fully_valid_count}",
            f"- **Degraded Accepted Packages**: {summary.degraded_accepted_count}",
            f"- **Target Reached**: {'YES' if summary.target_reached else 'NO'}",
            f"- **Terminal State**: `{summary.terminal_state}`",
            f"- **Requires Human Review**: `{summary.requires_human_review}`",
            f"- **Production Approved**: `{summary.production_approved}`",
            f"- **Distinct Candidate Attempts**: {summary.attempted_distinct_candidates_count}",
            f"- **Provider Retries**: {summary.provider_retry_count}",
            f"- **Remaining Pool Candidates**: {summary.remaining_candidates_count}",
            "",
            "## Accepted Packages",
            "",
        ]
        if summary.accepted_projects:
            for p in summary.accepted_projects:
                lines.append(f"- **{p['project_id']}** — Status: `{p['status']}`")
        else:
            lines.append("*(No fully valid packages generated)*")

        if summary.degraded_accepted_projects:
            lines.extend(["", "## Degraded Accepted Packages", ""])
            for p in summary.degraded_accepted_projects:
                lines.append(f"- **{p['project_id']}** — Status: `{p['status']}`")

        lines.extend(["", "## Rejected Candidates", ""])
        if summary.rejected_candidates:
            for r in summary.rejected_candidates:
                cid = r.get("candidate_id", "N/A")
                stage = r.get("stage", "N/A")
                code = r.get("error_code", "N/A")
                reason = r.get("reason", "N/A")
                lines.append(f"- Candidate `{cid}` | Stage: `{stage}` | Error: `{code}` — {reason}")
        else:
            lines.append("*(No candidates rejected)*")

        lines.extend(
            [
                "",
                "## Usage Summary",
                "",
                "```json",
                json.dumps(summary.usage_summary, indent=2),
                "```",
                "",
            ]
        )
        return "\n".join(lines)
