"""Command-line interface for Future Science Shorts Ideation Engine.

All arguments, help formatting, and version reporting operate completely offline
without reading credentials, accessing databases, or contacting external networks.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence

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
        "--live", action="store_true", help="Query live discovery endpoints."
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

    if args.command in {"health", "demo", "discover", "shortlist", "generate", "validate"}:
        sys.stdout.write(
            f"Command '{args.command}' is scheduled for implementation in a later build stage.\n"
        )
        return 0

    return 0


if __name__ == "__main__":
    sys.exit(main())
