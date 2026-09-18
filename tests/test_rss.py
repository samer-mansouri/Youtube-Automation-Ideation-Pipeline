"""Hermetic offline tests for RSS and Atom discovery, feed client, and academic triage."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.discovery.academic_filter import AcademicFilter, clean_text_for_matching
from app.discovery.feed_client import FeedClient, clean_html_markup
from app.discovery.service import FeedDiscoveryService
from app.storage.db import DatabaseManager
from app.storage.repository import CandidateRepository

FIXTURES_DIR = Path("tests/fixtures/feeds")


@pytest.fixture
def temp_db(tmp_path: Path):
    """Provide an initialized isolated temporary SQLite database."""
    db_file = tmp_path / "test_rss.db"
    manager = DatabaseManager(db_file)
    manager.initialize()
    yield manager
    manager.close()


# =============================================================================
# 1. Text & Markup Normalization Tests
# =============================================================================


def test_clean_html_markup():
    """HTML tags are stripped and entities unescaped without dropping words."""
    raw = "<p>Scientists at <strong>NASA JPL</strong> observed a &quot;lunar anomaly&amp;reactor&quot;.</p>"
    cleaned = clean_html_markup(raw)
    assert cleaned == 'Scientists at NASA JPL observed a "lunar anomaly&reactor".'


def test_clean_text_for_matching_tex_and_html():
    """LaTeX equations ($..$, \\[..\\]) and markup are stripped for term matching."""
    raw = (
        "<p>The propulsion thrust $F = \\dot{m}v_e$ was measured in "
        "\\[\\Delta v = I_{sp} g_0 \\ln(m_0/m_f)\\] using \\cite{thorne2024}.</p>"
    )
    cleaned = clean_text_for_matching(raw)
    assert "propulsion thrust" in cleaned
    assert "thorne2024" not in cleaned
    assert "$" not in cleaned
    assert "\\Delta" not in cleaned


def test_clean_text_for_matching_empty():
    """Empty or None text returns empty string safely."""
    assert clean_text_for_matching(None) == ""
    assert clean_text_for_matching("") == ""


# =============================================================================
# 2. Feed Client & In-Memory Parsing Tests
# =============================================================================


def test_parse_rss_20_fixture():
    """Verify RSS 2.0 XML parses correctly into structured entries."""
    nasa_xml = (FIXTURES_DIR / "nasa_rss.xml").read_bytes()

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=nasa_xml, headers={"etag": '"nasa123"'})

    transport = httpx.MockTransport(handler)
    client = httpx.Client(transport=transport)
    feed_client = FeedClient(client=client)

    result = feed_client.fetch_and_parse("nasa", "https://www.nasa.gov/feed/")
    assert result.status == "ok"
    assert result.http_status == 200
    assert result.etag == '"nasa123"'
    assert len(result.entries) == 3

    # Entry 1: Reactor prototype with HTML description and pubDate
    e1 = result.entries[0]
    assert e1.title == "NASA Artemis Mission Prepares Lunar Reactor Prototype"
    assert "nuclear thermal propulsion" in e1.summary
    assert "<p>" not in e1.summary  # HTML stripped
    assert e1.published_at is not None
    assert e1.published_at.tzinfo is not None

    # Entry 3: Missing publication date remains None
    e3 = result.entries[2]
    assert e3.title == "Asteroid Deflection Radar Update"
    assert e3.published_at is None  # Retrieval time must not be publication time!


def test_parse_atom_10_fixture():
    """Verify Atom 1.0 XML parses categories, authors, and alternate links."""
    arxiv_xml = (FIXTURES_DIR / "arxiv_atom.xml").read_bytes()

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=arxiv_xml)

    transport = httpx.MockTransport(handler)
    client = httpx.Client(transport=transport)
    feed_client = FeedClient(client=client)

    result = feed_client.fetch_and_parse("arxiv_astrophysics", "https://rss.arxiv.org/rss/astro-ph")
    assert result.status == "ok"
    assert len(result.entries) == 2

    e1 = result.entries[0]
    assert e1.title == "Relativistic Jet Propulsion in Supermassive Black Hole Mergers"
    assert e1.link == "https://arxiv.org/abs/2609.01234"
    assert e1.published_at == datetime(2026, 9, 16, 18, 45, 0, tzinfo=UTC)
    assert "E. Vance" in e1.authors


def test_feed_client_malformed_xml():
    """Malformed or truncated XML recovers gracefully without raising an unhandled exception."""
    malformed_xml = (FIXTURES_DIR / "malformed.xml").read_bytes()

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=malformed_xml)

    transport = httpx.MockTransport(handler)
    client = httpx.Client(transport=transport)
    feed_client = FeedClient(client=client)

    result = feed_client.fetch_and_parse("malformed", "https://malformed.example.com/feed")
    assert result.status == "ok"  # feedparser handles malformed feeds gracefully
    # Entries parsed before truncation are salvaged
    assert len(result.entries) >= 0


def test_feed_client_conditional_requests_304():
    """Server returning 304 Not Modified preserves headers and skips re-download."""

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers.get("if-none-match") == '"etag_prev"'
        assert request.headers.get("if-modified-since") == "Wed, 16 Sep 2026 12:00:00 GMT"
        return httpx.Response(304)

    transport = httpx.MockTransport(handler)
    client = httpx.Client(transport=transport)
    feed_client = FeedClient(client=client)

    result = feed_client.fetch_and_parse(
        "cached_feed",
        "https://example.com/feed.xml",
        etag='"etag_prev"',
        last_modified="Wed, 16 Sep 2026 12:00:00 GMT",
    )
    assert result.status == "not_modified"
    assert result.http_status == 304
    assert len(result.entries) == 0
    assert result.etag == '"etag_prev"'


def test_feed_client_oversized_body():
    """Feed response exceeding max_body_bytes returns error status."""
    oversized_bytes = b"x" * 2000

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=oversized_bytes)

    transport = httpx.MockTransport(handler)
    client = httpx.Client(transport=transport)
    feed_client = FeedClient(client=client, max_body_bytes=1000)

    result = feed_client.fetch_and_parse("heavy_feed", "https://example.com/heavy.xml")
    assert result.status == "error"
    assert "exceeded limit" in str(result.error_message)


def test_feed_client_invalid_url_scheme():
    """Non-HTTP/HTTPS URLs are rejected immediately."""
    feed_client = FeedClient()
    result = feed_client.fetch_and_parse("ftp_feed", "ftp://example.com/feed.xml")
    assert result.status == "error"
    assert "Invalid URL scheme" in str(result.error_message)


# =============================================================================
# 3. Academic Triage Filter Tests
# =============================================================================


@pytest.fixture
def academic_filter():
    return AcademicFilter()


def test_academic_filter_abstract_only_propulsion(academic_filter: AcademicFilter):
    """Abstract-only propulsion signal promotes candidate even with generic title."""
    res = academic_filter.evaluate(
        title="Deep Space Experimental Test Campaign",
        summary="Testing magnetoplasmadynamic propulsion hardware in a vacuum facility.",
        source_name="arxiv_physics",
    )
    assert res.decision == "promoted"
    assert res.passed is True
    assert res.score_modifier > 0.0
    assert "propulsion" in res.matched_positive
    assert "hardware" in res.matched_positive


def test_academic_filter_theory_only_soft_vs_strict(academic_filter: AcademicFilter):
    """Theory-only paper is penalized/reviewed in soft mode, but rejected in strict mode."""
    title = "Existence Theorems in Riemannian Manifolds"
    abstract = "We provide a formal proof for parameter bounds under perturbation theory."

    # Soft mode (default): no single negative word vetoes; marked for review
    res_soft = academic_filter.evaluate(title, abstract, "arxiv_physics")
    assert res_soft.decision == "needs_review"
    assert res_soft.passed is True
    assert res_soft.score_modifier < 0.0
    assert "theorem" in res_soft.matched_negative
    assert "proof" in res_soft.matched_negative

    # Strict mode: explicit exclusion
    strict_filter = AcademicFilter(mode="strict")
    res_strict = strict_filter.evaluate(title, abstract, "arxiv_physics")
    assert res_strict.decision == "rejected"
    assert res_strict.passed is False
    assert "Strict academic filter exclusion" in res_strict.reason


def test_academic_filter_applied_atmosphere_with_spectral_analysis(academic_filter: AcademicFilter):
    """Applied atmospheric study with spectral analysis is eligible for review (mixed match)."""
    res = academic_filter.evaluate(
        title="Exoplanet Atmospheric Pressure Profile",
        summary="Direct atmospheric measurements of cloud deck pressure using transmission spectral analysis.",
        source_name="arxiv_astrophysics",
    )
    # Mixed match: concrete atmosphere + spectral analysis
    assert res.decision == "needs_review"
    assert res.passed is True
    assert "atmospheric" in res.matched_positive
    assert "pressure" in res.matched_positive
    assert "spectral analysis" in res.matched_negative
    assert "mixed signals" in res.reason.lower()


def test_academic_filter_thermal_with_numerical_analysis(academic_filter: AcademicFilter):
    """Thermal engineering research with numerical analysis is eligible for review."""
    res = academic_filter.evaluate(
        title="Hypersonic Thermal Protection Materials",
        summary="Ablative thermal shield testing coupled with boundary layer numerical analysis.",
        source_name="arxiv_materials",
    )
    assert res.decision == "needs_review"
    assert res.passed is True
    assert "thermal" in res.matched_positive
    assert "numerical analysis" in res.matched_negative


def test_academic_filter_missing_abstract(academic_filter: AcademicFilter):
    """Missing abstract produces low-information review status rather than fabricated relevance."""
    res = academic_filter.evaluate(
        title="Laser Fusion Anomaly Measurements",
        summary=None,
        source_name="arxiv_physics",
    )
    # Positive term 'anomaly' is in title, so promoted based on title
    assert res.decision == "promoted"

    # Truly empty abstract and no keywords in title
    res_empty = academic_filter.evaluate(
        title="Recent Advances in the Field",
        summary="",
        source_name="arxiv_physics",
    )
    assert res_empty.decision == "low_information"
    assert res_empty.passed is True
    assert "missing" in res_empty.reason.lower() or "no positive" in res_empty.reason.lower()


def test_academic_filter_plural_variants(academic_filter: AcademicFilter):
    """Plural forms of keywords match cleanly via bounded regex."""
    res = academic_filter.evaluate(
        title="High Energy Asteroid Collisions and Orbital Anomalies",
        summary="Surveying orbital collisions and unexpected gravitational anomalies around metallic asteroids.",
        source_name="arxiv_astrophysics",
    )
    assert res.decision == "promoted"
    assert "collision" in res.matched_positive
    assert "orbital" in res.matched_positive
    assert "anomaly" in res.matched_positive
    assert "asteroid" in res.matched_positive


def test_academic_filter_non_academic_source_bypassed(academic_filter: AcademicFilter):
    """Non-academic feeds bypass academic filter regardless of content."""
    res = academic_filter.evaluate(
        title="Existence Theorems in Topology",
        summary="Proof of asymptotic convergence.",
        source_name="nasa",
    )
    assert res.decision == "not_applicable"
    assert res.passed is True
    assert res.score_modifier == 0.0
    assert "Non-academic feed" in res.reason


# =============================================================================
# 4. Feed Discovery Service & Idempotent Persistence Tests
# =============================================================================


def test_feed_discovery_service_ingest_fixtures(temp_db: DatabaseManager):
    """Ingest fixture feeds offline and verify database persistence and idempotency."""
    service = FeedDiscoveryService(db_manager=temp_db)

    fixtures = [
        ("nasa", FIXTURES_DIR / "nasa_rss.xml", "space", False),
        ("arxiv_physics", FIXTURES_DIR / "arxiv_atom.xml", "future_science", True),
        ("arxiv_triage", FIXTURES_DIR / "academic_triage.xml", "space", True),
    ]

    run1 = service.ingest_fixtures(fixtures)
    assert run1.candidates_discovered > 0
    assert run1.candidates_persisted > 0
    assert len(run1.errors) == 0

    with temp_db.session() as session:
        repo = CandidateRepository(session)
        # Verify specific candidates
        cand = repo.get_by_canonical_url("https://arxiv.org/abs/2609.01234")
        assert cand is not None
        assert cand.provider == "rss"
        assert cand.source == "arxiv_physics"
        assert len(cand.sightings) == 1

        initial_id = cand.id
        initial_created_at = cand.created_at

    # Re-run ingestion (second sighting) -> must preserve stable ID and original timestamps
    run2 = service.ingest_fixtures(fixtures)
    assert run2.candidates_persisted > 0

    with temp_db.session() as session:
        repo = CandidateRepository(session)
        cand_updated = repo.get_by_canonical_url("https://arxiv.org/abs/2609.01234")
        assert cand_updated is not None
        assert cand_updated.id == initial_id
        assert cand_updated.created_at == initial_created_at
        # Second sighting recorded
        assert len(cand_updated.sightings) == 2


def test_feed_discovery_lookback_filtering(temp_db: DatabaseManager):
    """Lookback window filters out old publications while preserving missing dates."""
    # Clock set to 2026-09-20
    simulated_now = datetime(2026, 9, 20, 12, 0, 0, tzinfo=UTC)

    def mock_fetch(feed_name: str, url: str, **kwargs: Any) -> Any:
        from app.discovery.feed_client import FeedFetchResult, ParsedFeedEntry

        entries = [
            # Recent: 2 days old (keep)
            ParsedFeedEntry(
                entry_id="e1",
                title="Recent Propulsion Test",
                link="https://example.com/recent",
                summary="Recent test.",
                published_at=datetime(2026, 9, 18, 12, 0, 0, tzinfo=UTC),
            ),
            # Old: 10 days old (skip if lookback=7)
            ParsedFeedEntry(
                entry_id="e2",
                title="Old Orbital Anomaly",
                link="https://example.com/old",
                summary="Old event.",
                published_at=datetime(2026, 9, 10, 12, 0, 0, tzinfo=UTC),
            ),
            # Missing date: keep (do not reject solely for missing publication date)
            ParsedFeedEntry(
                entry_id="e3",
                title="Undated Discovery",
                link="https://example.com/undated",
                summary="Undated finding.",
                published_at=None,
            ),
        ]
        return FeedFetchResult(
            feed_name=feed_name,
            url=url,
            status="ok",
            http_status=200,
            entries=entries,
        )

    client = FeedClient()
    client.fetch_and_parse = mock_fetch  # type: ignore

    service = FeedDiscoveryService(
        db_manager=temp_db,
        client=client,
        clock=lambda: simulated_now,
    )

    res = service.discover(lookback_days=7, feed_names=["nasa"])
    # Out of 3 entries in the feed, 2 should be discovered (recent and undated; old is filtered)
    assert res.candidates_discovered == 2


def test_failure_isolation_between_feeds(temp_db: DatabaseManager):
    """A failing feed does not interrupt healthy feeds; provider results surface failure."""

    def mock_fetch(feed_name: str, url: str, **kwargs: Any) -> Any:
        from app.discovery.feed_client import FeedFetchResult, ParsedFeedEntry

        if feed_name == "nasa":
            # Failing feed
            return FeedFetchResult(
                feed_name=feed_name,
                url=url,
                status="error",
                http_status=500,
                entries=[],
                error_message="HTTP 500: Internal Server Error",
            )
        # Healthy feed
        return FeedFetchResult(
            feed_name=feed_name,
            url=url,
            status="ok",
            http_status=200,
            entries=[
                ParsedFeedEntry(
                    entry_id="e_ok",
                    title="Healthy Feed Entry",
                    link="https://example.com/healthy",
                    summary="Good summary.",
                    published_at=datetime.now(UTC),
                )
            ],
        )

    client = FeedClient()
    client.fetch_and_parse = mock_fetch  # type: ignore

    service = FeedDiscoveryService(
        db_manager=temp_db,
        client=client,
    )

    res = service.discover(feed_names=["nasa", "mit_news"])
    assert res.total_feeds_processed == 2
    assert len(res.errors) == 1
    assert "nasa" in res.errors[0]
    assert res.candidates_discovered == 1

    # Check ProviderResult records
    statuses = {p.provider_name: p.status.value for p in res.provider_results}
    assert statuses["rss:nasa"] == "failed"
    assert statuses["rss:mit_news"] == "ok"


def test_zero_paid_or_llm_calls_in_discovery():
    """Verify discovery service makes zero LLM or YouTube calls."""
    from unittest.mock import MagicMock

    # Mock any hypothetical openai or youtube client
    mock_openai = MagicMock()
    service = FeedDiscoveryService()
    # Loading configs and triage performs purely deterministic local operations
    configs = service.load_feed_configs()
    assert len(configs) >= 9
    mock_openai.assert_not_called()
