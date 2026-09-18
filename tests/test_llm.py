"""Unit and integration tests for the shared OpenAI text gateway and role routing."""

from __future__ import annotations

from unittest.mock import MagicMock

import openai
import pytest
from pydantic import BaseModel, SecretStr

from app.config import Settings
from app.models.drafts import ResearchSynthesisDraft
from app.providers.llm import (
    FixtureLLMProvider,
    LLMAuthenticationError,
    LLMError,
    LLMRefusalError,
    LLMTruncationError,
    LLMUnsupportedFeatureError,
    OpenAITextGateway,
    TaskRole,
)
from app.storage.budget import BudgetExceededError, BudgetService, calculate_openai_cost
from app.storage.cache import CacheService
from app.storage.db import DatabaseManager


class SampleOutputDraft(BaseModel):
    summary: str
    key_points: list[str]


def test_task_role_model_routing_precedence() -> None:
    """Extraction routes to EXTRACTION_MODEL (gpt-4o-mini); creative routes to CREATIVE_MODEL (gpt-4o)."""
    settings = Settings(
        OPENAI_API_KEY=SecretStr("sk-test-key-12345"),
        EXTRACTION_MODEL="gpt-4o-mini-custom",
        CREATIVE_MODEL="gpt-4o-custom",
    )
    gateway = OpenAITextGateway(settings=settings)

    role_ext, model_ext = gateway.resolve_role_and_model(TaskRole.EXTRACTION)
    assert role_ext == "extraction"
    assert model_ext == "gpt-4o-mini-custom"

    role_cr, model_cr = gateway.resolve_role_and_model(TaskRole.CREATIVE)
    assert role_cr == "creative"
    assert model_cr == "gpt-4o-custom"


def test_unknown_task_role_rejected_locally() -> None:
    """Unknown task roles are rejected locally without dispatching to an LLM."""
    gateway = OpenAITextGateway(settings=Settings(OPENAI_API_KEY=SecretStr("sk-test-key-12345")))

    with pytest.raises(ValueError, match="Unknown task role: 'unauthorized_role'"):
        gateway.resolve_role_and_model("unauthorized_role")


def test_legacy_openai_model_fallback_precedence() -> None:
    """Legacy OPENAI_MODEL is only used when explicit role fields are unset."""
    with pytest.deprecated_call(match="OPENAI_MODEL is deprecated"):
        settings = Settings(
            _env_file=None,
            OPENAI_API_KEY=SecretStr("sk-test"),
            OPENAI_MODEL="gpt-3.5-legacy",
        )
    assert settings.EXTRACTION_MODEL == "gpt-3.5-legacy"
    assert settings.CREATIVE_MODEL == "gpt-3.5-legacy"

    # When explicit EXTRACTION_MODEL is specified, it overrides legacy
    with pytest.deprecated_call():
        settings_override = Settings(
            _env_file=None,
            OPENAI_API_KEY=SecretStr("sk-test"),
            OPENAI_MODEL="gpt-3.5-legacy",
            EXTRACTION_MODEL="gpt-4o-mini",
        )
    assert settings_override.EXTRACTION_MODEL == "gpt-4o-mini"
    assert settings_override.CREATIVE_MODEL == "gpt-3.5-legacy"


def test_budget_reservation_and_commit_shared_ceiling(tmp_path: pytest.TempPathFactory) -> None:
    """Both extraction and creative roles exhaust the same shared global run ceiling."""
    db = DatabaseManager(tmp_path / "budget_test.db")
    db.initialize()

    settings = Settings(
        OPENAI_API_KEY=SecretStr("sk-test"),
        OPENAI_MAX_CALLS_PER_RUN=2,  # Limit run to 2 total calls
    )

    with db.session() as session:
        budget = BudgetService(session=session, settings=settings)

        # 1. First call (extraction)
        res_1 = budget.check_and_reserve(
            run_id="run_1",
            provider="openai",
            task_role="extraction",
            model="gpt-4o-mini",
            unit_type="calls",
        )
        assert res_1.startswith("res_")
        budget.commit_reservation(res_1, actual_units=1.0, input_tokens=100, output_tokens=50)

        # 2. Second call (creative)
        res_2 = budget.check_and_reserve(
            run_id="run_1",
            provider="openai",
            task_role="creative",
            model="gpt-4o",
            unit_type="calls",
        )
        assert res_2.startswith("res_")
        budget.commit_reservation(res_2, actual_units=1.0, input_tokens=200, output_tokens=100)

        # 3. Third call should exceed shared run ceiling
        with pytest.raises(BudgetExceededError, match="OpenAI run ceiling exceeded"):
            budget.check_and_reserve(
                run_id="run_1",
                provider="openai",
                task_role="extraction",
                model="gpt-4o-mini",
                unit_type="calls",
            )


def test_model_change_invalidates_cache_identity(tmp_path: pytest.TempPathFactory) -> None:
    """Changing the effective model produces a different cache key, invalidating past entries."""
    db = DatabaseManager(tmp_path / "cache_test.db")
    db.initialize()

    payload = {"system": "system prompt", "user": "user text"}

    key_mini, _, _ = CacheService.generate_llm_cache_key(
        model="gpt-4o-mini",
        task_role="extraction",
        prompt_version="1.0",
        schema_version="1.0",
        input_payload=payload,
    )
    key_4o, _, _ = CacheService.generate_llm_cache_key(
        model="gpt-4o",
        task_role="extraction",
        prompt_version="1.0",
        schema_version="1.0",
        input_payload=payload,
    )

    assert key_mini != key_4o


