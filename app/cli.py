"""Command-line interface for Future Science Shorts Ideation Engine.

All arguments, help formatting, and version reporting operate completely offline
without reading credentials, accessing databases, or contacting external networks.
"""

from __future__ import annotations

import argparse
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
        "discover", help="Discover candidate topics from feeds."
    )
    discover_parser.add_argument(
        "--live", action="store_true", help="Query live discovery endpoints (requires opt-in)."
    )
    discover_parser.add_argument(
        "--fixtures", action="store_true", help="Ingest offline demo feeds from fixtures."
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

    subparsers.add_parser("shortlist", help="Display current ranked candidate shortlist.")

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
        from app.discovery.service import FeedDiscoveryService
        from app.storage.db import DatabaseManager

        db = DatabaseManager()
        db.initialize()
        service = FeedDiscoveryService(db_manager=db)

        if getattr(args, "health", False):
            from app.providers.nasa import NasaClient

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

        if getattr(args, "fixtures", False):
            fixture_dir = Path("tests/fixtures/feeds")
            default_fixtures: list[tuple[str, Path, str, bool]] = []
            if fixture_dir.exists():
                for f in fixture_dir.glob("*.xml"):
                    is_acad = "arxiv" in f.name.lower()
                    default_fixtures.append((f.stem, f, "future_science", is_acad))

            total_discovered = 0
            total_persisted = 0
            feeds_count = 0

            if default_fixtures and not getattr(args, "nasa", False):
                res = service.ingest_fixtures(default_fixtures)
                total_discovered += res.candidates_discovered
                total_persisted += res.candidates_persisted
                feeds_count += res.total_feeds_processed

            # Ingest NASA fixture if --nasa requested or general fixtures run
            nasa_fixture = Path("tests/fixtures/nasa/apod_sample.json")
            if (getattr(args, "nasa", False) or not default_fixtures) and nasa_fixture.exists():
                from app.providers.nasa import NasaClient

                nasa_client = NasaClient(db_manager=db)
                nasa_res = nasa_client.load_from_fixture(nasa_fixture)
                total_discovered += len(nasa_res.candidates)
                total_persisted += len(nasa_res.candidates)
                sys.stdout.write(
                    f"Discovered {len(nasa_res.candidates)} NASA APOD candidates from fixture.\n"
                )
                return 0

            if not default_fixtures:
                sys.stdout.write("No XML fixtures found in tests/fixtures/feeds.\n")
                return 0

            sys.stdout.write(
                f"Discovered {total_discovered} entries, "
                f"persisted {total_persisted} candidates across {feeds_count} fixture feeds.\n"
            )
            return 0

        if getattr(args, "live", False):
            if getattr(args, "nasa", False):
                from app.providers.nasa import NasaClient

                nasa_client = NasaClient(db_manager=db)
                nasa_res = nasa_client.discover(lookback_days=getattr(args, "lookback_days", None))
                if nasa_res.disabled:
                    sys.stdout.write("NASA adapter is disabled (missing credentials).\n")
                    return 1
                sys.stdout.write(
                    f"NASA live discovery complete: {len(nasa_res.candidates)} candidates discovered "
                    f"(from_cache={nasa_res.from_cache}, is_demo_key={nasa_res.is_demo_key}).\n"
                )
                return 0

            feeds = [args.feed] if getattr(args, "feed", None) else None
            res = service.discover(
                feed_names=feeds, lookback_days=getattr(args, "lookback_days", None)
            )
            sys.stdout.write(
                f"Live discovery complete: {res.candidates_discovered} discovered, "
                f"{res.candidates_persisted} persisted across {res.total_feeds_processed} feeds.\n"
            )
            return 0

        sys.stdout.write(
            "Feed discovery: specify --fixtures for offline demo ingestion, "
            "--health for configuration checking, or --live for live network discovery.\n"
        )
        return 0

    if args.command in {"health", "demo", "shortlist", "generate", "validate"}:
        sys.stdout.write(
            f"Command '{args.command}' is scheduled for implementation in a later build stage.\n"
        )
        return 0

    return 0


if __name__ == "__main__":
    sys.exit(main())
