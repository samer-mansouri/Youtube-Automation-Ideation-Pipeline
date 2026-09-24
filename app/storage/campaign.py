"""Live-verification campaign ledger service for persistent cross-process usage tracking."""

from __future__ import annotations

import json
import logging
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

    def __init__(self, session: Session) -> None:
        self.session = session

    def get_or_create_campaign(
        self,
        campaign_id: str,
        limits: dict[str, int] | None = None,
    ) -> CampaignLedgerModel:
        """Get an existing campaign ledger or create a new one with immutable limits."""
        stmt = select(CampaignLedgerModel).where(CampaignLedgerModel.campaign_id == campaign_id)
        existing = self.session.scalars(stmt).first()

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
        self.session.add(model)
        self.session.commit()
        return model

    def register_run(
        self,
        campaign_id: str,
        run_id: str,
        batch_id: str | None = None,
    ) -> None:
        """Register a participating pipeline run or batch ID with the campaign."""
        campaign = self.get_or_create_campaign(campaign_id)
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
            self.session.commit()

    def reserve(
        self,
        campaign_id: str,
        provider: str,
        amount: int = 1,
    ) -> None:
        """Reserve usage against campaign limits prior to dispatch."""
        campaign = self.get_or_create_campaign(campaign_id)
        limits = json.loads(campaign.immutable_limits_json)
        consumed = json.loads(campaign.consumed_usage_json)
        reserved = json.loads(campaign.reserved_usage_json)

        current_consumed = consumed.get(provider, 0)
        current_reserved = reserved.get(provider, 0)
        total_projected = current_consumed + current_reserved + amount

        limit_key = f"max_{provider}_calls" if not provider.endswith("units") else f"max_{provider}"
        if limit_key in limits and total_projected > limits[limit_key]:
            raise CampaignLimitExceededError(
                f"Campaign '{campaign_id}' limit exceeded for provider '{provider}': "
                f"projected {total_projected} exceeds ceiling of {limits[limit_key]}."
            )

        reserved[provider] = current_reserved + amount
        campaign.reserved_usage_json = json.dumps(reserved)
        campaign.updated_at = datetime.now(UTC)
        self.session.commit()

    def confirm(
        self,
        campaign_id: str,
        provider: str,
        amount: int = 1,
    ) -> None:
        """Confirm reserved usage upon successful request execution."""
        campaign = self.get_or_create_campaign(campaign_id)
        consumed = json.loads(campaign.consumed_usage_json)
        reserved = json.loads(campaign.reserved_usage_json)

        reserved[provider] = max(0, reserved.get(provider, 0) - amount)
        consumed[provider] = consumed.get(provider, 0) + amount

        campaign.reserved_usage_json = json.dumps(reserved)
        campaign.consumed_usage_json = json.dumps(consumed)
        campaign.updated_at = datetime.now(UTC)
        self.session.commit()

    def mark_outcome_unknown(
        self,
        campaign_id: str,
        provider: str,
        amount: int = 1,
    ) -> None:
        """Mark reserved usage as OUTCOME_UNKNOWN (retaining reservation as consumed)."""
        campaign = self.get_or_create_campaign(campaign_id)
        consumed = json.loads(campaign.consumed_usage_json)
        reserved = json.loads(campaign.reserved_usage_json)

        reserved[provider] = max(0, reserved.get(provider, 0) - amount)
        consumed[provider] = consumed.get(provider, 0) + amount

        campaign.reserved_usage_json = json.dumps(reserved)
        campaign.consumed_usage_json = json.dumps(consumed)
        campaign.updated_at = datetime.now(UTC)
        self.session.commit()

    def get_summary(self, campaign_id: str) -> dict[str, Any]:
        """Return campaign usage and limit summary."""
        campaign = self.get_or_create_campaign(campaign_id)
        return {
            "campaign_id": campaign.campaign_id,
            "limits": json.loads(campaign.immutable_limits_json),
            "consumed": json.loads(campaign.consumed_usage_json),
            "reserved": json.loads(campaign.reserved_usage_json),
            "participating_runs": json.loads(campaign.participating_run_ids_json),
            "participating_batches": json.loads(campaign.participating_batch_ids_json),
            "status": campaign.status,
        }
