"""Shared OpenAI text gateway with explicit task-role routing, structured outputs, and budgeting.

Handles:
- Role routing: EXTRACTION -> EXTRACTION_MODEL (gpt-4o-mini), CREATIVE -> CREATIVE_MODEL (gpt-4o)
- Precedence: explicit role fields take precedence over deprecated OPENAI_MODEL
- Structured output parsing using Pydantic draft schemas
- Single retry policy without multiplication across layers
- Pre-dispatch budget reservation and post-execution reconciliation
- Response caching partitioned by model, role, prompt version, schema version, and input hash
- Deterministic offline FixtureLLMProvider for unit tests and demo runs
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Protocol, TypeVar

import openai
from pydantic import BaseModel
from tenacity import (
    retry,
    retry_if_exception,
    stop_after_attempt,
    wait_exponential,
)

from app.config import Settings, get_settings
from app.models.base import utc_now
from app.models.drafts import (
    ClaimDraft,
    EvidenceReferenceDraft,
    ResearchSynthesisDraft,
)
from app.storage.budget import BudgetService
from app.storage.cache import CacheService

logger = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)


class TaskRole(StrEnum):
    """Explicit task roles for pipeline model routing."""

    EXTRACTION = "extraction"
    CREATIVE = "creative"


class LLMError(Exception):
    """Base exception for LLM operations."""

    pass


class LLMAuthenticationError(LLMError):
    """Authentication failure (invalid or missing API key)."""

    pass


class LLMRefusalError(LLMError):
    """Model refused to generate a response (safety policy or content refusal)."""

    def __init__(self, refusal: str) -> None:
        super().__init__(f"OpenAI model refused the request: {refusal}")
        self.refusal = refusal


class LLMTruncationError(LLMError):
    """Response was truncated due to output token length limits."""

    pass


class LLMResponseValidationError(LLMError):
    """Model output failed structured schema validation."""

    pass


class LLMUnsupportedFeatureError(LLMError):
    """Requested model feature or schema structure is not supported by target model."""

    pass


def _is_transient_openai_error(exc: BaseException) -> bool:
    """Determine whether an exception represents a transient network/server failure eligible for retry."""
    if isinstance(exc, (openai.RateLimitError, openai.InternalServerError, openai.APITimeoutError)):
        return True
    if isinstance(exc, openai.APIConnectionError):
        return True
    return False


class LLMGatewayInterface(Protocol):
    """Protocol for LLM gateways supporting structured output generation."""

    def generate_structured(
        self,
        task_role: TaskRole | str,
        response_model: type[T],
        system_prompt: str,
        user_prompt: str,
        run_id: str,
        prompt_version: str = "1.0",
        schema_version: str = "1.0",
        max_output_tokens: int | None = None,
        temperature: float = 0.2,
    ) -> T:
        """Generate structured Pydantic output routed to the role's assigned model."""
        ...


