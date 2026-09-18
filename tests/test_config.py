"""Tests for application settings, model routing, and validation."""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from app.config import ConfigurationError, Settings, reset_settings

SYNTHETIC_KEY = "sk-proj-SYNTHETIC_CONFIG_TEST_KEY_9999"


@pytest.fixture(autouse=True)
def clean_settings_state(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ensure clean settings cache and isolated environment for each test."""
    reset_settings()
    # Strip any stray environment variables
    for key in [
        "OPENAI_API_KEY",
        "YOUTUBE_API_KEY",
        "NASA_API_KEY",
        "TAVILY_API_KEY",
        "EXTRACTION_MODEL",
        "CREATIVE_MODEL",
        "OPENAI_MODEL",
        "TARGET_DURATION_SECONDS",
        "MIN_IMAGE_PROMPTS",
        "MAX_IMAGE_PROMPTS",
    ]:
        monkeypatch.delenv(key, raising=False)


def test_lazy_loading_import_has_no_side_effects() -> None:
    """Verify that importing app.config does not evaluate environment or instantiate settings."""
    import sys

    # Unload and reload to check side-effects
    if "app.config" in sys.modules:
        del sys.modules["app.config"]

    import app.config  # Should succeed with zero filesystem or env requirements

    assert app.config._SETTINGS_INSTANCE is None


def test_default_settings_values() -> None:
    """Verify standard documented defaults are applied."""
    settings = Settings(_env_file=None)
    assert settings.EXTRACTION_MODEL == "gpt-4o-mini"
    assert settings.CREATIVE_MODEL == "gpt-4o"
    assert settings.SEARXNG_ENABLED is True
    assert settings.SEARXNG_BASE_URL == "http://localhost:8080"
    assert settings.TAVILY_ENABLED is False
    assert settings.OPENAI_MAX_CALLS_PER_RUN == 12
    assert settings.OPENAI_MAX_INPUT_TOKENS_PER_RUN == 40000
    assert settings.OPENAI_MAX_OUTPUT_TOKENS_PER_RUN == 16000
    assert settings.YOUTUBE_ENRICH_TOP_N == 5
    assert settings.TARGET_DURATION_SECONDS == 35
    assert settings.TARGET_WPM == 155
    assert settings.MIN_IMAGE_PROMPTS == 6
    assert settings.MAX_IMAGE_PROMPTS == 14


def test_precedence_explicit_overrides_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify explicit parameters override environment variables."""
    monkeypatch.setenv("EXTRACTION_MODEL", "env-model-mini")
    settings = Settings(_env_file=None, EXTRACTION_MODEL="explicit-model-mini")
    assert settings.EXTRACTION_MODEL == "explicit-model-mini"


def test_secret_fields_use_secret_str() -> None:
    """Verify API keys are stored as SecretStr and masked in representations."""
    settings = Settings(_env_file=None, OPENAI_API_KEY=SYNTHETIC_KEY)
    assert settings.OPENAI_API_KEY is not None
    assert settings.OPENAI_API_KEY.get_secret_value() == SYNTHETIC_KEY
    assert SYNTHETIC_KEY not in str(settings.OPENAI_API_KEY)
    assert SYNTHETIC_KEY not in repr(settings.OPENAI_API_KEY)


def test_empty_secret_normalized_to_none() -> None:
    """Verify empty string for API key is normalized to None."""
    settings = Settings(_env_file=None, OPENAI_API_KEY="")
    assert settings.OPENAI_API_KEY is None


def test_independent_role_overrides() -> None:
    """Verify EXTRACTION_MODEL and CREATIVE_MODEL can be configured independently."""
    settings = Settings(
        _env_file=None,
        EXTRACTION_MODEL="custom-extraction-model",
        CREATIVE_MODEL="custom-creative-model",
    )
    assert settings.EXTRACTION_MODEL == "custom-extraction-model"
    assert settings.CREATIVE_MODEL == "custom-creative-model"
    assert settings.get_model_for_role("extraction") == "custom-extraction-model"
    assert settings.get_model_for_role("creative") == "custom-creative-model"


def test_legacy_openai_model_fallback_with_warning() -> None:
    """Verify legacy OPENAI_MODEL sets unset roles and emits a DeprecationWarning."""
    with pytest.deprecated_call(match="OPENAI_MODEL is deprecated"):
        settings = Settings(_env_file=None, OPENAI_MODEL="gpt-4-legacy")

    assert settings.EXTRACTION_MODEL == "gpt-4-legacy"
    assert settings.CREATIVE_MODEL == "gpt-4-legacy"


def test_explicit_role_overrides_legacy_model() -> None:
    """Verify explicit role takes precedence over legacy OPENAI_MODEL."""
    with pytest.deprecated_call():
        settings = Settings(
            _env_file=None,
            OPENAI_MODEL="gpt-4-legacy",
            EXTRACTION_MODEL="explicit-extraction",
        )
    assert settings.EXTRACTION_MODEL == "explicit-extraction"
    assert settings.CREATIVE_MODEL == "gpt-4-legacy"


def test_empty_role_field_treated_as_unset() -> None:
    """Verify empty string for role field triggers fallback/default."""
    with pytest.deprecated_call():
        settings = Settings(
            _env_file=None,
            OPENAI_MODEL="gpt-4-legacy",
            EXTRACTION_MODEL="",  # Empty string treated as unset
        )
    assert settings.EXTRACTION_MODEL == "gpt-4-legacy"


def test_unknown_role_rejection() -> None:
    """Verify requesting model for an unknown task role raises ValueError."""
    settings = Settings(_env_file=None)
    with pytest.raises(ValueError, match="Unknown task role: 'unknown_role'"):
        settings.get_model_for_role("unknown_role")


def test_contradictory_image_bounds_rejected() -> None:
    """Verify MIN_IMAGE_PROMPTS > MAX_IMAGE_PROMPTS raises validation error."""
    with pytest.raises(
        (ConfigurationError, ValidationError), match="Contradictory image prompt bounds"
    ):
        Settings(_env_file=None, MIN_IMAGE_PROMPTS=15, MAX_IMAGE_PROMPTS=10)


def test_invalid_duration_rejected() -> None:
    """Verify TARGET_DURATION_SECONDS outside 20-45 raises ValidationError."""
    with pytest.raises(ValidationError):
        Settings(_env_file=None, TARGET_DURATION_SECONDS=15)

    with pytest.raises(ValidationError):
        Settings(_env_file=None, TARGET_DURATION_SECONDS=50)


def test_negative_limits_rejected() -> None:
    """Verify negative limits raise ValidationError."""
    with pytest.raises(ValidationError):
        Settings(_env_file=None, YOUTUBE_SEARCH_CALLS_PER_DAY=-1)

    with pytest.raises(ValidationError):
        Settings(_env_file=None, OPENAI_MAX_CALLS_PER_RUN=0)


def test_live_generation_validation() -> None:
    """Verify validate_for_live_generation requires OPENAI_API_KEY."""
    settings_no_key = Settings(_env_file=None, OPENAI_API_KEY=None)
    with pytest.raises(ConfigurationError, match="OPENAI_API_KEY is required"):
        settings_no_key.validate_for_live_generation()

    settings_with_key = Settings(_env_file=None, OPENAI_API_KEY=SYNTHETIC_KEY)
    # Should succeed without exception
    settings_with_key.validate_for_live_generation()


def test_provider_status_reporting() -> None:
    """Verify provider status reflects configured keys and degradation."""
    settings = Settings(
        _env_file=None,
        OPENAI_API_KEY=SYNTHETIC_KEY,
        YOUTUBE_API_KEY=None,
        NASA_API_KEY=None,
        TAVILY_ENABLED=False,
    )
    status = settings.get_provider_status()
    assert status["openai"] == "ready"
    assert "degraded" in status["youtube"]
    assert "demo" in status["nasa"]
    assert status["tavily"] == "disabled"


def test_academic_filters_validation_success(tmp_path: Path) -> None:
    """Verify validate_academic_filters loads valid YAML configuration."""
    valid_yml = tmp_path / "filters.yml"
    valid_yml.write_text(
        "mode: soft\npositive_terms:\n  - prototype\nnegative_terms:\n  - simulation\n",
        encoding="utf-8",
    )
    settings = Settings(_env_file=None, ACADEMIC_FILTER_PATH=valid_yml)
    data = settings.validate_academic_filters()
    assert data["mode"] == "soft"
    assert "prototype" in data["positive_terms"]


def test_academic_filters_validation_missing_file(tmp_path: Path) -> None:
    """Verify missing academic filters file raises ConfigurationError."""
    missing_yml = tmp_path / "nonexistent.yml"
    settings = Settings(_env_file=None, ACADEMIC_FILTER_PATH=missing_yml)
    with pytest.raises(ConfigurationError, match="not found"):
        settings.validate_academic_filters()


def test_academic_filters_validation_invalid_mode(tmp_path: Path) -> None:
    """Verify invalid mode in YAML raises ConfigurationError."""
    invalid_yml = tmp_path / "invalid_mode.yml"
    invalid_yml.write_text(
        "mode: invalid_mode\npositive_terms: []\nnegative_terms: []\n",
        encoding="utf-8",
    )
    settings = Settings(_env_file=None, ACADEMIC_FILTER_PATH=invalid_yml)
    with pytest.raises(ConfigurationError, match="mode must be 'soft' or 'hard'"):
        settings.validate_academic_filters()
