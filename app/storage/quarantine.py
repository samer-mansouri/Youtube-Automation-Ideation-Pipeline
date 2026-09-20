"""Database quarantine tooling for isolating fixture-contaminated candidates safely and reversibly."""

from __future__ import annotations

import json
import logging
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.candidate import OriginMode, ProcessingStatus
from app.storage.db import DatabaseManager
from app.storage.models import CandidateModel

logger = logging.getLogger(__name__)


def backup_database(db_path: Path) -> Path:
    """Create a timestamped backup of the SQLite database file before applying mutations."""
    if not db_path.exists():
        raise FileNotFoundError(f"Database file not found at '{db_path}' for backup.")

    timestamp = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
    backup_path = db_path.parent / f"{db_path.name}.bak_{timestamp}"
    shutil.copy2(db_path, backup_path)
    logger.info("Database backed up to %s", backup_path)
    return backup_path


def scan_contaminated_candidates(session: Session) -> list[tuple[CandidateModel, list[str]]]:
    """Identify candidates contaminated with test fixture data or invalid origins.

    Returns:
        List of tuples: (candidate_model, reasons)
    """
    stmt = select(CandidateModel)
    candidates = list(session.scalars(stmt).all())
    contaminated: list[tuple[CandidateModel, list[str]]] = []

    for cand in candidates:
        reasons: list[str] = []
        has_fixture_sighting = False
        has_live_sighting = False

        for sighting in cand.sightings:
            raw_meta = {}
            if sighting.raw_metadata_json:
                try:
                    raw_meta = json.loads(sighting.raw_metadata_json)
                except Exception:
                    pass

            if "fixture_file" in raw_meta:
                has_fixture_sighting = True
                reasons.append(
                    f"Sighting from provider '{sighting.provider_name}' contains fixture_file='{raw_meta['fixture_file']}'"
                )
            elif "fixture" in (sighting.provider_name or "").lower():
                has_fixture_sighting = True
                reasons.append(f"Sighting from fixture provider '{sighting.provider_name}'")
            elif sighting.origin_mode == OriginMode.FIXTURE.value:
                has_fixture_sighting = True
                reasons.append("Sighting explicitly tagged as OriginMode.FIXTURE")
            else:
                has_live_sighting = True

        prov_str = (cand.provider or "").lower()
        src_str = (cand.source or "").lower()
        if "fixture" in prov_str or "fixture" in src_str:
            reasons.append(
                f"Candidate provider/source indicates fixture: {cand.provider}/{cand.source}"
            )
            has_fixture_sighting = True

        if has_fixture_sighting and has_live_sighting:
            reasons.append("Candidate contains mixed live and fixture sightings (OriginMode.MIXED)")

        if reasons:
            contaminated.append((cand, reasons))

    return contaminated


def apply_quarantine(
    db_manager: DatabaseManager,
    dry_run: bool = False,
    backup: bool = True,
) -> dict[str, Any]:
    """Scan and quarantine fixture-contaminated candidates.

    Args:
        db_manager: DatabaseManager connected to target database.
        dry_run: If True, simulate actions without modifying database.
        backup: If True, create a timestamped backup before mutation.

    Returns:
        Summary report dictionary.
    """
    db_manager.initialize()
    backup_file: str | None = None

    if not dry_run and backup and db_manager.db_path and db_manager.db_path.exists():
        backup_path = backup_database(db_manager.db_path)
        backup_file = str(backup_path)

    results: list[dict[str, Any]] = []

    with db_manager.session() as session:
        contaminated = scan_contaminated_candidates(session)

        for cand, reasons in contaminated:
            cand_info = {
                "candidate_id": cand.id,
                "title": cand.title,
                "current_status": cand.status,
                "current_origin": cand.origin_mode,
                "is_quarantined": cand.is_quarantined,
                "reasons": reasons,
                "action": "would_quarantine" if dry_run else "quarantined",
            }
            results.append(cand_info)

            if not dry_run:
                cand.is_quarantined = True
                cand.quarantine_reason = "; ".join(reasons)
                cand.status = ProcessingStatus.QUARANTINED.value
                if "mixed" in cand.quarantine_reason.lower():
                    cand.origin_mode = OriginMode.MIXED.value
                else:
                    cand.origin_mode = OriginMode.FIXTURE.value

                # Also update sighting origin modes
                for sighting in cand.sightings:
                    meta = {}
                    if sighting.raw_metadata_json:
                        try:
                            meta = json.loads(sighting.raw_metadata_json)
                        except Exception:
                            pass
                    if (
                        "fixture_file" in meta
                        or "fixture" in (sighting.provider_name or "").lower()
                    ):
                        sighting.origin_mode = OriginMode.FIXTURE.value

                cand.updated_at = datetime.now(UTC)

    return {
        "dry_run": dry_run,
        "backup_path": backup_file,
        "total_scanned_contaminated": len(results),
        "candidates": results,
    }


def restore_database(backup_path: Path, target_db_path: Path) -> None:
    """Restore a database file from a backup."""
    if not backup_path.exists():
        raise FileNotFoundError(f"Backup file not found at '{backup_path}'.")
    shutil.copy2(backup_path, target_db_path)
    logger.info("Restored database from %s to %s", backup_path, target_db_path)
