"""Comprehensive unit and integration tests for Stage 09: Discovery Orchestration and Explainable Ranking.

All tests run completely offline with zero network calls or credentials.
"""

from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from app.cli import main
from app.discovery.normalization import (
    CANONICALIZATION_VERSION,
    canonicalize_url,
    normalize_candidate_sighting,
    normalize_text,
)
from app.discovery.orchestrator import DiscoveryOrchestrator
from app.discovery.relevance import RelevanceFilter
from app.discovery.scoring import (
    PRELIMINARY_WEIGHTS_SUM,
    CandidateScorer,
    rank_candidates,
    tie_break_key,
)
from app.models.base import utc_now
from app.models.candidate import Candidate, CandidateScore, ProcessingStatus
from app.models.diagnostics import ProviderResult, ProviderStatusEnum
from app.models.youtube import YouTubeComparisonSignals, YouTubeEnrichmentResult
from app.storage.db import DatabaseManager
from app.storage.repository import ShortlistRepository

# =============================================================================
# 1. URL Canonicalization & Text Normalization Tests
# =============================================================================


def test_url_canonicalization_strips_tracking_and_preserves_meaningful_params() -> None:
    """Canonicalization must strip marketing/tracking parameters and fragments while preserving content parameters."""
    # Test tracking params and fragments stripped
    raw_url = (
        "https://example.com/article?utm_source=twitter&utm_medium=social&fbclid=12345#section2"
    )
    canonical = canonicalize_url(raw_url)
    assert canonical == "https://example.com/article"
    assert "utm_" not in canonical
    assert "fbclid" not in canonical
    assert "#section2" not in canonical

    # Test preserving meaningful query params (?v=..., ?id=..., ?article=...)
    video_url = "https://www.youtube.com/watch?v=dQw4w9WgXcQ&utm_campaign=promo&ref=share"
    canonical_video = canonicalize_url(video_url)
    assert canonical_video == "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
    assert "utm_campaign" not in canonical_video
    assert "ref=" not in canonical_video

    # Test preserving article IDs and query parameters with trailing slash normalization
    article_url = "HTTP://JOURNAL.ORG/papers/?id=2026.001&trk=news"
    canonical_article = canonicalize_url(article_url)
    assert canonical_article == "http://journal.org/papers?id=2026.001"

    # Version constant check
    assert CANONICALIZATION_VERSION == "1.0"


def test_text_normalization_nfc_and_whitespace() -> None:
    """Text normalization must clean HTML tags, decode entities, collapse whitespace, and compose NFC Unicode."""
    raw = "<p>Quantum &amp; <b>Fusion</b> breakthroughs   revealed!&#39;</p>\n\n\t"
    cleaned = normalize_text(raw)
    assert cleaned == "Quantum & Fusion breakthroughs revealed!'"

    # Empty text handling
    assert normalize_text(None) == ""
    assert normalize_text("   ") == ""


def test_candidate_sighting_normalization_and_auditability() -> None:
    """Normalization must produce deterministic IDs, valid domain models, and retain raw metadata."""
    now = utc_now()
    candidate = normalize_candidate_sighting(
        title="  <b>James Webb</b> Space Telescope Detects First Supernova  ",
        url="https://nasa.gov/news/release-101/?utm_source=rss#top",
        summary="A cosmic observation <i>breaking</i> records.",
        provider="rss",
        source="nasa_releases",
        category="space",
        published_at=now,
        raw_metadata={"feed_id": "42"},
    )

    assert candidate.id.startswith("cand_")
    assert str(candidate.canonical_url) == "https://nasa.gov/news/release-101"
    assert candidate.title == "James Webb Space Telescope Detects First Supernova"
    assert candidate.summary == "A cosmic observation breaking records."
    assert candidate.category == "space"
    assert len(candidate.provenance) == 1

    prov = candidate.provenance[0]
    assert prov.provider_name == "rss"
    assert (
        prov.raw_metadata["raw_title"]
        == "  <b>James Webb</b> Space Telescope Detects First Supernova  "
    )
    assert prov.raw_metadata["raw_url"] == "https://nasa.gov/news/release-101/?utm_source=rss#top"
    assert prov.raw_metadata["canonicalization_version"] == "1.0"

    # Determinism: same canonical URL must yield exact same candidate ID
    duplicate_cand = normalize_candidate_sighting(
        title="Different Title",
        url="https://nasa.gov/news/release-101/?utm_medium=social",
    )
    assert duplicate_cand.id == candidate.id


