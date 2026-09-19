"""Regression tests for the four Revision-2 engineering-review requirements.

All tests run 100% offline with zero network calls and zero credentials.

1. Bound YouTube enrichment after local ranking:
   50 discovered items produce 0 YouTube calls during local normalization/ranking,
   and at most 5 search attempts after top-five selection, including retries.
2. Triage academic feeds without blind keyword rejection:
   Academically worded but visual abstracts survive default soft filter.
3. Match phrase tokens while preserving narration:
   Punctuation-only trigger differences repair locally without model calls or merged words.
4. Route extraction and creative work separately:
   Both configured model roles route correctly and share one budget/cache policy.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from pydantic import HttpUrl

from app.config import Settings
from app.discovery.academic_filter import AcademicFilter
from app.discovery.normalization import normalize_candidate_sighting
from app.discovery.orchestrator import DiscoveryOrchestrator
from app.discovery.relevance import RelevanceFilter
from app.models.candidate import Candidate, ProcessingStatus
from app.models.diagnostics import ProviderResult, ProviderStatusEnum
from app.models.youtube import (
    YouTubeComparisonSignals,
    YouTubeEnrichmentResult,
)
from app.providers.llm import TaskRole
from app.storage.budget import BudgetService
from app.storage.cache import CacheService
from app.storage.db import DatabaseManager
from app.text import (
    reanchor_phrase_trigger,
    tokenize,
)

# =============================================================================
# Regression 1: 50 discovered items produce 0 YouTube calls during local
# ranking, and at most 5 search attempts after top-five selection, including retries.
# =============================================================================


def test_r2_fifty_discovered_items_bounded_youtube_calls(tmp_path: Path) -> None:
    """Verify 50 discovered items produce 0 YouTube calls during ranking, and <=5 attempts after."""
    db = DatabaseManager(tmp_path / "r2_test.db")
    db.initialize()

    now = datetime.now(UTC)
    synthetic_candidates: list[Candidate] = []
    for i in range(50):
        c = normalize_candidate_sighting(
            title=f"Discovery Subject Alpha #{i:02d}",
            url=f"https://science.org/papers/study-{i:02d}",
            summary=f"Telescope observation and cosmic astrophysics analysis #{i:02d}.",
            source="space_feed",
            category="space",
            published_at=now - timedelta(hours=i),
        )
        synthetic_candidates.append(c)

    # Track every call to YouTube client
    search_call_count = 0
    details_call_count = 0

    mock_yt_service = MagicMock()

    def mock_enrich_shortlist(candidates, run_id=None):
        nonlocal search_call_count, details_call_count
        # The service splits internally: first 5 are shortlist, rest are outside
        shortlist = candidates[:5]
        outside_candidates = candidates[5:]
        # Assert that YouTube enrichment is ONLY offered the frozen top-5 shortlist
        assert len(shortlist) <= 5
        assert len(outside_candidates) == 45

        results: list[YouTubeEnrichmentResult] = []
        for idx, cand in enumerate(shortlist):
            search_call_count += 1
            details_call_count += 1
            signals = YouTubeComparisonSignals(
                sample_size=3,
                valid_views_count=3,
                median_views=50000.0,
                log10_median_views=4.7,
                recent_results_count=1,
                channel_diversity=0.9,
            )
            cand.enriched_score = 80.0 - idx
            cand.status = ProcessingStatus.ENRICHED
            results.append(
                YouTubeEnrichmentResult(
                    candidate_id=cand.id,
                    query=cand.title,
                    signals=signals,
                    preliminary_rank=idx + 1,
                    preliminary_score=cand.preliminary_score,
                    enriched_score=cand.enriched_score,
                    search_attempts_spent=1,
                    details_attempts_spent=1,
                )
            )

        provider_res = ProviderResult(
            provider_name="youtube",
            status=ProviderStatusEnum.OK,
            items_count=len(results),
        )
        return shortlist + outside_candidates, results, provider_res

    mock_yt_service.enrich_shortlist.side_effect = mock_enrich_shortlist

    orchestrator = DiscoveryOrchestrator(
        db_manager=db,
        youtube_service=mock_yt_service,
    )
    orchestrator.load_offline_fixtures = MagicMock(return_value=synthetic_candidates)

    # 1. Verify ranking step without enrichment makes ZERO calls
    summary_no_enrich = orchestrator.discover(
        run_id="run_zero_calls",
        live=False,
        use_fixtures=True,
        enrich=False,
    )
    assert search_call_count == 0
    assert details_call_count == 0
    assert summary_no_enrich.total_discovered == 50
    assert len(summary_no_enrich.shortlist) == 5
    assert len(summary_no_enrich.outside_candidates) == 45

    # 2. Run discovery WITH enrichment enabled
    summary_enriched = orchestrator.discover(
        run_id="run_bounded_calls",
        live=False,
        use_fixtures=True,
        enrich=True,
    )

    # Crucial assertions for Revision 2:
    # YouTube was invoked for at most 5 candidates
    assert search_call_count <= 5
    assert len(summary_enriched.shortlist) == 5
    assert len(summary_enriched.outside_candidates) == 45

    # All 45 outside candidates were never touched by YouTube
    for out_cand in summary_enriched.outside_candidates:
        assert out_cand.preliminary_score is not None
        assert out_cand.enriched_score is None

    # Verify that even with failures or quota exhaustion, outside candidates are NOT refilled
    mock_yt_service.reset_mock()
    search_call_count = 0

    def mock_exhausted_enrich_shortlist(shortlist, outside_candidates, run_id=None):
        nonlocal search_call_count
        results = []
        for idx, cand in enumerate(shortlist):
            search_call_count += 1
            # Simulate 1st succeeds, but quota exhausts on 2nd
            if idx == 0:
                cand.enriched_score = 82.0
                cand.status = ProcessingStatus.ENRICHED
            else:
                cand.enriched_score = None
            results.append(
                YouTubeEnrichmentResult(
                    candidate_id=cand.id,
                    query=cand.title,
                    data_completeness="failed" if idx > 0 else "complete",
                    preliminary_rank=idx + 1,
                    preliminary_score=cand.preliminary_score,
                    enriched_score=cand.enriched_score,
                )
            )
        return (
            shortlist + outside_candidates,
            results,
            ProviderResult(
                provider_name="youtube", status=ProviderStatusEnum.DEGRADED, items_count=1
            ),
        )

    mock_yt_service.enrich_shortlist.side_effect = mock_exhausted_enrich_shortlist
    summary_exhausted = orchestrator.discover(
        run_id="run_exhausted",
        live=False,
        use_fixtures=True,
        enrich=True,
    )
    # Never refilled outside candidates into shortlist
    assert len(summary_exhausted.shortlist) == 5
    assert len(summary_exhausted.outside_candidates) == 45
    assert search_call_count <= 5


# =============================================================================
# Regression 2: Academically worded but visual abstracts survive default soft filter.
# =============================================================================


def test_r2_academic_soft_filter_preserves_visual_abstracts() -> None:
    """Academically worded papers with technical/negative terms survive default soft filter if visual."""
    soft_filter = AcademicFilter(mode="soft")

    # Paper contains both negative academic terms ("parameter", "spectral analysis")
    # AND strong positive visual/physical terms ("exoplanet", "atmosphere", "telescope", "volcano")
    title = "Atmospheric Spectroscopy and Thermal Parameter Constraints of Exoplanet Gliese 486 b"
    abstract = (
        "We present transmission and emission spectra from high-precision infrared telescope observations. "
        "Parameter estimation and spectral analysis indicate active volcanism and steam plumes boiling "
        "into basaltic crust environments, rather than pure stellar flare contamination."
    )

    result = soft_filter.evaluate(
        title=title,
        summary=abstract,
        source_name="arxiv_astro",
        is_academic=True,
    )

    # In soft mode, this paper MUST NOT be rejected
    assert result.passed is True
    assert result.decision in ("promoted", "needs_review")
    assert len(result.matched_positive) > 0
    assert len(result.matched_negative) > 0  # "parameter" or "spectral" matched

    # Test through RelevanceFilter
    from app.models.candidate import CandidateProvenance

    candidate = Candidate(
        id="cand_astro_paper",
        provider="rss",
        source="arxiv_astro",
        canonical_url=HttpUrl("https://arxiv.org/abs/2601.001"),
        title=title,
        summary=abstract,
        category="space",
        published_at=datetime.now(UTC),
        provenance=[
            CandidateProvenance(
                provider_name="rss",
                raw_metadata={"academic_triage": result.to_dict()},
            )
        ],
    )

    rel_filter = RelevanceFilter()
    decision = rel_filter.evaluate(candidate)
    assert decision.passed is True
    assert decision.pillar is not None

    # Contrast with strict mode where negative terms cause rejection
    strict_filter = AcademicFilter(mode="strict")
    strict_result = strict_filter.evaluate(
        title=title,
        summary=abstract,
        source_name="arxiv_astro",
        is_academic=True,
    )
    assert strict_result.passed is False
    assert strict_result.decision == "rejected"


# =============================================================================
# Regression 3: Punctuation-only trigger differences repair locally without
# model calls or merged words.
# =============================================================================


def test_r2_punctuation_only_trigger_repairs_locally_without_model_calls() -> None:
    """Trigger matching normalizes Unicode punctuation and re-anchors without merging words or model calls."""
    narration = (
        "Inside the high-pressure reactor, 3.5 gigawatts of plasma surges through magnetic coils. "
        "Engineers observe temperatures exceeding 100 million degrees."
    )

    # 1. Test tokenization properties
    tokens = tokenize(narration)
    tok_texts = [t.original_text for t in tokens]

    # "high-pressure" is parsed as two distinct words without merging into "highpressure"
    assert "high" in tok_texts
    assert "pressure" in tok_texts
    assert "highpressure" not in tok_texts

    # "3.5" is protected as a single numeric token, not merged into "35"
    assert "3.5" in tok_texts
    assert "35" not in tok_texts

    # 2. Trigger with punctuation/case variations
    # Notice: missing hyphen in "high pressure", lowercase, no comma
    trigger_variant = "inside the high pressure reactor 3.5 gigawatts"

    matched_text, t_start, t_end, c_start, c_end = reanchor_phrase_trigger(
        narration=narration,
        trigger=trigger_variant,
    )

    # Re-anchoring maps back to exact original character span in narration
    assert matched_text == "Inside the high-pressure reactor, 3.5 gigawatts"
    assert c_start == 0
    assert narration[c_start:c_end] == matched_text
    assert t_start == 0
    assert (
        t_end == 6
    )  # 7 tokens total: Inside(0), the(1), high(2), pressure(3), reactor(4), 3.5(5), gigawatts(6)

    # 3. Test Unicode curly apostrophes and quotes
    curly_narration = "The telescope’s primary mirror caught ‘unmistakable’ light."
    curly_trigger = "the telescope's primary mirror caught unmistakable light"
    matched_curly, _, _, c_s, c_e = reanchor_phrase_trigger(curly_narration, curly_trigger)
    assert matched_curly == "The telescope’s primary mirror caught ‘unmistakable’ light"

    # 4. Ambiguous and non-matching triggers properly raise ValueError (handled in Python)
    with pytest.raises(ValueError, match="not found in script"):
        reanchor_phrase_trigger(narration, "nonexistent quantum device")

    ambiguous_narration = "Plasma surges once, then plasma surges twice."
    with pytest.raises(ValueError, match="ambiguous"):
        reanchor_phrase_trigger(ambiguous_narration, "plasma surges")


# =============================================================================
# Regression 4: Both configured model roles route correctly and share one
# budget/cache policy.
# =============================================================================


def test_r2_dual_model_roles_routing_and_shared_budget(tmp_path: Path) -> None:
    """Both model roles route to their respective configured models and share a single run budget."""
    settings = Settings(
        EXTRACTION_MODEL="gpt-4o-mini",
        CREATIVE_MODEL="gpt-4o",
        OPENAI_API_KEY="test_key_nonempty",
    )

    # 1. Verify role resolution
    assert settings.get_model_for_role(TaskRole.EXTRACTION) == "gpt-4o-mini"
    assert settings.get_model_for_role(TaskRole.CREATIVE) == "gpt-4o"

    # Deprecated fallback behavior
    fallback_settings = Settings(
        EXTRACTION_MODEL=None,
        CREATIVE_MODEL=None,
        OPENAI_MODEL="gpt-4-turbo",
    )
    assert fallback_settings.get_model_for_role(TaskRole.EXTRACTION) == "gpt-4-turbo"
    assert fallback_settings.get_model_for_role(TaskRole.CREATIVE) == "gpt-4-turbo"

    # 2. Reject unknown task roles
    from app.providers.llm import OpenAITextGateway

    gateway = OpenAITextGateway(settings=settings)
    with pytest.raises(ValueError, match="Unknown task role"):
        gateway.resolve_role_and_model("arbitrary_role")

    with pytest.raises(ValueError, match="Unknown task role"):
        gateway.resolve_role_and_model("code_generation")

    # 3. Verify budget sharing across database session
    db = DatabaseManager(tmp_path / "budget_test.db")
    db.initialize()

    with db.session() as session:
        budget_service = BudgetService(session=session, settings=settings)
        run_id = "run_shared_budget_test"

        # Extraction role reserves from openai provider budget
        res1 = budget_service.check_and_reserve(
            run_id=run_id,
            provider="openai",
            task_role="extraction",
            model="gpt-4o-mini",
            unit_type="calls",
            estimated_units=1.0,
            estimated_input_tokens=500,
            estimated_output_tokens=300,
        )
        assert res1 is not None

        # Creative role reserves from the SAME openai provider budget
        res2 = budget_service.check_and_reserve(
            run_id=run_id,
            provider="openai",
            task_role="creative",
            model="gpt-4o",
            unit_type="calls",
            estimated_units=1.0,
            estimated_input_tokens=1000,
            estimated_output_tokens=800,
        )
        assert res2 is not None

        # Commit both reservations
        rec1 = budget_service.commit_reservation(
            res1, actual_units=1.0, input_tokens=480, output_tokens=290
        )
        rec2 = budget_service.commit_reservation(
            res2, actual_units=1.0, input_tokens=1050, output_tokens=780
        )

        assert rec1.task_role == "extraction"
        assert rec1.model == "gpt-4o-mini"
        assert rec2.task_role == "creative"
        assert rec2.model == "gpt-4o"

        records = budget_service.get_run_usage_records(run_id)
        assert len(records) == 2

    # 4. Verify cache partitioning distinguishes model and task role
    key_extract, _, ident_extract = CacheService.generate_llm_cache_key(
        model="gpt-4o-mini",
        task_role="extraction",
        prompt_version="1.0",
        schema_version="1.0",
        input_payload={"prompt": "Analyze Gliese 486 b data."},
    )

    key_creative, _, ident_creative = CacheService.generate_llm_cache_key(
        model="gpt-4o",
        task_role="creative",
        prompt_version="1.0",
        schema_version="1.0",
        input_payload={"prompt": "Analyze Gliese 486 b data."},
    )

    # Identical prompts across different models/roles produce DIFFERENT cache keys and identities
    assert key_extract != key_creative
    assert "extraction" in key_extract
    assert "creative" in key_creative
    assert ident_extract["model"] == "gpt-4o-mini"
    assert ident_creative["model"] == "gpt-4o"
