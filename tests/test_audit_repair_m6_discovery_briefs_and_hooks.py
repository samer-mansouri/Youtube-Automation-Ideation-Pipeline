"""Audit-Repair Milestone 6: Discovery Briefs & Hooks Verification Tests.

Validates:
1. Strong concrete mechanism outranks technically dense abstract on editorial suitability without fabricated audience metric.
2. Missing YouTube public comparison enrichment stays unknown (NOT_CHECKED, None, not 0.0).
3. Candidate pool size can exceed five while preserving quota control.
4. Source-diverse pool stays diverse when equally eligible without artificial topic misclassification.
5. Abstract-only data cannot enter verified briefs without grounding; dataset/review dumps deferred.
6. Mission/simulation qualifiers survive hook generation and operational assertion mismatches are rejected.
7. Hype with unsupported comparisons and sensationalism is rejected.
8. Final selected hook carries required claim/caveat mapping and Python-computed word count.
"""

from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import MagicMock

from app.discovery.academic_filter import AcademicFilter
from app.discovery.normalization import normalize_candidate_sighting
from app.discovery.orchestrator import DiscoveryOrchestrator, select_diverse_shortlist
from app.discovery.scoring import CandidateScorer, rank_candidates
from app.generation.hooks import HookGenerationContext, generate_hooks
from app.generation.scripts import build_creative_brief
from app.models.candidate import Candidate, CandidateScore, ProcessingStatus
from app.models.drafts import HookCandidateDraft
from app.models.hook import HookArchetype, HookCandidate
from app.models.research import ClaimEvidence, EvidenceStatus, ResearchPacket
from app.providers.llm import FixtureLLMProvider
from app.validation.hooks import validate_hook_candidate


def test_01_concrete_mechanism_outranks_dense_abstract_on_editorial_suitability() -> None:
    """Strong concrete mechanism outranks technically dense abstract on editorial suitability without audience metrics."""
    now = datetime(2026, 9, 25, 12, 0, 0, tzinfo=UTC)
    scorer = CandidateScorer()

    # Candidate A: Strong concrete physical mechanism
    cand_concrete = normalize_candidate_sighting(
        title="Supermassive Black Hole Relativistic Jets Blast Plasma into Accretion Cavity",
        url="https://example.com/black-hole-jets",
        summary=(
            "JWST observations reveal relativistic jets actively ejecting superheated plasma, "
            "driving a massive shockwave that expands an accretion cavity across the galactic core."
        ),
        source="nature",
        published_at=now,
    )
    cand_concrete.id = "cand_concrete_mech"

    # Candidate B: Technically dense abstract / procedural meta-study
    cand_dense = normalize_candidate_sighting(
        title="Parameter Estimation and Asymptotic Convergence of Numerical Error Bounds",
        url="https://example.com/asymptotic-bounds",
        summary=(
            "A multivariate statistical framework and literature review evaluating "
            "asymptotic convergence error bounds and parameter estimation across numerical simulations."
        ),
        source="nature",
        published_at=now,
    )
    cand_dense.id = "cand_dense_abstract"

    # Score both candidates completely offline (signals=None, zero YouTube metrics)
    scorer.score_candidate(cand_concrete, signals=None, now=now)
    scorer.score_candidate(cand_dense, signals=None, now=now)

    assert cand_concrete.score_details is not None
    assert cand_dense.score_details is not None

    # Concrete mechanism achieves significantly higher editorial suitability and mechanism clarity
    assert cand_concrete.score_details.editorial_suitability is not None
    assert cand_dense.score_details.editorial_suitability is not None
    assert (
        cand_concrete.score_details.editorial_suitability
        > cand_dense.score_details.editorial_suitability + 25.0
    )
    assert cand_concrete.score_details.mechanism_clarity is not None
    assert cand_dense.score_details.mechanism_clarity is not None
    assert (
        cand_concrete.score_details.mechanism_clarity > cand_dense.score_details.mechanism_clarity
    )

    # Ranking cleanly places concrete mechanism first without any fabricated audience metrics
    ranked = rank_candidates([cand_dense, cand_concrete], enriched=False)
    assert ranked[0].id == "cand_concrete_mech"
    assert ranked[1].id == "cand_dense_abstract"

    # Verify no audience metrics were fabricated
    assert cand_concrete.enriched_score is None
    assert cand_dense.enriched_score is None


