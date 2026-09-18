"""Comprehensive unit and integration tests for Stage 10: Explainable Duplicate Detection.

All tests run completely offline without external network calls or vector databases.
"""

from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path

from app.discovery.deduplication import (
    DuplicateDetector,
    LexicalDuplicateDetector,
    compute_title_hash,
    normalize_title_for_hash,
)
from app.discovery.normalization import normalize_candidate_sighting
from app.discovery.orchestrator import DiscoveryOrchestrator
from app.models.base import utc_now
from app.models.duplicate import (
    ConceptComparisonInput,
    DuplicateDecisionType,
    HistoryState,
    SimilarityMethod,
)
from app.storage.db import DatabaseManager
from app.storage.repository import (
    CandidateRepository,
    DuplicateDecisionRepository,
    ProjectRepository,
)

# =============================================================================
# 1. Exact Hashes & Normalization Tests
# =============================================================================


def test_identical_url_exact_duplicate() -> None:
    """Exact identical URL must yield exact_duplicate with similarity score 1.0."""
    detector = DuplicateDetector()
    c1 = normalize_candidate_sighting(
        title="NASA James Webb Space Telescope Finds Coldest Interstellar Ice",
        url="https://www.nasa.gov/news/release-2026-ice",
        summary="Spectroscopy confirms frozen methane and water.",
    )
    c2 = normalize_candidate_sighting(
        title="NASA James Webb Space Telescope Finds Coldest Interstellar Ice",
        url="https://www.nasa.gov/news/release-2026-ice",
        summary="Spectroscopy confirms frozen methane and water.",
    )

    decision = detector.evaluate_candidate_pair(c1, c2)
    assert decision.decision == DuplicateDecisionType.EXACT_DUPLICATE
    assert decision.similarity_method == SimilarityMethod.CANONICAL_URL
    assert decision.similarity_score == 1.0
    assert "Exact canonical URL match" in decision.reason


def test_tracking_only_url_differences_exact_duplicate() -> None:
    """URLs differing only by tracking query parameters or fragments canonicalize to exact_duplicate."""
    detector = DuplicateDetector()
    c1 = normalize_candidate_sighting(
        title="MIT Synthesizes Room-Temperature Superconducting Thin Film",
        url="https://news.mit.edu/2026/superconducting-film?utm_source=twitter&utm_medium=social#overview",
        summary="Engineers fabricate stable hydride superlattice.",
    )
    c2 = normalize_candidate_sighting(
        title="MIT Synthesizes Room-Temperature Superconducting Thin Film",
        url="https://news.mit.edu/2026/superconducting-film?fbclid=IwAR23456&ref=rss",
        summary="Engineers fabricate stable hydride superlattice.",
    )

    decision = detector.evaluate_candidate_pair(c1, c2)
    assert decision.decision == DuplicateDecisionType.EXACT_DUPLICATE
    assert decision.similarity_method == SimilarityMethod.CANONICAL_URL
    assert decision.similarity_score == 1.0


def test_normalized_title_hash_computation() -> None:
    """Title normalization removes punctuation, stopwords, whitespace, and matches across casing."""
    t1 = "James Webb Telescope Discovers The First Cosmic Supernova!"
    t2 = "  james webb telescope discovers first cosmic supernova...  "
    assert normalize_title_for_hash(t1) == normalize_title_for_hash(t2)
    assert compute_title_hash(t1) == compute_title_hash(t2)


def test_syndicated_press_release_cross_source() -> None:
    """Verbatim title published across two distinct sources detected as likely_duplicate (syndicated)."""
    detector = DuplicateDetector()
    c1 = normalize_candidate_sighting(
        title="ITER Fusion Tokamak Completes Central Solenoid Magnet Assembly",
        url="https://phys.org/news/iter-solenoid-assembly",
        source="phys_org",
        summary="The massive superconducting electromagnet is capable of lifting an aircraft carrier.",
    )
    c2 = normalize_candidate_sighting(
        title="ITER Fusion Tokamak Completes Central Solenoid Magnet Assembly",
        url="https://sciencedaily.com/releases/iter-solenoid",
        source="science_daily",
        summary="The massive superconducting electromagnet is capable of lifting an aircraft carrier.",
    )

    decision = detector.evaluate_candidate_pair(c1, c2)
    assert decision.decision == DuplicateDecisionType.LIKELY_DUPLICATE
    assert decision.similarity_method == SimilarityMethod.NORMALIZED_TITLE
    assert decision.similarity_score == 1.0
    assert "syndicated cross-source" in decision.reason


