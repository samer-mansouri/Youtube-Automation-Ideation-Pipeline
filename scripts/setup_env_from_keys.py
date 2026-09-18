#!/usr/bin/env python3
"""Safe environment importer from local keys.txt to .env.

Parses credentials locally and conservatively without shell execution, eval,
interpolation, prefix-guessing, or transmitting secrets to any LLM or process.
Fails closed with safe error codes and line numbers; never displays secret values.
"""

from __future__ import annotations

import argparse
import os
import sys
import tempfile
from pathlib import Path

KNOWN_LABELS: set[str] = {
    "OPENAI_API_KEY",
    "YOUTUBE_API_KEY",
    "NASA_API_KEY",
    "TAVILY_API_KEY",
}


class ParseError(Exception):
    """Raised when keys.txt contains malformed or ambiguous content."""

    def __init__(self, line_number: int, error_code: str, message: str) -> None:
        self.line_number = line_number
        self.error_code = error_code
        self.message = message
        super().__init__(f"Line {line_number}: [{error_code}] {message}")


def parse_keys_file(input_path: Path) -> dict[str, str]:
    """Parse keys from input file conservatively.

    Fails closed on duplicate labels, unknown syntax, missing values,
    unlabeled keys, or malformed quoting. Never includes secret values in errors.
    """
    if not input_path.exists():
        raise FileNotFoundError(f"Input file not found: {input_path}")

    if not input_path.is_file():
        raise ValueError(f"Input path is not a regular file: {input_path}")

    parsed: dict[str, str] = {}

    with open(input_path, encoding="utf-8") as f:
        lines = f.readlines()

    if not lines:
        raise ParseError(1, "ERR_EMPTY_FILE", "Input file is empty")

    has_any_entry = False

    for line_idx, raw_line in enumerate(lines, start=1):
        line = raw_line.strip()

        # Allow blank lines and comments
        if not line or line.startswith("#"):
            continue

        has_any_entry = True

        # Determine separator: '=' or ':'
        separator = None
        if "=" in line and ":" in line:
            idx_eq = line.index("=")
            idx_col = line.index(":")
            separator = "=" if idx_eq < idx_col else ":"
        elif "=" in line:
            separator = "="
        elif ":" in line:
            separator = ":"
        else:
            raise ParseError(
                line_idx,
                "ERR_UNLABELED_OR_UNKNOWN_LINE",
                "Line is not a valid assignment (missing '=' or ':').",
            )

        parts = line.split(separator, 1)
        raw_key = parts[0].strip()
        raw_val = parts[1].strip()

        if not raw_key:
            raise ParseError(
                line_idx,
                "ERR_MISSING_LABEL",
                "Line contains separator without a leading label.",
            )

        if raw_key not in KNOWN_LABELS:
            raise ParseError(
                line_idx,
                "ERR_UNKNOWN_LABEL",
                f"Label '{raw_key}' is unrecognized. Allowed labels: {sorted(KNOWN_LABELS)}",
            )

        if raw_key in parsed:
            raise ParseError(
                line_idx,
                "ERR_DUPLICATE_LABEL",
                f"Duplicate label '{raw_key}' encountered.",
            )

        if not raw_val:
            raise ParseError(
                line_idx,
                "ERR_MISSING_VALUE",
                f"Label '{raw_key}' has no assigned value.",
            )

        # Validate quoting
        if raw_val.startswith(('"', "'")):
            quote_char = raw_val[0]
            if len(raw_val) < 2 or not raw_val.endswith(quote_char):
                raise ParseError(
                    line_idx,
                    "ERR_MALFORMED_QUOTES",
                    f"Mismatched or unclosed quote for label '{raw_key}'.",
                )
            inner = raw_val[1:-1]
            if quote_char in inner:
                raise ParseError(
                    line_idx,
                    "ERR_MALFORMED_QUOTES",
                    f"Unescaped internal quote for label '{raw_key}'.",
                )
            val = inner
        else:
            if '"' in raw_val or "'" in raw_val:
                raise ParseError(
                    line_idx,
                    "ERR_MALFORMED_QUOTES",
                    f"Stray quote character detected for label '{raw_key}'.",
                )
            val = raw_val

        val_stripped = val.strip()
        if not val_stripped:
            raise ParseError(
                line_idx,
                "ERR_MISSING_VALUE",
                f"Empty value after stripping quotes for label '{raw_key}'.",
            )

        parsed[raw_key] = val_stripped

    if not has_any_entry:
        raise ParseError(1, "ERR_NO_ENTRIES", "Input file contains no secret entries.")

    return parsed