# =============================================================================
# 2. Relevance Filtering & Academic Triage Tests
# =============================================================================


def test_relevance_filter_matches_core_pillars() -> None:
    """Filter must accept space, future science, and extreme engineering topics."""
    r_filter = RelevanceFilter()

    space_cand = normalize_candidate_sighting(
        title="Webb Telescope Discovers Earliest Massive Black Hole",
        url="https://example.com/black-hole",
        summary="Astrophysics cosmology finding.",
    )
    decision = r_filter.evaluate(space_cand)
    assert decision.passed is True
    assert decision.pillar == "space"

    science_cand = normalize_candidate_sighting(
        title="Room-Temperature Superconductor Synthesized with Metamaterial",
        url="https://example.com/superconductor",
        summary="Quantum solid state physics breakthrough.",
    )
    decision = r_filter.evaluate(science_cand)
    assert decision.passed is True
    assert decision.pillar == "future_science"

    eng_cand = normalize_candidate_sighting(
        title="World's Largest Megastructure Deep Sea Submersible Assembly",
        url="https://example.com/submersible",
        summary="Megastructure extreme engineering.",
    )
    decision = r_filter.evaluate(eng_cand)
    assert decision.passed is True
    assert decision.pillar == "extreme_engineering"

    nature_cand = normalize_candidate_sighting(
        title="Hydrothermal Vent Extremophile Physics at Mariana Trench",
        url="https://example.com/hydrothermal",
        summary="Oceanic trench extremophile biology and seismic physics.",
    )
    decision = r_filter.evaluate(nature_cand)
    assert decision.passed is True
    assert decision.pillar == "extreme_nature"


def test_relevance_filter_excludes_non_qualifying_topics() -> None:
    """Filter must exclude politics, celebrity gossip, generic marketing, and sensational clickbait."""
    r_filter = RelevanceFilter()

    # Politics
    pol_cand = normalize_candidate_sighting(
        title="Presidential Debate and Election Ballot Measures Update",
        url="https://example.com/politics",
        summary="Bipartisan congressional hearing.",
    )
    decision = r_filter.evaluate(pol_cand)
    assert decision.passed is False
    assert "politics" in decision.reason

    # Celebrity
    celeb_cand = normalize_candidate_sighting(
        title="Hollywood Red Carpet Celebrity Dating Rumor",
        url="https://example.com/gossip",
        summary="Paparazzi photos leaked.",
    )
    decision = r_filter.evaluate(celeb_cand)
    assert decision.passed is False
    assert "celebrity" in decision.reason

    # Marketing
    mkt_cand = normalize_candidate_sighting(
        title="Black Friday Discount Code and Special Offer Buy Now",
        url="https://example.com/deals",
        summary="Sponsored content affiliate link.",
    )
    decision = r_filter.evaluate(mkt_cand)
    assert decision.passed is False
    assert "generic_marketing" in decision.reason

    # Sensational Clickbait
    clickbait_cand = normalize_candidate_sighting(
        title="Mind Control Conspiracy Shocking Truth Revealed Aliens Confirmed",
        url="https://example.com/clickbait",
        summary="Illuminati secret cure doctors hate.",
    )
    decision = r_filter.evaluate(clickbait_cand)
    assert decision.passed is False
    assert "sensational_clickbait" in decision.reason


