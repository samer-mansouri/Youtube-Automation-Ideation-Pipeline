"""Domain models, schemas, and typed contracts for Future Science Shorts Engine."""

from __future__ import annotations

from app.models.base import (
    DomainBaseModel,
    generate_candidate_id,
    generate_project_id,
    normalize_canonical_url,
    utc_now,
)
from app.models.candidate import (
    Candidate,
    CandidateProvenance,
    CandidateScore,
    ProcessingStatus,
)
from app.models.diagnostics import (
    ProviderResult,
    ProviderStatusEnum,
    QualityAssessment,
    QualityCriterionScore,
    RunManifest,
    UsageRecord,
    ValidationIssue,
    ValidationSeverity,
)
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
    ScriptGenerationDraft,
    ScriptVariantDraft,
    StoryboardDraft,
)
from app.models.duplicate import (
    ConceptComparisonInput,
    DuplicateDecision,
    DuplicateDecisionType,
    HistoryState,
    SemanticBackendInfo,
    SimilarityMethod,
)
from app.models.hook import (
    HOOK_ARCHETYPE_DESCRIPTIONS,
    HookArchetype,
    HookCandidate,
    HookDecisionReport,
    HookGenerationResult,
    RubricScores,
)
from app.models.payload import (
    IdeationPayload,
)
from app.models.research import (
    ClaimEvidence,
    EvidenceReference,
    EvidenceStatus,
    ResearchPacket,
)
from app.models.scene import (
    DepictionType,
    FocusPoint,
    SceneDraft,
    VisualRole,
)
from app.models.script import (
    NarrativeRole,
    ScriptBeat,
    ScriptVariant,
)
from app.models.search import SearchResult
from app.models.source import (
    ExtractedPassage,
    ExtractionStatus,
    SourceDocument,
    SourceType,
)
from app.models.youtube import (
    YouTubeComparisonSignals,
    YouTubeEnrichmentResult,
    YouTubeVideoMetadata,
)

__all__ = [
    # Base helpers
    "DomainBaseModel",
    "generate_candidate_id",
    "generate_project_id",
    "normalize_canonical_url",
    "utc_now",
    # Search
    "SearchResult",
    # Candidate
    "Candidate",
    "CandidateProvenance",
    "CandidateScore",
    "ProcessingStatus",
    # Source
    "SourceDocument",
    "SourceType",
    "ExtractionStatus",
    "ExtractedPassage",
    # Research
    "ClaimEvidence",
    "EvidenceReference",
    "EvidenceStatus",
    "ResearchPacket",
    # Hook
    "HOOK_ARCHETYPE_DESCRIPTIONS",
    "HookArchetype",
    "HookCandidate",
    "HookDecisionReport",
    "HookGenerationResult",
    "RubricScores",
    # Script
    "NarrativeRole",
    "ScriptBeat",
    "ScriptVariant",
    # Scene
    "DepictionType",
    "FocusPoint",
    "SceneDraft",
    "VisualRole",
    # Payload
    "IdeationPayload",
    # Diagnostics
    "ProviderResult",
    "ProviderStatusEnum",
    "QualityAssessment",
    "QualityCriterionScore",
    "RunManifest",
    "UsageRecord",
    "ValidationIssue",
    "ValidationSeverity",
    # Drafts
    "ClaimDraft",
    "EvidenceReferenceDraft",
    "HookBatchCritiqueDraft",
    "HookCandidateDraft",
    "HookCritiqueItemDraft",
    "HookFactualAuditDraft",
    "HookGenerationDraft",
    "QualityAuditDraft",
    "QualityCriterionDraft",
    "ResearchSynthesisDraft",
    "SceneDraftItem",
    "ScriptBeatDraft",
    "ScriptGenerationDraft",
    "ScriptVariantDraft",
    "StoryboardDraft",
    # YouTube Public Metadata
    "YouTubeVideoMetadata",
    "YouTubeComparisonSignals",
    "YouTubeEnrichmentResult",
    # Duplicate Detection
    "DuplicateDecisionType",
    "SimilarityMethod",
    "HistoryState",
    "SemanticBackendInfo",
    "ConceptComparisonInput",
    "DuplicateDecision",
]