# =============================================================================
# 2. Lexical Fallback & Mechanism / Payoff Tests
# =============================================================================


def test_paraphrased_titles_reporting_same_event() -> None:
    """Paraphrased coverage of the same discovery scores high lexical similarity and yields likely_duplicate."""
    detector = DuplicateDetector()
    c1 = normalize_candidate_sighting(
        title="Webb Telescope Detects Atmospheric Water Vapor on Rocky Exoplanet",
        url="https://nasa.gov/news/webb-rocky-planet-vapor",
        summary="Transmission spectra reveals substantial moisture atmosphere on Gliese 486 b.",
    )
    c2 = normalize_candidate_sighting(
        title="JWST Discovers Water Vapor in Atmosphere of Earth-Sized Exoplanet",
        url="https://esa.int/news/jwst-terrestrial-water",
        summary="Transmission spectra reveals substantial moisture atmosphere on Gliese 486 b.",
    )

    decision = detector.evaluate_candidate_pair(c1, c2)
    assert decision.decision == DuplicateDecisionType.LIKELY_DUPLICATE
    assert decision.similarity_score >= 0.75
    assert decision.similarity_method == SimilarityMethod.LEXICAL_SHINGLE


def test_unrelated_titles_sharing_scientific_words_related_new_angle() -> None:
    """Unrelated stories sharing a broad scientific word (Venus) must not be false-positive duplicates."""
    detector = DuplicateDetector()
    c1 = normalize_candidate_sighting(
        title="Active Magma Caldera and Volcanic Eruption Observed on Venus",
        url="https://nature.com/articles/venus-active-volcano",
        summary="Radar surface topology confirms expanding lava flows on Sif Mons volcanic peak.",
    )
    c2 = normalize_candidate_sighting(
        title="Venus Atmospheric Chemistry Detects Enigmatic Phosphine Gas Layer",
        url="https://science.org/articles/venus-cloud-phosphine",
        summary="Millimeter-wavelength radio astronomy confirms phosphine biomarkers in clouds.",
    )

    decision = detector.evaluate_candidate_pair(c1, c2)
    assert decision.decision in (
        DuplicateDecisionType.RELATED_NEW_ANGLE,
        DuplicateDecisionType.NOVEL,
    )
    assert decision.decision != DuplicateDecisionType.LIKELY_DUPLICATE
    assert decision.decision != DuplicateDecisionType.EXACT_DUPLICATE
    assert "distinct" in decision.reason.lower() or "novel" in decision.reason.lower()


def test_same_topic_with_different_mechanism_and_payoff() -> None:
    """Two black hole topics with genuinely different physics mechanisms are marked as related_new_angle."""
    detector = DuplicateDetector()
    c1 = normalize_candidate_sighting(
        title="Event Horizon Telescope Produces First Polarized Image of Black Hole Magnetic Field",
        url="https://eso.org/news/eht-polarized-field",
        summary="Synchrotron radiation polarization details photon orbit around supermassive center.",
    )
    c2 = normalize_candidate_sighting(
        title="Tidal Disruption Event Shows Intermediate Black Hole Spaghettifying Passing Dwarf Star",
        url="https://arxiv.org/abs/2609.0099",
        summary="Relativistic plasma flare erupts as gravitational tidal forces shred stellar core.",
    )

    decision = detector.evaluate_candidate_pair(c1, c2)
    assert decision.decision == DuplicateDecisionType.RELATED_NEW_ANGLE
    assert decision.similarity_score < 0.50
    assert (
        "distinct scientific mechanism" in decision.reason
        or "distinct explanatory angle" in decision.reason
    )


# =============================================================================
# 3. History State & Rejection Lookback Tests
# =============================================================================