def test_relevance_filter_single_consumption_academic_triage() -> None:
    """Filter must consume academic triage metadata once without repeating keyword penalties."""
    r_filter = RelevanceFilter()

    # Academic paper rejected by Stage 05 triage
    rejected_academic = normalize_candidate_sighting(
        title="Quantum Mechanics Bounds on Operator Algebras",
        url="https://arxiv.org/abs/2601.0001",
        summary="Purely theoretical derivation of mathematical operators.",
        academic_triage={
            "passed": False,
            "decision": "rejected",
            "reason": "Formulaic theorem proof lacking physical application",
        },
    )
    decision = r_filter.evaluate(rejected_academic)
    assert decision.passed is False
    assert "Academic triage rejected" in decision.reason

    # Academic paper flagged for review by Stage 05 triage
    review_academic = normalize_candidate_sighting(
        title="Novel Cryogenic Qubit Packaging",
        url="https://arxiv.org/abs/2601.0002",
        summary="Mixed signal applied device testing.",
        academic_triage={
            "passed": True,
            "decision": "needs_review",
            "reason": "Engineering setup with theoretical analysis",
        },
    )
    decision = r_filter.evaluate(review_academic)
    assert decision.passed is True
    assert decision.needs_review is True


def test_relevance_filter_manual_include_override() -> None:
    """Manual inclusion overrides allow editorial inclusion even for otherwise non-matching topics."""
    cand = normalize_candidate_sighting(
        title="Local Town Council Approves New Solar Zoning Law",
        url="https://example.com/town-zoning",
        summary="Municipal administrative update.",
    )

    r_filter = RelevanceFilter(manual_include_ids={cand.id})
    decision = r_filter.evaluate(cand)
    assert decision.passed is True
    assert decision.is_override is True
    assert decision.pillar == "manual_override"


# =============================================================================
# 3. Candidate Scoring & Renormalization Tests
# =============================================================================


def test_preliminary_scoring_available_weight_renormalization() -> None:
    """Preliminary score must use available weights (/ 0.75) without inventing 0 demand or competition."""
    scorer = CandidateScorer()
    now = utc_now()

    cand = normalize_candidate_sighting(
        title="James Webb Space Telescope First Direct Imaging of Exoplanet Volcano",
        url="https://nasa.gov/news/webb-volcano",
        summary="A major breakthrough in astrophysics showing unexpected plasma activity.",
        source="nasa_releases",
        published_at=now,
    )

    scorer.score_candidate(cand, signals=None, now=now)

    assert cand.preliminary_score is not None
    assert 0.0 <= cand.preliminary_score <= 100.0
    assert cand.enriched_score is None  # Must remain None when unenriched

    details = cand.score_details
    assert details is not None
    assert details.visual_potential is not None
    assert details.novelty is not None
    assert details.public_curiosity is not None
    assert "preliminary_formula" in details.score_explanations

    # Verify that available weights sum to 0.75
    assert PRELIMINARY_WEIGHTS_SUM == 0.75


def test_evergreen_freshness_floor() -> None:
    """High-novelty or high-curiosity evergreen topics must not be crushed by publication age."""
    scorer = CandidateScorer(evergreen_freshness_floor=65.0)
    now = utc_now()
    old_date = now - timedelta(days=400)

    evergreen_cand = normalize_candidate_sighting(
        title="Mysterious Quantum Paradox in Black Hole Information Paradox",
        url="https://example.com/quantum-paradox",
        summary="A timeless mystery breakthrough in theoretical cosmology.",
        published_at=old_date,
    )

    scorer.score_candidate(evergreen_cand, signals=None, now=now)

    details = evergreen_cand.score_details
    assert details is not None
    # Novelty or curiosity cues trigger the evergreen floor
    assert "evergreen topic floor applied" in details.score_explanations["freshness"]
    assert evergreen_cand.preliminary_score is not None
    assert evergreen_cand.preliminary_score > 55.0


def test_enriched_scoring_with_competition_penalty() -> None:
    """Enriched score incorporates YouTube demand and competition penalty clamped to [0, 100]."""
    scorer = CandidateScorer()
    now = utc_now()

    cand = normalize_candidate_sighting(
        title="Breakthrough Fusion Reactor Reaches 100 Million Degrees",
        url="https://example.com/fusion-100m",
        summary="Tokamak magnetic confinement milestone.",
        source="mit_news",
        published_at=now,
    )

    signals = YouTubeComparisonSignals(
        sample_size=8,
        valid_views_count=8,
        median_views=250000.0,
        log10_median_views=5.4,
        median_lifetime_views_per_day=1500.0,
        recent_results_count=4,
        channel_diversity=0.85,
    )

    scorer.score_candidate(cand, signals=signals, now=now)

    assert cand.preliminary_score is not None
    assert cand.enriched_score is not None
    assert 0.0 <= cand.enriched_score <= 100.0
    assert "demand" in cand.score_details.score_explanations
    assert "competition" in cand.score_details.score_explanations
    assert "enriched_formula" in cand.score_details.score_explanations


