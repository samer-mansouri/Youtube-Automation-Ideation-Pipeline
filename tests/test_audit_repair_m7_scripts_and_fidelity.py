"""Audit-Repair Milestone 7: Script Generation Quality & Fidelity Tests.

Validates Finding 6 resolutions:
1. Substantive variant differences: Two materially different narrative angles (e.g., physical mechanism inquiry vs comparative scale / engineering limit) rather than superficial synonym replacement.
2. Approved alternative hook propagation: Variants can adopt compatible evidence-approved alternative hooks; chosen hook propagates into Beat 1 verbatim.
3. Narration / teleprompter equality: Chosen narration equals joined beat texts and matches exported teleprompter text in script.md.
4. Evidentiary grounding & traceability: Every numerical/factual assertion maps to allowed claims; unknown claims are rejected.
5. Rejected claims suppression: Disallowed/rejected claims cannot reappear through generation or rewrites (ERR_REJECTED_CLAIM_RESURFACED).
6. Unicode & number normalization: normalize_spoken_text handles units, temperatures, percentages, dashes, quotes, and tokenization stays consistent with Python duration.
7. Incompatible hook/payoff & cliché resolution: Cliché endings (e.g., 'new era of discovery') and unfulfilled payoffs trigger structured findings.
8. No generic success fallback: When all variants fail validation or brief is deferred, generation does not fall back to picking an invalid variant (returns chosen_variant=None, status='failed', stage_outcome='SCRIPT_FAILED').
9. Scientific framing distinctions: Distinguishes gas vs. stellar metallicity, simulation vs. empirical observation, and proposed vs. operational missions.
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

from app.export.exporter import export_production_package
from app.generation.scripts import (
    ScriptGenerationContext,
    build_creative_brief,
    generate_script_variants,
    validate_script_variant,
)
from app.models.candidate import Candidate
from app.models.drafts import (
    ScriptBeatDraft,
    ScriptGenerationDraft,
    ScriptVariantDraft,
)
from app.models.hook import (
    HookArchetype,
    HookCandidate,
    HookDecisionReport,
    HookGenerationResult,
)
from app.models.research import ClaimEvidence, EvidenceStatus, ResearchPacket
from app.models.script import (
    CreativeBrief,
    NarrativeRole,
    ScriptBeat,
    ScriptVariant,
)
from app.providers.llm import FixtureLLMProvider
from app.text import (
    calculate_estimated_duration,
    count_words,
    normalize_spoken_text,
    tokenize,
)
from app.workflow.graph import route_after_script
from app.workflow.nodes import script_node


def _create_mock_packet(
    candidate_id: str = "cand_gliese_486b",
    decision: str = "proceed",
    rejected_claims: list[str] | None = None,
) -> ResearchPacket:
    """Helper to create a well-formed research packet for testing."""
    from pydantic import HttpUrl

    from app.models.research import EvidenceReference
    from app.models.source import (
        ExtractedPassage,
        ExtractionStatus,
        SourceDocument,
        SourceType,
    )

    ev_ref = EvidenceReference(
        source_document_id="src_doc_1",
        exact_excerpt="Transmission spectra of Gliese 486 b reveal a water vapor signature.",
        locator="Abstract",
    )
    return ResearchPacket(
        candidate_id=candidate_id,
        central_claim=ClaimEvidence(
            claim_id="claim_1",
            claim_text="Transmission spectra of Gliese 486 b reveal a water vapor signature.",
            status=EvidenceStatus.SUPPORTED,
            evidence_references=[ev_ref],
        ),
        claim_ledger=[
            ClaimEvidence(
                claim_id="claim_1",
                claim_text="Transmission spectra of Gliese 486 b reveal a water vapor signature.",
                status=EvidenceStatus.SUPPORTED,
                qualification="Signature could arise from stellar starspots instead of a planetary atmosphere.",
                evidence_references=[ev_ref],
            ),
            ClaimEvidence(
                claim_id="claim_2",
                claim_text="Gliese 486 b has an equilibrium temperature of 430 degrees Celsius.",
                status=EvidenceStatus.SUPPORTED,
                evidence_references=[ev_ref],
            ),
        ],
        visual_facts=[
            "Scorched rocky planetary surface with atmospheric haze",
            "Spectroscopic transmission curve showing 1.4-micron water absorption dip",
        ],
        uncertainties=[
            "Water vapor could originate from cool starspots on the host M-dwarf star.",
        ],
        rejected_claims=rejected_claims
        or [
            "Sensational claim that Gliese 486 b has liquid oceans or biological life.",
        ],
        source_documents=[
            SourceDocument(
                id="src_doc_1",
                url=HttpUrl("https://arxiv.org/abs/2305.00001"),
                publisher="Nature Astronomy",
                source_type=SourceType.ACADEMIC_PAPER,
                content_hash="hash_gliese_doc",
                relevant_passages=[
                    ExtractedPassage(
                        passage_id="pass_1",
                        text="Transmission spectra of Gliese 486 b reveal a water vapor signature.",
                        locator="Abstract",
                    )
                ],
                extraction_status=ExtractionStatus.EXTRACTED,
                is_primary_candidate_url=True,
            )
        ],
        decision=decision,
        decision_reasons=["Verified spectroscopic observation by JWST NIRSpec."],
    )


def _create_mock_hook(
    hook_id: str = "hook_1",
    text: str = "This super-Earth is hotter than an oven, yet its sky is loaded with water.",
    curiosity_gap: str = "How can superheated worlds retain water vapor?",
    promised_payoff: str = "Atmospheric pressure and gravity confine steam despite extreme heat.",
    claim_refs: list[str] | None = None,
) -> HookCandidate:
    """Helper to create a valid HookCandidate domain model."""
    return HookCandidate(
        id=hook_id,
        text=text,
        archetype=HookArchetype.CONTRADICTION,
        curiosity_gap=curiosity_gap,
        promised_payoff=promised_payoff,
        opening_visual_concept="Extreme close-up of boiling planetary crust against giant star.",
        claim_references=claim_refs or ["claim_1", "claim_2"],
    )


def _create_mock_candidate(
    candidate_id: str = "cand_gliese_486b",
    title: str = "Gliese 486 b Atmosphere",
    summary: str = "Spectroscopic detection of water vapor on Gliese 486 b.",
) -> Candidate:
    """Helper to create a valid Candidate domain model."""
    return Candidate(
        id=candidate_id,
        title=title,
        summary=summary,
        provider="arxiv",
        source="arxiv",
        canonical_url=f"https://arxiv.org/abs/{candidate_id}",
    )


def test_01_substantive_variant_differences_in_controlled_examples() -> None:
    """Two materially different narrative angles rather than superficial synonym replacement."""
    packet = _create_mock_packet()
    hook = _create_mock_hook()
    brief = build_creative_brief(
        research_packet=packet,
        chosen_hook=hook,
        candidate=_create_mock_candidate(),
    )
    ctx = ScriptGenerationContext(llm_gateway=FixtureLLMProvider())

    result = generate_script_variants(brief=brief, context=ctx, research_packet=packet)

    assert result.status == "success"
    assert result.chosen_variant is not None
    assert len(result.variants) >= 2

    v1, v2 = result.variants[0], result.variants[1]
    # Distinct narrative angles
    assert v1.narrative_angle != v2.narrative_angle
    assert "mechanism" in v1.narrative_angle.lower()
    assert "scale" in v2.narrative_angle.lower() or "engineering" in v2.narrative_angle.lower()

    # Verify not just synonym replacement: setup and escalation beats differ substantially
    tokens_v1_setup = {t.normalized_text for t in tokenize(v1.beats[1].exact_narration)}
    tokens_v2_setup = {t.normalized_text for t in tokenize(v2.beats[1].exact_narration)}
    jaccard_similarity = len(tokens_v1_setup & tokens_v2_setup) / float(
        len(tokens_v1_setup | tokens_v2_setup)
    )
    # Jaccard similarity must be under 0.6 to prove distinct framing
    assert jaccard_similarity < 0.60


def test_02_approved_alternative_hook_propagation() -> None:
    """Approved alternative hooks propagate correctly; variant adopting it has Beat 1 verbatim."""
    packet = _create_mock_packet()
    primary_hook = _create_mock_hook(
        hook_id="hook_1",
        text="This super-Earth is hotter than an oven, yet its sky is loaded with water.",
    )
    alt_hook = _create_mock_hook(
        hook_id="hook_2",
        text="Astronomers just detected steam on a planet hot enough to melt lead.",
        curiosity_gap="What allows steam on a scorching rocky world?",
        promised_payoff="Observational spectroscopy isolates water signatures.",
    )

    brief = build_creative_brief(
        research_packet=packet,
        chosen_hook=primary_hook,
        candidate=_create_mock_candidate(summary="Detection of water vapor."),
        alternative_hooks=[primary_hook, alt_hook],
    )

    # Ensure alternative hooks are recorded in brief
    assert len(brief.alternative_hooks) == 2
    assert brief.get_hook_text("hook_2") == alt_hook.text

    ctx = ScriptGenerationContext(llm_gateway=FixtureLLMProvider())
    result = generate_script_variants(brief=brief, context=ctx, research_packet=packet)

    # Variant 2 adopted alternative hook_2
    v2 = next((v for v in result.variants if v.selected_hook_id == "hook_2"), None)
    assert v2 is not None
    # Beat 1 exact narration matches the approved alternative hook verbatim
    assert v2.beats[0].exact_narration == alt_hook.text


def test_03_narration_and_teleprompter_equality(tmp_path: Path) -> None:
    """Chosen narration equals joined beat texts and matches exported teleprompter text in script.md."""
    packet = _create_mock_packet()
    hook = _create_mock_hook()
    candidate = _create_mock_candidate()
    brief = build_creative_brief(
        research_packet=packet,
        chosen_hook=hook,
        candidate=candidate,
    )
    ctx = ScriptGenerationContext(llm_gateway=FixtureLLMProvider())
    script_result = generate_script_variants(brief=brief, context=ctx, research_packet=packet)

    chosen = script_result.chosen_variant
    assert chosen is not None

    # 1. Chosen narration equals joined beat texts
    joined_beats = " ".join(b.exact_narration.strip() for b in chosen.beats)
    assert chosen.full_script_continuous == joined_beats

    # 2. Export package and verify script.md teleprompter section matches
    from app.generation.storyboard import StoryboardGenerationContext, generate_storyboard
    from app.models.diagnostics import RunManifest
    from app.models.hook import HookDecisionReport, HookGenerationResult
    from app.models.payload import IdeationPayload
    from app.workflow.orchestrator import WorkflowResult, WorkflowStatus

    sb_ctx = StoryboardGenerationContext(llm_gateway=FixtureLLMProvider())
    sb_result = generate_storyboard(chosen, brief, sb_ctx)

    from app.models.diagnostics import EvaluationStatus, QualityAssessment, QualityCriterionScore
    from app.validation.quality import DIMENSION_NAMES

    quality_assessment = QualityAssessment(
        status=EvaluationStatus.COMPLETED,
        overall_score=88.0,
        rubric_scores=[
            QualityCriterionScore(criterion_name=dim, score=88.0, explanation=f"High quality {dim}")
            for dim in DIMENSION_NAMES
        ],
        passed=True,
        summary="High quality short.",
        reviewer_model="gpt-4o",
        eval_version="1.0",
    )

    payload = IdeationPayload(
        project_id="proj_gliese_teleprompter",
        candidate_id=candidate.id,
        central_claim="Water vapor detected on Gliese 486 b.",
        chosen_hook=hook,
        narration=chosen.full_script_continuous,
        scenes=sb_result.scenes,
        evidence=packet.claim_ledger,
        quality_assessment=quality_assessment,
        target_duration_seconds=35,
        word_count=chosen.word_count,
        estimated_duration_seconds=chosen.estimated_duration_seconds,
    )
    hook_result = HookGenerationResult(
        options=[hook],
        chosen_hook=hook,
        decision_report=HookDecisionReport(
            candidate_id=candidate.id,
            status="success",
            chosen_hook_id=hook.id,
            selection_reason="Selected best hook",
            options=[hook],
        ),
    )
    manifest = RunManifest(
        project_id="proj_gliese_teleprompter",
        candidate_id=candidate.id,
        is_fixture_demo=True,
    )
    workflow_res = WorkflowResult(
        status=WorkflowStatus.READY_FOR_REVIEW,
        project_id="proj_gliese_teleprompter",
        candidate=candidate,
        payload=payload,
        hooks_result=hook_result,
        script_result=script_result,
        storyboard_result=sb_result,
        research_packet=packet,
        quality_assessment=quality_assessment,
        manifest=manifest,
    )

    export_dir = tmp_path / "exports"
    export_path = export_production_package(workflow_res, base_output_dir=export_dir, is_demo=True)
    assert export_path.exists()

    script_md_path = export_path / "script.md"
    assert script_md_path.exists()

    script_md_content = script_md_path.read_text(encoding="utf-8")
    assert "## Voiceover Teleprompter Text" in script_md_content

    # Extract teleprompter section
    parts = script_md_content.split("## Voiceover Teleprompter Text")
    teleprompter_text = parts[1].split("---")[0].strip()

    assert teleprompter_text == chosen.full_script_continuous.strip()
    assert teleprompter_text == joined_beats


def test_04_evidentiary_grounding_and_unknown_claims_rejected() -> None:
    """Every numerical/factual assertion maps to allowed claims; unknown claims are rejected."""
    packet = _create_mock_packet()
    hook = _create_mock_hook()
    brief = build_creative_brief(
        research_packet=packet,
        chosen_hook=hook,
        candidate=_create_mock_candidate(candidate_id="cand_1", title="Test", summary="Test"),
    )

    # Valid variant citing claim_1 and claim_2
    valid_beats = [
        ScriptBeat(
            beat_id="beat_1",
            narrative_role=NarrativeRole.HOOK,
            exact_narration=hook.text,
            claim_references=["claim_1"],
        ),
        ScriptBeat(
            beat_id="beat_2",
            narrative_role=NarrativeRole.SETUP,
            exact_narration="Astronomers observed Gliese 486 b baking at 430 degrees Celsius.",
            claim_references=["claim_2"],
        ),
        ScriptBeat(
            beat_id="beat_3",
            narrative_role=NarrativeRole.ESCALATION,
            exact_narration="At that heat volatiles escape, yet steam signatures were detected.",
            claim_references=["claim_1"],
        ),
        ScriptBeat(
            beat_id="beat_4",
            narrative_role=NarrativeRole.PAYOFF,
            exact_narration="High gravity holds dense gas, trapping steam inside.",
            claim_references=["claim_1", "claim_2"],
        ),
        ScriptBeat(
            beat_id="beat_5",
            narrative_role=NarrativeRole.RESOLUTION,
            exact_narration="Unless starspots interfered, this world shows atmospheres can endure.",
            claim_references=["claim_1"],
        ),
    ]
    valid_variant = ScriptVariant.from_beats("v_valid", "mechanism", "hook_1", valid_beats)
    is_valid, errors = validate_script_variant(valid_variant, brief, packet)
    assert is_valid
    assert len(errors) == 0

    # Invalid variant citing ungrounded / unknown claim_999
    invalid_beats = [
        b.model_copy(
            update={"claim_references": ["claim_unknown_999"]} if b.beat_id == "beat_2" else {}
        )
        for b in valid_beats
    ]
    invalid_variant = ScriptVariant.from_beats("v_invalid", "mechanism", "hook_1", invalid_beats)
    is_valid_inv, errors_inv = validate_script_variant(invalid_variant, brief, packet)
    assert not is_valid_inv
    assert any("unknown_claim_references" in err for err in errors_inv)


def test_05_rejected_claims_suppression_resurface_prevention() -> None:
    """Rejected claims cannot reappear through rewrites or generation (ERR_REJECTED_CLAIM_RESURFACED)."""
    packet = _create_mock_packet(
        rejected_claims=[
            "Sensational claim that Gliese 486 b has liquid oceans or biological life.",
            "Speculation about alien megastructures or broken physics.",
        ]
    )
    hook = _create_mock_hook()
    brief = build_creative_brief(
        research_packet=packet,
        chosen_hook=hook,
        candidate=_create_mock_candidate(candidate_id="cand_1", title="Test", summary="Test"),
    )

    # Variant injecting resurfaced rejected claim: "liquid oceans"
    beats_with_rejected = [
        ScriptBeat(
            beat_id="beat_1",
            narrative_role=NarrativeRole.HOOK,
            exact_narration=hook.text,
            claim_references=["claim_1"],
        ),
        ScriptBeat(
            beat_id="beat_2",
            narrative_role=NarrativeRole.SETUP,
            exact_narration="Astronomers observed liquid oceans on this blazing planet.",
            claim_references=["claim_1"],
        ),
        ScriptBeat(
            beat_id="beat_3",
            narrative_role=NarrativeRole.ESCALATION,
            exact_narration="Water signatures indicate complex atmospheric retention.",
            claim_references=["claim_1"],
        ),
        ScriptBeat(
            beat_id="beat_4",
            narrative_role=NarrativeRole.PAYOFF,
            exact_narration="Dense gravity holds the atmospheric envelope intact.",
            claim_references=["claim_1"],
        ),
        ScriptBeat(
            beat_id="beat_5",
            narrative_role=NarrativeRole.RESOLUTION,
            exact_narration="This world confirms atmospheric persistence in harsh systems.",
            claim_references=["claim_1"],
        ),
    ]
    variant_resurfaced = ScriptVariant.from_beats(
        "v_resurfaced", "mechanism", "hook_1", beats_with_rejected
    )
    is_valid, errors = validate_script_variant(variant_resurfaced, brief, packet)
    assert not is_valid
    assert any("ERR_REJECTED_CLAIM_RESURFACED" in e for e in errors)
    assert any("liquid oceans" in e for e in errors)


def test_06_unicode_and_number_tokenization_consistency() -> None:
    """Unicode and number tokenization stays consistent; normalize_spoken_text expands units."""
    raw_script = (
        "Baking at 430°C—over 700K—the super-Earth moves at 30km/s, "
        "holding 5% steam across 50nm bands at 1.5AU from a 0.2M_sun star… "
        'Scientists ask: "Can it survive?"'
    )

    normalized = normalize_spoken_text(raw_script)

    # 1. Temperature expansion
    assert "degrees Celsius" in normalized
    assert "°C" not in normalized
    assert "Kelvin" in normalized

    # 2. Percentage expansion
    assert "5 percent" in normalized
    assert "%" not in normalized

    # 3. Unit expansions
    assert "kilometers per second" in normalized
    assert "nanometers" in normalized
    assert "astronomical units" in normalized
    assert "solar masses" in normalized

    # 4. Typography normalization (dashes, quotes, ellipsis)
    assert "—" not in normalized
    assert "..." in normalized

    # 5. Tokenization and speech rate duration calculations
    tokens = tokenize(normalized)
    assert len(tokens) > 20
    w_count = count_words(normalized)
    assert w_count == len(tokens)

    # 6. Duration formula calculation
    est_dur = calculate_estimated_duration(w_count, target_wpm=155)
    expected_dur = round((w_count / 155.0) * 60.0, 2)
    assert est_dur == expected_dur


def test_07_incompatible_hook_payoff_and_cliche_resolution() -> None:
    """Incompatible hook/payoff and cliché endings trigger structured validation findings."""
    packet = _create_mock_packet()
    hook = _create_mock_hook()
    brief = build_creative_brief(
        research_packet=packet,
        chosen_hook=hook,
        candidate=_create_mock_candidate(candidate_id="cand_1", title="Test", summary="Test"),
    )

    # 1. Cliché ending in Beat 5
    cliche_beats = [
        ScriptBeat(
            beat_id="beat_1",
            narrative_role=NarrativeRole.HOOK,
            exact_narration=hook.text,
            claim_references=["claim_1"],
        ),
        ScriptBeat(
            beat_id="beat_2",
            narrative_role=NarrativeRole.SETUP,
            exact_narration="Astronomers observed Gliese 486 b baking at 430 degrees Celsius.",
            claim_references=["claim_2"],
        ),
        ScriptBeat(
            beat_id="beat_3",
            narrative_role=NarrativeRole.ESCALATION,
            exact_narration="At that heat volatiles escape, yet steam signatures were detected.",
            claim_references=["claim_1"],
        ),
        ScriptBeat(
            beat_id="beat_4",
            narrative_role=NarrativeRole.PAYOFF,
            exact_narration="High gravity holds dense gas, trapping steam inside.",
            claim_references=["claim_1"],
        ),
        ScriptBeat(
            beat_id="beat_5",
            narrative_role=NarrativeRole.RESOLUTION,
            exact_narration="This landmark discovery opens a new era of discovery for astronomy.",
            claim_references=["claim_1"],
        ),
    ]
    cliche_variant = ScriptVariant.from_beats("v_cliche", "mechanism", "hook_1", cliche_beats)
    is_valid_c, errors_c = validate_script_variant(cliche_variant, brief, packet)
    assert not is_valid_c
    assert any("ERR_CLICHE_RESOLUTION" in e for e in errors_c)

    # 2. Unsupported payoff in Beat 4 (empty claim references)
    unsupported_payoff_beats = [
        b.model_copy(update={"claim_references": []} if b.beat_id == "beat_4" else {})
        for b in cliche_beats
    ]
    # Fix beat 5 to not be cliché so we isolate the payoff check
    unsupported_payoff_beats[4] = ScriptBeat(
        beat_id="beat_5",
        narrative_role=NarrativeRole.RESOLUTION,
        exact_narration="This confirms how planetary envelopes persist in harsh systems.",
        claim_references=["claim_1"],
    )
    unsupported_payoff_variant = ScriptVariant.from_beats(
        "v_no_payoff", "mechanism", "hook_1", unsupported_payoff_beats
    )
    is_valid_p, errors_p = validate_script_variant(unsupported_payoff_variant, brief, packet)
    assert not is_valid_p
    assert any("ERR_INCOMPATIBLE_HOOK_PAYOFF" in e for e in errors_p)


def test_08_no_generic_success_fallback_on_failure() -> None:
    """No generic success fallback when generation fails validation or brief is deferred."""
    # Case A: Deferral gate check (zero supported claims)
    packet_empty = ResearchPacket(
        candidate_id="cand_defer",
        central_claim=ClaimEvidence(
            claim_id="claim_0",
            claim_text="Unverified claim.",
            status=EvidenceStatus.UNSUPPORTED,
        ),
        claim_ledger=[],
        decision="reject",
        decision_reasons=["No verified empirical claims."],
    )
    hook = _create_mock_hook(
        hook_id="hook_1",
        text="A curious mystery in deep space.",
        curiosity_gap="Why?",
        promised_payoff="Answer.",
        claim_refs=[],
    )
    brief_deferred = build_creative_brief(
        research_packet=packet_empty,
        chosen_hook=hook,
        candidate=_create_mock_candidate(
            candidate_id="cand_defer", title="Deferred Study", summary="Abstract-only."
        ),
    )
    assert brief_deferred.is_deferrable

    res_deferred = generate_script_variants(brief_deferred)
    assert res_deferred.status == "failed"
    assert res_deferred.chosen_variant is None
    assert len(res_deferred.findings) > 0

    # Case B: All variants fail validation
    packet = _create_mock_packet()
    brief = build_creative_brief(
        research_packet=packet,
        chosen_hook=hook,
        candidate=_create_mock_candidate(candidate_id="cand_1", title="Test", summary="Test"),
    )

    mock_llm = MagicMock(spec=FixtureLLMProvider)
    # Return mock draft variants with invalid claim references
    mock_llm.generate_structured.return_value = ScriptGenerationDraft(
        variants=[
            ScriptVariantDraft(
                id="variant_invalid",
                narrative_angle="test",
                selected_hook_id="hook_1",
                beats=[
                    ScriptBeatDraft(
                        beat_id="beat_1",
                        narrative_role="hook",
                        exact_narration=hook.text,
                        claim_references=["unknown_clm_99"],
                    ),
                    ScriptBeatDraft(
                        beat_id="beat_2",
                        narrative_role="setup",
                        exact_narration="Context",
                        claim_references=["unknown_clm_99"],
                    ),
                    ScriptBeatDraft(
                        beat_id="beat_3",
                        narrative_role="escalation",
                        exact_narration="Escalation",
                        claim_references=["unknown_clm_99"],
                    ),
                    ScriptBeatDraft(
                        beat_id="beat_4",
                        narrative_role="payoff",
                        exact_narration="Payoff",
                        claim_references=["unknown_clm_99"],
                    ),
                    ScriptBeatDraft(
                        beat_id="beat_5",
                        narrative_role="resolution",
                        exact_narration="Resolution",
                        claim_references=["unknown_clm_99"],
                    ),
                ],
            )
        ]
    )

    ctx = ScriptGenerationContext(llm_gateway=mock_llm)
    res_failed = generate_script_variants(brief=brief, context=ctx, research_packet=packet)
    assert res_failed.status == "failed"
    assert res_failed.chosen_variant is None
    assert len(res_failed.findings) > 0

    # Case C: Workflow node and routing behavior on script failure
    hook_result = HookGenerationResult(
        options=[hook],
        chosen_hook=hook,
        decision_report=HookDecisionReport(
            candidate_id="c1",
            status="success",
            chosen_hook_id=hook.id,
            selection_reason="Selected best hook",
            options=[hook],
        ),
    )
    state = {
        "candidate_data": _create_mock_candidate(
            candidate_id="c1", title="T", summary="S"
        ).model_dump(),
        "research_packet": packet_empty.model_dump(),
        "hook_result": hook_result.model_dump(),
        "artifact_versions": {"script_v": 0},
        "node_trace": [],
    }
    config = {"configurable": {"services": {"llm_gateway": FixtureLLMProvider()}}}
    node_out = script_node(state, config)

    assert node_out["stage_outcome"] == "SCRIPT_FAILED"
    # script_v is NOT advanced on failure
    assert node_out["artifact_versions"]["script_v"] == 0

    # Graph routing routes SCRIPT_FAILED directly to diagnostic_termination
    next_node = route_after_script(node_out)
    assert next_node == "diagnostic_termination"


def test_09_scientific_framing_distinctions() -> None:
    """Scientific framing distinctions: gas vs. stellar metallicity, simulation vs. observation, mission status."""
    packet = _create_mock_packet()

    # 1. Gas-phase vs stellar metallicity confusion
    brief_metal = CreativeBrief(
        candidate_id="c_metal",
        topic_title="Galaxy Gas-Phase Metallicity",
        topic_summary="Analysis of gas-phase oxygen abundance.",
        audience="global English",
        target_duration_seconds=35,
        target_wpm=155,
        preferred_word_bounds=(65, 90),
        allowed_duration_bounds=(20, 45),
        central_question="How does gas metallicity evolve?",
        core_claim_ids=["claim_1"],
        supported_claims=[{"claim_id": "claim_1", "claim_text": "Gas metallicity is measured."}],
        evidence_type="observational",
        mechanism_chain=["Gas enrichment"],
        intended_payoff="Gas phase understanding",
        promised_payoff="Gas phase understanding",
        selected_hook_id="hook_1",
        selected_hook_text="Gas clouds reveal ancient cosmic chemistry.",
        required_caveats=["Refers strictly to gas-phase metallicity, not stellar iron abundance."],
    )
    beats_metal = [
        ScriptBeat(
            beat_id="beat_1",
            narrative_role=NarrativeRole.HOOK,
            exact_narration="Gas clouds reveal ancient cosmic chemistry.",
            claim_references=["claim_1"],
        ),
        ScriptBeat(
            beat_id="beat_2",
            narrative_role=NarrativeRole.SETUP,
            exact_narration="Astronomers measured stellar iron and stellar metallicity in the galaxy core.",
            claim_references=["claim_1"],
        ),
        ScriptBeat(
            beat_id="beat_3",
            narrative_role=NarrativeRole.ESCALATION,
            exact_narration="Stellar iron signatures were traced through spectral lines.",
            claim_references=["claim_1"],
        ),
        ScriptBeat(
            beat_id="beat_4",
            narrative_role=NarrativeRole.PAYOFF,
            exact_narration="Spectrographs verified the stellar metallicity abundance profile.",
            claim_references=["claim_1"],
        ),
        ScriptBeat(
            beat_id="beat_5",
            narrative_role=NarrativeRole.RESOLUTION,
            exact_narration="This reveals the history of stellar iron formation across the cluster.",
            claim_references=["claim_1"],
        ),
    ]
    var_metal = ScriptVariant.from_beats("v_metal", "mechanism", "hook_1", beats_metal)
    is_valid_m, err_m = validate_script_variant(var_metal, brief_metal, packet)
    assert not is_valid_m
    assert any("ERR_GAS_STELLAR_METALLICITY_CONFUSION" in e for e in err_m)

    # 2. Simulation vs empirical observation confusion
    brief_sim = CreativeBrief(
        candidate_id="c_sim",
        topic_title="Simulated Cosmological Halo",
        topic_summary="Hydrodynamic model of dark matter halo.",
        audience="global English",
        target_duration_seconds=35,
        target_wpm=155,
        preferred_word_bounds=(65, 90),
        allowed_duration_bounds=(20, 45),
        central_question="How do halos form?",
        core_claim_ids=["claim_1"],
        supported_claims=[{"claim_id": "claim_1", "claim_text": "Hydrodynamic halo simulation."}],
        evidence_type="simulation",
        mechanism_chain=["Gravitational clustering"],
        intended_payoff="Halo dynamics",
        promised_payoff="Halo dynamics",
        selected_hook_id="hook_1",
        selected_hook_text="A massive dark matter halo looms across deep space.",
        required_caveats=["Numerical simulation."],
    )
    beats_sim = [
        ScriptBeat(
            beat_id="beat_1",
            narrative_role=NarrativeRole.HOOK,
            exact_narration="A massive dark matter halo looms across deep space.",
            claim_references=["claim_1"],
        ),
        ScriptBeat(
            beat_id="beat_2",
            narrative_role=NarrativeRole.SETUP,
            exact_narration="Telescopes caught and photographed by telescopes this ancient halo in orbit right now.",
            claim_references=["claim_1"],
        ),
        ScriptBeat(
            beat_id="beat_3",
            narrative_role=NarrativeRole.ESCALATION,
            exact_narration="Direct optical imaging confirms its empirical features.",
            claim_references=["claim_1"],
        ),
        ScriptBeat(
            beat_id="beat_4",
            narrative_role=NarrativeRole.PAYOFF,
            exact_narration="Direct detection proves the structure exists as imaged.",
            claim_references=["claim_1"],
        ),
        ScriptBeat(
            beat_id="beat_5",
            narrative_role=NarrativeRole.RESOLUTION,
            exact_narration="This landmark observation confirms empirical structure.",
            claim_references=["claim_1"],
        ),
    ]
    var_sim = ScriptVariant.from_beats("v_sim", "mechanism", "hook_1", beats_sim)
    is_valid_s, err_s = validate_script_variant(var_sim, brief_sim, packet)
    assert not is_valid_s
    assert any("ERR_SIMULATION_OBSERVATION_CONFUSION" in e for e in err_s)

    # 3. Mission status (proposed vs operational)
    brief_mission = CreativeBrief(
        candidate_id="c_mis",
        topic_title="PRIMA Observatory Concept",
        topic_summary="Proposed far-infrared probe concept.",
        audience="global English",
        target_duration_seconds=35,
        target_wpm=155,
        preferred_word_bounds=(65, 90),
        allowed_duration_bounds=(20, 45),
        central_question="How will PRIMA observe?",
        core_claim_ids=["claim_1"],
        supported_claims=[{"claim_id": "claim_1", "claim_text": "PRIMA mission proposal."}],
        evidence_type="observational",
        mechanism_chain=["Far infrared detection"],
        intended_payoff="Future capability",
        promised_payoff="Future capability",
        selected_hook_id="hook_1",
        selected_hook_text="A new observatory concept aims to peer through cosmic dust.",
        required_caveats=["PRIMA is currently a NASA mission proposal under study."],
    )
    beats_mission = [
        ScriptBeat(
            beat_id="beat_1",
            narrative_role=NarrativeRole.HOOK,
            exact_narration="A new observatory concept aims to peer through cosmic dust.",
            claim_references=["claim_1"],
        ),
        ScriptBeat(
            beat_id="beat_2",
            narrative_role=NarrativeRole.SETUP,
            exact_narration="This spacecraft is in orbit right now and now operating.",
            claim_references=["claim_1"],
        ),
        ScriptBeat(
            beat_id="beat_3",
            narrative_role=NarrativeRole.ESCALATION,
            exact_narration="Detectors are gathering far-infrared light across the galaxy.",
            claim_references=["claim_1"],
        ),
        ScriptBeat(
            beat_id="beat_4",
            narrative_role=NarrativeRole.PAYOFF,
            exact_narration="Live data streams confirm planetary signatures.",
            claim_references=["claim_1"],
        ),
        ScriptBeat(
            beat_id="beat_5",
            narrative_role=NarrativeRole.RESOLUTION,
            exact_narration="This operating mission delivers fresh insights into cosmic chemistry.",
            claim_references=["claim_1"],
        ),
    ]
    var_mis = ScriptVariant.from_beats("v_mis", "mechanism", "hook_1", beats_mission)
    is_valid_m2, err_m2 = validate_script_variant(var_mis, brief_mission, packet)
    assert not is_valid_m2
    assert any("ERR_MISSION_STATUS_CONFUSION" in e for e in err_m2)