def test_02_missing_enrichment_stays_unknown_not_zero() -> None:
    """Missing YouTube public comparison enrichment stays unknown (NOT_CHECKED / None, not 0.0)."""
    now = datetime(2026, 9, 25, 12, 0, 0, tzinfo=UTC)
    scorer = CandidateScorer()

    candidate = normalize_candidate_sighting(
        title="Sub-surface Ocean Geysers on Enceladus",
        url="https://example.com/enceladus-geysers",
        summary="Hydrothermal vents venting water vapor into Saturn's E ring.",
        source="esa_space_science",
        published_at=now,
    )

    # Score with signals=None (enrichment unobserved)
    scorer.score_candidate(candidate, signals=None, now=now)

    assert candidate.score_details is not None
    # Crucial acceptance criteria: missing measurements remain None rather than defaulting to zero
    assert candidate.score_details.competition is None
    assert candidate.score_details.demand is None
    assert candidate.score_details.enrichment_status == "NOT_CHECKED"
    assert "NOT_CHECKED" in candidate.score_details.score_explanations["competition"]
    assert "NOT_CHECKED" in candidate.score_details.score_explanations["demand"]
    assert candidate.enriched_score is None


def test_03_candidate_pool_exceeds_five() -> None:
    """Candidate pool size can exceed five while preserving top-N quota control."""
    now = datetime(2026, 9, 25, 12, 0, 0, tzinfo=UTC)
    candidates: list[Candidate] = []

    # Generate 14 distinct eligible candidates
    for i in range(14):
        c = normalize_candidate_sighting(
            title=f"Astrophysics Breakthrough #{i:02d}: Magnetar Giant Flare",
            url=f"https://example.com/flare-{i:02d}",
            summary=f"Relativistic shockwave and plasma ejection from magnetar #{i:02d}.",
            source="arxiv_astrophysics",
            category="space",
            published_at=now,
        )
        c.id = f"cand_flare_{i:02d}"
        candidates.append(c)

    orchestrator = DiscoveryOrchestrator()
    orchestrator.load_offline_fixtures = MagicMock(return_value=candidates)  # type: ignore[assignment]

    # Request pool size of 10 (exceeds default 5)
    summary = orchestrator.discover(
        run_id="run_pool_exceeds_5",
        live=False,
        use_fixtures=True,
        enrich=False,
        pool_size=10,
    )

    assert summary.total_eligible == 14
    assert len(summary.shortlist) == 10
    assert len(summary.outside_candidates) == 4
    for cand in summary.shortlist:
        assert cand.status == ProcessingStatus.SHORTLISTED