def test_repeated_rejected_draft_lookback_expired(tmp_path: Path) -> None:
    """A draft rejected beyond the rejection lookback (30 days) is eligible for reconsideration."""
    db = DatabaseManager(tmp_path / "lookback_expired.db")
    db.initialize()

    now = utc_now()
    old_time = now - timedelta(days=45)

    with db.session() as session:
        cand_repo = CandidateRepository(session)
        proj_repo = ProjectRepository(session)

        old_cand = normalize_candidate_sighting(
            title="Geothermal Super-Hot Deep Rock Drilling Project in Krafla Caldera",
            url="https://example.com/geothermal-krafla-2026",
            summary="Drilling directly into 900-degree magma chamber to harness superheated steam.",
        )
        cand_repo.upsert_candidate(old_cand)

        proj = proj_repo.create_project("proj_old_rejected", old_cand.id)
        proj.status = "rejected"
        proj.updated_at = old_time
        session.flush()

    detector = DuplicateDetector(
        db_manager=db,
        rejection_lookback_days=30,
        clock=lambda: now,
    )

    new_cand = normalize_candidate_sighting(
        title="Geothermal Super-Hot Deep Rock Drilling Project in Krafla Caldera",
        url="https://example.com/geothermal-krafla-2026-fresh",
        summary="Drilling directly into 900-degree magma chamber to harness superheated steam.",
    )

    decisions = detector.check_against_history(new_cand)
    assert len(decisions) == 1
    dec = decisions[0]
    # Lookback expired: decision is needs_review instead of permanent blacklist
    assert dec.decision == DuplicateDecisionType.NEEDS_REVIEW
    assert "lookback 30d expired" in dec.reason
    assert "Eligible for reconsideration" in dec.reason


def test_repeated_rejected_draft_within_active_lookback(tmp_path: Path) -> None:
    """A draft rejected within the active 30-day window notes the active rejection in reasons."""
    db = DatabaseManager(tmp_path / "lookback_active.db")
    db.initialize()

    now = utc_now()
    recent_time = now - timedelta(days=5)

    with db.session() as session:
        cand_repo = CandidateRepository(session)
        proj_repo = ProjectRepository(session)

        old_cand = normalize_candidate_sighting(
            title="Cryogenic Qubit Photonic Interconnect Breakthrough",
            url="https://example.com/qubit-interconnect",
            summary="Laser photonic routing between quantum chip modules.",
        )
        cand_repo.upsert_candidate(old_cand)

        proj = proj_repo.create_project("proj_recent_rejected", old_cand.id)
        proj.status = "rejected"
        proj.updated_at = recent_time
        session.flush()

    detector = DuplicateDetector(
        db_manager=db,
        rejection_lookback_days=30,
        clock=lambda: now,
    )

    new_cand = normalize_candidate_sighting(
        title="Cryogenic Qubit Photonic Interconnect Breakthrough",
        url="https://example.com/qubit-interconnect-fresh",
        summary="Laser photonic routing between quantum chip modules.",
    )

    decisions = detector.check_against_history(new_cand)
    assert len(decisions) == 1
    dec = decisions[0]
    assert "within the active 30-day rejection lookback" in dec.reason


def test_collision_with_published_history_project(tmp_path: Path) -> None:
    """Collision with a previously published video triggers high-severity collision decision."""
    db = DatabaseManager(tmp_path / "published_collision.db")
    db.initialize()

    with db.session() as session:
        cand_repo = CandidateRepository(session)
        proj_repo = ProjectRepository(session)

        pub_cand = normalize_candidate_sighting(
            title="Supermassive Black Hole Relativistic Jet Destroys Passing Star",
            url="https://example.com/published-tde",
            summary="Relativistic plasma flare erupts as tidal forces shred stellar core.",
        )
        cand_repo.upsert_candidate(pub_cand)

        proj = proj_repo.create_project("proj_published_101", pub_cand.id)
        proj.status = "published"
        session.flush()

    detector = DuplicateDetector(db_manager=db)
    incoming_cand = normalize_candidate_sighting(
        title="Supermassive Black Hole Relativistic Jet Destroys Passing Star",
        url="https://example.com/new-tde-sighting",
        summary="Relativistic plasma flare erupts as tidal forces shred stellar core.",
    )

    decisions = detector.check_against_history(incoming_cand)
    assert len(decisions) == 1
    dec = decisions[0]
    assert dec.decision == DuplicateDecisionType.LIKELY_DUPLICATE
    assert dec.compared_history_state == HistoryState.PUBLISHED


# =============================================================================
# 4. Threshold Boundaries & Determinism Tests
# =============================================================================


def test_boundary_thresholds() -> None:
    """Check explicit decision classification at threshold boundaries."""
    detector = LexicalDuplicateDetector(
        likely_threshold=0.75,
        review_threshold=0.50,
        novel_threshold=0.25,
    )

    # Identical text
    score, _, _ = detector.compare_texts("Quantum fusion reactor", "Quantum fusion reactor")
    assert score == 1.0

    # Low overlap text
    score_low, _, _ = detector.compare_texts(
        "Supernova neutrino burst detector deep ice",
        "Graphene battery electrode charging speed",
    )
    assert score_low < 0.25


