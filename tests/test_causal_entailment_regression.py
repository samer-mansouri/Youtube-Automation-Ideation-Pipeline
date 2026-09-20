"""Automated regression for causal entailment claim rejection."""

from __future__ import annotations

from app.models.hook import HookCandidate
from app.models.research import ClaimEvidence, EvidenceReference, EvidenceStatus, ResearchPacket
from app.models.script import NarrativeRole, ScriptBeat, ScriptVariant
from app.providers.llm import FixtureLLMProvider
from app.validation.claim_audit import ClaimAuditContext, audit_script_claims


def test_unsupported_causal_claim_entailment_rejection():
    """Verify that claiming gas retention when evidence indicates escaping material triggers ERR_UNSUPPORTED_CAUSAL_CLAIM."""
    claim = ClaimEvidence(
        claim_id="claim_retention_mismatch",
        claim_text="The thick atmosphere helps explain the planet's ability to retain gas.",
        evidence_references=[
            EvidenceReference(
                source_document_id="src_1",
                exact_excerpt="Some material is likely escaping into space, but perhaps not as quickly as expected.",
                locator="Paragraph 4",
            )
        ],
        status=EvidenceStatus.SUPPORTED,
    )
    packet = ResearchPacket(
        candidate_id="cand_toi561b",
        central_claim=claim,
        claim_ledger=[claim],
        decision="proceed",
    )
    hook = HookCandidate(
        id="h1",
        text="The thick atmosphere helps explain the planet's ability to retain gas.",
        archetype="hostile_environment",
        curiosity_gap="Gas retention mechanism",
        promised_payoff="Explains gas retention",
        opening_visual_concept="Planet in space",
        claim_references=["claim_retention_mismatch"],
    )
    beat = ScriptBeat(
        beat_id="beat_1",
        narrative_role=NarrativeRole.HOOK,
        exact_narration="The thick atmosphere helps explain the planet's ability to retain gas.",
        claim_references=["claim_retention_mismatch"],
        script_version_id="variant_1_v1",
    )
    script = ScriptVariant.from_beats(
        variant_id="variant_1",
        narrative_angle="Atmospheric Resilience",
        selected_hook_id="h1",
        beats=[beat],
        script_version_id="variant_1_v1",
    )

    ctx = ClaimAuditContext(llm_gateway=FixtureLLMProvider())
    passed, issues, draft = audit_script_claims(script, hook, packet, context=ctx)

    assert not passed
    assert any(i.code == "ERR_UNSUPPORTED_CAUSAL_CLAIM" for i in issues)
    matching_issue = next(i for i in issues if i.code == "ERR_UNSUPPORTED_CAUSAL_CLAIM")
    assert "escaping into space" in matching_issue.message
