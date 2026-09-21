"""Automated migration regression test for dynamic schema upgrade compatibility."""

from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path

from app.storage.db import DatabaseManager
from app.storage.repository import CandidateRepository


def test_additive_migration_adds_discovery_run_id_without_data_loss(tmp_path: Path):
    """Verify that applying additive migrations to a pre-existing DB adds discovery_run_id without data loss."""
    db_file = tmp_path / "legacy_schema.db"
    conn = sqlite3.connect(db_file)
    cursor = conn.cursor()

    cursor.execute(
        """
        CREATE TABLE schema_migrations (
            version VARCHAR(32) PRIMARY KEY,
            applied_at DATETIME NOT NULL
        );
        """
    )
    cursor.execute(
        "INSERT INTO schema_migrations (version, applied_at) VALUES ('1.0', '2026-09-19 12:00:00');"
    )

    cursor.execute(
        """
        CREATE TABLE candidates (
            id VARCHAR(64) PRIMARY KEY,
            provider VARCHAR(64) NOT NULL,
            source VARCHAR(128) NOT NULL,
            canonical_url VARCHAR(1024) UNIQUE NOT NULL,
            title TEXT NOT NULL,
            summary TEXT,
            category VARCHAR(64),
            status VARCHAR(32),
            published_at DATETIME,
            retrieved_at DATETIME NOT NULL,
            preliminary_score FLOAT,
            enriched_score FLOAT,
            score_details_json TEXT,
            rejection_reason TEXT,
            origin_mode VARCHAR(32) DEFAULT 'live',
            is_quarantined BOOLEAN DEFAULT 0,
            quarantine_reason TEXT,
            created_at DATETIME NOT NULL,
            updated_at DATETIME NOT NULL
        );
        """
    )

    # Note: legacy candidate_sightings table BEFORE discovery_run_id column
    cursor.execute(
        """
        CREATE TABLE candidate_sightings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            candidate_id VARCHAR(64) NOT NULL,
            provider_name VARCHAR(64) NOT NULL,
            provider_item_id VARCHAR(256),
            origin_mode VARCHAR(32) DEFAULT 'live',
            retrieved_at DATETIME NOT NULL,
            raw_metadata_json TEXT DEFAULT '{}',
            FOREIGN KEY (candidate_id) REFERENCES candidates(id) ON DELETE CASCADE
        );
        """
    )

    # Insert test data
    cursor.execute(
        """
        INSERT INTO candidates (id, provider, source, canonical_url, title, retrieved_at, created_at, updated_at)
        VALUES ('cand_mig_1', 'rss', 'nature', 'https://nature.com/articles/mig1', 'Migration Test', '2026-09-20 10:00:00', '2026-09-20 10:00:00', '2026-09-20 10:00:00');
        """
    )
    cursor.execute(
        """
        INSERT INTO candidate_sightings (candidate_id, provider_name, provider_item_id, origin_mode, retrieved_at)
        VALUES ('cand_mig_1', 'rss', 'item_mig_1', 'live', '2026-09-20 10:00:00');
        """
    )
    conn.commit()
    conn.close()

    # Initialize DatabaseManager on the pre-existing DB
    db_mgr = DatabaseManager(db_file)
    db_mgr.initialize()

    # Verify discovery_run_id column exists now
    conn_after = sqlite3.connect(db_file)
    cursor_after = conn_after.cursor()
    cursor_after.execute("PRAGMA table_info(candidate_sightings);")
    cols = [row[1] for row in cursor_after.fetchall()]
    conn_after.close()

    assert "discovery_run_id" in cols

    # Verify 100% data preservation
    with db_mgr.session() as session:
        repo = CandidateRepository(session)
        cand = repo.get_by_id("cand_mig_1")
        assert cand is not None
        assert cand.title == "Migration Test"
        assert len(cand.sightings) == 1
        assert cand.sightings[0].provider_item_id == "item_mig_1"


def test_existing_data_ideation_db_disposable_copy_migration(tmp_path: Path):
    """If data/ideation.db exists, copy to a temp path, initialize, and verify zero data loss."""
    source_db = Path("data/ideation.db")
    if not source_db.exists():
        return

    temp_db = tmp_path / "copy_ideation.db"
    shutil.copy2(source_db, temp_db)

    # Count pre-migration rows
    conn_pre = sqlite3.connect(temp_db)
    cur_pre = conn_pre.cursor()
    cur_pre.execute("SELECT COUNT(*) FROM candidates;")
    cand_count_pre = cur_pre.fetchone()[0]
    cur_pre.execute("SELECT COUNT(*) FROM candidate_sightings;")
    sight_count_pre = cur_pre.fetchone()[0]
    conn_pre.close()

    # Apply migration via DatabaseManager
    db_mgr = DatabaseManager(temp_db)
    db_mgr.initialize()

    # Count post-migration rows
    conn_post = sqlite3.connect(temp_db)
    cur_post = conn_post.cursor()
    cur_post.execute("SELECT COUNT(*) FROM candidates;")
    cand_count_post = cur_post.fetchone()[0]
    cur_post.execute("SELECT COUNT(*) FROM candidate_sightings;")
    sight_count_post = cur_post.fetchone()[0]

    cur_post.execute("PRAGMA table_info(candidate_sightings);")
    cols = [row[1] for row in cur_post.fetchall()]
    conn_post.close()

    assert "discovery_run_id" in cols
    assert cand_count_post == cand_count_pre
    assert sight_count_post == sight_count_pre


def test_additive_migration_is_idempotent_when_executed_twice(tmp_path: Path):
    """Verify that DatabaseManager._apply_additive_migrations() is idempotent when executed twice."""
    db_file = tmp_path / "idempotent_test.db"
    db_mgr = DatabaseManager(db_file)
    db_mgr.initialize()

    # Explicitly execute additive migrations a second time
    db_mgr._apply_additive_migrations()

    # Verify database remains in valid state and discovery_run_id column is present
    conn = sqlite3.connect(db_file)
    cursor = conn.cursor()
    cursor.execute("PRAGMA table_info(candidate_sightings);")
    cols = [row[1] for row in cursor.fetchall()]
    conn.close()

    assert "discovery_run_id" in cols
