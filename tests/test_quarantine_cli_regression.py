"""Automated regression test suite for database quarantine CLI tooling."""

from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from pydantic import HttpUrl

from app.cli import handle_quarantine
from app.models.candidate import Candidate, CandidateProvenance, OriginMode, ProcessingStatus
from app.storage.db import DatabaseManager
from app.storage.repository import CandidateRepository


@pytest.fixture
def test_db_with_candidates(tmp_path: Path) -> tuple[DatabaseManager, str, str]:
    """Create a temporary SQLite database containing one contaminated candidate and one clean candidate."""
    db_path = tmp_path / "ideation_test.db"
    db = DatabaseManager(db_path)
    db.initialize()

    contaminated_id = "cand_contaminated_001"
    clean_id = "cand_clean_002"

    with db.session() as session:
        repo = CandidateRepository(session)

        # Contaminated candidate (sighting contains fixture_file)
        contam_cand = Candidate(
            id=contaminated_id,
            provider="rss",
            source="NASA RSS",
            canonical_url=HttpUrl("https://example.org/fixture_test"),
            title="Contaminated Fixture Exoplanet Discovery",
            summary="Test summary",
            category="space",
            published_at=datetime.now(UTC),
            origin_mode=OriginMode.LIVE,
            status=ProcessingStatus.DISCOVERED,
            provenance=[
                CandidateProvenance(
                    provider_name="nasa_rss",
                    retrieved_at=datetime.now(UTC),
                    raw_metadata={"fixture_file": "nasa_rss.xml"},
                )
            ],
        )
        repo.upsert_candidate(contam_cand)

        # Clean live candidate
        clean_cand = Candidate(
            id=clean_id,
            provider="nasa_api",
            source="NASA APOD Live",
            canonical_url=HttpUrl("https://example.org/live_test"),
            title="Clean Live Space Observation",
            summary="Clean summary",
            category="space",
            published_at=datetime.now(UTC),
            origin_mode=OriginMode.LIVE,
            status=ProcessingStatus.DISCOVERED,
            provenance=[
                CandidateProvenance(
                    provider_name="nasa_api",
                    retrieved_at=datetime.now(UTC),
                    raw_metadata={"api_version": "v1"},
                )
            ],
        )
        repo.upsert_candidate(clean_cand)

    return db, contaminated_id, clean_id


def test_quarantine_dry_run_does_not_mutate_db_or_create_backup(
    test_db_with_candidates: tuple[DatabaseManager, str, str],
):
    """1. Prove that --dry-run scans contaminated candidates without creating backups or mutating state."""
    db, contam_id, clean_id = test_db_with_candidates
    db_path = str(db.db_path)

    args = argparse.Namespace(
        db_path=db_path,
        dry_run=True,
        list=False,
        unquarantine=None,
        json=True,
    )

    code = handle_quarantine(args)
    assert code == 0

    bak_files = list(db.db_path.parent.glob("*.bak_*"))
    assert len(bak_files) == 0, f"Expected 0 backup files on dry-run, found: {bak_files}"

    with db.session() as session:
        repo = CandidateRepository(session)
        cand = repo.get_by_id(contam_id)
        assert cand is not None
        assert not cand.is_quarantined
        assert cand.status == ProcessingStatus.DISCOVERED.value


def test_quarantine_apply_creates_backup_and_quarantines_contaminated(
    test_db_with_candidates: tuple[DatabaseManager, str, str],
):
    """2. Prove that applying quarantine creates a timestamped backup and updates contaminated candidate state."""
    db, contam_id, clean_id = test_db_with_candidates
    db_path = str(db.db_path)

    args = argparse.Namespace(
        db_path=db_path,
        dry_run=False,
        list=False,
        unquarantine=None,
        json=True,
    )

    code = handle_quarantine(args)
    assert code == 0

    bak_files = list(db.db_path.parent.glob("*.bak_*"))
    assert len(bak_files) >= 1, "Expected backup file created before applying quarantine."

    with db.session() as session:
        repo = CandidateRepository(session)

        contam_cand = repo.get_by_id(contam_id)
        assert contam_cand is not None
        assert contam_cand.is_quarantined
        assert contam_cand.status == ProcessingStatus.QUARANTINED.value
        assert "fixture_file='nasa_rss.xml'" in contam_cand.quarantine_reason

        clean_cand = repo.get_by_id(clean_id)
        assert clean_cand is not None
        assert not clean_cand.is_quarantined
        assert clean_cand.status == ProcessingStatus.DISCOVERED.value


def test_quarantine_list_and_unquarantine_restoration(
    test_db_with_candidates: tuple[DatabaseManager, str, str], capsys
):
    """3. Prove that CLI --list displays quarantined items and --unquarantine restores candidate state."""
    db, contam_id, clean_id = test_db_with_candidates
    db_path = str(db.db_path)

    # First apply quarantine
    handle_quarantine(
        argparse.Namespace(db_path=db_path, dry_run=False, list=False, unquarantine=None, json=True)
    )
    capsys.readouterr()  # Clear stdout from apply output

    # Test --list --json
    list_args = argparse.Namespace(
        db_path=db_path, dry_run=False, list=True, unquarantine=None, json=True
    )
    code = handle_quarantine(list_args)
    assert code == 0
    captured = capsys.readouterr()
    listed_data = json.loads(captured.out)
    assert len(listed_data) == 1
    assert listed_data[0]["candidate_id"] == contam_id

    # Test --unquarantine <candidate_id>
    unquar_args = argparse.Namespace(
        db_path=db_path, dry_run=False, list=False, unquarantine=contam_id, json=False
    )
    code = handle_quarantine(unquar_args)
    assert code == 0

    with db.session() as session:
        repo = CandidateRepository(session)
        cand = repo.get_by_id(contam_id)
        assert cand is not None
        assert not cand.is_quarantined
        assert cand.status == ProcessingStatus.DISCOVERED.value


def test_quarantine_idempotency(test_db_with_candidates: tuple[DatabaseManager, str, str]):
    """4. Prove that applying quarantine twice is idempotent and does not break database state."""
    db, contam_id, clean_id = test_db_with_candidates
    db_path = str(db.db_path)

    args = argparse.Namespace(
        db_path=db_path, dry_run=False, list=False, unquarantine=None, json=True
    )

    # First run
    assert handle_quarantine(args) == 0

    # Second run
    assert handle_quarantine(args) == 0

    with db.session() as session:
        repo = CandidateRepository(session)
        contam_cand = repo.get_by_id(contam_id)
        assert contam_cand is not None
        assert contam_cand.is_quarantined
        assert contam_cand.status == ProcessingStatus.QUARANTINED.value