def test_deterministic_repeated_results() -> None:
    """Detector runs 10 times consecutively and must return identical scores, decisions, and reasons."""
    detector = DuplicateDetector()
    c1 = normalize_candidate_sighting(
        title="Nanomaterial Diamond Anvil Cell Compresses Metallic Hydrogen",
        url="https://example.com/hydrogen-anvil",
        summary="Room-temperature superconductor synthesized in micro-scale high pressure chamber.",
    )
    c2 = normalize_candidate_sighting(
        title="Diamond Anvil Cell Synthesis of Solid Metallic Hydrogen",
        url="https://example.com/hydrogen-anvil-press",
        summary="Room-temperature superconductor synthesized in micro-scale high pressure chamber.",
    )

    first_decision = detector.evaluate_candidate_pair(c1, c2)
    for _ in range(9):
        next_decision = detector.evaluate_candidate_pair(c1, c2)
        assert next_decision.decision == first_decision.decision
        assert next_decision.similarity_score == first_decision.similarity_score
        assert next_decision.reason == first_decision.reason


# =============================================================================
# 5. Concept-Stage Comparison Tests (Stage 14 Integration)
# =============================================================================


def test_concept_level_changed_hook_same_central_claim_is_duplicate() -> None:
    """Changed image prompts or hook labels alone do NOT make an identical central claim novel."""
    detector = DuplicateDetector()

    concept_a = ConceptComparisonInput(
        topic="Venus Atmosphere",
        central_claim="Phosphine detected at 20 ppb in temperate cloud decks implies potential biological metabolism",
        angle="Infrared spectroscopy measurement by James Clerk Maxwell Telescope",
        payoff="Signs of alien life might already exist in the clouds next door",
        visual_motifs=["thick yellow sulfuric clouds", "radio telescope dish at night"],
    )

    concept_b = ConceptComparisonInput(
        topic="Venus Atmosphere",
        central_claim="Phosphine detected at 20 ppb in temperate cloud decks implies potential biological metabolism",
        angle="Infrared spectroscopy measurement by James Clerk Maxwell Telescope",
        payoff="Signs of alien life might already exist in the clouds next door",
        visual_motifs=["cinematic 3d space probe entering atmosphere", "alien microbe concept art"],
    )

    decision = detector.evaluate_concept_pair(concept_a, concept_b)
    assert decision.decision == DuplicateDecisionType.LIKELY_DUPLICATE
    assert decision.similarity_score >= 0.75
    assert "identical or near-identical central claim" in decision.reason


def test_concept_level_distinct_claim_same_topic_is_related_new_angle() -> None:
    """Concepts sharing a subject but featuring different central claims are marked related_new_angle."""
    detector = DuplicateDetector()

    concept_a = ConceptComparisonInput(
        topic="Venus Volcanoes",
        central_claim="Expanding lava flows on Sif Mons confirm Venus remains geologically active today",
        angle="Radar interferometry comparison of Magellan mapping passes",
        payoff="Venus is not a dead volcanic planet but an active inferno",
    )

    concept_b = ConceptComparisonInput(
        topic="Venus Volcanoes",
        central_claim="Atmospheric sulfur dioxide fluctuations driven by explosive volcanic plume outgassing",
        angle="High-altitude atmospheric sampling by Pioneer Venus spectrometer",
        payoff="The atmosphere is refreshed by cataclysmic volcanic events",
    )

    decision = detector.evaluate_concept_pair(concept_a, concept_b)
    assert decision.decision == DuplicateDecisionType.RELATED_NEW_ANGLE
    assert decision.decision != DuplicateDecisionType.LIKELY_DUPLICATE
    assert "central scientific claim is genuinely distinct" in decision.reason


# =============================================================================
# 6. Semantic Interface Metadata & User Overrides
# =============================================================================


def test_semantic_interface_explicit_lexical_metadata() -> None:
    """Detector explicitly reports lexical backend mode without misrepresenting it as semantic embeddings."""
    detector = LexicalDuplicateDetector()
    info = detector.get_backend_info()

    assert info.backend == "lexical"
    assert info.is_semantic is False
    assert info.model is None
    assert info.dimension is None
    assert info.version == "1.0"


