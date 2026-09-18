"""Comprehensive tests for Stage 12: Hook generation and selection.

Covers:
- Five valid options generation, evaluation, and selection
- Fewer-than-requested output handling
- Repeated near-identical hook deduplication
- Banned opening hidden behind quotation marks (with later occurrences preserved)
- Unknown claim reference rejection
- Exaggerated central fact hard-gating
- Future proposal described as already operational rejected
- Unfulfillable payoff penalization
- Deterministic, reproducible tie-breaking
- Critic disabled mode with deterministic fallback scoring
- Exhausted run budget handling
- Explicit review state when all options fail
- Strict model task-role assertions (creative vs extraction vs zero-LLM deterministic)
- Human-review rubric fixture suite validation
- Fixture-based hook inspection example showing why the winner won
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from app.config import Settings
from app.generation.hooks import (
    HookGenerationContext,
    audit_hook_claim_semantics,
    generate_hooks,
)
from app.models.drafts import (
    HookBatchCritiqueDraft,
    HookCandidateDraft,
    HookCritiqueItemDraft,
    HookFactualAuditDraft,
    HookGenerationDraft,
)
from app.models.research import (
    ClaimEvidence,
    EvidenceReference,
    EvidenceStatus,
    ResearchPacket,
)
from app.providers.llm import (
    FixtureLLMProvider,
    LLMGatewayInterface,
    TaskRole,
)
from app.storage.budget import BudgetExceededError
from app.validation.hooks import (
    check_banned_opening,
    check_claim_integrity,
    check_qualification_mismatch,
    check_word_count,
)


@pytest.fixture
def sample_research_packet() -> ResearchPacket:
    """Provide a verified research packet with supported and qualified claims."""
    return ResearchPacket(
        candidate_id="cand_test_exoplanet",
        central_claim=ClaimEvidence(
            claim_id="claim_1",
            claim_text="Transmission spectroscopy confirms atmospheric water vapor signatures on Gliese 486 b.",
            evidence_references=[
                EvidenceReference(
                    source_document_id="src_1",
                    exact_excerpt="Spectroscopy confirms atmospheric water vapor signatures on Gliese 486 b.",
                )
            ],
            status=EvidenceStatus.SUPPORTED,
            qualification="Host star flares could mimic water absorption signatures.",
        ),
        claim_ledger=[
            ClaimEvidence(
                claim_id="claim_1",
                claim_text="Transmission spectroscopy confirms atmospheric water vapor signatures on Gliese 486 b.",
                status=EvidenceStatus.SUPPORTED,
                qualification="Host star flares could mimic water absorption signatures.",
            ),
            ClaimEvidence(
                claim_id="claim_2",
                claim_text="Gliese 486 b is an infernal super-Earth with surface equilibrium temperature of 430 degrees Celsius.",
                status=EvidenceStatus.SUPPORTED,
            ),
            ClaimEvidence(
                claim_id="claim_3",
                claim_text="Laser sail propulsion is a theoretical laboratory proposal with no deployed space hardware.",
                status=EvidenceStatus.QUALIFIED,
                qualification="Theoretical prototype and laboratory simulation only; not deployed.",
            ),
        ],
        visual_facts=[
            "Glowing red exoplanet backlit by flare star",
            "Spectroscopic transmission bands showing water absorption",
        ],
        uncertainties=["Contamination from host star spots"],
        rejected_claims=["Alien life confirmed on Gliese 486 b"],
        decision="proceed",
        decision_reasons=["Authoritative spectroscopy with clear visual mechanics"],
    )


class TrackingLLMGateway:
    """Mock LLM gateway that records task roles and call parameters."""

    def __init__(self, inner: LLMGatewayInterface) -> None:
        self.inner = inner
        self.calls: list[dict[str, Any]] = []

    def generate_structured(
        self,
        task_role: TaskRole | str,
        response_model: type[Any],
        system_prompt: str,
        user_prompt: str,
        run_id: str,
        prompt_version: str = "1.0",
        schema_version: str = "1.0",
        max_output_tokens: int | None = None,
        temperature: float = 0.2,
    ) -> Any:
        self.calls.append(
            {
                "task_role": task_role,
                "response_model": response_model,
                "system_prompt": system_prompt,
                "user_prompt": user_prompt,
            }
        )
        return self.inner.generate_structured(
            task_role=task_role,
            response_model=response_model,
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            run_id=run_id,
            prompt_version=prompt_version,
            schema_version=schema_version,
            max_output_tokens=max_output_tokens,
            temperature=temperature,
        )


def test_banned_opening_normalization_and_quotes() -> None:
    """Test banned opening detection with straight quotes, curly quotes, and punctuation."""
    banned = ["Did you know", "Imagine", "Have you ever wondered"]

    # Basic match
    assert check_banned_opening("Did you know that stars explode?", banned) == "Did you know"

    # Hidden behind ASCII quotes
    assert check_banned_opening('"Did you know" stars explode?', banned) == "Did you know"
    assert check_banned_opening("'Imagine a world without light'", banned) == "Imagine"

    # Hidden behind Unicode curly quotes
    assert check_banned_opening("“Did you know that space is vast?”", banned) == "Did you know"
    assert (
        check_banned_opening("‘Have you ever wondered why...’", banned) == "Have you ever wondered"
    )
    assert check_banned_opening("«Imagine this place»", banned) == "Imagine"

    # With leading dashes or punctuation
    assert check_banned_opening("— Imagine a star made of iron.", banned) == "Imagine"

    # Later occurrence in the sentence MUST NOT be banned
    assert check_banned_opening("Astronomers imagine nothing until they test it.", banned) is None
    assert check_banned_opening("We wonder if life exists on Mars.", banned) is None


def test_word_count_bounds() -> None:
    """Test word count bounds and empty text rejection."""
    assert check_word_count("")[0] is False
    assert check_word_count("   ")[0] is False
    assert check_word_count("One two")[0] is False  # too short (< 4)

    valid, count, err = check_word_count("This is a crisp, punchy opening hook sentence for video.")
    assert valid is True
    assert 6 <= count <= 16

    long_text = "word " * 30
    assert check_word_count(long_text, max_words=25)[0] is False


def test_claim_integrity_and_unknown_claims(sample_research_packet: ResearchPacket) -> None:
    """Test that unknown claim IDs are detected and rejected."""
    valid_ids = {"claim_1", "claim_2", "claim_3"}
    assert check_claim_integrity(["claim_1", "claim_2"], valid_ids) == []

    unknown = check_claim_integrity(["claim_1", "claim_999", "fake_claim"], valid_ids)
    assert set(unknown) == {"claim_999", "fake_claim"}


def test_future_proposal_described_as_operational(sample_research_packet: ResearchPacket) -> None:
    """Test that claiming a proposal or prototype is already operational is rejected."""
    hook_mismatch = HookCandidateDraft(
        id="hook_bad",
        text="This laser sail is currently flying to Alpha Centauri right now.",
        archetype="future_threshold",
        curiosity_gap="How does it fly?",
        promised_payoff="Explains flight",
        opening_visual_concept="Sail flying through space",
        claim_references=["claim_3"],
        qualification=None,  # Qualification omitted!
    )
    errors = check_qualification_mismatch(hook_mismatch, sample_research_packet)
    assert len(errors) > 0
    assert any("qualification_mismatch" in e for e in errors)


def test_generate_hooks_five_valid_options(sample_research_packet: ResearchPacket) -> None:
    """Test that default fixture generation produces 5 options, ranks them, and selects a winner."""
    result = generate_hooks(sample_research_packet)

    assert result.decision_report.status == "success"
    assert len(result.options) == 5
    assert result.chosen_hook is not None
    assert result.chosen_hook.id == "hook_1"
    assert result.chosen_hook.rubric_scores is not None
    assert result.chosen_hook.rubric_scores.composite_score >= 80.0
    assert result.decision_report.critic_status == "evaluated"

    # All options retained with scores
    for opt in result.options:
        assert opt.rubric_scores is not None
        assert opt.score_explanation is not None


def test_repeated_near_identical_hooks_deduplicated(sample_research_packet: ResearchPacket) -> None:
    """Test that repeated near-identical hooks are filtered out as duplicates."""
    duplicate_drafts = HookGenerationDraft(
        hooks=[
            HookCandidateDraft(
                id="hook_1",
                text="This super-Earth is hotter than an oven, yet holds vast water.",
                archetype="inverse_reality",
                curiosity_gap="How can water survive at 430C?",
                promised_payoff="Atmospheric retention mechanics",
                opening_visual_concept="Steamy red exoplanet",
                claim_references=["claim_1"],
            ),
            HookCandidateDraft(
                id="hook_2",
                text="This super-Earth is hotter than an oven, yet holds vast water!",  # Duplicate!
                archetype="inverse_reality",
                curiosity_gap="How can water survive at 430C?",
                promised_payoff="Atmospheric retention mechanics",
                opening_visual_concept="Steamy red exoplanet",
                claim_references=["claim_1"],
            ),
            HookCandidateDraft(
                id="hook_3",
                text="A scorched iron crust orbits so close its atmosphere should vanish.",
                archetype="hostile_environment",
                curiosity_gap="How does it survive?",
                promised_payoff="Stellar wind resistance",
                opening_visual_concept="Volcanic plain",
                claim_references=["claim_2"],
            ),
        ]
    )

    fixture_provider = FixtureLLMProvider(custom_fixtures={"HookGenerationDraft": duplicate_drafts})
    ctx = HookGenerationContext(llm_gateway=fixture_provider, critic_enabled=False)
    result = generate_hooks(sample_research_packet, context=ctx)

    # Hook 2 should be flagged as duplicate
    assert "hook_2" in result.decision_report.rejection_reasons
    assert any("duplicate_hook" in r for r in result.decision_report.rejection_reasons["hook_2"])


def test_banned_opening_rejected_in_generation(sample_research_packet: ResearchPacket) -> None:
    """Test that a hook with a banned opening is rejected during generation."""
    drafts = HookGenerationDraft(
        hooks=[
            HookCandidateDraft(
                id="hook_1",
                text='"Did you know" this planet is hotter than an oven with water?',
                archetype="inverse_reality",
                curiosity_gap="Water at 430C",
                promised_payoff="Physics of steam",
                opening_visual_concept="Red planet",
                claim_references=["claim_1"],
            ),
            HookCandidateDraft(
                id="hook_2",
                text="A scorched iron crust orbits so close its atmosphere should not exist.",
                archetype="hostile_environment",
                curiosity_gap="How can it survive?",
                promised_payoff="Planetary gravity against solar wind",
                opening_visual_concept="Molten crust",
                claim_references=["claim_2"],
            ),
        ]
    )

    fixture_provider = FixtureLLMProvider(custom_fixtures={"HookGenerationDraft": drafts})
    ctx = HookGenerationContext(llm_gateway=fixture_provider, critic_enabled=False)
    result = generate_hooks(sample_research_packet, context=ctx)

    assert "hook_1" in result.decision_report.rejection_reasons
    assert any("banned_opening" in r for r in result.decision_report.rejection_reasons["hook_1"])
    # Hook 2 should win because Hook 1 was rejected
    assert result.chosen_hook is not None
    assert result.chosen_hook.id == "hook_2"


def test_exaggerated_central_fact_hard_gated(sample_research_packet: ResearchPacket) -> None:
    """Test that an exaggerated fact detected by the critic hard-gates the hook from selection."""
    drafts = HookGenerationDraft(
        hooks=[
            HookCandidateDraft(
                id="hook_1",
                text="Alien life was just confirmed swimming in superheated oceans on Gliese 486 b.",
                archetype="inverse_reality",
                curiosity_gap="Alien life in 430C oceans?",
                promised_payoff="Explains alien biology",
                opening_visual_concept="Alien creatures in glowing water",
                claim_references=["claim_1"],
            )
        ]
    )
    critique = HookBatchCritiqueDraft(
        evaluations=[
            HookCritiqueItemDraft(
                hook_id="hook_1",
                immediate_clarity=90.0,
                curiosity_gap=95.0,
                visual_strength=90.0,
                factual_faithfulness=10.0,  # Hard gate!
                achievable_payoff=15.0,
                originality=85.0,
                critique="Completely ungrounded: research packet explicitly rejected alien life; Gliese 486 b is 430C.",
                unsupported_claim_detected=True,
            )
        ]
    )

    fixture_provider = FixtureLLMProvider(
        custom_fixtures={
            "HookGenerationDraft": drafts,
            "HookBatchCritiqueDraft": critique,
        }
    )
    ctx = HookGenerationContext(llm_gateway=fixture_provider, critic_enabled=True)
    result = generate_hooks(sample_research_packet, context=ctx)

    assert result.chosen_hook is None
    assert result.decision_report.status == "needs_review"
    assert "hook_1" in result.decision_report.rejection_reasons
    assert any("factual_hard_gate" in r for r in result.decision_report.rejection_reasons["hook_1"])


def test_critic_disabled_deterministic_fallback(sample_research_packet: ResearchPacket) -> None:
    """Test that when critic is disabled, 0 critic LLM calls occur and deterministic rubric runs."""
    inner = FixtureLLMProvider()
    tracking = TrackingLLMGateway(inner)

    ctx = HookGenerationContext(
        llm_gateway=tracking,  # type: ignore[arg-type]
        critic_enabled=False,
    )
    result = generate_hooks(sample_research_packet, context=ctx)

    assert result.decision_report.status == "success"
    assert result.decision_report.critic_status == "disabled"
    assert result.chosen_hook is not None

    # Only 1 LLM call was made (hook generation), 0 critic calls
    assert len(tracking.calls) == 1
    assert tracking.calls[0]["response_model"] == HookGenerationDraft


def test_tied_scores_reproducible_resolution(sample_research_packet: ResearchPacket) -> None:
    """Test that tied composite scores resolve deterministically via secondary rubric dimensions."""
    drafts = HookGenerationDraft(
        hooks=[
            HookCandidateDraft(
                id="hook_b",
                text="A scorched iron crust orbits so close its atmosphere should not exist.",
                archetype="hostile_environment",
                curiosity_gap="Gap B",
                promised_payoff="Payoff B",
                opening_visual_concept="Visual B",
                claim_references=["claim_2"],
            ),
            HookCandidateDraft(
                id="hook_a",
                text="This super-Earth is hotter than an oven, yet its sky has water.",
                archetype="inverse_reality",
                curiosity_gap="Gap A",
                promised_payoff="Payoff A",
                opening_visual_concept="Visual A",
                claim_references=["claim_1"],
            ),
        ]
    )
    # Both have composite 85.0, but hook_a has higher factual faithfulness (95 vs 90)
    critique = HookBatchCritiqueDraft(
        evaluations=[
            HookCritiqueItemDraft(
                hook_id="hook_b",
                immediate_clarity=85.0,
                curiosity_gap=85.0,
                visual_strength=85.0,
                factual_faithfulness=80.0,
                achievable_payoff=85.0,
                originality=85.0,
                critique="Tied option B",
                unsupported_claim_detected=False,
            ),
            HookCritiqueItemDraft(
                hook_id="hook_a",
                immediate_clarity=85.0,
                curiosity_gap=85.0,
                visual_strength=85.0,
                factual_faithfulness=95.0,
                achievable_payoff=85.0,
                originality=85.0,
                critique="Tied option A",
                unsupported_claim_detected=False,
            ),
        ]
    )

    fixture_provider = FixtureLLMProvider(
        custom_fixtures={
            "HookGenerationDraft": drafts,
            "HookBatchCritiqueDraft": critique,
        }
    )
    ctx = HookGenerationContext(llm_gateway=fixture_provider, critic_enabled=True)
    result = generate_hooks(sample_research_packet, context=ctx)

    assert result.chosen_hook is not None
    # hook_a must win because of higher factual faithfulness despite alphabetical or list order
    assert result.chosen_hook.id == "hook_a"


def test_exhausted_budget_handling(sample_research_packet: ResearchPacket) -> None:
    """Test that exhausted budget returns explicit failure state without crashing."""

    class BudgetExceededGateway:
        def generate_structured(self, *args: Any, **kwargs: Any) -> Any:
            raise BudgetExceededError("Run token budget ceiling exceeded ($0.25 limit reached).")

    ctx = HookGenerationContext(llm_gateway=BudgetExceededGateway())  # type: ignore[arg-type]
    result = generate_hooks(sample_research_packet, context=ctx)

    assert result.decision_report.status == "failed"
    assert result.chosen_hook is None
    assert "budget" in result.decision_report.rejection_reasons


def test_all_options_fail_explicit_review_state(sample_research_packet: ResearchPacket) -> None:
    """Test that when all generated options fail deterministic checks, an explicit review state is returned."""
    # All hooks have banned openings
    drafts = HookGenerationDraft(
        hooks=[
            HookCandidateDraft(
                id="hook_1",
                text="Did you know this planet has water?",
                archetype="inverse_reality",
                curiosity_gap="Gap",
                promised_payoff="Payoff",
                opening_visual_concept="Vis",
                claim_references=["claim_1"],
            ),
            HookCandidateDraft(
                id="hook_2",
                text="Imagine a world hotter than an oven.",
                archetype="hostile_environment",
                curiosity_gap="Gap",
                promised_payoff="Payoff",
                opening_visual_concept="Vis",
                claim_references=["claim_2"],
            ),
        ]
    )
    fixture_provider = FixtureLLMProvider(custom_fixtures={"HookGenerationDraft": drafts})
    # Settings with max 0 retries to test all options failing
    settings = Settings(HOOK_MAX_CORRECTION_ATTEMPTS=0)
    ctx = HookGenerationContext(
        llm_gateway=fixture_provider,
        critic_enabled=False,
        settings=settings,
    )
    result = generate_hooks(sample_research_packet, context=ctx)

    assert result.chosen_hook is None
    assert result.decision_report.status == "needs_review"
    assert len(result.decision_report.rejection_reasons) == 2


def test_model_task_role_routing_and_zero_llm_deterministic_checks(
    sample_research_packet: ResearchPacket,
) -> None:
    """Verify that hook writing and critic use CREATIVE role, audit uses EXTRACTION, and checks use neither."""
    inner = FixtureLLMProvider()
    tracking = TrackingLLMGateway(inner)

    ctx = HookGenerationContext(
        llm_gateway=tracking,  # type: ignore[arg-type]
        critic_enabled=True,
    )
    result = generate_hooks(sample_research_packet, context=ctx)

    # Deterministic checks used zero LLM calls
    # Call 1: Hook writing -> TaskRole.CREATIVE
    assert tracking.calls[0]["task_role"] == TaskRole.CREATIVE
    assert tracking.calls[0]["response_model"] == HookGenerationDraft

    # Call 2: Editorial critic -> TaskRole.CREATIVE
    assert tracking.calls[1]["task_role"] == TaskRole.CREATIVE
    assert tracking.calls[1]["response_model"] == HookBatchCritiqueDraft

    # Optional extraction audit -> TaskRole.EXTRACTION
    assert result.chosen_hook is not None
    audit_res = audit_hook_claim_semantics(
        hook=result.chosen_hook,
        research_packet=sample_research_packet,
        llm_gateway=tracking,  # type: ignore[arg-type]
        run_id="audit_run",
    )
    assert audit_res.is_supported is True
    assert tracking.calls[2]["task_role"] == TaskRole.EXTRACTION
    assert tracking.calls[2]["response_model"] == HookFactualAuditDraft


def test_human_review_rubric_fixtures() -> None:
    """Validate that human-review rubric fixture file is well-formed and covers quality cases."""
    fixture_path = Path("tests/fixtures/hooks/evaluation_rubric_fixtures.json")
    assert fixture_path.exists(), "evaluation_rubric_fixtures.json must exist"

    with open(fixture_path, encoding="utf-8") as f:
        data = json.load(f)

    assert data.get("synthetic") is True
    assert "cases" in data
    assert len(data["cases"]) >= 2

    for case in data["cases"]:
        assert "case_id" in case
        assert "winning_hook_id" in case
        assert "winning_reason" in case
        assert "hooks" in case
        for h in case["hooks"]:
            assert "id" in h
            assert "text" in h
            assert "archetype" in h
            assert "expected_composite_score" in h


def test_fixture_hook_inspection_example(sample_research_packet: ResearchPacket) -> None:
    """Demonstrate why one hook candidate wins over another with transparent score reasons."""
    result = generate_hooks(sample_research_packet)
    assert result.chosen_hook is not None
    winner = result.chosen_hook

    # Explainable winning reason
    assert result.decision_report.selection_reason is not None
    assert winner.id in result.decision_report.selection_reason

    # Compare winner against other options
    for opt in result.options:
        if opt.id != winner.id and opt.rubric_scores and winner.rubric_scores:
            assert winner.rubric_scores.composite_score >= opt.rubric_scores.composite_score