def test_04_source_diverse_pool_stays_diverse_when_equally_eligible() -> None:
    """A source-diverse pool stays diverse when equally eligible without topic misclassification."""
    now = datetime(2026, 9, 25, 12, 0, 0, tzinfo=UTC)

    # 6 candidates with identical scores: 3 from arxiv, 2 from nasa, 1 from mit_news
    c1 = Candidate(
        id="cand_arxiv_01",
        title="NGC 3344 Gas-phase Dilution",
        provider="rss",
        source="arxiv_astrophysics",
        canonical_url="https://example.com/c1",  # type: ignore[arg-type]
        category="space",
        preliminary_score=80.0,
        published_at=now,
        score_details=CandidateScore(novelty=80.0, visual_potential=80.0, composite_score=80.0),
    )
    c2 = Candidate(
        id="cand_arxiv_02",
        title="Little Red Dots LRD Lifespan Models",
        provider="rss",
        source="arxiv_astrophysics",
        canonical_url="https://example.com/c2",  # type: ignore[arg-type]
        category="space",
        preliminary_score=80.0,
        published_at=now,
        score_details=CandidateScore(novelty=80.0, visual_potential=80.0, composite_score=80.0),
    )
    c3 = Candidate(
        id="cand_arxiv_03",
        title="N44 Superbubble Shell Compression",
        provider="rss",
        source="arxiv_astrophysics",
        canonical_url="https://example.com/c3",  # type: ignore[arg-type]
        category="space",
        preliminary_score=80.0,
        published_at=now,
        score_details=CandidateScore(novelty=80.0, visual_potential=80.0, composite_score=80.0),
    )
    c4 = Candidate(
        id="cand_nasa_01",
        title="Europa Clipper Trajectory Confirmation",
        provider="rss",
        source="nasa",
        canonical_url="https://example.com/c4",  # type: ignore[arg-type]
        category="space",
        preliminary_score=80.0,
        published_at=now,
        score_details=CandidateScore(novelty=80.0, visual_potential=80.0, composite_score=80.0),
    )
    c5 = Candidate(
        id="cand_mit_01",
        title="Tokamak High-Temperature Superconducting Magnets",
        provider="rss",
        source="mit_news",
        canonical_url="https://example.com/c5",  # type: ignore[arg-type]
        category="extreme_engineering",
        preliminary_score=80.0,
        published_at=now,
        score_details=CandidateScore(novelty=80.0, visual_potential=80.0, composite_score=80.0),
    )

    ranked_pool = [c1, c2, c3, c4, c5]
    # Pick a shortlist of 3
    diverse_shortlist = select_diverse_shortlist(ranked_pool, target_count=3, score_tolerance=5.0)

    assert len(diverse_shortlist) == 3
    sources = [c.source for c in diverse_shortlist]
    # Diversity selection selects across distinct sources rather than taking 3/3 from arxiv
    assert "arxiv_astrophysics" in sources
    assert "nasa" in sources
    assert "mit_news" in sources
    # Topic categories remain truthful without misclassification
    mit_cand = next(c for c in diverse_shortlist if c.id == "cand_mit_01")
    assert mit_cand.category == "extreme_engineering"
    arxiv_cand = next(c for c in diverse_shortlist if c.id == "cand_arxiv_01")
    assert arxiv_cand.category == "space"


def test_05_abstract_only_data_cannot_enter_verified_briefs_without_grounding() -> None:
    """Abstract-only data cannot enter verified creative briefs without grounding; dataset dumps deferred."""
    # Case A: Research packet with only unsupported / ungrounded claim
    unsupported_central = ClaimEvidence(
        claim_id="claim_unsupported",
        claim_text="Hypothetical warp drive metric perturbation.",
        evidence_references=[],
        status=EvidenceStatus.UNSUPPORTED,
        uncertainty_notes="Zero passage grounding in retrieved literature.",
    )
    packet_empty = ResearchPacket(
        candidate_id="cand_abstract_only",
        central_claim=unsupported_central,
        claim_ledger=[unsupported_central],
        decision="needs_more_evidence",
        decision_reasons=["Abstract-only data lacks verified source passages."],
    )

    chosen_hook = HookCandidate(
        id="hook_1",
        text="A warp drive was calculated in numerical simulations.",
        archetype=HookArchetype.FUTURE_THRESHOLD,
        curiosity_gap="Can metric perturbation move matter faster than light?",
        promised_payoff="Evaluating the energy requirements.",
        opening_visual_concept="Warp bubble visualization.",
        claim_references=["claim_unsupported"],
    )

    brief = build_creative_brief(
        research_packet=packet_empty,
        chosen_hook=chosen_hook,
        candidate_id="cand_abstract_only",
        topic_title="Abstract Warp Metric",
    )

    # Brief must reject / defer ungrounded abstract data
    assert brief.is_deferrable is True
    assert brief.supported_claims == []
    assert brief.core_claim_ids == []
    assert brief.deferral_reason is not None
    assert (
        "zero verified supported claims" in brief.deferral_reason.lower()
        or "needs_more_evidence" in brief.deferral_reason.lower()
    )

    # Case B: Dataset / review article without tangible mechanism
    supported_claim = ClaimEvidence(
        claim_id="claim_dataset",
        claim_text="SoLiD26 dataset tabulates 10,000 battery material calculations.",
        evidence_references=[],
        status=EvidenceStatus.SUPPORTED,
    )
    packet_dataset = ResearchPacket(
        candidate_id="cand_solid26",
        central_claim=supported_claim,
        claim_ledger=[supported_claim],
        decision="proceed",
    )
    brief_dataset = build_creative_brief(
        research_packet=packet_dataset,
        chosen_hook=chosen_hook,
        candidate_id="cand_solid26",
        topic_title="SoLiD26 Solid Electrolyte Dataset Dump and Literature Review",
        topic_summary="Comprehensive dataset benchmark compiling 10,000 battery simulations.",
    )
    assert brief_dataset.is_deferrable is True
    assert "tangible physical problem/mechanism" in brief_dataset.deferral_reason.lower()


