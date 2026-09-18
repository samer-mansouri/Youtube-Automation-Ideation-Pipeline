"""Comprehensive hermetic tests for SQLite persistence, repositories, cache, and budget ledger."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.config import Settings
from app.models.candidate import Candidate, CandidateProvenance, CandidateScore, ProcessingStatus
from app.models.hook import HookArchetype, HookCandidate, RubricScores
from app.models.research import ClaimEvidence, EvidenceReference, EvidenceStatus, ResearchPacket
from app.models.script import NarrativeRole, ScriptBeat, ScriptVariant
from app.models.source import ExtractedPassage, ExtractionStatus, SourceDocument, SourceType
from app.storage.budget import (
    BudgetExceededError,
    BudgetService,
    calculate_openai_cost,
    estimate_package_cost,
    get_quota_date,
)
from app.storage.cache import CacheService
from app.storage.db import (
    CURRENT_SCHEMA_VERSION,
    DatabaseManager,
    DatabaseSchemaMismatchError,
)
from app.storage.models import Base, SchemaVersionModel
from app.storage.repository import (
    CandidateRepository,
    ContentRepository,
    DuplicateDecisionRepository,
    ProjectRepository,
    ResearchRepository,
    ShortlistRepository,
    SourceDocumentRepository,
)


@pytest.fixture
def temp_db(tmp_path: Path):
    """Fixture providing an initialized DatabaseManager in a temporary directory."""
    db_file = tmp_path / "test_ideation.db"
    manager = DatabaseManager(db_file)
    manager.initialize()
    yield manager
    manager.close()


@pytest.fixture
def memory_db():
    """Fixture providing an in-memory DatabaseManager."""
    manager = DatabaseManager("sqlite:///:memory:")
    manager.initialize()
    yield manager
    manager.close()


# =============================================================================
# 1. Database Initialization & Schema Version Tests
# =============================================================================


def test_database_initialization_fresh_db(tmp_path: Path):
    """Verify fresh database initializes schema and records version 1.0."""
    db_file = tmp_path / "fresh.db"
    assert not db_file.exists()

    manager = DatabaseManager(db_file)
    manager.initialize()
    assert db_file.exists()

    with manager.session() as session:
        version = session.get(SchemaVersionModel, CURRENT_SCHEMA_VERSION)
        assert version is not None
        assert version.version == "1.0"
        assert version.applied_at.tzinfo is not None

    manager.close()


def test_database_initialization_idempotent(temp_db: DatabaseManager):
    """Calling initialize multiple times on a valid database must succeed without error."""
    temp_db.initialize()
    temp_db.initialize()


def test_database_schema_mismatch_incompatible_version(tmp_path: Path):
    """An incompatible schema version must raise DatabaseSchemaMismatchError with backup prompt."""
    db_file = tmp_path / "mismatch.db"
    manager = DatabaseManager(db_file)
    Base.metadata.create_all(manager.engine)
    with manager.session() as s:
        s.add(SchemaVersionModel(version="0.9", applied_at=datetime.now(UTC)))

    with pytest.raises(DatabaseSchemaMismatchError) as exc_info:
        manager.initialize()

    assert "Database schema mismatch" in str(exc_info.value)
    assert "Expected: '1.0'" in str(exc_info.value)
    assert "back up your database file" in str(exc_info.value)
    manager.close()


def test_database_schema_mismatch_missing_migrations_table(tmp_path: Path):
    """Existing tables without schema_migrations must raise DatabaseSchemaMismatchError."""
    db_file = tmp_path / "legacy.db"
    manager = DatabaseManager(db_file)
    with manager.engine.connect() as conn:
        conn.execute(text("CREATE TABLE legacy_data (id INT PRIMARY KEY)"))
        conn.commit()

    with pytest.raises(DatabaseSchemaMismatchError) as exc_info:
        manager.initialize()

    assert "missing schema_migrations" in str(exc_info.value)
    manager.close()


def test_sqlite_pragmas_enabled(temp_db: DatabaseManager):
    """Foreign keys, WAL mode, busy timeout, and normal sync must be active."""
    with temp_db.session() as session:
        fk = session.execute(text("PRAGMA foreign_keys")).scalar()
        jm = session.execute(text("PRAGMA journal_mode")).scalar()
        bt = session.execute(text("PRAGMA busy_timeout")).scalar()
        sync = session.execute(text("PRAGMA synchronous")).scalar()

        assert fk == 1
        assert str(jm).lower() == "wal"
        assert bt == 5000
        assert sync == 1


def test_foreign_key_enforcement(temp_db: DatabaseManager):
    """Foreign key violation must raise IntegrityError."""
    from app.storage.models import CandidateSightingModel

    with pytest.raises(IntegrityError):
        with temp_db.session() as session:
            # Insert sighting for nonexistent candidate
            sighting = CandidateSightingModel(
                candidate_id="nonexistent_id",
                provider_name="rss",
                retrieved_at=datetime.now(UTC),
            )
            session.add(sighting)


# =============================================================================
# 2. Candidate & Sighting Repository Tests
# =============================================================================


def test_candidate_upsert_preserves_id_and_original_timestamp(temp_db: DatabaseManager):
    """Upserting an existing candidate by canonical URL preserves ID and earliest timestamp."""
    with temp_db.session() as session:
        repo = CandidateRepository(session)
        t0 = datetime(2026, 9, 15, 10, 0, 0, tzinfo=UTC)

        cand1 = Candidate(
            id="cand_first12345",
            provider="rss",
            source="nature_feed",
            canonical_url="https://nature.com/articles/d41586-026-00123",
            title="Dyson Swarm Architecture",
            summary="Initial discovery summary",
            retrieved_at=t0,
            status=ProcessingStatus.DISCOVERED,
        )
        saved = repo.upsert_candidate(cand1, raw_sighting={"feed_id": "rss_1"})
        assert saved.id == "cand_first12345"
        assert saved.retrieved_at == t0
        assert len(saved.sightings) == 1

    # Second sighting from a different provider with different candidate ID and later timestamp
    with temp_db.session() as session:
        repo = CandidateRepository(session)
        t1 = datetime(2026, 9, 16, 12, 0, 0, tzinfo=UTC)

        cand2 = Candidate(
            id="cand_second67890",
            provider="searxng",
            source="arxiv_search",
            canonical_url="https://nature.com/articles/d41586-026-00123",
            title="Dyson Swarm Architecture (Updated Title)",
            summary="Updated rich summary",
            retrieved_at=t1,
            status=ProcessingStatus.TRIAGED,
            preliminary_score=88.5,
        )
        updated = repo.upsert_candidate(cand2, raw_sighting={"rank": 1})

        # MUST preserve original ID and original retrieved_at
        assert updated.id == "cand_first12345"
        assert updated.retrieved_at == t0
        # MUST update title, summary, and preliminary_score
        assert updated.title == "Dyson Swarm Architecture (Updated Title)"
        assert updated.summary == "Updated rich summary"
        assert updated.preliminary_score == 88.5

        # MUST have 2 sightings attached
        assert len(updated.sightings) == 2
        providers = {s.provider_name for s in updated.sightings}
        assert providers == {"rss", "searxng"}


def test_candidate_domain_roundtrip(temp_db: DatabaseManager):
    """CandidateModel must accurately convert back to a domain Candidate object."""
    with temp_db.session() as session:
        repo = CandidateRepository(session)
        t0 = datetime(2026, 9, 15, 10, 0, 0, tzinfo=UTC)

        domain_cand = Candidate(
            id="cand_test_rt",
            provider="nasa",
            source="nasa_breaking",
            canonical_url="https://nasa.gov/mission_pages/artemis/test",
            title="Artemis IX Launch Details",
            summary="Lunar base logistics",
            retrieved_at=t0,
            status=ProcessingStatus.TRIAGED,
            preliminary_score=92.0,
            score_details=CandidateScore(
                novelty=90.0,
                scientific_depth=95.0,
                feasibility=85.0,
                composite_score=92.0,
                score_explanations={"novelty": "First lunar reactor"},
            ),
            provenance=[
                CandidateProvenance(
                    provider_name="nasa",
                    provider_item_id="nasa_artemis_9",
                    retrieved_at=t0,
                    raw_metadata={"category": "spaceflight"},
                )
            ],
        )
        saved_model = repo.upsert_candidate(domain_cand)
        restored = repo.to_domain(saved_model)

        assert restored.id == domain_cand.id
        assert str(restored.canonical_url) == str(domain_cand.canonical_url)
        assert restored.preliminary_score == 92.0
        assert restored.score_details is not None
        assert restored.score_details.novelty == 90.0
        assert restored.score_details.score_explanations["novelty"] == "First lunar reactor"
        assert len(restored.provenance) == 1
        assert restored.provenance[0].provider_item_id == "nasa_artemis_9"


# =============================================================================
# 3. Shortlist Snapshot & Rank Resolution Tests
# =============================================================================


def test_shortlist_snapshot_rank_resolution(temp_db: DatabaseManager):
    """Ranked snapshots allow reproducible 1-indexed candidate resolution (--rank N)."""
    with temp_db.session() as session:
        repo = CandidateRepository(session)
        # Create 3 candidates
        for i in range(1, 4):
            c = Candidate(
                id=f"cand_rank_{i}",
                provider="rss",
                source="src",
                canonical_url=f"https://science.org/paper_{i}",
                title=f"Paper Title {i}",
                retrieved_at=datetime.now(UTC),
            )
            repo.upsert_candidate(c)

    with temp_db.session() as session:
        shortlist_repo = ShortlistRepository(session)
        # Save ranked snapshot
        snapshot = shortlist_repo.save_snapshot(
            ranked_candidate_ids=["cand_rank_2", "cand_rank_1", "cand_rank_3"],
            configuration={"min_score": 80.0},
        )
        assert snapshot.id is not None

        # Resolve rank 1 -> should return candidate cand_rank_2
        cand_1 = shortlist_repo.resolve_rank(1, snapshot_id=snapshot.id)
        assert cand_1 is not None
        assert cand_1.id == "cand_rank_2"

        # Resolve rank 2 -> cand_rank_1
        cand_2 = shortlist_repo.resolve_rank(2)
        assert cand_2 is not None
        assert cand_2.id == "cand_rank_1"

        # Resolve rank out of bounds
        assert shortlist_repo.resolve_rank(99) is None

        # Invalid 0 or negative rank
        with pytest.raises(ValueError):
            shortlist_repo.resolve_rank(0)


# =============================================================================
# 4. Content & Research Repositories Tests
# =============================================================================


def test_source_document_and_research_packet_repo(temp_db: DatabaseManager):
    """Verify document extraction and research packet persistence."""
    with temp_db.session() as session:
        cand_repo = CandidateRepository(session)
        cand = Candidate(
            id="cand_res_1",
            provider="rss",
            source="nature",
            canonical_url="https://nature.com/test_article",
            title="Fusion Ignition Threshold",
            retrieved_at=datetime.now(UTC),
        )
        cand_repo.upsert_candidate(cand)

        doc_repo = SourceDocumentRepository(session)
        doc = SourceDocument(
            id="doc_1",
            url="https://nature.com/test_article",
            publisher="Nature",
            source_type=SourceType.ACADEMIC_PAPER,
            content_hash="hash123",
            extraction_status=ExtractionStatus.EXTRACTED,
            relevant_passages=[
                ExtractedPassage(
                    passage_id="pass_1",
                    text="Net energy gain achieved at 3.15 MJ output.",
                )
            ],
        )
        saved_doc = doc_repo.save_document(doc, candidate_id="cand_res_1")
        assert saved_doc.id == "doc_1"

        res_repo = ResearchRepository(session)
        packet = ResearchPacket(
            candidate_id="cand_res_1",
            central_claim=ClaimEvidence(
                claim_id="claim_1",
                claim_text="Net energy gain reached 3.15 MJ.",
                evidence_references=[
                    EvidenceReference(
                        source_document_id="doc_1",
                        exact_excerpt="Net energy gain achieved at 3.15 MJ output.",
                        locator="Section 3, para 2",
                    )
                ],
                status=EvidenceStatus.SUPPORTED,
            ),
            claim_ledger=[],
            visual_facts=["Laser bay glowing blue during target shot"],
            uncertainties=[],
            rejected_claims=[],
            decision="proceed",
            decision_reasons=["Fully verified primary study"],
        )
        saved_pkt = res_repo.save_packet(packet)
        assert saved_pkt.decision == "proceed"

        # Lookup
        loaded_pkt = res_repo.get_by_candidate("cand_res_1")
        assert loaded_pkt is not None
        assert "3.15 MJ" in loaded_pkt.central_claim_json


def test_hook_and_script_variant_repo(temp_db: DatabaseManager):
    """Verify hook generation and script variant persistence."""
    with temp_db.session() as session:
        cand_repo = CandidateRepository(session)
        cand = Candidate(
            id="cand_creative_1",
            provider="rss",
            source="nature",
            canonical_url="https://nature.com/creative_article",
            title="Antimatter Containment",
            retrieved_at=datetime.now(UTC),
        )
        cand_repo.upsert_candidate(cand)

        content_repo = ContentRepository(session)
        hook = HookCandidate(
            id="hk_1",
            text="We trapped antimatter for 1,000 seconds, and physics almost broke.",
            archetype=HookArchetype.FORBIDDEN_TECH,
            curiosity_gap="How antimatter doesn't instantly annihilate",
            promised_payoff="Magnetic bottle trap geometry",
            opening_visual_concept="Glowing Penning-Malmberg magnetic trap",
            rubric_scores=RubricScores(
                curiosity_gap=95.0,
                payoff_strength=90.0,
                scientific_accuracy=98.0,
                visual_intrigue=92.0,
                composite_score=94.0,
            ),
        )
        saved_hooks = content_repo.save_hooks("cand_creative_1", [hook])
        assert len(saved_hooks) == 1
        assert saved_hooks[0].archetype == "forbidden_tech"

        beat = ScriptBeat(
            beat_id="beat_1",
            narrative_role=NarrativeRole.HOOK,
            exact_narration="We trapped antimatter for 1,000 seconds, and physics almost broke.",
            claim_references=["claim_1"],
        )
        variant = ScriptVariant.from_beats(
            variant_id="var_1",
            narrative_angle="Extreme Physics",
            selected_hook_id=hook.id,
            beats=[beat],
            target_wpm=155,
        )
        saved_var = content_repo.save_script_variant("cand_creative_1", variant)
        assert saved_var.id == "var_1"
        assert saved_var.word_count > 0


# =============================================================================
# 5. Project Repository & Duplicate Decision Tests
# =============================================================================


def test_project_status_transitions(temp_db: DatabaseManager):
    """Project status transitions enforce valid states and notes."""
    with temp_db.session() as session:
        cand_repo = CandidateRepository(session)
        cand = Candidate(
            id="cand_proj_1",
            provider="rss",
            source="nature",
            canonical_url="https://nature.com/proj_article",
            title="Project Test Topic",
            retrieved_at=datetime.now(UTC),
        )
        cand_repo.upsert_candidate(cand)

        proj_repo = ProjectRepository(session)
        p = proj_repo.create_project("proj_001", "cand_proj_1")
        assert p.status == "drafting"

        proj_repo.update_status("proj_001", "ready_for_review", note="Passed automated checks")
        p_loaded = proj_repo.get_project("proj_001")
        assert p_loaded.status == "ready_for_review"
        assert "Passed automated checks" in p_loaded.notes_json

        # Invalid status must raise ValueError
        with pytest.raises(ValueError):
            proj_repo.update_status("proj_001", "invalid_status")


def test_duplicate_decision_repository(temp_db: DatabaseManager):
    """Duplicate decisions are recorded and support bidirectional lookup."""
    with temp_db.session() as session:
        repo = DuplicateDecisionRepository(session)
        repo.record_decision(
            candidate_id="cand_A",
            matched_candidate_id="cand_B",
            decision="merge",
            similarity_score=0.92,
            reason="Exact title and claim match across feeds",
        )

        # Lookup in order A, B
        d1 = repo.find_decision("cand_A", "cand_B")
        assert d1 is not None
        assert d1.decision == "merge"

        # Lookup reversed order B, A
        d2 = repo.find_decision("cand_B", "cand_A")
        assert d2 is not None
        assert d2.decision == "merge"


# =============================================================================
# 6. Cache Service Tests
# =============================================================================


def test_cache_key_isolation_model_role_and_prompt_version(temp_db: DatabaseManager):
    """LLM cache identity distinguishes model, task_role, and prompt_version."""
    payload = {"prompt": "Analyze this scientific text."}

    k1, _, _ = CacheService.generate_llm_cache_key(
        "gpt-4o-mini", "extraction", "v1.0", "v1.0", payload
    )
    k2, _, _ = CacheService.generate_llm_cache_key("gpt-4o", "extraction", "v1.0", "v1.0", payload)
    k3, _, _ = CacheService.generate_llm_cache_key(
        "gpt-4o-mini", "creative", "v1.0", "v1.0", payload
    )
    k4, _, _ = CacheService.generate_llm_cache_key(
        "gpt-4o-mini", "extraction", "v2.0", "v1.0", payload
    )

    # All cache keys must be distinct
    keys = {k1, k2, k3, k4}
    assert len(keys) == 4


def test_cache_keys_never_leak_raw_secrets():
    """Cache identity hashes scrub potential secrets before hashing."""
    payload = "Bearer sk-proj-1234567890abcdef1234567890"
    key, query_hash, identity = CacheService.generate_llm_cache_key(
        "gpt-4o-mini", "extraction", "v1.0", "v1.0", payload
    )
    # The raw token must NOT appear in the key or cache identity
    assert "sk-proj" not in key
    assert "sk-proj" not in str(identity)


def test_cache_ttl_and_clock_injection(temp_db: DatabaseManager):
    """CacheService respects TTL and clock injection for expiration."""
    current_time = datetime(2026, 9, 18, 12, 0, 0, tzinfo=UTC)

    def fake_clock():
        return current_time

    with temp_db.session() as session:
        cache = CacheService(session, clock=fake_clock)
        k, qh, ident = cache.generate_search_cache_key("searxng", "quantum gravity")

        cache.set(k, "searxng", qh, ident, {"results": [1, 2, 3]}, ttl_seconds=60)
        # Immediate lookup succeeds
        hit = cache.get(k)
        assert hit == {"results": [1, 2, 3]}

    # Advance clock by 61 seconds
    current_time += timedelta(seconds=61)

    with temp_db.session() as session:
        cache = CacheService(session, clock=fake_clock)
        # Entry should be expired and return None
        miss = cache.get(k)
        assert miss is None


def test_cache_purge_expired(temp_db: DatabaseManager):
    """Purge expired removes only entries that have passed their TTL."""
    current_time = datetime(2026, 9, 18, 12, 0, 0, tzinfo=UTC)

    with temp_db.session() as session:
        cache = CacheService(session, clock=lambda: current_time)
        k1, qh1, id1 = cache.generate_search_cache_key("searxng", "query 1")
        k2, qh2, id2 = cache.generate_search_cache_key("searxng", "query 2")

        cache.set(k1, "searxng", qh1, id1, {"res": 1}, ttl_seconds=30)  # expires at +30s
        cache.set(k2, "searxng", qh2, id2, {"res": 2}, ttl_seconds=120)  # expires at +120s

    # Advance clock by 40s
    current_time += timedelta(seconds=40)

    with temp_db.session() as session:
        cache = CacheService(session, clock=lambda: current_time)
        deleted = cache.purge_expired()
        assert deleted == 1

        assert cache.get(k1) is None
        assert cache.get(k2) == {"res": 2}


# =============================================================================
# 7. Budget & Quota Service Tests
# =============================================================================


def test_calculate_openai_cost_pricing_table():
    """Verify 2024-08 pricing table calculations for regular and cached tokens."""
    # gpt-4o-mini: $0.15/1M input, $0.075/1M cached, $0.60/1M output
    # 1,000 total prompt tokens (200 cached, 800 non-cached), 500 output tokens:
    # uncached: 800 * 0.15 / 1M = 0.000120
    # cached: 200 * 0.075 / 1M = 0.000015
    # output: 500 * 0.60 / 1M = 0.000300
    # total = 0.000435
    cost_mini = calculate_openai_cost(
        "gpt-4o-mini", input_tokens=1000, output_tokens=500, cached_tokens=200
    )
    assert cost_mini == 0.000435

    # gpt-4o: $2.50/1M input, $1.25/1M cached, $10.00/1M output
    # 1,000 total prompt (0 cached), 1,000 output:
    # 1000 * 2.50 / 1M + 1000 * 10.00 / 1M = 0.0025 + 0.01 = 0.0125
    cost_4o = calculate_openai_cost(
        "gpt-4o", input_tokens=1000, output_tokens=1000, cached_tokens=0
    )
    assert cost_4o == 0.0125


def test_estimate_package_cost_minimum_floor():
    """Never promise less than $0.01 per package when LLM calls were made."""
    from app.models.diagnostics import UsageRecord

    rec_cheap = UsageRecord(
        provider="openai",
        model="gpt-4o-mini",
        task_role="extraction",
        input_tokens=10,
        output_tokens=10,
        cached_tokens=0,
        total_calls=1,
        estimated_cost_usd=0.00002,
        timestamp=datetime.now(UTC),
    )
    # Total is $0.00002, but floor must enforce $0.01
    assert estimate_package_cost([rec_cheap]) == 0.01


def test_shared_openai_run_ceiling_across_roles(temp_db: DatabaseManager, monkeypatch):
    """Extraction and creative roles share the same run ceiling."""
    # Set ceiling of 3 calls per run
    monkeypatch.setenv("OPENAI_MAX_CALLS_PER_RUN", "3")
    monkeypatch.setattr("app.config.get_settings", lambda: Settings(OPENAI_MAX_CALLS_PER_RUN=3))

    run_id = "run_shared_ceiling_test"
    with temp_db.session() as session:
        budget = BudgetService(session, settings=Settings(OPENAI_MAX_CALLS_PER_RUN=3))

        # Call 1: extraction
        r1 = budget.check_and_reserve(run_id, "openai", task_role="extraction")
        budget.commit_reservation(r1, actual_units=1.0)

        # Call 2: creative
        r2 = budget.check_and_reserve(run_id, "openai", task_role="creative")
        budget.commit_reservation(r2, actual_units=1.0)

        # Call 3: extraction
        r3 = budget.check_and_reserve(run_id, "openai", task_role="extraction")
        budget.commit_reservation(r3, actual_units=1.0)

        # Call 4: creative -> must raise BudgetExceededError
        with pytest.raises(BudgetExceededError) as exc_info:
            budget.check_and_reserve(run_id, "openai", task_role="creative")

        assert "OpenAI run ceiling exceeded" in str(exc_info.value)


def test_youtube_quota_resets_at_pacific_time_midnight(temp_db: DatabaseManager):
    """YouTube daily quota resets at midnight US Pacific Time, not UTC midnight."""
    yt_settings = Settings(YOUTUBE_SEARCH_CALLS_PER_DAY=2)

    # PDT is UTC-7.
    # 2026-09-18 06:00:00 UTC is 2026-09-17 23:00:00 PDT (Day 1 in Pacific Time)
    t_day1 = datetime(2026, 9, 18, 6, 0, 0, tzinfo=UTC)
    current_time = t_day1

    assert get_quota_date("youtube", t_day1) == "2026-09-17"
    assert get_quota_date("other", t_day1) == "2026-09-18"

    with temp_db.session() as session:
        budget = BudgetService(session, clock=lambda: current_time, settings=yt_settings)

        # Consume 2 calls on Day 1 in Pacific Time
        r1 = budget.check_and_reserve("run_yt_1", "youtube")
        budget.commit_reservation(r1)

        r2 = budget.check_and_reserve("run_yt_1", "youtube")
        budget.commit_reservation(r2)

        # Third attempt on Day 1 must exceed daily quota
        with pytest.raises(BudgetExceededError) as exc_info:
            budget.check_and_reserve("run_yt_1", "youtube")
        assert "YouTube daily search ceiling exceeded" in str(exc_info.value)

    # Advance clock to 2026-09-18 07:05:00 UTC -> 2026-09-18 00:05:00 PDT (Day 2 in Pacific Time)
    current_time = datetime(2026, 9, 18, 7, 5, 0, tzinfo=UTC)
    assert get_quota_date("youtube", current_time) == "2026-09-18"

    # In Day 2, daily quota has reset! Reservation must succeed
    with temp_db.session() as session:
        budget = BudgetService(session, clock=lambda: current_time, settings=yt_settings)
        r_day2 = budget.check_and_reserve("run_yt_2", "youtube")
        assert r_day2 is not None


def test_retry_accounting_and_uncertain_failures(temp_db: DatabaseManager):
    """Retries record separate attempts; ambiguous network failures remain uncertain and consume budget."""
    retry_settings = Settings(OPENAI_MAX_CALLS_PER_RUN=2)
    run_id = "run_retry_test"

    with temp_db.session() as session:
        budget = BudgetService(session, settings=retry_settings)

        # Attempt 1: reservation
        r1 = budget.check_and_reserve(run_id, "openai", task_role="extraction", attempt_number=1)

        # Network timeout / mid-stream disconnect occurred -> marked uncertain
        budget.fail_reservation(r1, error_code="TIMEOUT", is_uncertain=True)

        # Attempt 2: retry reservation
        r2 = budget.check_and_reserve(run_id, "openai", task_role="extraction", attempt_number=2)
        budget.commit_reservation(r2, actual_units=1.0, input_tokens=500, output_tokens=200)

        # Attempt 3: Run ceiling was 2, attempt 1 was uncertain (consumed 1 slot) and attempt 2 committed (consumed 1 slot)
        # Attempt 3 must be blocked!
        with pytest.raises(BudgetExceededError) as exc_info:
            budget.check_and_reserve(run_id, "openai", task_role="extraction", attempt_number=3)

        assert "OpenAI run ceiling exceeded" in str(exc_info.value)


def test_deterministic_failure_releases_reservation(temp_db: DatabaseManager):
    """Deterministic failure (is_uncertain=False) cancels reservation and releases capacity."""
    rel_settings = Settings(OPENAI_MAX_CALLS_PER_RUN=1)
    run_id = "run_release_test"

    with temp_db.session() as session:
        budget = BudgetService(session, settings=rel_settings)

        # Reserve
        r1 = budget.check_and_reserve(run_id, "openai", task_role="extraction")

        # Deterministic local error (e.g. invalid arguments before network dispatch)
        budget.fail_reservation(r1, error_code="VALIDATION_ERROR", is_uncertain=False)

        # Capacity should be released: second attempt must succeed despite ceiling of 1
        r2 = budget.check_and_reserve(run_id, "openai", task_role="extraction")
        assert r2 is not None