def test_token_normalization_and_cost_calculation() -> None:
    """Cached tokens receive discounted rate without double counting."""
    # 10,000 total prompt tokens, of which 5,000 are cached; 1,000 completion tokens
    cost_mini = calculate_openai_cost(
        model="gpt-4o-mini",
        input_tokens=10_000,
        output_tokens=1_000,
        cached_tokens=5_000,
    )
    # mini pricing: $0.15/M input, $0.075/M cached input, $0.60/M output
    # Uncached input = 5000 * 0.15/1M = $0.00075
    # Cached input = 5000 * 0.075/1M = $0.000375
    # Output = 1000 * 0.60/1M = $0.0006
    # Total = 0.00075 + 0.000375 + 0.0006 = $0.001725
    assert cost_mini == 0.001725


def test_openai_sdk_refusal_handling() -> None:
    """Model refusal generates explicit LLMRefusalError."""
    mock_client = MagicMock()
    mock_choice = MagicMock()
    mock_choice.message.refusal = "I cannot fulfill this request due to safety policies."
    mock_choice.message.parsed = None
    mock_completion = MagicMock()
    mock_completion.choices = [mock_choice]
    mock_client.beta.chat.completions.parse.return_value = mock_completion

    gateway = OpenAITextGateway(
        client=mock_client,
        settings=Settings(OPENAI_API_KEY=SecretStr("sk-test")),
    )

    with pytest.raises(LLMRefusalError, match="safety policies"):
        gateway.generate_structured(
            task_role=TaskRole.EXTRACTION,
            response_model=SampleOutputDraft,
            system_prompt="system",
            user_prompt="user",
            run_id="run_test",
        )


def test_openai_sdk_truncation_handling() -> None:
    """Finish reason length generates explicit LLMTruncationError."""
    mock_client = MagicMock()
    mock_choice = MagicMock()
    mock_choice.message.refusal = None
    mock_choice.finish_reason = "length"
    mock_completion = MagicMock()
    mock_completion.choices = [mock_choice]
    mock_client.beta.chat.completions.parse.return_value = mock_completion

    gateway = OpenAITextGateway(
        client=mock_client,
        settings=Settings(OPENAI_API_KEY=SecretStr("sk-test")),
    )

    with pytest.raises(LLMTruncationError, match="truncated"):
        gateway.generate_structured(
            task_role=TaskRole.EXTRACTION,
            response_model=SampleOutputDraft,
            system_prompt="system",
            user_prompt="user",
            run_id="run_test",
        )


def test_openai_authentication_error_handling() -> None:
    """Authentication errors raise LLMAuthenticationError cleanly."""
    mock_client = MagicMock()
    mock_client.beta.chat.completions.parse.side_effect = openai.AuthenticationError(
        message="Incorrect API key provided: sk-invalid",
        response=MagicMock(status_code=401),
        body={},
    )

    gateway = OpenAITextGateway(
        client=mock_client,
        settings=Settings(OPENAI_API_KEY=SecretStr("sk-test")),
    )

    with pytest.raises(LLMAuthenticationError, match="authentication failed"):
        gateway.generate_structured(
            task_role=TaskRole.EXTRACTION,
            response_model=SampleOutputDraft,
            system_prompt="system",
            user_prompt="user",
            run_id="run_test",
        )


def test_openai_unsupported_schema_feature_handling() -> None:
    """Unsupported schema errors raise LLMUnsupportedFeatureError."""
    mock_client = MagicMock()
    mock_client.beta.chat.completions.parse.side_effect = openai.BadRequestError(
        message="Invalid schema: anyOf is not supported in structured outputs",
        response=MagicMock(status_code=400),
        body={},
    )

    gateway = OpenAITextGateway(
        client=mock_client,
        settings=Settings(OPENAI_API_KEY=SecretStr("sk-test")),
    )

    with pytest.raises(LLMUnsupportedFeatureError, match="incompatibility"):
        gateway.generate_structured(
            task_role=TaskRole.EXTRACTION,
            response_model=SampleOutputDraft,
            system_prompt="system",
            user_prompt="user",
            run_id="run_test",
        )


def test_zero_silent_model_escalation() -> None:
    """A failed extraction call never escalates to creative model."""
    mock_client = MagicMock()
    mock_client.beta.chat.completions.parse.side_effect = openai.InternalServerError(
        message="500 Internal Server Error",
        response=MagicMock(status_code=500),
        body={},
    )

    gateway = OpenAITextGateway(
        client=mock_client,
        settings=Settings(OPENAI_API_KEY=SecretStr("sk-test")),
    )

    with pytest.raises(LLMError, match="OpenAI call failed for role 'extraction'"):
        gateway.generate_structured(
            task_role=TaskRole.EXTRACTION,
            response_model=SampleOutputDraft,
            system_prompt="system",
            user_prompt="user",
            run_id="run_test",
        )

    # Ensure all attempts were strictly dispatched with extraction model (gpt-4o-mini)
    for call in mock_client.beta.chat.completions.parse.call_args_list:
        assert call.kwargs["model"] == "gpt-4o-mini"
        assert call.kwargs["model"] != "gpt-4o"


def test_fixture_llm_provider_offline() -> None:
    """FixtureLLMProvider operates 100% offline and produces valid research synthesis drafts."""
    provider = FixtureLLMProvider()
    assert provider.is_fixture is True

    result = provider.generate_structured(
        task_role=TaskRole.EXTRACTION,
        response_model=ResearchSynthesisDraft,
        system_prompt="system",
        user_prompt="Gliese 486 b water vapor",
        run_id="run_offline",
    )

    assert isinstance(result, ResearchSynthesisDraft)
    assert result.central_claim.claim_id == "claim_1"
    assert "spectroscopy" in result.central_claim.claim_text.lower()
    assert len(result.visual_facts) >= 2
    assert result.decision_recommendation == "proceed"