def build_env_content(
    parsed_keys: dict[str, str],
    template_path: Path | None = None,
) -> str:
    """Build .env content using .env.example template if available, or generate standard output."""
    if template_path and template_path.is_file():
        with open(template_path, encoding="utf-8") as f:
            template_lines = f.readlines()

        rendered_lines: list[str] = []
        handled_keys: set[str] = set()

        for line in template_lines:
            stripped = line.strip()
            matched = False
            for key, val in parsed_keys.items():
                if stripped.startswith(f"{key}=") or stripped.startswith(f"# {key}="):
                    rendered_lines.append(f"{key}={val}\n")
                    handled_keys.add(key)
                    matched = True
                    break
            if not matched:
                rendered_lines.append(line)

        # Append any parsed keys that were not in the template
        for key, val in parsed_keys.items():
            if key not in handled_keys:
                rendered_lines.append(f"{key}={val}\n")

        return "".join(rendered_lines)

    # Fallback default generation without template
    lines = [
        "# Generated by scripts/setup_env_from_keys.py\n",
        "# DO NOT COMMIT OR SHARE THIS FILE\n\n",
    ]
    for key, val in parsed_keys.items():
        lines.append(f"{key}={val}\n")
    return "".join(lines)


def write_env_safely(output_path: Path, content: str) -> None:
    """Atomically write content to output_path with restrictive permissions.

    Refuses to overwrite existing destination or follow symlinks.
    On POSIX, enforces owner-only 0o600 permissions.
    On Windows, relies on NTFS ACLs and documents limitation.
    """
    if output_path.is_symlink():
        raise FileExistsError(
            f"Security refusal: output path '{output_path}' is a symlink. Will not follow."
        )

    if output_path.exists():
        raise FileExistsError(
            f"Security refusal: output file '{output_path}' already exists. Will not overwrite."
        )

    output_dir = output_path.resolve().parent
    output_dir.mkdir(parents=True, exist_ok=True)

    # Use a secure temporary file in the same directory for atomic rename
    fd, temp_file_path = tempfile.mkstemp(
        dir=str(output_dir),
        prefix=".env.tmp.",
    )
    temp_path = Path(temp_file_path)

    try:
        # On POSIX, restrict permissions immediately
        if os.name == "posix":
            try:
                os.fchmod(fd, 0o600)
            except OSError:
                pass

        with open(fd, "w", encoding="utf-8", closefd=True) as f:
            f.write(content)

        # Atomic replacement into final destination
        os.replace(temp_path, output_path)

        # Attempt chmod again on destination if supported
        if os.name == "posix":
            try:
                os.chmod(output_path, 0o600)
            except OSError:
                pass

    except Exception:
        if temp_path.exists():
            temp_path.unlink()
        raise


def run_import(
    input_path: Path,
    output_path: Path,
    template_path: Path | None = None,
) -> int:
    """Execute import workflow, printing only provider summary on success.

    Never prints secret values or sensitive line contents.
    Returns:
        0 on success, 1 on failure.
    """
    try:
        parsed = parse_keys_file(input_path)
        content = build_env_content(parsed, template_path)
        write_env_safely(output_path, content)

        imported = sorted(parsed.keys())
        missing = sorted(KNOWN_LABELS - set(parsed.keys()))

        sys.stdout.write("Successfully imported credentials into .env\n")
        sys.stdout.write(f"Imported providers: {', '.join(imported)}\n")
        sys.stdout.write(f"Missing providers: {', '.join(missing) if missing else 'None'}\n")
        if os.name != "posix":
            sys.stdout.write(
                "Note: Running on Windows. Standard NTFS user ACLs apply (POSIX 0600 mode unsupported).\n"
            )
        return 0

    except ParseError as e:
        sys.stderr.write(f"Error on line {e.line_number}: [{e.error_code}] {e.message}\n")
        return 1
    except FileExistsError as e:
        sys.stderr.write(f"Refusal Error: {e}\n")
        return 1
    except Exception as e:
        sys.stderr.write(f"Import Error: {type(e).__name__}: {e}\n")
        return 1


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Safely import credentials from keys.txt into .env without leaking secrets.",
    )
    parser.add_argument(
        "--input",
        "-i",
        type=Path,
        default=Path("keys.txt"),
        help="Path to input keys file (default: keys.txt)",
    )
    parser.add_argument(
        "--output",
        "-o",
        type=Path,
        default=Path(".env"),
        help="Path to output env file (default: .env)",
    )
    parser.add_argument(
        "--template",
        "-t",
        type=Path,
        default=Path(".env.example"),
        help="Path to template env file (default: .env.example)",
    )

    args = parser.parse_args()
    return run_import(
        input_path=args.input,
        output_path=args.output,
        template_path=args.template if args.template.exists() else None,
    )


if __name__ == "__main__":
    sys.exit(main())
