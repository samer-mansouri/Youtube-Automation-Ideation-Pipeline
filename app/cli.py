"""Command-line interface for Future Science Shorts Ideation Engine.

All arguments, help formatting, and version reporting operate completely offline
without reading credentials, accessing databases, or contacting external networks.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from app import __version__


def build_parser() -> argparse.ArgumentParser:
    """Construct the command-line argument parser.

    Does not inspect environment variables, read secrets, initialize database connections,
    or perform network calls.
    """
    parser = argparse.ArgumentParser(
        prog="python -m app",
        description=(
            "Future Science Shorts Ideation Engine - Local Python ideation engine "
            "for future science, space, and extreme engineering cinematic Shorts."
        ),
    )
    parser.add_argument(
        "-v",
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
        help="Show program's version number and exit.",
    )

    subparsers = parser.add_subparsers(
        title="Commands",
        dest="command",
        description="Supported pipeline commands (implemented across stages 01-15)",
    )

    # Placeholders for future stage commands to document the CLI contract
    health_parser = subparsers.add_parser(
        "health", help="Check local environment and optional live services."
    )
    health_parser.add_argument("--live", action="store_true", help="Check live network endpoints.")

    subparsers.add_parser(
        "demo", help="Generate an offline demo production package using fixtures."
    )

    discover_parser = subparsers.add_parser(
        "discover", help="Discover candidate topics from feeds and run explainable ranking."
    )
    discover_parser.add_argument(
        "--live", action="store_true", help="Query live discovery endpoints (requires opt-in)."
    )
    discover_parser.add_argument(
        "--fixtures", action="store_true", help="Ingest offline demo feeds from fixtures."
    )
    discover_parser.add_argument(
        "--enrich",
        action="store_true",
        default=False,
        help="Enrich frozen shortlist with YouTube comparison signals.",
    )
    discover_parser.add_argument(
        "--no-enrich",
        dest="enrich",
        action="store_false",
        help="Disable YouTube comparison enrichment.",
    )
    discover_parser.add_argument("--feed", type=str, help="Ingest from a specific named feed.")
    discover_parser.add_argument(
        "--health",
        action="store_true",
        help="Validate feed configurations and endpoint reachability.",
    )
    discover_parser.add_argument(
        "--nasa", action="store_true", help="Discover space candidates from NASA APOD."
    )
    discover_parser.add_argument(
        "--lookback-days", type=int, default=None, help="Lookback window in days for discovery."
    )

    shortlist_parser = subparsers.add_parser(
        "shortlist", help="Display current ranked candidate shortlist (offline)."
    )
    shortlist_parser.add_argument(
        "--snapshot-id", type=str, default=None, help="Inspect a specific shortlist snapshot ID."
    )

    generate_parser = subparsers.add_parser(
        "generate", help="Generate production package for a candidate."
    )
    gen_group = generate_parser.add_mutually_exclusive_group()
    gen_group.add_argument("--candidate-id", type=str, help="Candidate ID to generate for.")
    gen_group.add_argument("--rank", type=int, help="Rank on shortlist snapshot to generate for.")
    generate_parser.add_argument("--live", action="store_true", help="Perform live LLM generation.")

    validate_parser = subparsers.add_parser(
        "validate", help="Validate a generated package directory."
    )
    validate_parser.add_argument("path", help="Path to package directory to validate.")

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point.

    Returns:
        Exit code (0 for success).
    """
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command is None:
        parser.print_help()
        return 0

    if args.command == "discover":
        from app.discovery.orchestrator import DiscoveryOrchestrator
        from app.discovery.service import FeedDiscoveryService
        from app.storage.db import DatabaseManager

        db = DatabaseManager()
        db.initialize()

        if getattr(args, "health", False):
            from app.providers.nasa import NasaClient

            service = FeedDiscoveryService(db_manager=db)
            reports = service.check_feed_health(live=getattr(args, "live", False))
            for r in reports:
                status_label = "OK" if r.get("accessible") else "FAIL"
                sys.stdout.write(f"[{status_label}] {r['name']} ({r['url']}): {r['status']}\n")

            nasa_client = NasaClient(db_manager=db)
            nasa_health = nasa_client.check_health(live=getattr(args, "live", False))
            nasa_status_label = (
                "OK" if nasa_health["status"] == "ok" else nasa_health["status"].upper()
            )
            sys.stdout.write(
                f"[{nasa_status_label}] nasa_apod ({nasa_health['endpoint']}): {nasa_health['detail']}\n"
            )
            return 0

        if getattr(args, "fixtures", False) and getattr(args, "nasa", False):
            from app.providers.nasa import NasaClient

            nasa_fixture = Path("tests/fixtures/nasa/apod_sample.json")
            if nasa_fixture.exists():
                nasa_client = NasaClient(db_manager=db)
                nasa_res = nasa_client.load_from_fixture(nasa_fixture)
                sys.stdout.write(
                    f"Discovered {len(nasa_res.candidates)} NASA APOD candidates from fixture.\n"
                )
                return 0

        is_live = getattr(args, "live", False)
        enrich = getattr(args, "enrich", False)
        lookback_days = getattr(args, "lookback_days", None)

        orchestrator = DiscoveryOrchestrator(db_manager=db)
        summary = orchestrator.discover(
            live=is_live,
            use_fixtures=not is_live or getattr(args, "fixtures", False),
            lookback_days=lookback_days,
            enrich=enrich,
        )

        sys.stdout.write("\n=== Discovery & Ranking Summary ===\n")
        sys.stdout.write(f"Run ID:            {summary.run_id}\n")
        sys.stdout.write(f"Total Discovered:  {summary.total_discovered}\n")
        sys.stdout.write(f"Eligible Topics:   {summary.total_eligible}\n")
        sys.stdout.write(f"Rejected Topics:   {summary.total_rejected}\n")
        if summary.snapshot_id:
            sys.stdout.write(f"Snapshot ID:       {summary.snapshot_id}\n")

        if summary.shortlist:
            sys.stdout.write("\n--- Frozen Shortlist (Top Candidates) ---\n")
            header = f"{'Rank':<5} {'Score':<8} {'Enriched':<9} {'Category':<18} {'Title'}\n"
            sys.stdout.write(header)
            sys.stdout.write("-" * 80 + "\n")
            for rank_idx, cand in enumerate(summary.shortlist, 1):
                prelim_str = (
                    f"{cand.preliminary_score:.1f}" if cand.preliminary_score is not None else "N/A"
                )
                enrich_str = (
                    f"{cand.enriched_score:.1f}" if cand.enriched_score is not None else "N/A"
                )
                title_trunc = cand.title[:45] + "..." if len(cand.title) > 48 else cand.title
                sys.stdout.write(
                    f"{rank_idx:<5} {prelim_str:<8} {enrich_str:<9} {cand.category:<18} {title_trunc}\n"
                )
        else:
            sys.stdout.write("\nNo eligible candidates met shortlist criteria.\n")

        return 0

    if args.command == "shortlist":
        from app.storage.db import DatabaseManager
        from app.storage.repository import CandidateRepository, ShortlistRepository

        db = DatabaseManager()
        db.initialize()

        with db.session() as session:
            shortlist_repo = ShortlistRepository(session)
            cand_repo = CandidateRepository(session)

            snapshot_id = getattr(args, "snapshot_id", None)
            if snapshot_id:
                snapshot = shortlist_repo.get_snapshot(snapshot_id)
            else:
                snapshot = shortlist_repo.get_latest_snapshot()

            if not snapshot:
                sys.stdout.write(
                    "No shortlist snapshot found in database. Run 'python -m app discover' first.\n"
                )
                return 0

            cand_ids: list[str] = json.loads(snapshot.ranked_candidate_ids_json)
            sys.stdout.write(f"\n=== Shortlist Snapshot: {snapshot.id} ===\n")
            sys.stdout.write(f"Created At:      {snapshot.created_at.isoformat()}\n")
            sys.stdout.write(f"Scoring Version: {snapshot.scoring_version}\n")
            sys.stdout.write(f"Total Ranked:    {len(cand_ids)}\n\n")

            header = f"{'Rank':<5} {'Score':<8} {'Enriched':<9} {'Category':<18} {'Title'}\n"
            sys.stdout.write(header)
            sys.stdout.write("-" * 80 + "\n")

            for rank_idx, cid in enumerate(cand_ids, 1):
                cand_model = cand_repo.get_by_id(cid)
                if not cand_model:
                    continue
                prelim_str = (
                    f"{cand_model.preliminary_score:.1f}"
                    if cand_model.preliminary_score is not None
                    else "N/A"
                )
                enrich_str = (
                    f"{cand_model.enriched_score:.1f}"
                    if cand_model.enriched_score is not None
                    else "N/A"
                )
                title_trunc = (
                    cand_model.title[:45] + "..."
                    if len(cand_model.title) > 48
                    else cand_model.title
                )
                sys.stdout.write(
                    f"{rank_idx:<5} {prelim_str:<8} {enrich_str:<9} {cand_model.category:<18} {title_trunc}\n"
                )

        return 0

    if args.command in {"health", "demo", "generate", "validate"}:
        sys.stdout.write(
            f"Command '{args.command}' is scheduled for implementation in a later build stage.\n"
        )
        return 0

    return 0


if __name__ == "__main__":
    sys.exit(main())
