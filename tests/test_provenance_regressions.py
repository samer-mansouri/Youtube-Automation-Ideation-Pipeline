"""Automated regressions for candidate provenance deduplication, origin mode, and export bounding."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from app.export.exporter import validate_exported_package
from app.models.candidate import Candidate, CandidateProvenance, ProcessingStatus
from app.storage.db import DatabaseManager
from app.storage.repository import CandidateRepository


def test_fixture_file_nested_under_raw_metadata_detected(tmp_path: Path):
    """1. Verify that fixture_file nested inside raw_metadata triggers fixture contamination FAIL in live package validation."""
    pkg_dir = tmp_path / "proj_live_test"
    pkg_dir.mkdir(parents=True, exist_ok=True)

    # Candidate with fixture_file inside raw_metadata
    cand_data = {
        "id": "cand_fixture_nested",
        "provider": "rss",
        "source": "nature",
        "canonical_url": "https://nature.com/articles/d41586-026-00123",
        "title": "Nested Fixture Contamination Test",
        "summary": "Summary text",
        "status": "triaged",
        "origin_mode": "mixed",
        "provenance": [
            {
                "schema_version": "1.0",
                "provider_name": "rss",
                "provider_item_id": "item_1",
                "retrieved_at": "2026-09-20T10:00:00Z",
                "origin_mode": "fixture",
                "raw_metadata": {"fixture_file": "nasa_rss.xml"},
            }
        ],
    }
    (pkg_dir / "candidate.json").write_text(json.dumps(cand_data, indent=2))
    (pkg_dir / "manifest.json").write_text(
        json.dumps({"is_fixture_demo": False, "ready_for_review": True})
    )
    (pkg_dir / "sources.md").write_text(
        "# Sources\n| Doc ID | Publisher |\n| :--- | :--- |\n| `src_1` | Nature |\n"
    )
    (pkg_dir / "research.json").write_text(json.dumps({"claim_ledger": [], "source_documents": []}))

    is_valid, issues, layers = validate_exported_package(pkg_dir, return_layers=True)
    assert not is_valid
    assert layers["source_integrity"]["status"] == "FAIL"
    assert any("contains fixture_file" in msg for msg in layers["source_integrity"]["issues"])


def test_duplicate_sighting_same_run_not_duplicated(tmp_path: Path):
    """2. Verify re-inserting an identical sighting in the same discovery run is not duplicated."""
    db_path = tmp_path / "dedup_test.db"
    db = DatabaseManager(db_path)
    db.initialize()

    t1 = datetime(2026, 9, 20, 10, 0, 0, tzinfo=UTC)
    cand = Candidate(
        id="cand_dedup_1",
        provider="rss",
        source="nature",
        canonical_url="https://nature.com/articles/d41586-026-00123",
        title="Deduplication Test",
        summary="Summary",
        status=ProcessingStatus.DISCOVERED,
        retrieved_at=t1,
        provenance=[
            CandidateProvenance(
                provider_name="rss",
                provider_item_id="item_100",
                retrieved_at=t1,
                raw_metadata={"run": 1},
            )
        ],
    )

    with db.session() as session:
        repo = CandidateRepository(session)
        repo.upsert_candidate(cand)
        repo.upsert_candidate(cand)  # Duplicate same run

    with db.session() as session:
        repo = CandidateRepository(session)
        c_m = repo.get_by_id("cand_dedup_1")
        assert len(c_m.sightings) == 1


def test_later_legitimate_resighting_preserved(tmp_path: Path):
    """3. Verify a legitimate later re-sighting at a distinct timestamp is preserved in SQLite."""
    db_path = tmp_path / "resighting_test.db"
    db = DatabaseManager(db_path)
    db.initialize()

    t1 = datetime(2026, 9, 20, 10, 0, 0, tzinfo=UTC)
    t2 = datetime(2026, 9, 20, 14, 0, 0, tzinfo=UTC)

    cand1 = Candidate(
        id="cand_resight_1",
        provider="rss",
        source="nature",
        canonical_url="https://nature.com/articles/d41586-026-00123",
        title="Resighting Test",
        summary="Summary",
        status=ProcessingStatus.DISCOVERED,
        retrieved_at=t1,
        provenance=[
            CandidateProvenance(
                provider_name="rss",
                provider_item_id="item_100",
                retrieved_at=t1,
                raw_metadata={"run": 1},
            )
        ],
    )
    cand2 = Candidate(
        id="cand_resight_1",
        provider="rss",
        source="nature",
        canonical_url="https://nature.com/articles/d41586-026-00123",
        title="Resighting Test",
        summary="Summary updated",
        status=ProcessingStatus.TRIAGED,
        retrieved_at=t2,
        provenance=[
            CandidateProvenance(
                provider_name="rss",
                provider_item_id="item_100",
                retrieved_at=t2,
                raw_metadata={"run": 2},
            )
        ],
    )

    with db.session() as session:
        repo = CandidateRepository(session)
        repo.upsert_candidate(cand1)
        repo.upsert_candidate(cand2)

    with db.session() as session:
        repo = CandidateRepository(session)
        c_m = repo.get_by_id("cand_resight_1")
        assert len(c_m.sightings) == 2


def test_1000_sightings_export_bounding_and_history_summary(tmp_path: Path):
    """5. Demonstrate export bound with 1,000 stored sightings, verifying max 20 exported + history_summary."""
    db_path = tmp_path / "1000_sightings_test.db"
    db = DatabaseManager(db_path)
    db.initialize()

    t_base = datetime(2026, 9, 20, 10, 0, 0, tzinfo=UTC)
    cand = Candidate(
        id="cand_1000_test",
        provider="rss",
        source="nature",
        canonical_url="https://nature.com/articles/d41586-026-00999",
        title="1,000 Sightings Test",
        summary="Summary text",
        status=ProcessingStatus.DISCOVERED,
        retrieved_at=t_base,
    )

    with db.session() as session:
        repo = CandidateRepository(session)
        repo.upsert_candidate(cand)

    # Insert 999 additional sightings (total 1,000 with initial) across multiple providers and run IDs
    with db.session() as session:
        c_m = session.get(
            CandidateRepository(session).get_by_id("cand_1000_test").__class__, "cand_1000_test"
        )
        from app.storage.models import CandidateSightingModel

        for i in range(999):
            prov_name = "rss" if i % 2 == 0 else "nasa"
            c_m.sightings.append(
                CandidateSightingModel(
                    candidate_id="cand_1000_test",
                    provider_name=prov_name,
                    provider_item_id=f"item_{i}",
                    discovery_run_id=f"run_{i // 100}",
                    origin_mode="live",
                    retrieved_at=t_base,
                    raw_metadata_json=f'{{"index": {i}}}',
                )
            )

    with db.session() as session:
        repo = CandidateRepository(session)
        c_m = repo.get_by_id("cand_1000_test")
        assert len(c_m.sightings) == 1000

        domain_cand = repo.to_domain(c_m)
        assert len(domain_cand.provenance) == 20
        assert domain_cand.history_summary is not None
        assert domain_cand.history_summary.total_sightings == 1000
        assert domain_cand.history_summary.max_exported_provenance == 20
        assert domain_cand.history_summary.unique_providers == 2

        dump = domain_cand.model_dump(mode="json")
        assert len(dump["provenance"]) == 20
        assert dump["history_summary"]["total_sightings"] == 1000
        assert dump["history_summary"]["max_exported_provenance"] == 20
