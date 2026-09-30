"""Configuration management and settings for Future Science Shorts Ideation Engine.

Uses Pydantic v2 and pydantic-settings with lazy evaluation.
No environment parsing, provider construction, or network access occurs at import time.
"""

from __future__ import annotations

import warnings
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import (
    Field,
    SecretStr,
    field_validator,
    model_validator,
)
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.redaction import register_secret


class ConfigurationError(ValueError):
    """Raised when application configuration is contradictory or missing required values."""

    pass


class Settings(BaseSettings):
    """Application settings with strict validation, model routing, and quota ceilings."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # -------------------------------------------------------------------------
    # API Credentials (secret-aware, None when unconfigured)
    # -------------------------------------------------------------------------
    OPENAI_API_KEY: SecretStr | None = None
    YOUTUBE_API_KEY: SecretStr | None = None
    NASA_API_KEY: SecretStr | None = None
    TAVILY_API_KEY: SecretStr | None = None

    # -------------------------------------------------------------------------
    # Model Routing (Extraction vs. Creative roles, sharing OPENAI_API_KEY)
    # -------------------------------------------------------------------------
    EXTRACTION_MODEL: str = "gpt-4o-mini"
    CREATIVE_MODEL: str = "gpt-4o"
    OPENAI_MODEL: str | None = None  # Deprecated legacy fallback

    # -------------------------------------------------------------------------
    # SearXNG Metasearch (Local Docker service)
    # -------------------------------------------------------------------------
    SEARXNG_ENABLED: bool = True
    SEARXNG_BASE_URL: str = "http://localhost:8080"
    SEARXNG_TIMEOUT_SECONDS: float = Field(default=15.0, gt=0)
    SEARXNG_MAX_RESULTS: int = Field(default=10, ge=1, le=50)

    # -------------------------------------------------------------------------
    # NASA Discovery Adapter (APOD)
    # -------------------------------------------------------------------------
    NASA_ENABLED: bool = True
    NASA_BASE_URL: str = "https://api.nasa.gov"
    NASA_APOD_ENDPOINT: str = "/planetary/apod"
    NASA_LOOKBACK_DAYS: int = Field(default=7, ge=1, le=30)
    NASA_ALLOW_DEMO_KEY: bool = False

    # -------------------------------------------------------------------------
    # Tavily Optional Fallback
    # -------------------------------------------------------------------------
    TAVILY_ENABLED: bool = False
    TAVILY_FALLBACK_ENABLED: bool = False
    TAVILY_BASE_URL: str = "https://api.tavily.com"
    TAVILY_SEARCH_DEPTH: Literal["basic", "advanced"] = "basic"
    TAVILY_MAX_RESULTS: int = Field(default=10, ge=1, le=50)
    TAVILY_MAX_CREDITS_PER_RUN: int = Field(default=5, ge=0)
    TAVILY_MAX_CREDITS_PER_DAY: int = Field(default=20, ge=0)

    # -------------------------------------------------------------------------
    # Shared OpenAI Ceilings (Ceilings, not dollar budgets)
    # -------------------------------------------------------------------------
    OPENAI_MAX_CALLS_PER_RUN: int = Field(default=12, gt=0)
    OPENAI_MAX_INPUT_TOKENS_PER_RUN: int = Field(default=40000, gt=0)
    OPENAI_MAX_OUTPUT_TOKENS_PER_RUN: int = Field(default=16000, gt=0)

    # -------------------------------------------------------------------------
    # YouTube Public Metadata & Quota Controls
    # -------------------------------------------------------------------------
    YOUTUBE_ENABLED: bool = True
    YOUTUBE_BASE_URL: str = "https://www.googleapis.com/youtube/v3"
    YOUTUBE_ENRICH_TOP_N: int = Field(default=5, ge=0)
    YOUTUBE_SEARCH_QUERIES_PER_CANDIDATE: int = Field(default=1, ge=0)
    YOUTUBE_SEARCH_MAX_PAGES: int = Field(default=1, ge=0)
    YOUTUBE_SEARCH_ATTEMPTS_PER_RUN: int = Field(default=5, ge=0)
    YOUTUBE_SEARCH_CALLS_PER_DAY: int = Field(default=20, ge=0)
    YOUTUBE_DETAILS_ATTEMPTS_PER_RUN: int = Field(default=5, ge=0)
    YOUTUBE_DETAILS_CALLS_PER_DAY: int = Field(default=20, ge=0)
    YOUTUBE_SEARCH_MAX_RESULTS: int = Field(default=10, ge=1, le=50)
    YOUTUBE_LOOKBACK_DAYS: int = Field(default=90, ge=1)
    YOUTUBE_RELEVANCE_LANGUAGE: str = Field(default="en")
    YOUTUBE_MIN_AGE_DAYS: float = Field(default=1.0, gt=0.0)
    YOUTUBE_CACHE_TTL_HOURS: int = Field(default=168, ge=1)

    # -------------------------------------------------------------------------
    # Academic Feed Triage
    # -------------------------------------------------------------------------
    ACADEMIC_FILTER_MODE: Literal["soft", "hard"] = "soft"
    ACADEMIC_FILTER_PATH: Path = Path("config/academic_filters.yml")

    # -------------------------------------------------------------------------
    # Storage & Network
    # -------------------------------------------------------------------------
    DATABASE_URL: str = "sqlite:///data/ideation.db"
    OUTPUT_DIRECTORY: Path = Path("output")
    RSS_CONFIG_PATH: Path = Path("config/rss_feeds.yml")
    HTTP_TIMEOUT_SECONDS: float = Field(default=30.0, gt=0)
    HTTP_MAX_RETRIES: int = Field(default=3, ge=0)

    # -------------------------------------------------------------------------
    # Editorial Parameters
    # -------------------------------------------------------------------------
    TARGET_DURATION_SECONDS: int = Field(default=35, ge=20, le=45)
    TARGET_WPM: int = Field(default=155, gt=0)
    MIN_IMAGE_PROMPTS: int = Field(default=6, gt=0)
    MAX_IMAGE_PROMPTS: int = Field(default=14, gt=0)
    HOOK_CANDIDATES: int = Field(default=5, gt=0)
    SCRIPT_VARIANTS: int = Field(default=2, gt=0)
    MAX_REWRITE_ATTEMPTS: int = Field(default=3, ge=0)
    CONTENT_REVISION_MAX: int = Field(default=3, ge=0)
    STRUCTURED_REPAIR_MAX: int = Field(default=1, ge=0)
    FOCUSED_RESEARCH_MAX: int = Field(default=2, ge=0)
    NO_PROGRESS_LIMIT: int = Field(default=2, ge=0)
    TRANSPORT_MAX_ATTEMPTS: int = Field(default=3, ge=0)

    # -------------------------------------------------------------------------
    # Duplicate Detection & History Scoping
    # -------------------------------------------------------------------------
    DEDUPLICATION_LIKELY_THRESHOLD: float = Field(default=0.75, ge=0.0, le=1.0)
    DEDUPLICATION_REVIEW_THRESHOLD: float = Field(default=0.50, ge=0.0, le=1.0)
    DEDUPLICATION_NOVEL_THRESHOLD: float = Field(default=0.25, ge=0.0, le=1.0)
    DEDUPLICATION_REJECTION_LOOKBACK_DAYS: int = Field(default=30, ge=1)
    DEDUPLICATION_ACTION: Literal["flag", "skip", "review"] = "flag"

    # -------------------------------------------------------------------------
    # Public Source Retrieval & Safety
    # -------------------------------------------------------------------------
    RETRIEVAL_TIMEOUT_SECONDS: float = Field(default=15.0, gt=0)
    RETRIEVAL_MAX_BYTES: int = Field(default=2_000_000, gt=0)
    RETRIEVAL_MAX_REDIRECTS: int = Field(default=3, ge=0, le=10)
    RETRIEVAL_ALLOWLIST_PATH: Path = Path("config/authoritative_sources.yml")
    RETRIEVAL_USER_AGENT: str = "FutureScienceShortsEngine/1.0 (Research Lead Ingestion; +https://github.com/samer-mansouri)"

    # -------------------------------------------------------------------------
    # Hook Generation & Evaluation
    # -------------------------------------------------------------------------
    HOOK_BANNED_OPENINGS: list[str] = Field(
        default_factory=lambda: [
            "Did you know",
            "Imagine",
            "Have you ever wondered",
            "In this video",
            "Today we will",
            "Scientists have discovered something amazing",
        ]
    )
    HOOK_TARGET_MIN_WORDS: int = Field(default=6, gt=0)
    HOOK_TARGET_MAX_WORDS: int = Field(default=16, gt=0)
    HOOK_MIN_WORDS: int = Field(default=4, gt=0)
    HOOK_MAX_WORDS: int = Field(default=25, gt=0)
    HOOK_CRITIC_ENABLED: bool = Field(default=True)
    HOOK_MAX_CORRECTION_ATTEMPTS: int = Field(default=1, ge=0, le=3)

    # -------------------------------------------------------------------------
    # Field Validators
    # -------------------------------------------------------------------------
    @field_validator(
        "OPENAI_API_KEY",
        "YOUTUBE_API_KEY",
        "NASA_API_KEY",
        "TAVILY_API_KEY",
        mode="before",
    )
    @classmethod
    def _normalize_secrets(cls, value: Any) -> SecretStr | None:
        if value is None:
            return None
        if isinstance(value, SecretStr):
            return value if value.get_secret_value().strip() else None
        if isinstance(value, str):
            cleaned = value.strip()
            return SecretStr(cleaned) if cleaned else None
        return value

    @field_validator("SEARXNG_BASE_URL")
    @classmethod
    def _validate_searxng_url(cls, v: str) -> str:
        cleaned = v.strip().rstrip("/")
        if not (cleaned.startswith("http://") or cleaned.startswith("https://")):
            raise ConfigurationError(f"SEARXNG_BASE_URL must begin with http:// or https://: {v}")
        return cleaned

    # -------------------------------------------------------------------------
    # Model Validators: Model Routing & Precedence
    # -------------------------------------------------------------------------
    @model_validator(mode="before")
    @classmethod
    def _resolve_model_routing(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data

        # Normalize legacy fallback
        legacy = data.get("OPENAI_MODEL")
        if legacy is not None and not str(legacy).strip():
            legacy = None

        extraction = data.get("EXTRACTION_MODEL")
        if extraction is not None and not str(extraction).strip():
            extraction = None

        creative = data.get("CREATIVE_MODEL")
        if creative is not None and not str(creative).strip():
            creative = None

        used_legacy = False

        if extraction is None:
            if legacy is not None:
                data["EXTRACTION_MODEL"] = str(legacy).strip()
                used_legacy = True
            else:
                data["EXTRACTION_MODEL"] = "gpt-4o-mini"
        else:
            data["EXTRACTION_MODEL"] = str(extraction).strip()

        if creative is None:
            if legacy is not None:
                data["CREATIVE_MODEL"] = str(legacy).strip()
                used_legacy = True
            else:
                data["CREATIVE_MODEL"] = "gpt-4o"
        else:
            data["CREATIVE_MODEL"] = str(creative).strip()

        if used_legacy:
            warnings.warn(
                "OPENAI_MODEL is deprecated and will be removed in a future release. "
                "Specify EXTRACTION_MODEL and CREATIVE_MODEL explicitly instead.",
                DeprecationWarning,
                stacklevel=2,
            )

        return data

    @model_validator(mode="after")
    def _validate_bounds(self) -> Settings:
        if self.MIN_IMAGE_PROMPTS > self.MAX_IMAGE_PROMPTS:
            raise ConfigurationError(
                f"Contradictory image prompt bounds: MIN_IMAGE_PROMPTS ({self.MIN_IMAGE_PROMPTS}) "
                f"cannot exceed MAX_IMAGE_PROMPTS ({self.MAX_IMAGE_PROMPTS})."
            )

        if not (20 <= self.TARGET_DURATION_SECONDS <= 45):
            raise ConfigurationError(
                f"TARGET_DURATION_SECONDS ({self.TARGET_DURATION_SECONDS}) must be between 20 and 45 seconds."
            )

        return self

    # -------------------------------------------------------------------------
    # Helper Methods: Role Routing & Operational Validation
    # -------------------------------------------------------------------------
    def get_model_for_role(self, role: str) -> str:
        """Resolve model identifier for a specific pipeline task role.

        Raises ValueError if an unknown role is requested.
        """
        role_key = role.strip().lower()
        if role_key in {
            "extraction",
            "audit",
            "evidence_extraction",
            "support_audit",
            "claim_extraction",
        }:
            return self.EXTRACTION_MODEL
        elif role_key in {
            "creative",
            "hooks",
            "hook_generation",
            "scripts",
            "script_variants",
            "storyboard",
            "visual_prompts",
            "critique",
            "editorial_critique",
        }:
            return self.CREATIVE_MODEL
        else:
            raise ValueError(
                f"Unknown task role: '{role}'. Supported roles are 'extraction' and 'creative'."
            )

    def validate_for_live_generation(self) -> None:
        """Ensure credentials required for live LLM generation are present."""
        if not self.OPENAI_API_KEY or not self.OPENAI_API_KEY.get_secret_value().strip():
            raise ConfigurationError(
                "OPENAI_API_KEY is required for live text generation. "
                "Provide it via .env or environment variable."
            )

    def get_provider_status(self) -> dict[str, str]:
        """Report degraded or operational status for all configured providers."""
        status = {}
        if self.OPENAI_API_KEY and self.OPENAI_API_KEY.get_secret_value().strip():
            status["openai"] = "ready"
        else:
            status["openai"] = "unconfigured (live generation disabled)"

        if self.SEARXNG_ENABLED:
            status["searxng"] = f"enabled ({self.SEARXNG_BASE_URL})"
        else:
            status["searxng"] = "disabled"

        if not self.YOUTUBE_ENABLED:
            status["youtube"] = "disabled"
        elif self.YOUTUBE_API_KEY and self.YOUTUBE_API_KEY.get_secret_value().strip():
            status["youtube"] = "ready"
        else:
            status["youtube"] = "degraded (enrichment disabled, missing YOUTUBE_API_KEY)"

        if not self.NASA_ENABLED:
            status["nasa"] = "disabled"
        elif self.NASA_API_KEY and self.NASA_API_KEY.get_secret_value().strip():
            status["nasa"] = "ready"
        elif self.NASA_ALLOW_DEMO_KEY:
            status["nasa"] = (
                "demo (explicit DEMO_KEY with public rate limits: 30 req/hr, 50 req/day)"
            )
        else:
            status["nasa"] = (
                "disabled (missing NASA_API_KEY; set NASA_ALLOW_DEMO_KEY=true for limited demo mode)"
            )

        if self.TAVILY_ENABLED:
            if self.TAVILY_API_KEY and self.TAVILY_API_KEY.get_secret_value().strip():
                status["tavily"] = "ready"
            else:
                status["tavily"] = "degraded (enabled but missing TAVILY_API_KEY)"
        else:
            status["tavily"] = "disabled"

        return status

    def validate_academic_filters(self) -> dict[str, Any]:
        """Validate and return academic filters YAML configuration."""
        path = self.ACADEMIC_FILTER_PATH
        if not path.is_file():
            raise ConfigurationError(f"Academic filter configuration not found at: {path}")

        try:
            with open(path, encoding="utf-8") as f:
                data = yaml.safe_load(f)
        except Exception as e:
            raise ConfigurationError(f"Failed to parse academic filters YAML: {e}") from e

        if not isinstance(data, dict):
            raise ConfigurationError(f"Academic filters YAML must contain a dictionary: {path}")

        mode = data.get("mode")
        if mode not in {"soft", "hard"}:
            raise ConfigurationError(
                f"Academic filter file mode must be 'soft' or 'hard', got: '{mode}'"
            )

        if "positive_terms" not in data or not isinstance(data["positive_terms"], list):
            raise ConfigurationError("Academic filters file missing 'positive_terms' list")

        if "negative_terms" not in data or not isinstance(data["negative_terms"], list):
            raise ConfigurationError("Academic filters file missing 'negative_terms' list")

        return data


# -----------------------------------------------------------------------------
# Lazy Singleton Management
# -----------------------------------------------------------------------------
_SETTINGS_INSTANCE: Settings | None = None


def get_settings(**overrides: Any) -> Settings:
    """Retrieve application settings instance (lazy loaded, cached unless overrides provided).

    Args:
        **overrides: Explicit overrides (e.g. during testing). When provided,
                     returns a new Settings instance without mutating the cache.
    """
    global _SETTINGS_INSTANCE

    if overrides:
        instance = Settings(**overrides)
        _register_secrets_from_settings(instance)
        return instance

    if _SETTINGS_INSTANCE is None:
        _SETTINGS_INSTANCE = Settings()
        _register_secrets_from_settings(_SETTINGS_INSTANCE)

    return _SETTINGS_INSTANCE


def reset_settings() -> None:
    """Reset the cached settings instance. Primarily used in test isolation."""
    global _SETTINGS_INSTANCE
    _SETTINGS_INSTANCE = None


def _register_secrets_from_settings(s: Settings) -> None:
    """Register all non-empty API keys with the redaction utility."""
    for key in (s.OPENAI_API_KEY, s.YOUTUBE_API_KEY, s.NASA_API_KEY, s.TAVILY_API_KEY):
        if key:
            register_secret(key.get_secret_value())
