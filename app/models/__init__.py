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
    PackageValidationStatus,
    ProviderResult,
    ProviderStatusEnum,
    QualityAssessment,
    QualityCriterionScore,
    RunManifest,
    SemanticAuditStatus,
    UsageRecord,
    ValidationIssue,
    ValidationLayerStatus,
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
    RevisionFindingResolution,
    SceneDraftItem,
    ScriptBeatDraft,
    ScriptClaimAuditDraft,
    ScriptGenerationDraft,
    ScriptSelectionDraft,
    ScriptVariantDraft,
    ScriptVariantEvaluationDraft,
    SemanticAuditFinding,
    StoryboardDraft,
    TargetedRevisionDraft,
    TargetedRevisionRequestDraft,
    VisualStyleGuideDraft,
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
    ExcerptMatchClassification,
    ResearchPacket,
)
from app.models.scene import (
    DepictionType,
    FocusPoint,
    SceneDraft,
    StoryboardResult,
    VisualRole,
    VisualStyleGuide,
)
from app.models.script import (
    CreativeBrief,
    NarrativeRole,
    ScriptBeat,
    ScriptSelectionResult,
    ScriptVariant,
    ScriptVariantEvaluation,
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
    "ExcerptMatchClassification",
    "ResearchPacket",
    # Hook
    "HOOK_ARCHETYPE_DESCRIPTIONS",
    "HookArchetype",
    "HookCandidate",
    "HookDecisionReport",
    "HookGenerationResult",
    "RubricScores",
    # Script
    "CreativeBrief",
    "NarrativeRole",
    "ScriptBeat",
    "ScriptSelectionResult",
    "ScriptVariant",
    "ScriptVariantEvaluation",
    # Scene
    "DepictionType",
    "FocusPoint",
    "SceneDraft",
    "StoryboardResult",
    "VisualRole",
    "VisualStyleGuide",
    # Payload
    "IdeationPayload",
    # Diagnostics
    "PackageValidationStatus",
    "ProviderResult",
    "ProviderStatusEnum",
    "QualityAssessment",
    "QualityCriterionScore",
    "RunManifest",
    "SemanticAuditStatus",
    "UsageRecord",
    "ValidationIssue",
    "ValidationLayerStatus",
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
    "RevisionFindingResolution",
    "SceneDraftItem",
    "ScriptBeatDraft",
    "ScriptClaimAuditDraft",
    "SemanticAuditFinding",
    "ScriptGenerationDraft",
    "ScriptSelectionDraft",
    "ScriptVariantDraft",
    "ScriptVariantEvaluationDraft",
    "StoryboardDraft",
    "TargetedRevisionDraft",
    "TargetedRevisionRequestDraft",
    "VisualStyleGuideDraft",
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
