"""SQLAlchemy 2 Declarative ORM models for SQLite persistence."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    TypeDecorator,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class TZDateTime(TypeDecorator):
    """DateTime type that guarantees timezone-aware UTC datetime instances on read."""

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is not None:
            if value.tzinfo is None:
                value = value.replace(tzinfo=UTC)
            else:
                value = value.astimezone(UTC)
        return value

    def process_result_value(self, value, dialect):
        if value is not None and value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value


class Base(DeclarativeBase):
    """Base class for all SQLAlchemy 2 declarative models."""

    pass


class SchemaVersionModel(Base):
    """Tracks applied schema migrations to prevent silent database corruption."""

    __tablename__ = "schema_migrations"

    version: Mapped[str] = mapped_column(String(32), primary_key=True)
    applied_at: Mapped[datetime] = mapped_column(TZDateTime)


class CandidateModel(Base):
    """Persisted candidate topics discovered across feeds and search."""

    __tablename__ = "candidates"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    provider: Mapped[str] = mapped_column(String(64), index=True)
    source: Mapped[str] = mapped_column(String(128))
    canonical_url: Mapped[str] = mapped_column(String(1024), unique=True, index=True)
    title: Mapped[str] = mapped_column(Text)
    summary: Mapped[str] = mapped_column(Text, default="")
    category: Mapped[str] = mapped_column(String(64), default="future_science")
    status: Mapped[str] = mapped_column(String(32), index=True, default="discovered")
    published_at: Mapped[datetime | None] = mapped_column(TZDateTime, nullable=True)
    retrieved_at: Mapped[datetime] = mapped_column(TZDateTime)
    preliminary_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    enriched_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    score_details_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    rejection_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    origin_mode: Mapped[str] = mapped_column(String(32), default="live", index=True)
    is_quarantined: Mapped[bool] = mapped_column(default=False, index=True)
    quarantine_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(TZDateTime)
    updated_at: Mapped[datetime] = mapped_column(TZDateTime)

    sightings: Mapped[list[CandidateSightingModel]] = relationship(
        "CandidateSightingModel",
        back_populates="candidate",
        cascade="all, delete-orphan",
        order_by="CandidateSightingModel.retrieved_at.desc()",
    )


class CandidateSightingModel(Base):
    """Individual provider sightings for a candidate topic."""

    __tablename__ = "candidate_sightings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    candidate_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("candidates.id", ondelete="CASCADE"), index=True
    )
    provider_name: Mapped[str] = mapped_column(String(64), index=True)
    provider_item_id: Mapped[str | None] = mapped_column(String(256), nullable=True)
    discovery_run_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    origin_mode: Mapped[str] = mapped_column(String(32), default="live", index=True)
    retrieved_at: Mapped[datetime] = mapped_column(TZDateTime)
    raw_metadata_json: Mapped[str] = mapped_column(Text, default="{}")

    candidate: Mapped[CandidateModel] = relationship("CandidateModel", back_populates="sightings")


class SourceDocumentModel(Base):
    """Retrieved research documents and extracted factual passages."""

    __tablename__ = "source_documents"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    candidate_id: Mapped[str | None] = mapped_column(
        String(64), ForeignKey("candidates.id", ondelete="SET NULL"), nullable=True, index=True
    )
    url: Mapped[str] = mapped_column(String(1024), index=True)
    resolved_url: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    publisher: Mapped[str] = mapped_column(String(256))
    source_type: Mapped[str] = mapped_column(String(64))
    content_hash: Mapped[str] = mapped_column(String(64))
    extraction_status: Mapped[str] = mapped_column(String(32))
    origin_mode: Mapped[str] = mapped_column(String(32), default="live")
    http_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    is_primary_candidate_url: Mapped[bool] = mapped_column(default=False)
    response_headers_json: Mapped[str] = mapped_column(Text, default="{}")
    publication_date: Mapped[datetime | None] = mapped_column(TZDateTime, nullable=True)
    retrieved_at: Mapped[datetime] = mapped_column(TZDateTime)
    relevant_passages_json: Mapped[str] = mapped_column(Text, default="[]")


class ResearchPacketModel(Base):
    """Synthesized factual research packet associated with a candidate."""

    __tablename__ = "research_packets"

    candidate_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("candidates.id", ondelete="CASCADE"), primary_key=True
    )
    central_claim_json: Mapped[str] = mapped_column(Text)
    claim_ledger_json: Mapped[str] = mapped_column(Text, default="[]")
    visual_facts_json: Mapped[str] = mapped_column(Text, default="[]")
    uncertainties_json: Mapped[str] = mapped_column(Text, default="[]")
    rejected_claims_json: Mapped[str] = mapped_column(Text, default="[]")
    decision: Mapped[str] = mapped_column(String(32))
    decision_reasons_json: Mapped[str] = mapped_column(Text, default="[]")
    created_at: Mapped[datetime] = mapped_column(TZDateTime)


class HookModel(Base):
    """Generated hook candidates and rubric scores."""

    __tablename__ = "hooks"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    candidate_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("candidates.id", ondelete="CASCADE"), index=True
    )
    text: Mapped[str] = mapped_column(Text)
    archetype: Mapped[str] = mapped_column(String(64))
    curiosity_gap: Mapped[str] = mapped_column(Text)
    promised_payoff: Mapped[str] = mapped_column(Text)
    opening_visual_concept: Mapped[str] = mapped_column(Text)
    claim_references_json: Mapped[str] = mapped_column(Text, default="[]")
    rubric_scores_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    score_explanation: Mapped[str | None] = mapped_column(Text, nullable=True)
    qualification: Mapped[str | None] = mapped_column(Text, nullable=True)


class ScriptVariantModel(Base):
    """Generated script variants and storyboard narrative beats."""

    __tablename__ = "script_variants"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    candidate_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("candidates.id", ondelete="CASCADE"), index=True
    )
    narrative_angle: Mapped[str] = mapped_column(Text)
    selected_hook_id: Mapped[str] = mapped_column(String(64))
    beats_json: Mapped[str] = mapped_column(Text)
    full_script_continuous: Mapped[str] = mapped_column(Text)
    word_count: Mapped[int] = mapped_column(Integer)
    estimated_duration_seconds: Mapped[float] = mapped_column(Float)
    scenes_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    style_guide_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    evaluation_json: Mapped[str | None] = mapped_column(Text, nullable=True)


class ShortlistSnapshotModel(Base):
    """Stored snapshots of ranked shortlists for reproducible --rank N resolution."""

    __tablename__ = "shortlist_snapshots"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(TZDateTime, index=True)
    ranked_candidate_ids_json: Mapped[str] = mapped_column(Text)
    configuration_json: Mapped[str] = mapped_column(Text)
    scoring_version: Mapped[str] = mapped_column(String(32))


class ProjectModel(Base):
    """Complete Shorts project ideation package history."""

    __tablename__ = "projects"

    project_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    candidate_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("candidates.id", ondelete="RESTRICT"), index=True
    )
    status: Mapped[str] = mapped_column(String(32), index=True, default="drafting")
    payload_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(TZDateTime, index=True)
    updated_at: Mapped[datetime] = mapped_column(TZDateTime)
    notes_json: Mapped[str] = mapped_column(Text, default="[]")


class DuplicateDecisionModel(Base):
    """Recorded duplicate evaluation decisions preventing repeated processing."""

    __tablename__ = "duplicate_decisions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    candidate_id: Mapped[str] = mapped_column(String(64), index=True)
    matched_candidate_id: Mapped[str] = mapped_column(String(64), index=True)
    decision: Mapped[str] = mapped_column(String(32))
    similarity_score: Mapped[float] = mapped_column(Float)
    reason: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(TZDateTime)
    metadata_json: Mapped[str | None] = mapped_column(Text, nullable=True, default=None)


class RunModel(Base):
    """Execution run logs and stage lifecycle manifests."""

    __tablename__ = "pipeline_runs"

    run_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    project_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    candidate_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    stage: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(32), default="running")
    started_at: Mapped[datetime] = mapped_column(TZDateTime)
    completed_at: Mapped[datetime | None] = mapped_column(TZDateTime, nullable=True)
    manifest_json: Mapped[str | None] = mapped_column(Text, nullable=True)


class ProviderCacheModel(Base):
    """Persistent local cache for external responses."""

    __tablename__ = "provider_cache"

    cache_key: Mapped[str] = mapped_column(String(128), primary_key=True)
    provider: Mapped[str] = mapped_column(String(64), index=True)
    query_hash: Mapped[str] = mapped_column(String(64))
    cache_identity_json: Mapped[str] = mapped_column(Text)
    response_data_json: Mapped[str] = mapped_column(Text)
    fetched_at: Mapped[datetime] = mapped_column(TZDateTime)
    expires_at: Mapped[datetime] = mapped_column(TZDateTime, index=True)


class BudgetReservationModel(Base):
    """Transactional pre-dispatch budget reservations."""

    __tablename__ = "budget_reservations"

    reservation_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    run_id: Mapped[str] = mapped_column(String(64), index=True)
    provider: Mapped[str] = mapped_column(String(64), index=True)
    unit_type: Mapped[str] = mapped_column(String(32))
    task_role: Mapped[str | None] = mapped_column(String(32), nullable=True)
    model: Mapped[str | None] = mapped_column(String(64), nullable=True)
    reserved_amount: Mapped[float] = mapped_column(Float)
    confirmed_amount: Mapped[float | None] = mapped_column(Float, nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="reserved")
    attempt_number: Mapped[int] = mapped_column(Integer, default=1)
    reserved_at: Mapped[datetime] = mapped_column(TZDateTime)
    resolved_at: Mapped[datetime | None] = mapped_column(TZDateTime, nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)


class CampaignLedgerModel(Base):
    """Live-verification campaign ledger tracking cumulative limits and usage across CLI processes."""

    __tablename__ = "campaign_ledger"

    campaign_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    immutable_limits_json: Mapped[str] = mapped_column(Text, default="{}")
    participating_batch_ids_json: Mapped[str] = mapped_column(Text, default="[]")
    participating_run_ids_json: Mapped[str] = mapped_column(Text, default="[]")
    consumed_usage_json: Mapped[str] = mapped_column(Text, default="{}")
    reserved_usage_json: Mapped[str] = mapped_column(Text, default="{}")
    status: Mapped[str] = mapped_column(String(32), default="active")
    created_at: Mapped[datetime] = mapped_column(TZDateTime)
    updated_at: Mapped[datetime] = mapped_column(TZDateTime)


class DailyUsageModel(Base):
    """Aggregated daily provider usage indexed by provider and quota date."""

    __tablename__ = "daily_provider_usage"

    provider: Mapped[str] = mapped_column(String(64), primary_key=True)
    usage_date: Mapped[str] = mapped_column(
        String(32), primary_key=True
    )  # YYYY-MM-DD in quota reset TZ
    bucket_name: Mapped[str] = mapped_column(String(32), primary_key=True)
    units_used: Mapped[float] = mapped_column(Float, default=0.0)


class BatchRunModel(Base):
    """Execution state and checkpoint store for Batch Generation V1."""

    __tablename__ = "batch_runs"

    batch_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    target: Mapped[int] = mapped_column(Integer)
    max_attempts: Mapped[int] = mapped_column(Integer)
    pool_size: Mapped[int] = mapped_column(Integer)
    allow_degraded: Mapped[bool] = mapped_column(Boolean, default=False)
    is_live: Mapped[bool] = mapped_column(Boolean, default=False)
    engine: Mapped[str] = mapped_column(String(32), default="legacy")
    routing_mode: Mapped[str] = mapped_column(String(32), default="fixed")
    campaign_id: Mapped[str | None] = mapped_column(String(64), nullable=True, default=None)
    frozen_pool_json: Mapped[str] = mapped_column(Text, default="[]")
    attempted_candidate_ids_json: Mapped[str] = mapped_column(Text, default="[]")
    accepted_project_ids_json: Mapped[str] = mapped_column(Text, default="[]")
    degraded_project_ids_json: Mapped[str] = mapped_column(Text, default="[]")
    rejected_records_json: Mapped[str] = mapped_column(Text, default="[]")
    provider_retries_json: Mapped[str] = mapped_column(Text, default="{}")
    usage_summary_json: Mapped[str] = mapped_column(Text, default="{}")
    budget_limits_json: Mapped[str] = mapped_column(Text, default="{}")
    terminal_state: Mapped[str | None] = mapped_column(String(32), nullable=True)
    created_at: Mapped[datetime] = mapped_column(TZDateTime)
    updated_at: Mapped[datetime] = mapped_column(TZDateTime)


class BatchCandidateAcceptanceModel(Base):
    """Uniqueness constraints for candidate acceptance per batch."""

    __tablename__ = "batch_candidate_acceptances"
    __table_args__ = (
        UniqueConstraint("batch_id", "candidate_id", name="uq_batch_candidate_acceptance"),
        UniqueConstraint("batch_id", "project_id", name="uq_batch_project_acceptance"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    batch_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("batch_runs.batch_id", ondelete="CASCADE"), index=True
    )
    candidate_id: Mapped[str] = mapped_column(String(64), index=True)
    project_id: Mapped[str] = mapped_column(String(64), index=True)
