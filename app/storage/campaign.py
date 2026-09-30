"""Live-verification campaign ledger service for persistent cross-process usage tracking."""

from __future__ import annotations

import json
import logging
from collections.abc import Generator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.storage.models import CampaignLedgerModel

logger = logging.getLogger(__name__)


class CampaignLimitExceededError(ValueError):
    """Raised when a campaign-level budget limit is reached."""

    pass


class CampaignLedgerService:
    """Manages persistent live-verification campaign records across CLI processes."""

    def __init__(self, session_or_db: Session | Any) -> None:
        if hasattr(session_or_db, "session") and callable(session_or_db.session):
            self._db_manager = session_or_db
            self._session = None
        else:
            self._db_manager = None
            self._session = session_or_db

    @property
    def session(self) -> Session:
        """Direct session reference for backwards compatibility with test fixtures."""
        if self._session is not None:
            return self._session
        raise RuntimeError(
            "Direct .session property accessed on a DatabaseManager-backed CampaignLedgerService; "
            "use session-scoped operations."
        )

    @contextmanager
    def _get_session(self) -> Generator[Session, None, None]:
        if self._db_manager is not None:
            with self._db_manager.session() as sess:
                yield sess
        else:
            yield self._session

    def _create_campaign_in_session(
        self,
        session: Session,
        campaign_id: str,
        limits: dict[str, int] | None = None,
    ) -> CampaignLedgerModel:
        now = datetime.now(UTC)
        limits_dict = limits or {}
        model = CampaignLedgerModel(
            campaign_id=campaign_id,
            immutable_limits_json=json.dumps(limits_dict),
            participating_batch_ids_json=json.dumps([]),
            participating_run_ids_json=json.dumps([]),
            consumed_usage_json=json.dumps({}),
            reserved_usage_json=json.dumps({}),
            status="active",
            created_at=now,
            updated_at=now,
        )
        session.add(model)
        session.commit()
        return model

    def get_or_create_campaign(
        self,
        campaign_id: str,
        limits: dict[str, int] | None = None,
    ) -> CampaignLedgerModel:
        """Get an existing campaign ledger or create a new one with immutable limits."""
        with self._get_session() as session:
            stmt = select(CampaignLedgerModel).where(CampaignLedgerModel.campaign_id == campaign_id)
            existing = session.scalars(stmt).first()

            if existing:
                if limits:
                    stored_limits = json.loads(existing.immutable_limits_json)
                    for k, v in limits.items():
                        if k in stored_limits and stored_limits[k] != v:
                            raise ValueError(
                                f"FAILED_CONFIGURATION: Cannot alter immutable campaign limit '{k}' "
                                f"from {stored_limits[k]} to {v} for campaign '{campaign_id}'."
                            )
                return existing

            return self._create_campaign_in_session(session, campaign_id, limits)

    def register_run(
        self,
        campaign_id: str,
        run_id: str,
        batch_id: str | None = None,
    ) -> None:
        """Register a participating pipeline run or batch ID with the campaign."""
        with self._get_session() as session:
            stmt = select(CampaignLedgerModel).where(CampaignLedgerModel.campaign_id == campaign_id)
            campaign = session.scalars(stmt).first()
            if not campaign:
                campaign = self._create_campaign_in_session(session, campaign_id, None)

            runs = json.loads(campaign.participating_run_ids_json)
            batches = json.loads(campaign.participating_batch_ids_json)

            updated = False
            if run_id not in runs:
                runs.append(run_id)
                updated = True
            if batch_id and batch_id not in batches:
                batches.append(batch_id)
                updated = True

            if updated:
                campaign.participating_run_ids_json = json.dumps(runs)
                campaign.participating_batch_ids_json = json.dumps(batches)
                campaign.updated_at = datetime.now(UTC)
                session.commit()

    def reserve(
        self,
        campaign_id: str,
        provider: str,
        amount: int = 1,
    ) -> None:
        """Reserve usage against campaign limits prior to dispatch."""
        with self._get_session() as session:
            stmt = select(CampaignLedgerModel).where(CampaignLedgerModel.campaign_id == campaign_id)
            campaign = session.scalars(stmt).first()
            if not campaign:
                campaign = self._create_campaign_in_session(session, campaign_id, None)

            limits = json.loads(campaign.immutable_limits_json)
            consumed = json.loads(campaign.consumed_usage_json)
            reserved = json.loads(campaign.reserved_usage_json)

            current_consumed = consumed.get(provider, 0)
            current_reserved = reserved.get(provider, 0)
            total_projected = current_consumed + current_reserved + amount

            # Match possible limit keys: max_{provider}_calls, max_{provider}_units, max_{provider}_credits, max_{provider}_searches, max_{provider}
            limit_key = None
            for candidate_key in (
                f"max_{provider}_calls",
                f"max_{provider}_units",
                f"max_{provider}_credits",
                f"max_{provider}_searches",
                f"max_{provider}",
                provider,
            ):
                if candidate_key in limits:
                    limit_key = candidate_key
                    break

            if limit_key and total_projected > limits[limit_key]:
                raise CampaignLimitExceededError(
                    f"Campaign '{campaign_id}' limit exceeded for provider '{provider}': "
                    f"projected {total_projected} exceeds ceiling of {limits[limit_key]}."
                )

            reserved[provider] = current_reserved + amount
            campaign.reserved_usage_json = json.dumps(reserved)
            campaign.updated_at = datetime.now(UTC)
            session.commit()

    def confirm(
        self,
        campaign_id: str,
        provider: str,
        amount: int = 1,
    ) -> None:
        """Confirm reserved usage upon successful request execution."""
        with self._get_session() as session:
            stmt = select(CampaignLedgerModel).where(CampaignLedgerModel.campaign_id == campaign_id)
            campaign = session.scalars(stmt).first()
            if not campaign:
                campaign = self._create_campaign_in_session(session, campaign_id, None)

            consumed = json.loads(campaign.consumed_usage_json)
            reserved = json.loads(campaign.reserved_usage_json)

            reserved[provider] = max(0, reserved.get(provider, 0) - amount)
            consumed[provider] = consumed.get(provider, 0) + amount

            campaign.reserved_usage_json = json.dumps(reserved)
            campaign.consumed_usage_json = json.dumps(consumed)
            campaign.updated_at = datetime.now(UTC)
            session.commit()

    def release(
        self,
        campaign_id: str,
        provider: str,
        amount: int = 1,
    ) -> None:
        """Release reservation if request was aborted before physical dispatch."""
        with self._get_session() as session:
            stmt = select(CampaignLedgerModel).where(CampaignLedgerModel.campaign_id == campaign_id)
            campaign = session.scalars(stmt).first()
            if not campaign:
                campaign = self._create_campaign_in_session(session, campaign_id, None)

            reserved = json.loads(campaign.reserved_usage_json)
            reserved[provider] = max(0, reserved.get(provider, 0) - amount)
            campaign.reserved_usage_json = json.dumps(reserved)
            campaign.updated_at = datetime.now(UTC)
            session.commit()

    def mark_outcome_unknown(
        self,
        campaign_id: str,
        provider: str,
        amount: int = 1,
    ) -> None:
        """Mark reserved usage as OUTCOME_UNKNOWN (retaining reservation as consumed)."""
        with self._get_session() as session:
            stmt = select(CampaignLedgerModel).where(CampaignLedgerModel.campaign_id == campaign_id)
            campaign = session.scalars(stmt).first()
            if not campaign:
                campaign = self._create_campaign_in_session(session, campaign_id, None)

            consumed = json.loads(campaign.consumed_usage_json)
            reserved = json.loads(campaign.reserved_usage_json)

            reserved[provider] = max(0, reserved.get(provider, 0) - amount)
            consumed[provider] = consumed.get(provider, 0) + amount

            campaign.reserved_usage_json = json.dumps(reserved)
            campaign.consumed_usage_json = json.dumps(consumed)
            campaign.updated_at = datetime.now(UTC)
            session.commit()

    def get_summary(self, campaign_id: str) -> dict[str, Any]:
        """Return campaign usage and limit summary with remaining headroom."""
        with self._get_session() as session:
            stmt = select(CampaignLedgerModel).where(CampaignLedgerModel.campaign_id == campaign_id)
            campaign = session.scalars(stmt).first()
            if not campaign:
                campaign = self._create_campaign_in_session(session, campaign_id, None)

            limits = json.loads(campaign.immutable_limits_json)
            consumed = json.loads(campaign.consumed_usage_json)
            reserved = json.loads(campaign.reserved_usage_json)

            headroom: dict[str, int] = {}
            for k, lim in limits.items():
                prov = (
                    k.removeprefix("max_")
                    .removesuffix("_calls")
                    .removesuffix("_units")
                    .removesuffix("_credits")
                    .removesuffix("_searches")
                )
                c = consumed.get(prov, 0)
                r = reserved.get(prov, 0)
                headroom[k] = max(0, lim - (c + r))

            return {
                "campaign_id": campaign.campaign_id,
                "limits": limits,
                "consumed": consumed,
                "reserved": reserved,
                "headroom": headroom,
                "participating_runs": json.loads(campaign.participating_run_ids_json),
                "participating_batches": json.loads(campaign.participating_batch_ids_json),
                "status": campaign.status,
                "created_at": campaign.created_at.isoformat() if campaign.created_at else None,
                "updated_at": campaign.updated_at.isoformat() if campaign.updated_at else None,
            }