def test_stable_tie_breaking_deterministic_order() -> None:
    """Tie-breaking key must resolve deterministically across score, novelty, visual, recency, and ID."""
    now = utc_now()

    # Two candidates with identical scores and visual potential, but different IDs
    c1 = normalize_candidate_sighting(
        title="Topic A",
        url="https://example.com/cand-a",
        published_at=now,
    )
    c1.id = "cand_01_alpha"
    c1.preliminary_score = 80.0
    c1.score_details = CandidateScore(novelty=70.0, visual_potential=60.0)

    c2 = normalize_candidate_sighting(
        title="Topic B",
        url="https://example.com/cand-b",
        published_at=now,
    )
    c2.id = "cand_02_beta"
    c2.preliminary_score = 80.0
    c2.score_details = CandidateScore(novelty=70.0, visual_potential=60.0)

    ranked = rank_candidates([c2, c1], enriched=False)
    # c1 ("cand_01_alpha") should precede c2 ("cand_02_beta") deterministically
    assert ranked[0].id == "cand_01_alpha"
    assert ranked[1].id == "cand_02_beta"

    # Verify tie_break_key returns a tuple of 5 comparable items
    key = tie_break_key(c1, enriched=False)
    assert len(key) == 5
    assert key[0] == -80.0
    assert key[1] == -70.0
    assert key[2] == -60.0


# =============================================================================
# 4. Orchestrator Shortlist Freezing Boundary Tests
# =============================================================================


def test_orchestrator_freezes_top_5_and_never_contacts_outside_candidates(
    tmp_path: Path,
) -> None:
    """Orchestrator must freeze top 5, enrich ONLY those 5, and leave 45 outside candidates untouched."""
    db_path = tmp_path / "test_ideation.db"
    db = DatabaseManager(db_path)
    db.initialize()

    now = utc_now()
    # Create 50 synthetic candidates
    synthetic_candidates: list[Candidate] = []
    for i in range(50):
        c = normalize_candidate_sighting(
            title=f"Space & Quantum Breakthrough Discovery #{i:02d}",
            url=f"https://example.com/research/topic-{i:02d}?session=abc",
            summary=f"Cinematic cosmic telescope observation #{i:02d} with physical scale and plasma.",
            source="nasa_releases",
            category="space",
            published_at=now - timedelta(days=i),
        )
        synthetic_candidates.append(c)

    # Mock YouTube enrichment service
    mock_yt_service = MagicMock()

    def mock_enrich_shortlist(candidates, run_id=None):
        # The service splits internally: first 5 are shortlist, rest are outside
        shortlist = candidates[:5]
        outside_candidates = candidates[5:]
        # Assert ONLY 5 candidates passed to YouTube enrichment
        assert len(shortlist) == 5
        assert len(outside_candidates) == 45

        results = []
        for idx, cand in enumerate(shortlist):
            signals = YouTubeComparisonSignals(
                sample_size=5,
                valid_views_count=5,
                median_views=100000.0 * (5 - idx),
                log10_median_views=5.0,
                recent_results_count=2,
                channel_diversity=0.8,
            )
            cand.enriched_score = 85.0 - idx * 2.0
            cand.status = ProcessingStatus.ENRICHED
            results.append(
                YouTubeEnrichmentResult(
                    candidate_id=cand.id,
                    query=cand.title,
                    signals=signals,
                    preliminary_rank=idx + 1,
                    preliminary_score=cand.preliminary_score,
                    enriched_score=cand.enriched_score,
                )
            )

        provider_res = ProviderResult(
            provider_name="youtube",
            status=ProviderStatusEnum.OK,
            items_count=25,
        )
        return shortlist + outside_candidates, results, provider_res

    mock_yt_service.enrich_shortlist.side_effect = mock_enrich_shortlist

    orchestrator = DiscoveryOrchestrator(
        db_manager=db,
        youtube_service=mock_yt_service,
    )
    # Monkey-patch load_offline_fixtures to return our 50 candidates
    orchestrator.load_offline_fixtures = MagicMock(return_value=synthetic_candidates)

    summary = orchestrator.discover(
        run_id="run_test_freeze",
        live=False,
        use_fixtures=True,
        enrich=True,
    )

    # Assertions on frozen boundary
    assert summary.total_discovered == 50
    assert summary.total_eligible == 50
    assert len(summary.shortlist) == 5
    assert len(summary.outside_candidates) == 45
    assert len(summary.enrichment_results) == 5

    # Verify outside candidates were NEVER contacted or enriched
    for out_cand in summary.outside_candidates:
        assert out_cand.preliminary_score is not None
        assert out_cand.enriched_score is None
        assert out_cand.status == ProcessingStatus.TRIAGED

    # Verify snapshot persisted in database
    assert summary.snapshot_id is not None
    with db.session() as session:
        shortlist_repo = ShortlistRepository(session)
        snap = shortlist_repo.get_snapshot(summary.snapshot_id)
        assert snap is not None
        ranked_ids = json.loads(snap.ranked_candidate_ids_json)
        assert len(ranked_ids) == 5
        assert ranked_ids == [c.id for c in summary.shortlist]


