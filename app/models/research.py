"""Domain models for factual claim ledgers and research packets."""

from __future__ import annotations

from enum import StrEnum
from typing import Literal

from pydantic import Field

from app.models.base import DomainBaseModel
from app.models.source import SourceDocument


class PrimarySourceStatus(StrEnum):
    """Integrity state of the candidate's primary source URL."""

    VERIFIED = "verified"
    DEGRADED_404 = "degraded_404"
    UNREACHABLE = "unreachable"
    FAILED = "failed"


class EvidenceStatus(StrEnum):
    """Machine-assessed factual support status (does not constitute scientific proof)."""

    SUPPORTED = "supported"
    QUALIFIED = "qualified"
    UNSUPPORTED = "unsupported"
    CONTRADICTED = "contradicted"


class ExcerptMatchClassification(StrEnum):
    """Classification of evidence excerpt matching against source text."""

    EXACT = "EXACT"
    NORMALIZED_EXACT = "NORMALIZED_EXACT"
    FUZZY_CANDIDATE = "FUZZY_CANDIDATE"
    NOT_FOUND = "NOT_FOUND"


class EvidenceReference(DomainBaseModel):
    """Reference linking a claim to a specific source document and supporting excerpt."""

    source_document_id: str = Field(..., min_length=1, description="Known source document ID")
    exact_excerpt: str = Field(
        ..., min_length=1, description="Short exact excerpt supporting the claim"
    )
    locator: str | None = Field(
        default=None, description="Section, page, or paragraph locator in source"
    )
    match_classification: ExcerptMatchClassification = Field(
        default=ExcerptMatchClassification.EXACT,
        description="Exactness tier of the cited quote in source",
    )


class ClaimEvidence(DomainBaseModel):
    """A discrete factual claim linked to supporting or qualifying evidence."""

    claim_id: str = Field(..., min_length=1, description="Unique claim identifier, e.g. claim_1")
    claim_text: str = Field(..., min_length=1, description="The specific factual claim statement")
    evidence_references: list[EvidenceReference] = Field(
        default_factory=list, description="Linked excerpts from source documents"
    )
    status: EvidenceStatus = Field(
        default=EvidenceStatus.UNSUPPORTED,
        description="Machine assessment of evidentiary support",
    )
    qualification: str | None = Field(
        default=None,
        description="Contextual nuances, bounds, or caveats to the claim",
    )
    uncertainty_notes: str | None = Field(
        default=None,
        description="Scientific uncertainties, competing hypotheses, or unresolved questions",
    )
    has_fuzzy_only_excerpt: bool = Field(
        default=False,
        description="Whether this claim relies only on fuzzy match candidates without exact match verification",
    )


class ResearchPacket(DomainBaseModel):
    """Complete research synthesis for a candidate topic before narrative generation."""

    candidate_id: str = Field(..., min_length=1, description="ID of the associated candidate topic")
    central_claim: ClaimEvidence = Field(
        ..., description="The primary scientific claim anchoring the Short"
    )
    claim_ledger: list[ClaimEvidence] = Field(
        default_factory=list, description="All verified, qualified, and evaluated claims"
    )
    visual_facts: list[str] = Field(
        default_factory=list,
        description="Concrete physical or visual elements confirmed in research",
    )
    uncertainties: list[str] = Field(
        default_factory=list, description="Noted scientific ambiguities or data limits"
    )
    rejected_claims: list[str] = Field(
        default_factory=list, description="Sensational or unsupported claims explicitly rejected"
    )
    decision: Literal["proceed", "reject", "needs_more_evidence"] = Field(
        default="proceed", description="Editorial gate decision based on evidence depth"
    )
    decision_reasons: list[str] = Field(
        default_factory=list, description="Explanations justifying the editorial decision"
    )
    primary_source_status: PrimarySourceStatus = Field(
        default=PrimarySourceStatus.VERIFIED,
        description="Integrity status of the candidate's canonical URL",
    )
    source_documents: list[SourceDocument] = Field(
        default_factory=list,
        description="Retrieved source documents supporting this research packet",
    )