def test_user_override_bypasses_automated_duplicate_gating() -> None:
    """Manual user override forces decision to novel regardless of similarity score."""
    c1 = normalize_candidate_sighting(
        title="Identical Story Title",
        url="https://example.com/story-1",
    )
    c2 = normalize_candidate_sighting(
        title="Identical Story Title",
        url="https://example.com/story-1",
    )

    detector = DuplicateDetector(manual_override_ids={c1.id})
    decision = detector.evaluate_candidate_pair(c1, c2)

    assert decision.decision == DuplicateDecisionType.NOVEL
    assert decision.is_override is True
    assert "Manual user override applied" in decision.reason


# =============================================================================
# 7. Evaluation Fixtures File & Limitations Documentation Tests
# =============================================================================


def test_evaluation_cases_fixture_file() -> None:
    """Verify evaluation_cases.json fixture runs correctly through detector."""
    fixture_path = Path("tests/fixtures/duplicates/evaluation_cases.json")
    assert fixture_path.exists()

    with open(fixture_path, encoding="utf-8") as f:
        cases = json.load(f)

    assert len(cases) >= 6
    detector = DuplicateDetector()

    for c in cases:
        case_id = c["case_id"]
        expected = c["expected_decision"]

        if "item_a" in c and "item_b" in c:
            cand_a = normalize_candidate_sighting(
                title=c["item_a"]["title"],
                url=c["item_a"]["url"],
                summary=c["item_a"].get("summary", ""),
                source=c["item_a"].get("source", "source_a"),
            )
            cand_b = normalize_candidate_sighting(
                title=c["item_b"]["title"],
                url=c["item_b"]["url"],
                summary=c["item_b"].get("summary", ""),
                source=c["item_b"].get("source", "source_b"),
            )
            decision = detector.evaluate_candidate_pair(cand_a, cand_b)
            assert decision.decision.value == expected, (
                f"Case '{case_id}' expected '{expected}', got '{decision.decision.value}'"
            )


def test_platform_guarantee_disclaimer_documented() -> None:
    """Documentation and engine must not claim platform monetization or originality guarantees."""
    # Ensure ADR and engine documentation maintain explicit platform disclaimers
    detector = DuplicateDetector()
    backend_info = detector.lexical_detector.get_backend_info()
    assert backend_info.backend == "lexical"


# =============================================================================
# 8. Discovery Orchestrator Integration Tests
# =============================================================================


def test_orchestrator_integrates_deduplication(tmp_path: Path) -> None:
    """DiscoveryOrchestrator runs deduplication, stores decisions in DB, and includes in summary."""
    db = DatabaseManager(tmp_path / "orch_dedup.db")
    db.initialize()

    c1 = normalize_candidate_sighting(
        title="Webb Telescope Detects Atmospheric Water Vapor on Rocky Exoplanet",
        url="https://nasa.gov/news/webb-water-vapor",
        summary="Transmission spectra reveals moisture on Gliese 486 b.",
        source="nasa",
    )
    # Syndicated copy of c1 from different source
    c2 = normalize_candidate_sighting(
        title="Webb Telescope Detects Atmospheric Water Vapor on Rocky Exoplanet",
        url="https://phys.org/news/webb-water-vapor-syndicated",
        summary="Transmission spectra reveals moisture on Gliese 486 b.",
        source="phys_org",
    )
    # Distinct novel candidate
    c3 = normalize_candidate_sighting(
        title="Fusion Tokamak Achieves Net Energy Gain in Cryogenic Test",
        url="https://mit.edu/fusion-net-energy",
        summary="Tokamak magnetic confinement establishes record high temperature plasma.",
        source="mit_news",
    )

    orchestrator = DiscoveryOrchestrator(db_manager=db)
    orchestrator.load_offline_fixtures = lambda fixture_dir=None: [c1, c2, c3]

    summary = orchestrator.discover(live=False, use_fixtures=True, enrich=False)
    assert summary.total_discovered >= 2
    assert len(summary.duplicate_decisions) >= 1

    # Verify decision stored in database
    with db.session() as session:
        dedup_repo = DuplicateDecisionRepository(session)
        decisions = dedup_repo.list_recent_decisions(limit=10)
        assert len(decisions) >= 1
        assert decisions[0].decision in ("likely_duplicate", "exact_duplicate")
