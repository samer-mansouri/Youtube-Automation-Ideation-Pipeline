"""Provider response caching with strict identity isolation, secret scrubbing, and clock injection."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import delete
from sqlalchemy.orm import Session

from app.redaction import redact_text
from app.storage.models import ProviderCacheModel


def _default_clock() -> datetime:
    return datetime.now(UTC)


class CacheService:
    """Manages external response caching with TTL, clock injection, and cryptographic cache keys."""

    def __init__(
        self,
        session: Session,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.session = session
        self._clock = clock or _default_clock

    @property
    def clock(self) -> Callable[[], datetime]:
        return self._clock

    def current_time(self) -> datetime:
        now = self._clock()
        if now.tzinfo is None:
            return now.replace(tzinfo=UTC)
        return now

    @staticmethod
    def generate_llm_cache_key(
        model: str,
        task_role: str,
        prompt_version: str,
        schema_version: str,
        input_payload: str | dict[str, Any],
    ) -> tuple[str, str, dict[str, Any]]:
        """Generate a collision-free LLM cache identity and key.

        Separates cache identity by model, task role, prompt version, schema version,
        and redacted input hash.
        """
        if isinstance(input_payload, dict):
            serialized_payload = json.dumps(input_payload, sort_keys=True)
        else:
            serialized_payload = str(input_payload)

        # Ensure no raw secrets can contribute directly to cache identity
        redacted_payload = redact_text(serialized_payload)
        input_hash = hashlib.sha256(redacted_payload.encode("utf-8")).hexdigest()

        identity: dict[str, Any] = {
            "provider": "openai",
            "model": model.strip(),
            "task_role": task_role.strip(),
            "prompt_version": prompt_version.strip(),
            "schema_version": schema_version.strip(),
            "input_hash": input_hash,
        }

        identity_serialized = json.dumps(identity, sort_keys=True)
        key_digest = hashlib.sha256(identity_serialized.encode("utf-8")).hexdigest()
        cache_key = f"llm_{task_role.strip()}_{key_digest[:32]}"

        return cache_key, input_hash, identity

    @staticmethod
    def generate_search_cache_key(
        provider: str,
        query: str,
        search_params: dict[str, Any] | None = None,
    ) -> tuple[str, str, dict[str, Any]]:
        """Generate a search provider cache key and query hash."""
        prov_clean = provider.strip().lower()
        query_clean = query.strip()
        redacted_query = redact_text(query_clean)
        query_hash = hashlib.sha256(redacted_query.encode("utf-8")).hexdigest()

        # Sanitize parameters (exclude potential auth tokens)
        sanitized_params: dict[str, Any] = {}
        if search_params:
            for k, v in sorted(search_params.items()):
                if any(sec in k.lower() for sec in ("key", "token", "auth", "secret", "password")):
                    continue
                sanitized_params[k] = v

        identity: dict[str, Any] = {
            "provider": prov_clean,
            "query_hash": query_hash,
            "params": sanitized_params,
        }

        identity_serialized = json.dumps(identity, sort_keys=True)
        key_digest = hashlib.sha256(identity_serialized.encode("utf-8")).hexdigest()
        cache_key = f"{prov_clean}_{key_digest[:32]}"

        return cache_key, query_hash, identity

    def get(self, cache_key: str) -> Any | None:
        """Retrieve cached response data if present and not expired."""
        record = self.session.get(ProviderCacheModel, cache_key)
        if not record:
            return None

        now = self.current_time()
        record_expires_at = record.expires_at
        if record_expires_at.tzinfo is None:
            record_expires_at = record_expires_at.replace(tzinfo=UTC)

        if record_expires_at <= now:
            # Expired: lazy deletion
            self.session.delete(record)
            self.session.flush()
            return None

        return json.loads(record.response_data_json)

    def set(
        self,
        cache_key: str,
        provider: str,
        query_hash: str,
        cache_identity: dict[str, Any],
        response_data: Any,
        ttl_seconds: int,
    ) -> ProviderCacheModel:
        """Store or update a cached provider response with TTL expiration."""
        now = self.current_time()
        expires_at = now + timedelta(seconds=max(1, ttl_seconds))

        existing = self.session.get(ProviderCacheModel, cache_key)
        response_json = json.dumps(response_data)
        identity_json = json.dumps(cache_identity, sort_keys=True)

        if existing:
            existing.response_data_json = response_json
            existing.cache_identity_json = identity_json
            existing.fetched_at = now
            existing.expires_at = expires_at
            self.session.flush()
            return existing

        record = ProviderCacheModel(
            cache_key=cache_key,
            provider=provider,
            query_hash=query_hash,
            cache_identity_json=identity_json,
            response_data_json=response_json,
            fetched_at=now,
            expires_at=expires_at,
        )
        self.session.add(record)
        self.session.flush()
        return record

    def invalidate(self, cache_key: str) -> bool:
        """Explicitly invalidate a cache key."""
        record = self.session.get(ProviderCacheModel, cache_key)
        if record:
            self.session.delete(record)
            self.session.flush()
            return True
        return False

    def purge_expired(self) -> int:
        """Purge all expired cache entries based on current clock."""
        now = self.current_time()
        stmt = delete(ProviderCacheModel).where(ProviderCacheModel.expires_at <= now)
        res = self.session.execute(stmt)
        self.session.flush()
        return int(res.rowcount)