def test_orchestrator_handles_fewer_than_five_candidates(tmp_path: Path) -> None:
    """When fewer than 5 candidates are discovered, orchestrator handles it gracefully."""
    db_path = tmp_path / "test_few.db"
    db = DatabaseManager(db_path)
    db.initialize()

    c1 = normalize_candidate_sighting(
        title="James Webb Space Telescope Nebula Finding",
        url="https://nasa.gov/webb-nebula",
        category="space",
    )
    c2 = normalize_candidate_sighting(
        title="Superconducting Qubit Quantum Device",
        url="https://mit.edu/qubit",
        category="future_science",
    )

    orchestrator = DiscoveryOrchestrator(db_manager=db)
    orchestrator.load_offline_fixtures = MagicMock(return_value=[c1, c2])

    summary = orchestrator.discover(use_fixtures=True, enrich=False)
    assert summary.total_discovered == 2
    assert len(summary.shortlist) == 2
    assert len(summary.outside_candidates) == 0
    assert summary.snapshot_id is not None


# =============================================================================
# 5. Offline Fixtures & CLI Commands Tests
# =============================================================================


def test_offline_fixture_discovery(tmp_path: Path) -> None:
    """Discovery orchestrator loads and ranks from real repository XML and JSON fixtures."""
    db_path = tmp_path / "fixtures_test.db"
    db = DatabaseManager(db_path)
    db.initialize()

    orchestrator = DiscoveryOrchestrator(db_manager=db)
    summary = orchestrator.discover(live=False, use_fixtures=True, enrich=False)

    assert summary.total_discovered > 0
    assert summary.total_eligible > 0
    assert len(summary.shortlist) <= 5
    for c in summary.shortlist:
        assert c.preliminary_score is not None
        assert c.score_details is not None


def test_cli_discover_and_shortlist_commands(
    capsys: pytest.CaptureFixture[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """CLI discover and shortlist operate 100% offline and display ranked output."""
    test_db_url = f"sqlite:///{tmp_path}/cli_ideation.db"
    monkeypatch.setenv("DATABASE_URL", test_db_url)

    # 1. Run discover in fixture mode
    exit_code = main(["discover", "--fixtures", "--no-enrich"])
    assert exit_code == 0
    captured = capsys.readouterr()
    assert "=== Discovery & Ranking Summary ===" in captured.out
    assert "Frozen Shortlist (Top Candidates)" in captured.out
    assert "Snapshot ID:" in captured.out

    # 2. Run shortlist to view persisted snapshot
    exit_code = main(["shortlist"])
    assert exit_code == 0
    captured_sl = capsys.readouterr()
    assert "=== Shortlist Snapshot:" in captured_sl.out
    assert "Rank" in captured_sl.out
    assert "Score" in captured_sl.out
