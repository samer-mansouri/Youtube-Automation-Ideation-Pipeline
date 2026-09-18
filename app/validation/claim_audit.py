"""Source-grounded semantic claim audit using EXTRACTION_MODEL (gpt-4o-mini).

Evaluates the chosen script and hook against research claims and source context:
1. Novel unsupported assertions not grounded in evidence.
2. Dropped scientific uncertainties and qualifications.
3. Distorted units, measurements, or numerical values.
4. Promises from the opening hook not delivered in narration.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

from app.config import Settings, get_settings
from app.models.diagnostics import ValidationIssue, ValidationSeverity
from app.models.drafts import ScriptClaimAuditDraft
from app.models.hook import HookCandidate
from app.models.research import ResearchPacket
from app.models.script import ScriptVariant
from app.providers.llm import (
    FixtureLLMProvider,
    LLMGatewayInterface,
    TaskRole,
)
from app.storage.budget import BudgetExceededError, BudgetService
from app.storage.cache import CacheService

logger = logging.getLogger(__name__)

CLAIM_AUDIT_SYSTEM_PROMPT = """You are an exacting scientific auditor fact-checking a YouTube Shorts script against authoritative research.

Your task is to identify any factual deviations, exaggerated claims, distorted numbers, or dropped uncertainties.

CRITICAL CHECKS:
1. Unsupported Assertions: Did the script introduce novel scientific claims not backed by the provided research packet?
2. Dropped Uncertainty: Were stated caveats, starspot contamination warnings, laboratory prototype qualifiers, or statistical limits erased to sound more dramatic?
3. Distorted Numbers/Units: Were temperatures, distances, years, or physical constants altered or distorted (e.g. converting Celsius to Fahrenheit without conversion, inflating light years)?
4. Unfulfilled Payoff: Did the script fail to deliver the revelation promised by the opening hook?

Return a structured audit assessment. If any critical check fails, set passed = false and enumerate specific findings.
"""


@dataclass
class ClaimAuditContext:
    """Execution context and dependency container for semantic claim audits."""

    run_id: str = "default_run"
    llm_gateway: LLMGatewayInterface | None = None
    budget_service: BudgetService | None = None
    cache_service: CacheService | None = None
    settings: Settings = field(default_factory=get_settings)


def audit_script_claims(
    script: ScriptVariant,
    hook: HookCandidate,
    research_packet: ResearchPacket,
    context: ClaimAuditContext | None = None,
) -> tuple[bool, list[ValidationIssue], ScriptClaimAuditDraft]:
    """Audit the script and hook against research claims using TaskRole.EXTRACTION.

    Returns:
        (passed, validation_issues, raw_audit_draft)
    """
    ctx = context or ClaimAuditContext()
    llm_gateway = ctx.llm_gateway or FixtureLLMProvider(
        budget_service=ctx.budget_service,
        cache_service=ctx.cache_service,
    )

    claims_summary = "\n".join(
        f"- [{c.claim_id}] {c.claim_text}"
        + (f" (Status: {c.status})" if hasattr(c, "status") else "")
        + (f" (Caveat: {c.qualification})" if getattr(c, "qualification", None) else "")
        for c in research_packet.claim_ledger
    )
    uncertainties_summary = (
        "\n".join(f"- {u}" for u in research_packet.uncertainties) or "- None stated"
    )

    user_prompt = (
        f"Verified Research Claims:\n{claims_summary}\n\n"
        f"Mandatory Scientific Uncertainties & Caveats:\n{uncertainties_summary}\n\n"
        f'Opening Hook:\n"{hook.text}"\n'
        f"Promised Payoff: {hook.promised_payoff}\n\n"
        f'Script Spoken Narration:\n"{script.full_script_continuous}"\n\n'
        f"Beats Detail:\n"
    )
    for b in script.beats:
        user_prompt += f'- [{b.beat_id} - {b.narrative_role}] (Claims: {b.claim_references}): "{b.exact_narration}"\n'

    try:
        response: ScriptClaimAuditDraft = llm_gateway.generate_structured(
            task_role=TaskRole.EXTRACTION,
            response_model=ScriptClaimAuditDraft,
            system_prompt=CLAIM_AUDIT_SYSTEM_PROMPT,
            user_prompt=user_prompt,
            run_id=ctx.run_id,
            prompt_version="1.0",
            schema_version="1.0",
            temperature=0.1,
        )
    except BudgetExceededError:
        logger.warning("Budget exceeded during claim audit; failing audit pass.")
        raise
    except Exception as e:
        logger.warning("Claim audit LLM call failed: %s; generating fallback issue.", e)
        fallback_issue = ValidationIssue(
            code="ERR_CLAIM_AUDIT_ERROR",
            field_path="evidence",
            severity=ValidationSeverity.ERROR,
            message=f"Semantic claim audit could not be completed: {e}",
            repair_hint="Review script manually against research claims.",
        )
        return (
            False,
            [fallback_issue],
            ScriptClaimAuditDraft(
                unsupported_claims_detected=True,
                dropped_uncertainty=False,
                distorted_numbers_or_units=False,
                unfulfilled_payoff=False,
                passed=False,
                audit_findings=[str(e)],
                audit_notes="Audit call failed or timed out.",
            ),
        )

    issues: list[ValidationIssue] = []

    if response.unsupported_claims_detected:
        issues.append(
            ValidationIssue(
                code="ERR_UNSUPPORTED_ASSERTION",
                field_path="narration",
                severity=ValidationSeverity.ERROR,
                message="Novel scientific assertions unsupported by research evidence were detected.",
                repair_hint="Ground all script claims in the verified research packet.",
            )
        )

    if response.dropped_uncertainty:
        issues.append(
            ValidationIssue(
                code="ERR_DROPPED_UNCERTAINTY",
                field_path="narration",
                severity=ValidationSeverity.ERROR,
                message="Mandatory scientific caveats or uncertainty qualifications were dropped.",
                repair_hint="Reinstate the scientific qualification or uncertainty in narration.",
            )
        )

    if response.distorted_numbers_or_units:
        issues.append(
            ValidationIssue(
                code="ERR_DISTORTED_NUMBERS",
                field_path="narration",
                severity=ValidationSeverity.ERROR,
                message="Measurements, numbers, or physical units were distorted in narration.",
                repair_hint="Check exact numbers and units against the source research.",
            )
        )

    if response.unfulfilled_payoff:
        issues.append(
            ValidationIssue(
                code="ERR_UNFULFILLED_PAYOFF",
                field_path="narration",
                severity=ValidationSeverity.ERROR,
                message="The script failed to deliver on the explanation promised by the opening hook.",
                repair_hint="Ensure the narrative payoff directly resolves the hook's curiosity gap.",
            )
        )

    for finding in response.audit_findings:
        issues.append(
            ValidationIssue(
                code="ERR_FACTUAL_AUDIT_FINDING",
                field_path="narration",
                severity=ValidationSeverity.ERROR,
                message=finding,
                repair_hint=response.audit_notes,
            )
        )

    passed = response.passed and len(issues) == 0
    return passed, issues, response