class OpenAITextGateway:
    """Production OpenAI text gateway with explicit role routing and budget enforcement."""

    def __init__(
        self,
        client: openai.OpenAI | None = None,
        settings: Settings | None = None,
        budget_service: BudgetService | None = None,
        cache_service: CacheService | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.budget_service = budget_service
        self.cache_service = cache_service
        self._clock = clock or utc_now
        self._client = client

    def current_time(self) -> datetime:
        now = self._clock()
        if now.tzinfo is None:
            return now.replace(tzinfo=UTC)
        return now

    @property
    def client(self) -> openai.OpenAI:
        if self._client is None:
            self.settings.validate_for_live_generation()
            assert self.settings.OPENAI_API_KEY is not None
            # max_retries=0 avoids internal SDK retries multiplying outer tenacity retries
            self._client = openai.OpenAI(
                api_key=self.settings.OPENAI_API_KEY.get_secret_value(),
                max_retries=0,
            )
        return self._client

    def resolve_role_and_model(self, task_role: TaskRole | str) -> tuple[str, str]:
        """Validate task role and resolve the assigned model.

        Raises ValueError if an unknown role is requested.
        Does not allow external prompt text to choose or escalate models.
        """
        role_key = (
            (task_role.value if isinstance(task_role, TaskRole) else str(task_role)).strip().lower()
        )
        if role_key not in (TaskRole.EXTRACTION.value, TaskRole.CREATIVE.value):
            raise ValueError(
                f"Unknown task role: '{task_role}'. Supported roles are 'extraction' and 'creative'."
            )
        model = self.settings.get_model_for_role(role_key)
        return role_key, model

    def generate_structured(
        self,
        task_role: TaskRole | str,
        response_model: type[T],
        system_prompt: str,
        user_prompt: str,
        run_id: str,
        prompt_version: str = "1.0",
        schema_version: str = "1.0",
        max_output_tokens: int | None = None,
        temperature: float = 0.2,
    ) -> T:
        """Generate structured Pydantic output using official OpenAI SDK structured parsing."""
        role_key, effective_model = self.resolve_role_and_model(task_role)

        # 1. Check local cache
        cache_key = None
        input_hash = None
        cache_identity = None

        if self.cache_service:
            cache_payload = {
                "system": system_prompt,
                "user": user_prompt,
                "schema": response_model.__name__,
            }
            cache_key, input_hash, cache_identity = self.cache_service.generate_llm_cache_key(
                model=effective_model,
                task_role=role_key,
                prompt_version=prompt_version,
                schema_version=schema_version,
                input_payload=cache_payload,
            )
            cached_data = self.cache_service.get(cache_key)
            if cached_data is not None:
                try:
                    logger.debug("LLM cache hit for role '%s' [%s]", role_key, cache_key)
                    return response_model.model_validate(cached_data)
                except Exception as exc:
                    logger.warning("Failed to validate cached LLM response: %s", exc)

        # 2. Check and reserve budget before dispatch
        reservation_id = None
        est_input_tokens = max(100, (len(system_prompt) + len(user_prompt)) // 4)
        est_output_tokens = max_output_tokens or 1500

        if self.budget_service:
            reservation_id = self.budget_service.check_and_reserve(
                run_id=run_id,
                provider="openai",
                task_role=role_key,
                model=effective_model,
                unit_type="calls",
                estimated_units=1.0,
                estimated_input_tokens=est_input_tokens,
                estimated_output_tokens=est_output_tokens,
            )

        # 3. Dispatch call with single retry policy
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]

        @retry(
            retry=retry_if_exception(_is_transient_openai_error),
            stop=stop_after_attempt(3),
            wait=wait_exponential(multiplier=1.0, min=1.0, max=4.0),
            reraise=True,
        )
        def _invoke_openai() -> Any:
            kwargs: dict[str, Any] = {
                "model": effective_model,
                "messages": messages,
                "response_format": response_model,
                "temperature": temperature,
            }
            if max_output_tokens is not None:
                kwargs["max_tokens"] = max_output_tokens

            return self.client.beta.chat.completions.parse(**kwargs)

        try:
            completion = _invoke_openai()
        except openai.AuthenticationError as exc:
            if reservation_id and self.budget_service:
                self.budget_service.fail_reservation(
                    reservation_id, error_code="auth_error", is_uncertain=False
                )
            raise LLMAuthenticationError(
                "OpenAI authentication failed. Verify OPENAI_API_KEY."
            ) from exc
        except (openai.BadRequestError, openai.UnprocessableEntityError) as exc:
            if reservation_id and self.budget_service:
                self.budget_service.fail_reservation(
                    reservation_id, error_code="bad_request", is_uncertain=False
                )
            err_msg = str(exc)
            if "schema" in err_msg.lower() or "unsupported" in err_msg.lower():
                raise LLMUnsupportedFeatureError(
                    f"Model or schema incompatibility: {err_msg}"
                ) from exc
            raise LLMResponseValidationError(f"OpenAI rejected request: {err_msg}") from exc
        except Exception as exc:
            is_uncertain = isinstance(exc, (openai.APITimeoutError, openai.APIConnectionError))
            if reservation_id and self.budget_service:
                self.budget_service.fail_reservation(
                    reservation_id, error_code=type(exc).__name__, is_uncertain=is_uncertain
                )
            raise LLMError(
                f"OpenAI call failed for role '{role_key}' ({effective_model}): {exc}"
            ) from exc

        # 4. Handle response status (refusals, truncation, parse result)
        choice = completion.choices[0]

        if getattr(choice.message, "refusal", None):
            if reservation_id and self.budget_service:
                self.budget_service.fail_reservation(
                    reservation_id, error_code="refusal", is_uncertain=False
                )
            raise LLMRefusalError(choice.message.refusal)

        if choice.finish_reason == "length":
            if reservation_id and self.budget_service:
                self.budget_service.fail_reservation(
                    reservation_id, error_code="truncated", is_uncertain=False
                )
            raise LLMTruncationError("OpenAI output truncated due to output token limit.")

        parsed_data = choice.message.parsed
        if parsed_data is None:
            if reservation_id and self.budget_service:
                self.budget_service.fail_reservation(
                    reservation_id, error_code="invalid_parse", is_uncertain=False
                )
            raise LLMResponseValidationError("OpenAI returned no parsed structured output.")

        # 5. Extract normalized provider token metrics
        usage = completion.usage
        input_tokens = getattr(usage, "prompt_tokens", 0) or 0
        output_tokens = getattr(usage, "completion_tokens", 0) or 0
        cached_tokens = 0
        prompt_details = getattr(usage, "prompt_tokens_details", None)
        if prompt_details is not None:
            cached_tokens = getattr(prompt_details, "cached_tokens", 0) or 0

        # 6. Reconcile usage reservation
        if reservation_id and self.budget_service:
            self.budget_service.commit_reservation(
                reservation_id=reservation_id,
                actual_units=1.0,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                cached_tokens=cached_tokens,
            )

        # 7. Store response in cache
        if self.cache_service and cache_key and input_hash and cache_identity:
            try:
                self.cache_service.set(
                    cache_key=cache_key,
                    provider="openai",
                    query_hash=input_hash,
                    cache_identity=cache_identity,
                    response_data=parsed_data.model_dump(mode="json"),
                    ttl_seconds=86400 * 7,
                )
            except Exception as exc:
                logger.warning("Failed to cache LLM response: %s", exc)

        return parsed_data


class FixtureLLMProvider:
    """Deterministic offline mock LLM provider for zero-network testing and demo runs."""

    is_fixture: bool = True

    def __init__(
        self,
        settings: Settings | None = None,
        budget_service: BudgetService | None = None,
        cache_service: CacheService | None = None,
        custom_fixtures: dict[str, Any] | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.budget_service = budget_service
        self.cache_service = cache_service
        self.custom_fixtures = custom_fixtures or {}
        self._clock = clock or utc_now

    def resolve_role_and_model(self, task_role: TaskRole | str) -> tuple[str, str]:
        role_key = (
            (task_role.value if isinstance(task_role, TaskRole) else str(task_role)).strip().lower()
        )
        if role_key not in (TaskRole.EXTRACTION.value, TaskRole.CREATIVE.value):
            raise ValueError(
                f"Unknown task role: '{task_role}'. Supported roles are 'extraction' and 'creative'."
            )
        model = self.settings.get_model_for_role(role_key)
        return role_key, model

    def generate_structured(
        self,
        task_role: TaskRole | str,
        response_model: type[T],
        system_prompt: str,
        user_prompt: str,
        run_id: str,
        prompt_version: str = "1.0",
        schema_version: str = "1.0",
        max_output_tokens: int | None = None,
        temperature: float = 0.2,
    ) -> T:
        role_key, effective_model = self.resolve_role_and_model(task_role)

        # 1. Check cache
        cache_key = None
        input_hash = None
        cache_identity = None

        if self.cache_service:
            cache_payload = {
                "system": system_prompt,
                "user": user_prompt,
                "schema": response_model.__name__,
            }
            cache_key, input_hash, cache_identity = self.cache_service.generate_llm_cache_key(
                model=effective_model,
                task_role=role_key,
                prompt_version=prompt_version,
                schema_version=schema_version,
                input_payload=cache_payload,
            )
            cached = self.cache_service.get(cache_key)
            if cached is not None:
                return response_model.model_validate(cached)

        # 2. Check and reserve budget
        reservation_id = None
        if self.budget_service:
            reservation_id = self.budget_service.check_and_reserve(
                run_id=run_id,
                provider="openai",
                task_role=role_key,
                model=effective_model,
                unit_type="calls",
                estimated_units=1.0,
                estimated_input_tokens=450,
                estimated_output_tokens=250,
            )

        # 3. Produce synthetic fixture
        fixture_data = self._generate_fixture(response_model, user_prompt)

        # 4. Commit budget
        if reservation_id and self.budget_service:
            self.budget_service.commit_reservation(
                reservation_id=reservation_id,
                actual_units=1.0,
                input_tokens=450,
                output_tokens=250,
                cached_tokens=0,
            )

        # 5. Cache result
        if self.cache_service and cache_key and input_hash and cache_identity:
            self.cache_service.set(
                cache_key=cache_key,
                provider="openai",
                query_hash=input_hash,
                cache_identity=cache_identity,
                response_data=fixture_data.model_dump(mode="json"),
                ttl_seconds=86400 * 7,
            )

        return fixture_data

    def _generate_fixture(self, response_model: type[T], user_prompt: str) -> T:
        """Produce deterministic mock responses for supported draft schemas."""
        schema_name = response_model.__name__

        if schema_name in self.custom_fixtures:
            custom_data = self.custom_fixtures[schema_name]
            if isinstance(custom_data, response_model):
                return custom_data
            return response_model.model_validate(custom_data)

        if issubclass(response_model, ResearchSynthesisDraft):
            return response_model(
                central_claim=ClaimDraft(
                    claim_id="claim_1",
                    claim_text="James Webb Space Telescope spectroscopy confirms high-temperature atmospheric water vapor on Gliese 486 b.",
                    evidence_references=[
                        EvidenceReferenceDraft(
                            source_document_id="src_1",
                            exact_excerpt="Transmission spectra reveals substantial moisture atmosphere on Gliese 486 b.",
                            locator="Paragraph 2",
                        )
                    ],
                    status="supported",
                    qualification="Host star stellar flares could contribute to unconstrained spectral contamination.",
                    uncertainty_notes="Requires follow-up high-contrast direct imaging to rule out stellar spot origin.",
                ),
                supporting_claims=[
                    ClaimDraft(
                        claim_id="claim_2",
                        claim_text="Gliese 486 b is a rocky super-Earth orbiting an M-dwarf star at 430 degrees Celsius.",
                        evidence_references=[
                            EvidenceReferenceDraft(
                                source_document_id="src_1",
                                exact_excerpt="rocky super-Earth orbits an M-dwarf host star",
                                locator="Paragraph 1",
                            )
                        ],
                        status="supported",
                    )
                ],
                visual_facts=[
                    "Silhouette of red dwarf M-star with glowing stellar flares",
                    "Spectroscopic transmission bands showing distinct 1.4-micron water absorption dips",
                    "Scorched rocky planetary crust under 430C radiation equilibrium",
                ],
                uncertainties=[
                    "Uncertainty whether water vapor originates from planetary atmosphere or cool starspots on host star",
                ],
                rejected_claims=[
                    "Sensational claim that Gliese 486 b possesses liquid oceans or biological life",
                ],
                technology_or_mission_stage="observational_finding",
                decision_recommendation="proceed",
                decision_reasons=[
                    "Primary spectroscopy from authoritative agency confirms observable atmospheric signature.",
                    "Concrete visual mechanics for transmission spectroscopy and exoplanetary atmospheres.",
                ],
            )

        try:
            return response_model.model_validate({})
        except Exception:
            raise NotImplementedError(
                f"No synthetic default fixture configured for schema '{schema_name}'. Provide custom_fixtures."
            ) from None
