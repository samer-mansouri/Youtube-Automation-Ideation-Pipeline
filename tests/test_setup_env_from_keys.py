"""Tests for safe keys.txt -> .env importer script."""

from __future__ import annotations

from pathlib import Path

import pytest

from scripts.setup_env_from_keys import (
    ParseError,
    parse_keys_file,
    run_import,
)

SYNTHETIC_OPENAI = "sk-proj-SYNTHETIC_OPENAI_TEST_KEY_12345"
SYNTHETIC_YOUTUBE = "AIzaSySYNTHETIC_YOUTUBE_TEST_KEY_67890"
SYNTHETIC_NASA = "SYNTHETIC_NASA_TEST_KEY_ABCDE"
SYNTHETIC_TAVILY = "tvly-SYNTHETIC_TAVILY_TEST_KEY_FGHIJ"


def test_parse_valid_keys(tmp_path: Path) -> None:
    """Verify standard syntax, colon-syntax, quotes, blanks, and comments parse correctly."""
    input_file = tmp_path / "keys.txt"
    input_file.write_text(
        f"# Leading comment\n"
        f"OPENAI_API_KEY={SYNTHETIC_OPENAI}\n\n"
        f'YOUTUBE_API_KEY: "{SYNTHETIC_YOUTUBE}"\n'
        f"NASA_API_KEY='{SYNTHETIC_NASA}'\n"
        f"# Middle comment\n"
        f"TAVILY_API_KEY: {SYNTHETIC_TAVILY}\n",
        encoding="utf-8",
    )

    parsed = parse_keys_file(input_file)
    assert parsed["OPENAI_API_KEY"] == SYNTHETIC_OPENAI
    assert parsed["YOUTUBE_API_KEY"] == SYNTHETIC_YOUTUBE
    assert parsed["NASA_API_KEY"] == SYNTHETIC_NASA
    assert parsed["TAVILY_API_KEY"] == SYNTHETIC_TAVILY


def test_parse_duplicate_label_fails_closed(tmp_path: Path) -> None:
    """Verify duplicate labels fail closed with ERR_DUPLICATE_LABEL and line number."""
    input_file = tmp_path / "keys.txt"
    input_file.write_text(
        f"OPENAI_API_KEY={SYNTHETIC_OPENAI}\nOPENAI_API_KEY={SYNTHETIC_OPENAI}_second\n",
        encoding="utf-8",
    )

    with pytest.raises(ParseError) as exc_info:
        parse_keys_file(input_file)

    err = exc_info.value
    assert err.line_number == 2
    assert err.error_code == "ERR_DUPLICATE_LABEL"
    # Ensure synthetic secret value is NOT in exception message
    assert SYNTHETIC_OPENAI not in str(err)


def test_parse_unknown_label_fails_closed(tmp_path: Path) -> None:
    """Verify unknown labels fail closed with ERR_UNKNOWN_LABEL and line number."""
    input_file = tmp_path / "keys.txt"
    input_file.write_text(
        "UNKNOWN_CUSTOM_API_KEY=some_value\n",
        encoding="utf-8",
    )

    with pytest.raises(ParseError) as exc_info:
        parse_keys_file(input_file)

    err = exc_info.value
    assert err.line_number == 1
    assert err.error_code == "ERR_UNKNOWN_LABEL"
    assert "some_value" not in str(err)


def test_parse_missing_value_fails_closed(tmp_path: Path) -> None:
    """Verify empty values fail closed with ERR_MISSING_VALUE."""
    input_file = tmp_path / "keys.txt"
    input_file.write_text("OPENAI_API_KEY=\n", encoding="utf-8")

    with pytest.raises(ParseError) as exc_info:
        parse_keys_file(input_file)

    err = exc_info.value
    assert err.line_number == 1
    assert err.error_code == "ERR_MISSING_VALUE"


def test_parse_unlabeled_key_fails_closed(tmp_path: Path) -> None:
    """Verify lines without key-value separators fail closed."""
    input_file = tmp_path / "keys.txt"
    input_file.write_text(f"{SYNTHETIC_OPENAI}\n", encoding="utf-8")

    with pytest.raises(ParseError) as exc_info:
        parse_keys_file(input_file)

    err = exc_info.value
    assert err.line_number == 1
    assert err.error_code == "ERR_UNLABELED_OR_UNKNOWN_LINE"
    assert SYNTHETIC_OPENAI not in str(err)


def test_parse_malformed_quotes_fails_closed(tmp_path: Path) -> None:
    """Verify mismatched quotes fail closed with ERR_MALFORMED_QUOTES."""
    input_file = tmp_path / "keys.txt"
    input_file.write_text(f"OPENAI_API_KEY=\"{SYNTHETIC_OPENAI}'\n", encoding="utf-8")

    with pytest.raises(ParseError) as exc_info:
        parse_keys_file(input_file)

    err = exc_info.value
    assert err.line_number == 1
    assert err.error_code == "ERR_MALFORMED_QUOTES"
    assert SYNTHETIC_OPENAI not in str(err)


def test_run_import_refuses_to_overwrite(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Verify importer refuses to overwrite existing output file."""
    input_file = tmp_path / "keys.txt"
    output_file = tmp_path / ".env"
    input_file.write_text(f"OPENAI_API_KEY={SYNTHETIC_OPENAI}\n", encoding="utf-8")
    output_file.write_text("# Existing content\n", encoding="utf-8")

    code = run_import(input_file, output_file)
    assert code == 1

    captured = capsys.readouterr()
    assert "already exists" in captured.err
    assert SYNTHETIC_OPENAI not in captured.out
    assert SYNTHETIC_OPENAI not in captured.err
    # Verify original file was preserved
    assert output_file.read_text(encoding="utf-8") == "# Existing content\n"


def test_run_import_preserves_input_file(tmp_path: Path) -> None:
    """Verify keys.txt is never modified or truncated during import."""
    input_file = tmp_path / "keys.txt"
    output_file = tmp_path / ".env"
    original_content = f"OPENAI_API_KEY={SYNTHETIC_OPENAI}\n"
    input_file.write_text(original_content, encoding="utf-8")

    code = run_import(input_file, output_file)
    assert code == 0
    assert input_file.read_text(encoding="utf-8") == original_content


def test_run_import_reports_providers_without_secrets(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Verify stdout reports imported and missing provider labels, never secret values."""
    input_file = tmp_path / "keys.txt"
    output_file = tmp_path / ".env"
    input_file.write_text(
        f"OPENAI_API_KEY={SYNTHETIC_OPENAI}\nYOUTUBE_API_KEY={SYNTHETIC_YOUTUBE}\n",
        encoding="utf-8",
    )

    code = run_import(input_file, output_file)
    assert code == 0

    captured = capsys.readouterr()
    assert "OPENAI_API_KEY" in captured.out
    assert "YOUTUBE_API_KEY" in captured.out
    assert "NASA_API_KEY" in captured.out
    assert "TAVILY_API_KEY" in captured.out
    assert SYNTHETIC_OPENAI not in captured.out
    assert SYNTHETIC_YOUTUBE not in captured.out
    assert SYNTHETIC_OPENAI not in captured.err
    assert SYNTHETIC_YOUTUBE not in captured.err

    # Output file content must contain the secrets
    written_env = output_file.read_text(encoding="utf-8")
    assert f"OPENAI_API_KEY={SYNTHETIC_OPENAI}" in written_env
    assert f"YOUTUBE_API_KEY={SYNTHETIC_YOUTUBE}" in written_env
