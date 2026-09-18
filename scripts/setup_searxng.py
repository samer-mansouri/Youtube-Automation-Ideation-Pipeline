#!/usr/bin/env python3
"""SearXNG runtime settings setup utility.

Generates an untracked, local searxng/settings.yml configuration file
from searxng/settings.template.yml with a cryptographically secure random secret_key.

Secrets are NEVER printed to stdout or logs.
"""

from __future__ import annotations

import argparse
import os
import re
import secrets
import sys
from pathlib import Path


def generate_secret_key() -> str:
    """Generate a 64-character cryptographically secure hex secret key."""
    return secrets.token_hex(32)


def is_valid_secret(secret: str) -> bool:
    """Validate that a secret key is non-empty, not a placeholder, and at least 32 characters."""
    if not secret or secret == "@SEARXNG_SECRET_KEY@":
        return False
    return len(secret.strip()) >= 32


def extract_existing_secret(content: str) -> str | None:
    """Extract an existing secret_key from settings content if present."""
    match = re.search(r'^\s*secret_key:\s*["\']?([^"\'\s]+)["\']?', content, re.MULTILINE)
    if match:
        candidate = match.group(1).strip()
        if is_valid_secret(candidate):
            return candidate
    return None


def setup_searxng_settings(
    template_path: Path,
    output_path: Path,
    force: bool = False,
) -> int:
    """Generate or update searxng/settings.yml with a secure secret key.

    Returns:
        0 on success, non-zero on failure.
    """
    if not template_path.is_file():
        sys.stderr.write(f"Error: SearXNG template not found at {template_path}\n")
        return 1

    output_path.parent.mkdir(parents=True, exist_ok=True)

    # Check for existing runtime configuration
    if output_path.is_file() and not force:
        try:
            existing_content = output_path.read_text(encoding="utf-8")
            existing_secret = extract_existing_secret(existing_content)
            if existing_secret:
                sys.stdout.write(
                    f"SearXNG runtime configuration already exists at {output_path} "
                    "with a valid secret key. Preserving existing configuration (use --force to regenerate).\n"
                )
                return 0
        except Exception as e:
            sys.stderr.write(f"Warning: Could not read existing {output_path}: {e}\n")

    # Read template
    try:
        template_content = template_path.read_text(encoding="utf-8")
    except Exception as e:
        sys.stderr.write(f"Error reading template: {e}\n")
        return 1

    # Generate new random secret
    secret = generate_secret_key()
    runtime_content = template_content.replace("@SEARXNG_SECRET_KEY@", secret)

    # Write output file
    try:
        output_path.write_text(runtime_content, encoding="utf-8")
        # Restrict permissions on POSIX systems (chmod 600)
        if os.name == "posix":
            try:
                output_path.chmod(0o600)
            except OSError:
                pass

        sys.stdout.write(
            f"Successfully generated SearXNG runtime settings at {output_path}.\n"
            "Secret key was generated securely and stored without displaying.\n"
        )
        return 0
    except Exception as e:
        sys.stderr.write(f"Error writing settings to {output_path}: {e}\n")
        return 1


def check_searxng_settings(output_path: Path) -> bool:
    """Verify that the runtime settings file exists and contains valid JSON search config."""
    if not output_path.is_file():
        sys.stderr.write(f"SearXNG settings file missing: {output_path}\n")
        return False

    try:
        content = output_path.read_text(encoding="utf-8")
        secret = extract_existing_secret(content)
        if not secret:
            sys.stderr.write("Error: SearXNG settings file missing valid secret_key.\n")
            return False

        if "json" not in content:
            sys.stderr.write("Warning: 'json' format does not appear in search formats.\n")
            return False

        sys.stdout.write(f"SearXNG settings verified at {output_path}.\n")
        return True
    except Exception as e:
        sys.stderr.write(f"Error checking SearXNG settings: {e}\n")
        return False


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Generate SearXNG runtime configuration with secure secret."
    )
    parser.add_argument(
        "--template",
        type=Path,
        default=Path("searxng/settings.template.yml"),
        help="Path to non-secret settings template (default: searxng/settings.template.yml)",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("searxng/settings.yml"),
        help="Path to output runtime settings (default: searxng/settings.yml)",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Force regeneration of secret key even if valid settings exist.",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Check validity of existing settings without modifying.",
    )

    args = parser.parse_args()

    if args.check:
        return 0 if check_searxng_settings(args.output) else 1

    return setup_searxng_settings(args.template, args.output, force=args.force)


if __name__ == "__main__":
    sys.exit(main())