def test_06_mission_and_simulation_qualifiers_survive_hook_generation() -> None:
    """Mission and simulation qualifiers must survive into hook dialogue without sounding operational."""
    central_claim = ClaimEvidence(
        claim_id="claim_prima_01",
        claim_text="PRIMA far-infrared telescope concept is proposed to study interstellar water.",
        evidence_references=[],
        status=EvidenceStatus.QUALIFIED,
        qualification="PRIMA proposed concept under study",
        uncertainty_notes="Mission concept not yet approved or launched.",
    )
    packet = ResearchPacket(
        candidate_id="cand_prima",
        central_claim=central_claim,
        claim_ledger=[central_claim],
        decision="proceed",
    )

    # Case A: False operational assertion (violates qualification)
    invalid_hook = HookCandidateDraft(
        id="hook_invalid",
        text="NASA's PRIMA telescope is actively orbiting Earth and now observing deep nebulae.",
        archetype="future_threshold",
        curiosity_gap="What is PRIMA detecting?",
        promised_payoff="Showing its latest orbital images.",
        opening_visual_concept="A telescope orbiting Earth.",
        claim_references=["claim_prima_01"],
        qualification=None,  # Dropped qualifier
    )
    is_valid, errors = validate_hook_candidate(
        hook=invalid_hook,
        research_packet=packet,
        banned_openings=[],
    )
    assert is_valid is False
    assert any(
        "qualification_mismatch" in err or "missing_mandatory_qualifier" in err for err in errors
    )

    # Case B: Qualified proposal framing preserved
    valid_hook = HookCandidateDraft(
        id="hook_valid",
        text="NASA's proposed PRIMA concept telescope could map hidden interstellar water vapor.",
        archetype="future_threshold",
        curiosity_gap="How could a far-infrared concept reveal hidden cosmic water?",
        promised_payoff="Explaining the proposed spectrometer design.",
        opening_visual_concept="Artist concept of the proposed PRIMA telescope.",
        claim_references=["claim_prima_01"],
        qualification="PRIMA proposed concept",
    )
    is_valid_ok, errors_ok = validate_hook_candidate(
        hook=valid_hook,
        research_packet=packet,
        banned_openings=[],
    )
    assert is_valid_ok is True
    assert len(errors_ok) == 0


def test_07_hype_with_unsupported_comparison_is_rejected() -> None:
    """Hype with unsupported comparisons (e.g. 'million times larger', 'defies physics') is rejected."""
    central_claim = ClaimEvidence(
        claim_id="claim_n44",
        claim_text="Superbubble N44 spans 250 light-years across the Large Magellanic Cloud.",
        evidence_references=[],
        status=EvidenceStatus.SUPPORTED,
    )
    packet = ResearchPacket(
        candidate_id="cand_n44",
        central_claim=central_claim,
        claim_ledger=[central_claim],
        decision="proceed",
    )

    # Hype comparison 1: "million times larger"
    hook_hype_1 = HookCandidateDraft(
        id="hook_h1",
        text="This cosmic superbubble is a million times larger than our entire solar system.",
        archetype="scale_shock",
        curiosity_gap="How large is N44?",
        promised_payoff="Scale comparison.",
        opening_visual_concept="Nebula scale.",
        claim_references=["claim_n44"],
    )
    valid_1, errs_1 = validate_hook_candidate(hook_hype_1, packet, banned_openings=[])
    assert valid_1 is False
    assert any("unsupported_hype_comparison" in err for err in errs_1)

    # Hype comparison 2: "defies all physics"
    hook_hype_2 = HookCandidateDraft(
        id="hook_h2",
        text="Astronomers detected a bizarre cosmic structure that defies all known physics.",
        archetype="inverse_reality",
        curiosity_gap="Why does it defy physics?",
        promised_payoff="Explaining the anomaly.",
        opening_visual_concept="Glowing void.",
        claim_references=["claim_n44"],
    )
    valid_2, errs_2 = validate_hook_candidate(hook_hype_2, packet, banned_openings=[])
    assert valid_2 is False
    assert any("unsupported_hype_comparison" in err for err in errs_2)

    # Grounded, hype-free comparison: passes
    hook_clean = HookCandidateDraft(
        id="hook_clean",
        text="A 250-light-year superbubble was carved out by dying stars in our neighbor galaxy.",
        archetype="scale_shock",
        curiosity_gap="What physical force carved a 250-light-year cavity?",
        promised_payoff="Revealing the combined stellar winds.",
        opening_visual_concept="A deep field optical view of N44.",
        claim_references=["claim_n44"],
    )
    valid_clean, errs_clean = validate_hook_candidate(hook_clean, packet, banned_openings=[])
    assert valid_clean is True
    assert len(errs_clean) == 0


