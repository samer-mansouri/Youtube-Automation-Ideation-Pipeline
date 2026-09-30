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

import json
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
from app.models.coordinator import CoordinatorAction, CoordinatorActionType, CoordinatorProposal
from app.models.diagnostics import UsageRecord
from app.models.drafts import (
    ClaimDraft,
    EvidenceReferenceDraft,
    HookBatchCritiqueDraft,
    HookCandidateDraft,
    HookCritiqueItemDraft,
    HookFactualAuditDraft,
    HookGenerationDraft,
    QualityAuditDraft,
    QualityCriterionDraft,
    ResearchSynthesisDraft,
    SceneDraftItem,
    ScriptBeatDraft,
    ScriptClaimAuditDraft,
    ScriptGenerationDraft,
    ScriptSelectionDraft,
    ScriptVariantDraft,
    ScriptVariantEvaluationDraft,
    StoryboardDraft,
    TargetedRevisionDraft,
    VisualStyleGuideDraft,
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
    if isinstance(exc, openai.RateLimitError):
        err_str = str(exc).lower()
        if hasattr(exc, "body") and isinstance(exc.body, dict):
            body_err = exc.body.get("error", {})
            if isinstance(body_err, dict) and body_err.get("code") in (
                "insufficient_quota",
                "quota_exceeded",
            ):
                return False
        if any(
            k in err_str
            for k in (
                "insufficient_quota",
                "quota_exceeded",
                "exceeded your current quota",
                "billing",
                "credit balance",
            )
        ):
            return False
        return True
    if isinstance(exc, (openai.InternalServerError, openai.APITimeoutError)):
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

    def get_usage_records(self, run_id: str | None = None) -> list[UsageRecord]:
        """Return usage records filtered by run_id (or all if run_id is None)."""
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
        budget_tracker: Any | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.budget_service = budget_service
        self.cache_service = cache_service
        self.budget_tracker = budget_tracker
        self._clock = clock or utc_now
        self._client = client
        self.usage_records: list[UsageRecord] = []
        self.recorded_calls: list[dict[str, Any]] = []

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

    def check_health(self) -> bool:
        """Probe OpenAI API connectivity by listing available models."""
        try:
            self.client.models.list()
            return True
        except Exception as exc:
            logger.warning("OpenAI health check probe failed: %s", exc)
            return False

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
                "task_role": role_key,
                "temperature": temperature,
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
                    hit_rec = UsageRecord(
                        provider="openai",
                        model=effective_model,
                        task_role=role_key,
                        input_tokens=0,
                        output_tokens=0,
                        cached_tokens=0,
                        total_calls=1,
                        estimated_cost_usd=0.0,
                        is_cache_hit=True,
                        cache_provenance={
                            "cache_key": cache_key,
                            "cache_identity": cache_identity,
                        },
                        run_id=run_id,
                    )
                    self.usage_records.append(hit_rec)
                    self.recorded_calls.append(
                        {
                            "provider": "openai",
                            "task_role": role_key,
                            "model": effective_model,
                            "is_cache_hit": True,
                            "cache_key": cache_key,
                        }
                    )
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
            if self.budget_tracker is not None:
                self.budget_tracker.consume_openai_call()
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
            is_uncertain = isinstance(
                exc, (openai.APITimeoutError, openai.APIConnectionError, TimeoutError)
            )
            if reservation_id and self.budget_service:
                self.budget_service.fail_reservation(
                    reservation_id, error_code=type(exc).__name__, is_uncertain=is_uncertain
                )
            if is_uncertain:
                uncertain_rec = UsageRecord(
                    provider="openai",
                    model=effective_model,
                    task_role=role_key,
                    input_tokens=None,
                    output_tokens=None,
                    cached_tokens=None,
                    total_calls=1,
                    estimated_cost_usd=None,
                    tokens_unknown_reason="DISPATCH_OUTCOME_UNKNOWN",
                    cost_unknown_reason="DISPATCH_OUTCOME_UNKNOWN",
                    run_id=run_id,
                    request_id=reservation_id,
                )
                self.usage_records.append(uncertain_rec)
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
        input_tokens = getattr(usage, "prompt_tokens", None)
        output_tokens = getattr(usage, "completion_tokens", None)
        cached_tokens = 0
        prompt_details = getattr(usage, "prompt_tokens_details", None)
        if prompt_details is not None:
            cached_tokens = getattr(prompt_details, "cached_tokens", 0) or 0

        # 6. Reconcile usage reservation and record metrics
        cost_usd = None
        cost_reason = None
        if input_tokens is not None and output_tokens is not None:
            if self.budget_service:
                cost_usd = self.budget_service.calculate_cost(
                    provider="openai",
                    model=effective_model,
                    input_tokens=input_tokens,
                    output_tokens=output_tokens,
                    cached_tokens=cached_tokens,
                )
            else:
                rates = {
                    "gpt-4o-mini": (0.15 / 1_000_000, 0.60 / 1_000_000),
                    "gpt-4o": (2.50 / 1_000_000, 10.00 / 1_000_000),
                }
                if effective_model in rates:
                    in_rate, out_rate = rates[effective_model]
                    cost_usd = round(
                        max(0, input_tokens - cached_tokens) * in_rate
                        + (cached_tokens * in_rate * 0.5)
                        + output_tokens * out_rate,
                        6,
                    )
                else:
                    cost_reason = "UNCONFIGURED_PRICING"
        else:
            cost_reason = "PROVIDER_USAGE_OMITTED"

        live_rec = UsageRecord(
            provider="openai",
            model=effective_model,
            task_role=role_key,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cached_tokens=cached_tokens if input_tokens is not None else None,
            total_calls=1,
            estimated_cost_usd=cost_usd,
            tokens_unknown_reason="PROVIDER_USAGE_OMITTED" if input_tokens is None else None,
            cost_unknown_reason=cost_reason,
            run_id=run_id,
            request_id=reservation_id,
            receipt_id=getattr(completion, "id", None)
            if isinstance(getattr(completion, "id", None), str)
            else None,
        )
        self.usage_records.append(live_rec)
        self.recorded_calls.append(
            {
                "provider": "openai",
                "task_role": role_key,
                "model": effective_model,
                "is_cache_hit": False,
                "input_tokens": input_tokens,
                "output_tokens": output_tokens,
                "cached_tokens": cached_tokens,
                "cost_usd": cost_usd,
            }
        )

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

    def get_usage_records(self, run_id: str | None = None) -> list[UsageRecord]:
        """Return usage records filtered by run_id (or all if run_id is None)."""
        if run_id is None:
            return list(self.usage_records)
        return [r for r in self.usage_records if r.run_id in (None, run_id)]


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
        budget_tracker: Any | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.budget_service = budget_service
        self.cache_service = cache_service
        self.budget_tracker = budget_tracker
        self.custom_fixtures = custom_fixtures or {}
        self._clock = clock or utc_now
        self.usage_records: list[UsageRecord] = []
        self.recorded_calls: list[dict[str, Any]] = []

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

        if self.budget_tracker is not None:
            self.budget_tracker.consume_openai_call()

        # 3. Produce synthetic fixture

        fixture_data = self._generate_fixture(response_model, user_prompt)

        # 4. Record usage metrics and commit budget
        fixture_rec = UsageRecord(
            provider="fixture_simulation",
            model=effective_model,
            task_role=role_key,
            input_tokens=450,
            output_tokens=250,
            cached_tokens=0,
            total_calls=1,
            estimated_cost_usd=0.0,
            run_id=run_id,
            request_id=reservation_id,
        )
        self.usage_records.append(fixture_rec)
        self.recorded_calls.append(
            {
                "provider": "fixture_simulation",
                "task_role": role_key,
                "model": effective_model,
                "is_fixture": True,
                "run_id": run_id,
            }
        )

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

        # Dynamically extract topic title from user_prompt to ensure topical alignment
        user_prompt_lower = user_prompt.lower()
        is_gliese = "gliese" in user_prompt_lower

        if is_gliese:
            topic_title = "Gliese 486 b"
        else:
            topic_title = ""
            import re

            m_topic = re.search(r"for topic ['\"]([^'\"]+)['\"]", user_prompt, re.IGNORECASE)
            if m_topic:
                topic_title = m_topic.group(1).strip()
            else:
                m = re.search(
                    r"(?:candidate\s+topic|topic\s+title|candidate\s+title|topic\s+id|topic|candidate):\s*([^\n]+)",
                    user_prompt,
                    re.IGNORECASE,
                )
                if m:
                    val = m.group(1).strip()
                    if not val.lower().startswith("cand_") and not val.lower().startswith("proj_"):
                        topic_title = val
            if not topic_title:
                for line in user_prompt.splitlines():
                    clean_line = line.strip()
                    if ":" in clean_line and any(
                        p in clean_line.lower() for p in ("title", "topic", "candidate", "claim")
                    ):
                        val = clean_line.split(":", 1)[1].strip()
                        if len(val) >= 4 and not val.lower().startswith("cand_"):
                            topic_title = val
                            break
            if not topic_title:
                topic_title = "Future Science Discovery"

        short_title = topic_title.split("#")[0].strip()

        if issubclass(response_model, ResearchSynthesisDraft):
            # Inspect user_prompt for structured source documents and passages
            import re

            doc_blocks = re.findall(
                r'<source_document id="([^"]+)"[^>]*>([\s\S]*?)</source_document>', user_prompt
            )

            if doc_blocks:
                doc_id_1, doc_body_1 = doc_blocks[0]
                doc_id_2, doc_body_2 = doc_blocks[1] if len(doc_blocks) > 1 else doc_blocks[0]

                p1_matches = re.findall(
                    r'<passage id="([^"]+)"(?: locator="([^"]*)")?>\s*([\s\S]*?)\s*</passage>',
                    doc_body_1,
                )
                p2_matches = re.findall(
                    r'<passage id="([^"]+)"(?: locator="([^"]*)")?>\s*([\s\S]*?)\s*</passage>',
                    doc_body_2,
                )

                if p1_matches:
                    p1_id, p1_loc, p1_text = p1_matches[0]
                    p1_sentences = [
                        s.strip()
                        for s in re.split(r"[.\n]+", p1_text)
                        if len(s.strip()) >= 15 and not s.strip().startswith("[TRUNCATION")
                    ]
                    excerpt_1 = p1_sentences[0] if p1_sentences else p1_text[:60].strip()
                    loc_1 = p1_loc or "Section 1"
                else:
                    excerpt_1 = "Breakthrough observational research and spectroscopic data confirm key physical signatures."
                    loc_1 = "Section 1"

                if p2_matches:
                    p2_id, p2_loc, p2_text = p2_matches[0]
                    p2_sentences = [
                        s.strip()
                        for s in re.split(r"[.\n]+", p2_text)
                        if len(s.strip()) >= 15 and not s.strip().startswith("[TRUNCATION")
                    ]
                    # If same doc, try second sentence
                    if doc_id_1 == doc_id_2 and len(p2_sentences) > 1:
                        excerpt_2 = p2_sentences[1]
                    else:
                        excerpt_2 = p2_sentences[0] if p2_sentences else p2_text[:60].strip()
                    loc_2 = p2_loc or "Section 2"
                else:
                    excerpt_2 = "Experimental analysis demonstrates physical scale signatures and verifiable mechanics."
                    loc_2 = "Section 2"
            else:
                doc_id_1 = "src_1"
                doc_id_2 = "src_1"
                loc_1 = "Paragraph 2"
                loc_2 = "Paragraph 1"
                excerpt_1 = (
                    "Transmission spectra reveals substantial moisture atmosphere."
                    if is_gliese
                    else "Breakthrough observational research and spectroscopic data confirm key physical signatures."
                )
                excerpt_2 = (
                    "rocky super-Earth orbits an M-dwarf host star"
                    if is_gliese
                    else "Experimental analysis demonstrates physical scale signatures and verifiable mechanics."
                )

            qual_1 = (
                "Host star stellar flares could contribute to unconstrained spectral contamination."
                if is_gliese
                else None
            )
            return response_model(
                central_claim=ClaimDraft(
                    claim_id="claim_1",
                    claim_text=f"{topic_title}: transmission spectroscopy confirms high-temperature atmospheric water vapor and physical scale signatures.",
                    evidence_references=[
                        EvidenceReferenceDraft(
                            source_document_id=doc_id_1,
                            exact_excerpt=excerpt_1,
                            locator=loc_1,
                        )
                    ],
                    status="supported",
                    qualification=qual_1,
                    uncertainty_notes="Requires follow-up high-contrast direct imaging to rule out stellar spot origin.",
                ),
                supporting_claims=[
                    ClaimDraft(
                        claim_id="claim_2",
                        claim_text=f"{topic_title} is a major scientific advancement demonstrating physical scale signatures.",
                        evidence_references=[
                            EvidenceReferenceDraft(
                                source_document_id=doc_id_2,
                                exact_excerpt=excerpt_2,
                                locator=loc_2,
                            )
                        ],
                        status="supported",
                    )
                ],
                visual_facts=[
                    f"Silhouette of {topic_title} with glowing stellar flares",
                    "Spectroscopic transmission bands showing distinct 1.4-micron water absorption dips",
                    "Scorched rocky planetary crust under 430C radiation equilibrium",
                ],
                uncertainties=[
                    "Uncertainty whether water vapor originates from planetary atmosphere or cool starspots on host star",
                ],
                rejected_claims=[
                    f"Sensational claim that {topic_title} possesses liquid oceans or biological life",
                ],
                technology_or_mission_stage="observational_finding",
                decision_recommendation="proceed",
                decision_reasons=[
                    "Primary spectroscopy from authoritative agency confirms observable atmospheric signature.",
                    "Concrete visual mechanics for transmission spectroscopy and exoplanetary atmospheres.",
                ],
            )

        if issubclass(response_model, HookGenerationDraft):
            import re

            extracted_claim_ids = []
            m_central = re.findall(r"Central Claim \(([^)]+)\)", user_prompt)
            if m_central:
                extracted_claim_ids.extend(m_central)
            m_bullets = re.findall(r"-\s*\[([a-zA-Z0-9_\-]+)\]", user_prompt)
            if m_bullets:
                extracted_claim_ids.extend(m_bullets)
            m_bracket_id = re.findall(r"\[ID:\s*([^\]]+)\]", user_prompt)
            if m_bracket_id:
                extracted_claim_ids.extend(m_bracket_id)

            extracted_claim_ids = list(dict.fromkeys(extracted_claim_ids))
            if not extracted_claim_ids:
                extracted_claim_ids = ["claim_1", "claim_2"]
            prim_cid = extracted_claim_ids[0]
            sec_cid = extracted_claim_ids[1] if len(extracted_claim_ids) > 1 else prim_cid
            c_refs_both = list(dict.fromkeys([prim_cid, sec_cid]))

            return response_model(
                hooks=[
                    HookCandidateDraft(
                        id="hook_1",
                        text=f"Breakthrough research on {short_title} reveals an unexpected physical mechanism.",
                        archetype="inverse_reality",
                        curiosity_gap="Why would this high temperature system hold onto volatile signatures without boiling away?",
                        promised_payoff=f"Explains how {short_title} creates high-temperature atmospheric moisture signatures.",
                        opening_visual_concept=f"Shimmering planetary rim for {short_title} backlit by a flare star.",
                        claim_references=c_refs_both,
                        qualification="Stellar flares on the host star could mimic or contaminate atmospheric water signals.",
                    ),
                    HookCandidateDraft(
                        id="hook_2",
                        text=f"A scorched crust in {short_title} orbits so close its atmosphere should not exist.",
                        archetype="hostile_environment",
                        curiosity_gap="How can a planetary atmosphere survive orbiting in extreme stellar proximity?",
                        promised_payoff="Reveals how planetary gravity fights ferocious stellar winds to retain heavy vapor.",
                        opening_visual_concept="Molten volcanic plains trembling under a massive low-hanging red dwarf sun.",
                        claim_references=[sec_cid],
                        qualification=None,
                    ),
                    HookCandidateDraft(
                        id="hook_3",
                        text=f"Instruments caught {short_title} holding pure vapor in its atmospheric clouds.",
                        archetype="calm_to_tension_contrast",
                        curiosity_gap="How did modern telescopes spot water on a world hot enough to melt lead?",
                        promised_payoff="Demonstrates precision infrared transmission spectroscopy isolating molecular absorption lines.",
                        opening_visual_concept="Golden hexagonal mirror array reflecting starlight split into absorption spectra bands.",
                        claim_references=[prim_cid],
                        qualification="Requires follow-up high-contrast imaging to definitively rule out stellar spot contamination.",
                    ),
                    HookCandidateDraft(
                        id="hook_4",
                        text=f"Three times heavier than Earth, {short_title} turns volatile elements into superheated gas.",
                        archetype="scale_shock",
                        curiosity_gap="What happens to volatile chemistry on a super-Earth with immense surface gravity?",
                        promised_payoff="Shows how super-Earth density and high temperatures change atmospheric chemistry.",
                        opening_visual_concept="Split-screen size comparison between blue Earth and violent orange super-Earth.",
                        claim_references=c_refs_both,
                        qualification=None,
                    ),
                    HookCandidateDraft(
                        id="hook_5",
                        text=f"Astronomers built instruments precise enough to study {short_title} across light years.",
                        archetype="engineering_against_nature",
                        curiosity_gap="How can human technology isolate minute chemical traces across interstellar space?",
                        promised_payoff="Details the engineering feat of advanced spectrographs.",
                        opening_visual_concept="Microscopic optical diffraction grating filtering photons against deep cosmic blackness.",
                        claim_references=[prim_cid],
                        qualification="Spectral signal could originate from cool starspots rather than true planetary atmosphere.",
                    ),
                ]
            )

        if issubclass(response_model, HookBatchCritiqueDraft):
            return response_model(
                evaluations=[
                    HookCritiqueItemDraft(
                        hook_id="hook_1",
                        immediate_clarity=92.0,
                        curiosity_gap=94.0,
                        visual_strength=90.0,
                        factual_faithfulness=95.0,
                        achievable_payoff=91.0,
                        originality=88.0,
                        critique="Outstanding inverse reality hook; sharp contrast between heat and water vapor with strong visual imagery.",
                        unsupported_claim_detected=False,
                    ),
                    HookCritiqueItemDraft(
                        hook_id="hook_2",
                        immediate_clarity=88.0,
                        curiosity_gap=86.0,
                        visual_strength=89.0,
                        factual_faithfulness=90.0,
                        achievable_payoff=85.0,
                        originality=84.0,
                        critique="Strong hostile environment motif with good physical grounding.",
                        unsupported_claim_detected=False,
                    ),
                    HookCritiqueItemDraft(
                        hook_id="hook_3",
                        immediate_clarity=89.0,
                        curiosity_gap=88.0,
                        visual_strength=87.0,
                        factual_faithfulness=92.0,
                        achievable_payoff=88.0,
                        originality=82.0,
                        critique="Good contrast and technical accuracy.",
                        unsupported_claim_detected=False,
                    ),
                    HookCritiqueItemDraft(
                        hook_id="hook_4",
                        immediate_clarity=86.0,
                        curiosity_gap=82.0,
                        visual_strength=85.0,
                        factual_faithfulness=91.0,
                        achievable_payoff=84.0,
                        originality=80.0,
                        critique="Intelligible scale comparison with clean phrasing.",
                        unsupported_claim_detected=False,
                    ),
                    HookCritiqueItemDraft(
                        hook_id="hook_5",
                        immediate_clarity=84.0,
                        curiosity_gap=85.0,
                        visual_strength=83.0,
                        factual_faithfulness=90.0,
                        achievable_payoff=82.0,
                        originality=85.0,
                        critique="Compelling engineering angle.",
                        unsupported_claim_detected=False,
                    ),
                ],
                editorial_summary="High-quality batch with zero ungrounded claims. Hook 1 leads on curiosity gap and visual intrigue.",
            )

        if issubclass(response_model, HookFactualAuditDraft):
            return response_model(
                hook_id="hook_1",
                is_supported=True,
                exaggeration_detected=False,
                missing_qualification=False,
                audit_notes="Synthetic fixture: Hook claim is backed by verified spectroscopy findings and notes starspot caveat.",
            )

        if issubclass(response_model, ScriptGenerationDraft):
            import re

            # Extract allowed claim IDs from user prompt
            allowed_claim_ids = ["claim_1", "claim_2"]
            cid_match = re.search(r"Allowed Claim IDs:\s*\[(.*?)\]", user_prompt)
            if cid_match:
                extracted = [
                    c.strip()
                    for c in cid_match.group(1).split(",")
                    if c.strip() and c.strip().lower() != "none"
                ]
                if extracted:
                    allowed_claim_ids = extracted

            claim_a = allowed_claim_ids[0]
            claim_b = allowed_claim_ids[1] if len(allowed_claim_ids) > 1 else allowed_claim_ids[0]

            # Extract Primary Approved Opening Hook
            primary_hook_id = "hook_1"
            primary_hook_text = (
                "This super-Earth is hotter than an oven, yet its sky is loaded with water."
                if is_gliese
                else f"Breakthrough research on {short_title} reveals an unexpected physical mechanism."
            )
            hook_match = re.search(
                r"Primary Approved Opening Hook:\s*\[(.*?)\]\s*\"(.*?)\"", user_prompt, re.DOTALL
            )
            if hook_match:
                primary_hook_id = hook_match.group(1).strip()
                primary_hook_text = hook_match.group(2).strip()

            # Extract Alternative Approved Hooks
            alt_hooks: list[tuple[str, str]] = []
            alt_section = re.search(
                r"Alternative Approved Hooks.*?:\s*\n(.*?)(?=\n\n|\Z)", user_prompt, re.DOTALL
            )
            if alt_section:
                for line in alt_section.group(1).strip().splitlines():
                    alt_m = re.match(r"-\s*\[(.*?)\]\s*\"(.*?)\"", line.strip())
                    if alt_m:
                        alt_hooks.append((alt_m.group(1).strip(), alt_m.group(2).strip()))

            v2_hook_id = alt_hooks[0][0] if alt_hooks else primary_hook_id
            v2_hook_text = alt_hooks[0][1] if alt_hooks else primary_hook_text

            # Parse claim text map from user prompt
            claim_text_map: dict[str, str] = {}
            for cm in re.finditer(r"-\s*\[([a-zA-Z0-9_\-]+)\]\s*([^\n]+)", user_prompt):
                cid = cm.group(1).strip()
                raw_c = cm.group(2).strip()
                clean_c = re.sub(r"\s*\(Caution:.*?\)\s*$", "", raw_c).strip()
                claim_text_map[cid] = clean_c

            claim_a_text = claim_text_map.get(claim_a, f"physical behavior of {short_title}")
            claim_b_text = claim_text_map.get(claim_b, f"scale observations of {short_title}")

            meaningful_a = [
                w.lower()
                for w in re.findall(r"[a-zA-Z]{4,}", claim_a_text)
                if w.lower()
                not in {
                    "about",
                    "above",
                    "after",
                    "again",
                    "against",
                    "almost",
                    "along",
                    "already",
                    "also",
                    "although",
                    "always",
                    "among",
                    "another",
                    "around",
                    "because",
                    "been",
                    "before",
                    "being",
                    "between",
                    "both",
                    "could",
                    "does",
                    "doing",
                    "down",
                    "during",
                    "each",
                    "early",
                    "even",
                    "every",
                    "first",
                    "from",
                    "further",
                    "have",
                    "having",
                    "here",
                    "into",
                    "just",
                    "like",
                    "more",
                    "most",
                    "much",
                    "must",
                    "only",
                    "other",
                    "over",
                    "same",
                    "some",
                    "such",
                    "than",
                    "that",
                    "their",
                    "them",
                    "then",
                    "there",
                    "these",
                    "they",
                    "this",
                    "those",
                    "through",
                    "under",
                    "until",
                    "very",
                    "were",
                    "what",
                    "when",
                    "where",
                    "which",
                    "while",
                    "will",
                    "with",
                    "would",
                }
            ]
            term_a = meaningful_a[0] if meaningful_a else "physical"

            meaningful_b = [
                w.lower()
                for w in re.findall(r"[a-zA-Z]{4,}", claim_b_text)
                if w.lower()
                not in {
                    "about",
                    "above",
                    "after",
                    "again",
                    "against",
                    "almost",
                    "along",
                    "already",
                    "also",
                    "although",
                    "always",
                    "among",
                    "another",
                    "around",
                    "because",
                    "been",
                    "before",
                    "being",
                    "between",
                    "both",
                    "could",
                    "does",
                    "doing",
                    "down",
                    "during",
                    "each",
                    "early",
                    "even",
                    "every",
                    "first",
                    "from",
                    "further",
                    "have",
                    "having",
                    "here",
                    "into",
                    "just",
                    "like",
                    "more",
                    "most",
                    "much",
                    "must",
                    "only",
                    "other",
                    "over",
                    "same",
                    "some",
                    "such",
                    "than",
                    "that",
                    "their",
                    "them",
                    "then",
                    "there",
                    "these",
                    "they",
                    "this",
                    "those",
                    "through",
                    "under",
                    "until",
                    "very",
                    "were",
                    "what",
                    "when",
                    "where",
                    "which",
                    "while",
                    "will",
                    "with",
                    "would",
                }
            ]
            term_b = meaningful_b[0] if meaningful_b else "laboratory"

            if is_gliese:
                return response_model(
                    variants=[
                        ScriptVariantDraft(
                            id="variant_1",
                            narrative_angle="physical mechanism inquiry",
                            selected_hook_id=primary_hook_id,
                            beats=[
                                ScriptBeatDraft(
                                    beat_id="beat_1",
                                    narrative_role="hook",
                                    exact_narration=primary_hook_text,
                                    claim_references=[claim_a, claim_b],
                                ),
                                ScriptBeatDraft(
                                    beat_id="beat_2",
                                    narrative_role="setup",
                                    exact_narration="Twenty-six light years away, astronomers measured Gliese 486 b baking at 430 degrees Celsius.",
                                    claim_references=[claim_b],
                                ),
                                ScriptBeatDraft(
                                    beat_id="beat_3",
                                    narrative_role="escalation",
                                    exact_narration="At that searing temperature volatile liquids vaporize rapidly, yet spectrographs caught distinct atmospheric steam signals.",
                                    claim_references=[claim_a],
                                ),
                                ScriptBeatDraft(
                                    beat_id="beat_4",
                                    narrative_role="payoff",
                                    exact_narration="The secret is atmospheric pressure: massive super-Earth gravity holds dense gas, trapping superheated steam within.",
                                    claim_references=[claim_a, claim_b],
                                ),
                                ScriptBeatDraft(
                                    beat_id="beat_5",
                                    narrative_role="resolution",
                                    exact_narration="Unless host starspots contaminated the signal, this boiling world proves atmospheres can persist in extreme environments.",
                                    claim_references=[claim_a],
                                ),
                            ],
                        ),
                        ScriptVariantDraft(
                            id="variant_2",
                            narrative_angle="comparative scale and engineering limit",
                            selected_hook_id=v2_hook_id,
                            beats=[
                                ScriptBeatDraft(
                                    beat_id="beat_1",
                                    narrative_role="hook",
                                    exact_narration=v2_hook_text,
                                    claim_references=[claim_a, claim_b],
                                ),
                                ScriptBeatDraft(
                                    beat_id="beat_2",
                                    narrative_role="setup",
                                    exact_narration="Twenty-six light years away, high-precision instruments targeted Gliese 486 b across multiple transit observations.",
                                    claim_references=[claim_b],
                                ),
                                ScriptBeatDraft(
                                    beat_id="beat_3",
                                    narrative_role="escalation",
                                    exact_narration="At that extreme thermal boundary, spectrographs pushed signal thresholds to detect high-temperature water vapor signatures.",
                                    claim_references=[claim_a],
                                ),
                                ScriptBeatDraft(
                                    beat_id="beat_4",
                                    narrative_role="payoff",
                                    exact_narration="Massive atmospheric pressure holds dense gas against stellar radiation on this compact super-Earth.",
                                    claim_references=[claim_a, claim_b],
                                ),
                                ScriptBeatDraft(
                                    beat_id="beat_5",
                                    narrative_role="resolution",
                                    exact_narration="These measurements demonstrate the precise engineering limits required to confirm atmospheres around boiling rocky worlds.",
                                    claim_references=[claim_a],
                                ),
                            ],
                        ),
                    ]
                )

            return response_model(
                variants=[
                    ScriptVariantDraft(
                        id="variant_1",
                        narrative_angle="physical mechanism inquiry",
                        selected_hook_id=primary_hook_id,
                        beats=[
                            ScriptBeatDraft(
                                beat_id="beat_1",
                                narrative_role="hook",
                                exact_narration=primary_hook_text,
                                claim_references=[claim_a, claim_b],
                            ),
                            ScriptBeatDraft(
                                beat_id="beat_2",
                                narrative_role="setup",
                                exact_narration=f"Across deep space, astronomers studying these phenomena observed subtle physical {term_b} signatures operating under extreme laboratory conditions.",
                                claim_references=[claim_b],
                            ),
                            ScriptBeatDraft(
                                beat_id="beat_3",
                                narrative_role="escalation",
                                exact_narration=f"Under standard physical assumptions volatile states disperse rapidly, yet detailed measurements isolate unexpected {term_a} signatures.",
                                claim_references=[claim_a],
                            ),
                            ScriptBeatDraft(
                                beat_id="beat_4",
                                narrative_role="payoff",
                                exact_narration="The underlying physical mechanism relies on phase stability and robust structural confinement under severe gravitational pressure.",
                                claim_references=[claim_a, claim_b],
                            ),
                            ScriptBeatDraft(
                                beat_id="beat_5",
                                narrative_role="resolution",
                                exact_narration="Unless unresolved stellar activity contaminated the signal, this landmark observation confirms how complex physical systems endure cosmic environments.",
                                claim_references=[claim_a],
                            ),
                        ],
                    ),
                    ScriptVariantDraft(
                        id="variant_2",
                        narrative_angle="comparative scale and engineering limit",
                        selected_hook_id=v2_hook_id,
                        beats=[
                            ScriptBeatDraft(
                                beat_id="beat_1",
                                narrative_role="hook",
                                exact_narration=v2_hook_text,
                                claim_references=[claim_a, claim_b],
                            ),
                            ScriptBeatDraft(
                                beat_id="beat_2",
                                narrative_role="setup",
                                exact_narration=f"Deploying extreme sensitivity instruments, researchers observed these phenomena to isolate fine scale {term_b} signals from background noise across operational trials.",
                                claim_references=[claim_b],
                            ),
                            ScriptBeatDraft(
                                beat_id="beat_3",
                                narrative_role="escalation",
                                exact_narration=f"At detector signal limits, multi-instrument calibration isolated key empirical data directly confirming {term_a} signatures under high precision.",
                                claim_references=[claim_a],
                            ),
                            ScriptBeatDraft(
                                beat_id="beat_4",
                                narrative_role="payoff",
                                exact_narration="Cross-instrument spectroscopy isolated the true physical boundary, separating genuine transmission from instrumental artifacts.",
                                claim_references=[claim_a, claim_b],
                            ),
                            ScriptBeatDraft(
                                beat_id="beat_5",
                                narrative_role="resolution",
                                exact_narration="These rigorous measurements establish the engineering precision necessary to verify physical phenomena at extreme cosmic scales.",
                                claim_references=[claim_a],
                            ),
                        ],
                    ),
                ]
            )

        if issubclass(response_model, ScriptSelectionDraft):
            import re

            pattern = re.compile(
                r"---\s*(Option\s+[A-Za-z0-9_]+|variant_\d+|draft_\w+)(?:\s*\((?:Narrative Angle:\s*)?([^)]*)\))?\s*---([\s\S]*?)(?=(?:---\s*(?:Option|variant_|draft_)|</untrusted_draft_content>|\Z))",
                re.IGNORECASE,
            )
            matches = list(pattern.finditer(user_prompt))

            if matches:
                evaluations_list = []
                overclaim_phrases = (
                    "rewrites all of physics",
                    "rewrites known physics",
                    "rewrite all of physics",
                    "breaks all known physics",
                    "breaks the laws of physics",
                    "breaks known physics",
                    "impossible object",
                    "scientists are terrified",
                    "alien oceans exist",
                    "proves alien life",
                    "confirming life has evolved",
                    "simulation proves",
                    "10,000 times hotter",
                )
                jargon_cues = (
                    "metallicity index",
                    "bolometric transit depth",
                    "stellar plage contamination",
                )
                vague_cues = (
                    "changes everything we know",
                    "unlocks cosmic secrets",
                    "new era of discovery",
                    "endless mysteries",
                )

                for m in matches:
                    raw_id = m.group(1).strip()
                    angle = (m.group(2) or "").strip()
                    body = m.group(3).strip()
                    body_lower = body.lower()

                    flow = 91.0
                    factual = 94.0
                    pacing = 90.0
                    payoff = 92.0
                    critique_points = []

                    found_overclaims = [p for p in overclaim_phrases if p in body_lower]
                    if found_overclaims:
                        factual = 35.0
                        critique_points.append(
                            f"Contains unscientific overclaim: '{found_overclaims[0]}'."
                        )

                    found_jargon = [j for j in jargon_cues if j in body_lower]
                    if found_jargon:
                        flow = 55.0
                        pacing = 60.0
                        critique_points.append(
                            f"Dense unexplained jargon: '{found_jargon[0]}' obscures physical mechanics."
                        )

                    found_vague = [v for v in vague_cues if v in body_lower]
                    if found_vague:
                        payoff = 58.0
                        critique_points.append(
                            f"Cliché payoff ('{found_vague[0]}') fails to deliver scientific resolution."
                        )

                    if not found_overclaims and not found_jargon:
                        if any(k in angle.lower() for k in ("mystery", "question", "mechanism")):
                            flow = 93.0
                            factual = 95.0
                            pacing = 92.0
                            payoff = 94.0
                            critique_points.append(
                                "Engaging narrative scaffolding clearly develops core scientific question."
                            )
                        elif any(k in angle.lower() for k in ("tension", "dramatic")):
                            flow = 90.0
                            factual = 93.0
                            pacing = 91.0
                            payoff = 91.0
                            critique_points.append(
                                "Strong dramatic tension around observational stakes."
                            )
                        else:
                            critique_points.append(
                                "Solid technical narration adhering to verified claims."
                            )

                    comp = round(0.30 * factual + 0.30 * pacing + 0.25 * payoff + 0.15 * flow, 1)
                    critique_text = (
                        " ".join(critique_points)
                        or "Adheres to research brief and editorial guidelines."
                    )

                    evaluations_list.append(
                        ScriptVariantEvaluationDraft(
                            variant_id=raw_id,
                            narrative_flow_score=flow,
                            factual_integration_score=factual,
                            pacing_score=pacing,
                            payoff_delivery_score=payoff,
                            composite_score=comp,
                            critique=critique_text,
                        )
                    )

                max_score = max(e.composite_score for e in evaluations_list)
                min_score = min(e.composite_score for e in evaluations_list)
                top_evals = [e for e in evaluations_list if e.composite_score == max_score]

                all_failed = all(e.factual_integration_score < 50.0 for e in evaluations_list)
                is_explicit_neither = "neither acceptable" in user_prompt.lower() or all_failed

                if is_explicit_neither:
                    return response_model(
                        evaluations=evaluations_list,
                        chosen_variant_id="neither",
                        selection_reason="Neither candidate option satisfies scientific fidelity constraints.",
                        is_tie=False,
                    )

                is_tie = len(top_evals) > 1 and max_score == min_score
                winner = top_evals[0]

                return response_model(
                    evaluations=evaluations_list,
                    chosen_variant_id=winner.variant_id,
                    selection_reason=(
                        f"Both options tied at composite {max_score}."
                        if is_tie
                        else f"{winner.variant_id} delivers the strongest emotional payoff and clearest explanation of physical mechanisms."
                    ),
                    is_tie=is_tie,
                )

            return response_model(
                evaluations=[
                    ScriptVariantEvaluationDraft(
                        variant_id="variant_1",
                        narrative_flow_score=93.0,
                        factual_integration_score=95.0,
                        pacing_score=92.0,
                        payoff_delivery_score=94.0,
                        composite_score=93.6,
                        critique="Exceptional explanation of physical mechanics while preserving technical qualifications.",
                    ),
                    ScriptVariantEvaluationDraft(
                        variant_id="variant_2",
                        narrative_flow_score=88.0,
                        factual_integration_score=90.0,
                        pacing_score=87.0,
                        payoff_delivery_score=88.0,
                        composite_score=88.4,
                        critique="Strong engineering focus on experimental measurement instrumentation.",
                    ),
                ],
                chosen_variant_id="variant_1",
                selection_reason="Variant 1 delivers the strongest emotional payoff and clearest explanation of physical mechanisms.",
                is_tie=False,
            )

        if issubclass(response_model, StoryboardDraft):
            if is_gliese:
                return response_model(
                    style_guide=VisualStyleGuideDraft(
                        subject_design="Scorched rocky exoplanet Gliese 486 b depicted with high scientific fidelity",
                        materials="Dark basalt, cracked obsidian crust, reflective atmospheric mist",
                        environment="Orbiting in extreme proximity to a crimson M-dwarf star",
                        lighting="Intense crimson directional key light with high contrast specular highlights",
                        color_language="Deep basalt black, fiery orange heat glows, and brilliant sapphire water vapor accents",
                        scale_cues="Cross-section comparison with Earth diameter for physical scale",
                    ),
                    scenes=[
                        SceneDraftItem(
                            scene_id=1,
                            spoken_phrase_trigger="This super-Earth is hotter than",
                            visual_role="establishing",
                            focus_point="center",
                            image_prompt="Cinematic extreme wide shot, scorched rocky super-Earth Gliese 486 b rim backlit by massive crimson red dwarf star, vertical 9:16, leaving lower third empty for captions, photorealistic sci-fi render, 8k.",
                            negative_prompt="text, labels, captions, blur, fake spacecraft, cartoon",
                            suggested_camera_motion="Slow forward camera dolly toward glowing planetary limb",
                            motif_ids=["gliese_486b_globe"],
                            claim_references=["claim_1", "claim_2"],
                            depiction_type="conceptual_visualization",
                            scientific_cautions=[
                                "Do not depict liquid surface oceans; temperature is 430C."
                            ],
                            is_reused=False,
                        ),
                        SceneDraftItem(
                            scene_id=2,
                            spoken_phrase_trigger="yet its sky is loaded with",
                            visual_role="detail",
                            focus_point="top",
                            image_prompt="Cinematic close-up of upper exoplanet atmosphere, shimmering supercritical water vapor bands backlit by solar flares, vertical 9:16, clean composition.",
                            suggested_camera_motion="Slow upward camera tilt following rising vapor currents",
                            motif_ids=["atmospheric_steam"],
                            claim_references=["claim_1"],
                            depiction_type="conceptual_visualization",
                            scientific_cautions=[
                                "Steam vapor must appear as high-temperature gas, not rain clouds."
                            ],
                            is_reused=False,
                        ),
                        SceneDraftItem(
                            scene_id=3,
                            spoken_phrase_trigger="Twenty-six light years away",
                            visual_role="scale_comparison",
                            focus_point="center",
                            image_prompt="Interstellar cosmic perspective, distant constellation with glowing orange beacon star circled by orbit trail, vertical 9:16, deep starfield.",
                            suggested_camera_motion="Rapid cosmic zoom-in toward the red dwarf system",
                            motif_ids=["interstellar_deep_space"],
                            claim_references=["claim_2"],
                            depiction_type="conceptual_visualization",
                            scientific_cautions=[
                                "Accurate stellar type M-dwarf with deep orange hue."
                            ],
                            is_reused=False,
                        ),
                        SceneDraftItem(
                            scene_id=4,
                            spoken_phrase_trigger="At that searing temperature liquid",
                            visual_role="action_mechanism",
                            focus_point="bottom",
                            image_prompt="Low angle ground-level perspective across cracked volcanic obsidian crust, heat mirages wavering over glowing fissures, vertical 9:16.",
                            suggested_camera_motion="Low tracking shot skimming fractured volcanic ground",
                            motif_ids=["scorched_crust"],
                            claim_references=["claim_2"],
                            depiction_type="conceptual_visualization",
                            scientific_cautions=[
                                "Surface is dry rock baking at 430 degrees Celsius."
                            ],
                            is_reused=False,
                        ),
                        SceneDraftItem(
                            scene_id=5,
                            spoken_phrase_trigger="yet Webb's spectrographs caught",
                            visual_role="action_mechanism",
                            focus_point="top",
                            image_prompt="Cinematic view of James Webb Space Telescope golden hexagonal mirror array, starlight reflecting into spectrograph sensor aperture, deep space background, vertical 9:16.",
                            suggested_camera_motion="Slow rotating orbital pass around secondary mirror strut",
                            motif_ids=["webb_telescope"],
                            claim_references=["claim_1"],
                            depiction_type="operational_hardware",
                            scientific_cautions=[
                                "Accurate Webb sunshield and gold mirror geometry."
                            ],
                            is_reused=False,
                        ),
                        SceneDraftItem(
                            scene_id=6,
                            spoken_phrase_trigger="The secret is atmospheric pressure",
                            visual_role="action_mechanism",
                            focus_point="center",
                            image_prompt="Tight crop and macro detail on James Webb golden hexagonal mirror array, starlight reflecting across mirror facets, vertical 9:16.",
                            suggested_camera_motion="Static reframe cropping into the central gold mirror segments",
                            motif_ids=["webb_telescope"],
                            claim_references=["claim_1"],
                            depiction_type="operational_hardware",
                            scientific_cautions=[
                                "Do not render fake equations or charts directly in image prompt."
                            ],
                            manual_overlay_notes="Overlay graphic: 1.4-micron water transmission dip diagram.",
                            is_reused=True,
                            reused_from_scene_id=5,
                        ),
                        SceneDraftItem(
                            scene_id=7,
                            spoken_phrase_trigger="trapping superheated steam within",
                            visual_role="cinematic_payoff",
                            focus_point="center",
                            image_prompt="Cinematic wide cross-section visual of massive super-Earth gravity holding dense convective steam atmosphere against ferocious stellar winds, vertical 9:16.",
                            suggested_camera_motion="Epic slow zoom-out revealing the complete atmospheric envelope",
                            motif_ids=["gliese_486b_globe", "atmospheric_steam"],
                            claim_references=["claim_1", "claim_2"],
                            depiction_type="conceptual_visualization",
                            scientific_cautions=[
                                "Gravity and magnetic pressure balance must feel scientifically grounded."
                            ],
                            is_reused=False,
                        ),
                        SceneDraftItem(
                            scene_id=8,
                            spoken_phrase_trigger="Unless host starspots contaminated",
                            visual_role="outro",
                            focus_point="center",
                            image_prompt="Cinematic parting view of the boiling exoplanet drifting past the dark rim of its host star's magnetic starspot, vertical 9:16, lingering awe.",
                            suggested_camera_motion="Slow seamless drift into cosmic shadow",
                            motif_ids=["gliese_486b_globe"],
                            claim_references=["claim_1"],
                            depiction_type="conceptual_visualization",
                            scientific_cautions=[
                                "Clearly visually convey the starspot as an alternative explanation."
                            ],
                            is_reused=False,
                        ),
                    ],
                )

            first_word = short_title.split()[0]
            narr_m = re.search(r'Script Narration[^\n]*:\s*\n"([^"]+)"', user_prompt)
            narration_text = narr_m.group(1).strip() if narr_m else ""
            first_sentence = narration_text.split(".")[0].strip() if narration_text else ""
            words_in_first = first_sentence.rstrip(".!?").split()
            if len(words_in_first) >= 7:
                s1_trigger = " ".join(words_in_first[:4])
                s2_trigger = " ".join(words_in_first[-4:])
            elif len(words_in_first) >= 4:
                s1_trigger = " ".join(words_in_first[:3])
                s2_trigger = " ".join(words_in_first[3:])
            else:
                s1_trigger = f"Breakthrough research on {first_word}"
                s2_trigger = "reveals an unexpected physical mechanism"

            return response_model(
                style_guide=VisualStyleGuideDraft(
                    subject_design=f"{short_title} depicted with sharp scientific detail and photorealistic physical rendering",
                    materials="High-contrast optical elements, laser emission paths, glowing plasma fields",
                    environment="High-tech orbital observatory laboratory against deep space background",
                    lighting="Harsh directional key light, high rim specular highlights on experimental apparatus",
                    color_language="Deep slate blue and amber with glowing ultraviolet energy accents",
                    scale_cues="Microscopic scale grids and human laboratory observer silhouettes for scale",
                ),
                scenes=[
                    SceneDraftItem(
                        scene_id=1,
                        spoken_phrase_trigger=s1_trigger,
                        visual_role="establishing",
                        focus_point="center",
                        image_prompt=f"Cinematic extreme wide shot, establishing visualization of {short_title}, vertical 9:16, clean composition for captions, photorealistic 8k render.",
                        negative_prompt="text, labels, captions, blur, cartoon",
                        suggested_camera_motion="Slow forward camera dolly toward central experiment",
                        motif_ids=["topic_establishing_motif"],
                        claim_references=["claim_1", "claim_2"],
                        depiction_type="conceptual_visualization",
                        scientific_cautions=["Do not depict unverified exaggerated claims."],
                        is_reused=False,
                    ),
                    SceneDraftItem(
                        scene_id=2,
                        spoken_phrase_trigger=s2_trigger,
                        visual_role="detail",
                        focus_point="top",
                        image_prompt=f"Cinematic close-up of internal physical reaction for {short_title}, vertical 9:16, clean composition.",
                        negative_prompt="text, labels, captions, blur",
                        suggested_camera_motion="Slow tilt upward across high-precision detector array",
                        motif_ids=["topic_detail_motif"],
                        claim_references=["claim_1"],
                        depiction_type="conceptual_visualization",
                        scientific_cautions=[],
                        is_reused=False,
                    ),
                    SceneDraftItem(
                        scene_id=3,
                        spoken_phrase_trigger="Across deep space, astronomers studying",
                        visual_role="scale_comparison",
                        focus_point="center",
                        image_prompt=f"Interstellar perspective showing cosmic origin of {short_title}, vertical 9:16.",
                        suggested_camera_motion="Rapid cosmic zoom-in toward the system",
                        motif_ids=["topic_deep_space_motif"],
                        claim_references=["claim_2"],
                        depiction_type="conceptual_visualization",
                        scientific_cautions=[],
                        is_reused=False,
                    ),
                    SceneDraftItem(
                        scene_id=4,
                        spoken_phrase_trigger="operating under extreme laboratory conditions",
                        visual_role="process",
                        focus_point="center",
                        image_prompt=f"Cinematic medium shot of research instrumentation tracking {short_title}, vertical 9:16, high contrast.",
                        negative_prompt="text, labels, captions, blur",
                        suggested_camera_motion="Static lock-off shot with active particle flow",
                        motif_ids=["topic_process_motif"],
                        claim_references=["claim_2"],
                        depiction_type="conceptual_visualization",
                        scientific_cautions=[],
                        is_reused=False,
                    ),
                    SceneDraftItem(
                        scene_id=5,
                        spoken_phrase_trigger="Under standard physical assumptions volatile",
                        visual_role="action_mechanism",
                        focus_point="center",
                        image_prompt=f"Cinematic macro detail of thermal phase changes in {short_title}, vertical 9:16.",
                        suggested_camera_motion="Slow tracking shot skimming reaction chamber",
                        motif_ids=["topic_thermal_motif"],
                        claim_references=["claim_1"],
                        depiction_type="conceptual_visualization",
                        scientific_cautions=[],
                        is_reused=False,
                    ),
                    SceneDraftItem(
                        scene_id=6,
                        spoken_phrase_trigger="yet detailed measurements isolate unexpected",
                        visual_role="action_mechanism",
                        focus_point="center",
                        image_prompt=f"Cinematic macro detail of instrumentation recording data on {short_title}, vertical 9:16.",
                        suggested_camera_motion="Static reframe skimming across measurement array",
                        motif_ids=["topic_measurement_motif"],
                        claim_references=["claim_1"],
                        depiction_type="operational_hardware",
                        scientific_cautions=[],
                        is_reused=False,
                    ),
                    SceneDraftItem(
                        scene_id=7,
                        spoken_phrase_trigger="The underlying physical mechanism relies",
                        visual_role="payoff",
                        focus_point="center",
                        image_prompt=f"Cinematic hero shot demonstrating key breakthrough mechanism of {short_title}, vertical 9:16, dramatic lighting.",
                        negative_prompt="text, labels, captions, blur",
                        suggested_camera_motion="Dynamic slow orbital camera arc around central core",
                        motif_ids=["topic_payoff_motif"],
                        claim_references=["claim_1"],
                        depiction_type="conceptual_visualization",
                        scientific_cautions=[],
                        is_reused=False,
                    ),
                    SceneDraftItem(
                        scene_id=8,
                        spoken_phrase_trigger="Unless unresolved stellar activity contaminated",
                        visual_role="outro",
                        focus_point="center",
                        image_prompt=f"Cinematic parting view of {short_title} experiment drifting into deep space shadow, vertical 9:16, lingering awe.",
                        suggested_camera_motion="Slow seamless drift into cosmic shadow",
                        motif_ids=["topic_outro_motif"],
                        claim_references=["claim_1"],
                        depiction_type="conceptual_visualization",
                        scientific_cautions=[],
                        is_reused=False,
                    ),
                ],
            )

        if issubclass(response_model, ScriptClaimAuditDraft):
            prompt_lower = user_prompt.lower()
            is_mismatch = ("gliese" in prompt_lower or "exoplanet" in prompt_lower) and (
                "graphene" in prompt_lower
                or "capacitor" in prompt_lower
                or "battery" in prompt_lower
            )
            if is_mismatch:
                return response_model(
                    unsupported_claims_detected=True,
                    dropped_uncertainty=True,
                    distorted_numbers_or_units=False,
                    unfulfilled_payoff=True,
                    passed=False,
                    audit_findings=[
                        "Critical domain mismatch: Script narration discusses exoplanetary science, but cited research claims pertain entirely to graphene supercapacitors.",
                        "Novel scientific assertions unsupported by research evidence were detected across script beats.",
                    ],
                    audit_notes="Synthetic fixture: Detected severe factual mismatch between candidate research packet and script narration.",
                )

            return response_model(
                unsupported_claims_detected=False,
                dropped_uncertainty=False,
                distorted_numbers_or_units=False,
                unfulfilled_payoff=False,
                passed=True,
                audit_findings=[],
                audit_notes="Synthetic fixture: Script narration is completely grounded in verified spectroscopy claims, preserves the starspot caveat, and maintains accurate physical temperature (430C) and distance (26 light-years).",
            )

        if issubclass(response_model, QualityAuditDraft):
            prompt_lower = user_prompt.lower()

            overclaim_detected = any(
                p in prompt_lower
                for p in (
                    "rewrites all of physics",
                    "breaks all known physics",
                    "impossible object",
                    "alien oceans exist",
                    "proves alien life",
                    "confirming life has evolved",
                    "simulation proves",
                    "10,000 times hotter",
                    "rewrites",
                    "alien vegetation",
                    "confirmed alien",
                )
            )
            jargon_detected = any(
                p in prompt_lower
                for p in (
                    "metallicity index",
                    "bolometric transit depth",
                    "stellar plage contamination",
                )
            )
            generic_payoff_detected = any(
                p in prompt_lower
                for p in (
                    "changes everything we know",
                    "unlocks cosmic secrets",
                    "new era of discovery",
                )
            )
            misleading_scene_detected = any(
                p in prompt_lower
                for p in (
                    "lush green alien oceans",
                    "twin moons",
                    "blue skies and twin moons",
                )
            )
            unsupported_hook_detected = any(
                p in prompt_lower
                for p in (
                    "10,000 times hotter",
                    "scientists are terrified",
                )
            )

            hook_score = 50.0 if unsupported_hook_detected else 94.0
            hook_exp = (
                "Opening hook relies on unverified hyperbole or cliché tropes."
                if unsupported_hook_detected
                else "Immediate, visceral contrast in simple global English."
            )

            mech_score = 48.0 if jargon_detected else 92.0
            mech_exp = (
                "Mechanism obscured by dense unexplained academic jargon."
                if jargon_detected
                else "Clean explanation of atmospheric pressure and volatile retention."
            )

            readability_score = 52.0 if jargon_detected else 95.0
            readability_exp = (
                "Spoken phrasing inaccessible to global English learners without explanation."
                if jargon_detected
                else "Short spoken sentences accessible to worldwide audience."
            )

            payoff_score = 55.0 if generic_payoff_detected else 91.0
            payoff_exp = (
                "Payoff is generic and vague, failing to resolve the core scientific question."
                if generic_payoff_detected
                else "Delivers on the promised explanation without overclaiming."
            )

            vis_score = 42.0 if misleading_scene_detected else 90.0
            vis_exp = (
                "Visual prompt depicts physically impossible or ungrounded environment."
                if misleading_scene_detected
                else "Concrete scenes with clear focal points for vertical 9:16 viewing."
            )

            sci_score = 35.0 if overclaim_detected else 94.0
            sci_exp = (
                "Violates scientific fidelity by presenting sensationalized overclaims without required caveats."
                if overclaim_detected
                else "Strictly respects starspot uncertainty and accurate exoplanet parameters."
            )

            criterion_scores = [
                QualityCriterionDraft(
                    criterion_name="hook_clarity",
                    score=hook_score,
                    explanation=hook_exp,
                ),
                QualityCriterionDraft(
                    criterion_name="curiosity",
                    score=65.0 if generic_payoff_detected else 95.0,
                    explanation="Powerful gap between scorching temperature and water vapor presence.",
                ),
                QualityCriterionDraft(
                    criterion_name="mechanism_clarity",
                    score=mech_score,
                    explanation=mech_exp,
                ),
                QualityCriterionDraft(
                    criterion_name="narrative_progression",
                    score=65.0 if overclaim_detected else 93.0,
                    explanation="Seamless 5-beat progression from hook to satisfying resolution.",
                ),
                QualityCriterionDraft(
                    criterion_name="payoff",
                    score=payoff_score,
                    explanation=payoff_exp,
                ),
                QualityCriterionDraft(
                    criterion_name="global_english_readability",
                    score=readability_score,
                    explanation=readability_exp,
                ),
                QualityCriterionDraft(
                    criterion_name="visual_feasibility",
                    score=vis_score,
                    explanation=vis_exp,
                ),
                QualityCriterionDraft(
                    criterion_name="originality",
                    score=58.0 if (overclaim_detected or generic_payoff_detected) else 89.0,
                    explanation="Fresh angle avoiding generic science video tropes.",
                ),
                QualityCriterionDraft(
                    criterion_name="scientific_fidelity",
                    score=sci_score,
                    explanation=sci_exp,
                ),
            ]

            overall_score = round(sum(c.score for c in criterion_scores) / len(criterion_scores), 1)
            passed = overall_score >= 80.0 and all(c.score >= 50.0 for c in criterion_scores)

            return response_model(
                overall_score=overall_score,
                criterion_scores=criterion_scores,
                passed=passed,
                summary=(
                    "Exemplary Shorts ideation package with strong curiosity, tight pacing, and strict scientific accuracy."
                    if passed
                    else "Package fails quality criteria due to scientific inaccuracies or editorial weaknesses."
                ),
                recommendations=[
                    "Ensure caption styling highlights power words in the opening 3 seconds."
                    if passed
                    else "Resolve highlighted weaknesses before proceeding to production."
                ],
            )

        if schema_name == "TargetedRevisionDraft" or issubclass(
            response_model, TargetedRevisionDraft
        ):
            prompt_lower = user_prompt.lower()
            import re

            elem_m = re.search(r"Target Element ID:\s*([a-zA-Z0-9_]+)", user_prompt)
            target_elem = elem_m.group(1).strip() if elem_m else "beat_1"

            # Check test simulation flags
            if "simulate_worsening_revision" in prompt_lower:
                return response_model(
                    target_element_id=target_elem,
                    revised_text="This alien super-Earth breaks all laws of physics and universe chemistry with impossible magic clouds.",
                    explanation="Simulated worsening revision introducing unsupported physics violation.",
                    change_to_finding_map={"finding_1": "Introduced new fatal overclaim"},
                    revised_claim_references=["claim_unsupported_magic_999"],
                    preserved_elements_intact=True,
                )

            if "simulate_no_progress" in prompt_lower:
                return response_model(
                    target_element_id=target_elem,
                    revised_text="Twenty-six light years away, Gliese 486 b bakes under an intense red dwarf star at four hundred thirty degrees.",
                    explanation="Simulated no-progress revision with identical ungrounded assertions.",
                    change_to_finding_map={"finding_1": "Unchanged text without progress"},
                    revised_claim_references=["claim_unsupported_999"],
                    preserved_elements_intact=True,
                )

            # Target-specific compliant repairs
            if "target artifact: scene" in prompt_lower or target_elem.startswith("scene"):
                return response_model(
                    target_element_id=target_elem,
                    revised_text="Clean technical diagram illustrating structured illumination optical paths, primary mirror passively gathering incoming photons, vertical 9:16 composition.",
                    explanation="Corrected optical physics to passive photon gathering and technical diagram line art.",
                    change_to_finding_map={"finding_1": "Repaired optical physics direction"},
                    revised_claim_references=["claim_1"],
                    preserved_elements_intact=True,
                )
            elif "target artifact: hook" in prompt_lower or target_elem in (
                "hook",
                "hook_1",
                "beat_1",
            ):
                return response_model(
                    target_element_id=target_elem,
                    revised_text="This scorched super-Earth is hot enough to melt lead, yet telescopes just spotted steam in its sky.",
                    explanation="Revised opening hook to eliminate hype and ground in verified lead-melting temperature.",
                    change_to_finding_map={
                        "finding_1": "Eliminated hype and grounded in verified scale"
                    },
                    revised_claim_references=["claim_1"],
                    preserved_elements_intact=True,
                )
            else:
                # Script beat revision
                if "beat_2" in target_elem:
                    revised_beat_text = "Twenty-six light-years away, Gliese 486 b orbits a red dwarf star at four hundred thirty degrees Celsius."
                elif "beat_3" in target_elem:
                    revised_beat_text = "When the planet crossed its host star, Webb detected the chemical fingerprint of water vapor."
                elif "beat_4" in target_elem:
                    revised_beat_text = "The secret is atmospheric pressure and volatile chemistry, trapping steam within a heavy scorched atmosphere."
                else:
                    revised_beat_text = "Astronomers caution that stellar starspots could mimic the water signal, which future observations will resolve."

                return response_model(
                    target_element_id=target_elem,
                    revised_text=revised_beat_text,
                    explanation=f"Updated narration for {target_elem} to ground assertions in verified research claims.",
                    change_to_finding_map={"finding_1": "Grounded in verified claim_1"},
                    revised_claim_references=["claim_1"],
                    preserved_elements_intact=True,
                )

        if issubclass(response_model, CoordinatorProposal):
            prompt_lower = user_prompt.lower()
            if (
                "unsupported claims count: 1" in prompt_lower
                or "unsupported_claims" in prompt_lower
            ):
                return response_model(
                    action_type=CoordinatorActionType.TARGETED_REVISION,
                    target_artifact_type="script",
                    relevant_finding_ids=["claim_1"],
                    focused_instruction="Align narration with verified research claim.",
                    rationale="Fixture revision proposal to fix unsupported claim.",
                )

            # Extract permissible section
            if "PERMISSIBLE NEXT ACTIONS" in user_prompt:
                perm_section = user_prompt.split("PERMISSIBLE NEXT ACTIONS")[1]
                import re

                m = re.search(r"\d+\.\s*([A-Z_]+)\s*(?:\(target:\s*([a-z_]+)\))?", perm_section)
                if m:
                    action_type_str = m.group(1).strip()
                    target_str = m.group(2).strip() if m.group(2) else "candidate"
                    try:
                        act_enum = CoordinatorActionType(action_type_str)
                        return response_model(
                            action_type=act_enum,
                            target_artifact_type=target_str,
                            rationale=f"Fixture coordinator proposal selecting permissible action {action_type_str}.",
                        )
                    except ValueError:
                        pass

            return response_model(
                action_type=CoordinatorActionType.RECOMMEND_COMPLETION,
                target_artifact_type="candidate",
                rationale="Fixture coordinator proposal recommendation for completion.",
            )

        if issubclass(response_model, CoordinatorAction):
            prompt_lower = user_prompt.lower()
            if (
                "unsupported claims count: 1" in prompt_lower
                or "unsupported_claims" in prompt_lower
            ):
                return response_model(
                    action_type=CoordinatorActionType.TARGETED_REVISION,
                    target_artifact_type="script",
                    target_artifact_versions={
                        "research_v": 1,
                        "hook_v": 1,
                        "script_v": 1,
                        "storyboard_v": 1,
                        "review_v": 1,
                    },
                    relevant_finding_ids=["claim_1"],
                    focused_instruction="Align narration with verified research claim.",
                    rationale="Fixture revision action to fix unsupported claim.",
                )

            curr_versions = {}
            if "Current Artifact Versions:" in user_prompt:
                try:
                    v_text = user_prompt.split("Current Artifact Versions:")[1].split(
                        "Revision Counters:"
                    )[0]
                    curr_versions = json.loads(v_text.strip())
                except Exception:
                    curr_versions = {}

            # Extract permissible section
            if "PERMISSIBLE NEXT ACTIONS" in user_prompt:
                perm_section = user_prompt.split("PERMISSIBLE NEXT ACTIONS")[1]
                m = re.search(r"\d+\.\s*([A-Z_]+)\s*(?:\(target:\s*([a-z_]+)\))?", perm_section)
                if m:
                    action_type_str = m.group(1).strip()
                    target_str = m.group(2).strip() if m.group(2) else "candidate"
                    try:
                        act_enum = CoordinatorActionType(action_type_str)
                        return response_model(
                            action_type=act_enum,
                            target_artifact_type=target_str,
                            target_artifact_versions=curr_versions,
                            rationale=f"Fixture coordinator action selecting permissible action {action_type_str}.",
                        )
                    except ValueError:
                        pass

            return response_model(
                action_type=CoordinatorActionType.RECOMMEND_COMPLETION,
                target_artifact_type="candidate",
                target_artifact_versions=curr_versions,
                rationale="Fixture coordinator action recommendation for completion.",
            )

        try:
            return response_model.model_validate({})
        except Exception:
            raise NotImplementedError(
                f"No synthetic default fixture configured for schema '{schema_name}'. Provide custom_fixtures."
            ) from None

    def get_usage_records(self, run_id: str | None = None) -> list[UsageRecord]:
        """Return usage records filtered by run_id (or all if run_id is None)."""
        if run_id is None:
            return list(self.usage_records)
        return [r for r in self.usage_records if r.run_id in (None, run_id)]