def test_08_final_selected_hook_carries_required_claim_caveat_mapping() -> None:
    """The final selected hook carries the required claim/caveat mapping and Python-computed word count."""
    claim_1 = ClaimEvidence(
        claim_id="claim_ngc_gas",
        claim_text="NGC 3344 displays sub-solar gas-phase oxygen metallicity in its outer disc.",
        evidence_references=[],
        status=EvidenceStatus.QUALIFIED,
        qualification="Gas-phase metallicity measured, not stellar iron abundance",
        uncertainty_notes="Dilution model remains a candidate mechanism pending high-resolution spectroscopy.",
    )
    packet = ResearchPacket(
        candidate_id="cand_ngc3344",
        central_claim=claim_1,
        claim_ledger=[claim_1],
        decision="proceed",
    )

    ctx = HookGenerationContext(
        llm_gateway=FixtureLLMProvider(),
        critic_enabled=False,  # deterministic fallback selection
    )

    # Run hook generation
    result = generate_hooks(
        research_packet=packet,
        context=ctx,
        topic_title="NGC 3344 Outer Disc Metallicity",
    )

    assert result.chosen_hook is not None
    chosen = result.chosen_hook

    # Python computes lengths / word count
    assert chosen.word_count is not None
    assert chosen.word_count > 0

    # Claim-to-caveat mapping is explicitly populated
    assert chosen.claim_caveat_mapping is not None
    assert len(chosen.claim_caveat_mapping) > 0

    # Verify claim caveats contain the required qualification and uncertainty notes
    for _cid, caveats in chosen.claim_caveat_mapping.items():
        assert len(caveats) > 0
        assert any(
            "gas-phase" in cav.lower() or "dilution" in cav.lower() or "metallicity" in cav.lower()
            for cav in caveats
        )


def test_09_arxiv_triage_preserves_mathematical_text_and_observational_context() -> None:
    """arXiv triage assesses visual fit without crude censorship of 'parameter' or 'spectral'."""
    filter_soft = AcademicFilter(mode="soft")

    # Observational spectroscopy paper mentioning 'spectral analysis' and 'parameter'
    title = "Atmospheric Water Vapor and Temperature Parameters on Gliese 1214 b"
    summary = (
        "Transmission spectral analysis using JWST NIRSpec reveals H2O absorption features "
        "and constrains atmospheric metallicity to [M/H] > 2.0 with bound Q_gas < 1."
    )
    result = filter_soft.evaluate(title=title, summary=summary, source_name="arxiv_astrophysics")

    # Must pass and route through explainability/visual fit assessment
    assert result.passed is True
    assert result.visual_fit_assessment is not None
    assert result.visual_fit_assessment["is_visually_viable"] is True
    assert result.visual_fit_assessment["preserves_math"] is True
    assert result.visual_fit_assessment["contextual_justification"] != ""
    assert "observational" in result.visual_fit_assessment["contextual_justification"]
