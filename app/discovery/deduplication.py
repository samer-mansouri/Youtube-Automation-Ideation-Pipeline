"""Explainable duplicate detection engine with exact hashes, lexical shingles, and semantic backend interface.

Distinguishes three cases:
1. Same URL/item observed again (upsert sighting, append provenance, no duplicate candidate).
2. Different sources reporting the same event/claim (group evidence, keep sources distinct).
3. New video concept too similar to generated or published history (flag conceptual overlap).

Explanatory angle and payoff matter; shared broad topic words (e.g. Venus, black holes)
with genuinely different mechanisms are classified as related_new_angle.
Prevents generated-but-rejected drafts from permanently blacklisting topics through an
explicit rejection lookback window.
"""

from __future__ import annotations

import hashlib
import logging
import re
import unicodedata
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any, Protocol

from sqlalchemy import select

from app.config import Settings, get_settings
from app.discovery.normalization import canonicalize_url, normalize_text
from app.models.base import utc_now
from app.models.candidate import Candidate
from app.models.duplicate import (
    ConceptComparisonInput,
    DuplicateDecision,
    DuplicateDecisionType,
    HistoryState,
    SemanticBackendInfo,
    SimilarityMethod,
)
from app.storage.db import DatabaseManager
from app.storage.models import CandidateModel, ProjectModel
from app.storage.repository import CandidateRepository, DuplicateDecisionRepository

logger = logging.getLogger(__name__)

# Broad scientific subject keywords that should not trigger false-positive duplicates alone
BROAD_SUBJECT_KEYWORDS = {
    "venus",
    "mars",
    "moon",
    "lunar",
    "sun",
    "solar",
    "jupiter",
    "saturn",
    "europa",
    "titan",
    "black hole",
    "black holes",
    "neutron star",
    "supernova",
    "galaxy",
    "galaxies",
    "exoplanet",
    "exoplanets",
    "telescope",
    "jwst",
    "hubble",
    "quantum",
    "fusion",
    "tokamak",
    "superconductor",
    "rocket",
    "rockets",
    "starship",
    "artemis",
    "nanotech",
    "nanotechnology",
    "graphene",
    "crispr",
    "deep sea",
    "megastructure",
}

# Generic English & reporting stopwords
SCIENCE_STOPWORDS = {
    "a",
    "an",
    "the",
    "and",
    "or",
    "but",
    "if",
    "then",
    "of",
    "at",
    "by",
    "for",
    "with",
    "about",
    "against",
    "between",
    "into",
    "through",
    "during",
    "before",
    "after",
    "above",
    "below",
    "to",
    "from",
    "up",
    "down",
    "in",
    "on",
    "off",
    "over",
    "under",
    "again",
    "further",
    "once",
    "here",
    "there",
    "when",
    "where",
    "why",
    "how",
    "all",
    "any",
    "both",
    "each",
    "few",
    "more",
    "most",
    "other",
    "some",
    "such",
    "no",
    "nor",
    "not",
    "only",
    "own",
    "same",
    "so",
    "than",
    "too",
    "very",
    "s",
    "t",
    "can",
    "will",
    "just",
    "don",
    "should",
    "now",
    "study",
    "research",
    "researchers",
    "scientist",
    "scientists",
    "new",
    "first",
    "find",
    "finds",
    "reveals",
    "shows",
    "reports",
    "claims",
    "discovers",
    "discovery",
    "detect",
    "detects",
    "detected",
    "detecting",
    "detection",
    "observe",
    "observes",
    "observed",
    "observing",
    "observation",
    "observations",
    "identify",
    "identifies",
    "identified",
    "measure",
    "measures",
    "measuring",
    "measured",
}

SCIENCE_ACRONYM_ALIASES = {
    "jwst": "webb",
    "hst": "hubble",
    "eht": "event-horizon",
    "lhc": "cern",
    "atmospheric": "atmosphere",
    "terrestrial": "rocky",
    "earth-sized": "rocky",
}


def stem_token(token: str) -> str:
    """Light deterministic suffix normalization for plurals and verb inflections."""
    t = SCIENCE_ACRONYM_ALIASES.get(token, token)
    if t.endswith("ing") and len(t) > 5:
        return t[:-3]
    if t.endswith("ed") and len(t) > 4:
        return t[:-2]
    if t.endswith("s") and not t.endswith("ss") and len(t) > 3:
        return t[:-1]
    return t


PUNCTUATION_REGEX = re.compile(r"[^\w\s-]")
WORD_TOKEN_REGEX = re.compile(r"\b[a-z0-9]+(?:-[a-z0-9]+)*\b")


def normalize_title_for_hash(title: str) -> str:
    """Normalize a title string into a deterministic canonical string for hash comparison.

    Applies NFC normalization, lowercasing, punctuation removal, stopword filtering,
    and whitespace collapsing.
    """
    if not title:
        return ""

    nfc = unicodedata.normalize("NFC", title).lower()
    no_punct = PUNCTUATION_REGEX.sub(" ", nfc)
    tokens = WORD_TOKEN_REGEX.findall(no_punct)
    meaningful = [t for t in tokens if t not in SCIENCE_STOPWORDS and len(t) > 1]
    return " ".join(meaningful)


def compute_title_hash(title: str) -> str:
    """Compute SHA-256 hash of normalized title."""
    canonical_title = normalize_title_for_hash(title)
    return hashlib.sha256(canonical_title.encode("utf-8")).hexdigest()


def extract_word_shingles(tokens: list[str], n: int = 2) -> set[tuple[str, ...]]:
    """Extract n-gram word shingles from a token list."""
    if len(tokens) < n:
        return {tuple(tokens)} if tokens else set()
    return {tuple(tokens[i : i + n]) for i in range(len(tokens) - n + 1)}


def calculate_jaccard(set_a: set[Any], set_b: set[Any]) -> float:
    """Compute Jaccard similarity index between two sets."""
    if not set_a and not set_b:
        return 1.0
    if not set_a or not set_b:
        return 0.0
    intersection = len(set_a & set_b)
    union = len(set_a | set_b)
    return intersection / union if union > 0 else 0.0


def calculate_containment(set_a: set[Any], set_b: set[Any]) -> float:
    """Compute containment similarity coefficient (overlap over min set size)."""
    if not set_a or not set_b:
        return 0.0
    intersection = len(set_a & set_b)
    min_size = min(len(set_a), len(set_b))
    return intersection / min_size if min_size > 0 else 0.0


class SemanticDuplicateDetectorInterface(Protocol):
    """Protocol for duplicate detection engines.

    Allows plugging in optional semantic embedding backends in the future without
    altering pipeline contracts. Implementations must explicitly state their backend.
    """

    def get_backend_info(self) -> SemanticBackendInfo:
        """Return explicit metadata about the similarity engine."""
        ...

    def compare_texts(self, text_a: str, text_b: str) -> tuple[float, SimilarityMethod, str]:
        """Compare two text passages and return (similarity_score, method, explanation)."""
        ...


class LexicalDuplicateDetector:
    """Deterministic lexical similarity detector using token and shingle overlap.

    Operates completely offline without vector databases or paid embedding APIs.
    Explicitly reports 'lexical' backend mode.
    """

    def __init__(
        self,
        shingle_n: int = 2,
        likely_threshold: float = 0.75,
        review_threshold: float = 0.50,
        novel_threshold: float = 0.25,
    ) -> None:
        self.shingle_n = shingle_n
        self.likely_threshold = likely_threshold
        self.review_threshold = review_threshold
        self.novel_threshold = novel_threshold

    def get_backend_info(self) -> SemanticBackendInfo:
        return SemanticBackendInfo(
            backend="lexical",
            model=None,
            version="1.0",
            dimension=None,
            is_semantic=False,
        )

    def tokenize(self, text: str) -> list[str]:
        """Tokenize text into lowercase words excluding stopwords with light normalization."""
        clean = normalize_text(text).lower()
        no_punct = PUNCTUATION_REGEX.sub(" ", clean)
        raw_tokens = WORD_TOKEN_REGEX.findall(no_punct)
        return [stem_token(t) for t in raw_tokens if t not in SCIENCE_STOPWORDS and len(t) > 1]

    def compare_texts(self, text_a: str, text_b: str) -> tuple[float, SimilarityMethod, str]:
        """Compute composite lexical similarity score across tokens and shingles."""
        tokens_a = self.tokenize(text_a)
        tokens_b = self.tokenize(text_b)

        if not tokens_a or not tokens_b:
            return 0.0, SimilarityMethod.LEXICAL_SHINGLE, "Empty token representation"

        set_tokens_a = set(tokens_a)
        set_tokens_b = set(tokens_b)

        token_jaccard = calculate_jaccard(set_tokens_a, set_tokens_b)
        containment = calculate_containment(set_tokens_a, set_tokens_b)

        shingles_a = extract_word_shingles(tokens_a, n=self.shingle_n)
        shingles_b = extract_word_shingles(tokens_b, n=self.shingle_n)
        shingle_jaccard = calculate_jaccard(shingles_a, shingles_b)

        # Balanced composite score: 45% Token Jaccard, 35% Containment, 20% Shingle Jaccard
        composite = round(0.45 * token_jaccard + 0.35 * containment + 0.20 * shingle_jaccard, 4)
        composite = max(0.0, min(1.0, composite))

        common_words = sorted(set_tokens_a & set_tokens_b)
        reason = (
            f"Lexical shingle composite {composite:.2f} (token_jaccard={token_jaccard:.2f}, "
            f"shingle_jaccard={shingle_jaccard:.2f}, containment={containment:.2f}; "
            f"shared: {', '.join(common_words[:5]) if common_words else 'none'})"
        )
        return composite, SimilarityMethod.LEXICAL_SHINGLE, reason


class DuplicateDetector:
    """Orchestrates multi-stage explainable duplicate detection.

    Distinguishes:
    - Same URL/item (exact_duplicate)
    - Multi-source reporting of identical claim/event (likely_duplicate / syndicated)
    - Prior project collision (with history state: draft, published, rejected)
    - Shared broad topic with distinct angle/payoff (related_new_angle)
    """

    def __init__(
        self,
        lexical_detector: LexicalDuplicateDetector | None = None,
        db_manager: DatabaseManager | None = None,
        settings: Settings | None = None,
        rejection_lookback_days: int | None = None,
        manual_override_ids: set[str] | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.lexical_detector = lexical_detector or LexicalDuplicateDetector(
            likely_threshold=self.settings.DEDUPLICATION_LIKELY_THRESHOLD,
            review_threshold=self.settings.DEDUPLICATION_REVIEW_THRESHOLD,
            novel_threshold=self.settings.DEDUPLICATION_NOVEL_THRESHOLD,
        )
        self.db_manager = db_manager
        self.rejection_lookback_days = (
            rejection_lookback_days
            if rejection_lookback_days is not None
            else self.settings.DEDUPLICATION_REJECTION_LOOKBACK_DAYS
        )
        self.manual_override_ids = manual_override_ids or set()
        self._clock = clock or utc_now

    def current_time(self) -> datetime:
        now = self._clock()
        if now.tzinfo is None:
            return now.replace(tzinfo=UTC)
        return now

    def evaluate_candidate_pair(
        self,
        candidate_a: Candidate,
        candidate_b: Candidate,
        history_state: HistoryState = HistoryState.NONE,
    ) -> DuplicateDecision:
        """Compare two candidates at the candidate stage (title & summary)."""
        now = self.current_time()
        backend_info = self.lexical_detector.get_backend_info()

        # 0. Check manual include/novel override
        if candidate_a.id in self.manual_override_ids:
            return DuplicateDecision(
                candidate_id=candidate_a.id,
                matched_id=candidate_b.id,
                decision=DuplicateDecisionType.NOVEL,
                similarity_method=SimilarityMethod.LEXICAL_SHINGLE,
                similarity_score=0.0,
                threshold=self.lexical_detector.novel_threshold,
                reason="Manual user override applied; marked novel unconditionally.",
                compared_history_state=history_state,
                backend_info=backend_info,
                is_override=True,
                created_at=now,
            )

        # 1. Exact Canonical URL check
        url_a = canonicalize_url(str(candidate_a.canonical_url))
        url_b = canonicalize_url(str(candidate_b.canonical_url))
        if url_a and url_b and url_a == url_b:
            return DuplicateDecision(
                candidate_id=candidate_a.id,
                matched_id=candidate_b.id,
                decision=DuplicateDecisionType.EXACT_DUPLICATE,
                similarity_method=SimilarityMethod.CANONICAL_URL,
                similarity_score=1.0,
                threshold=1.0,
                reason=f"Exact canonical URL match: '{url_a}'.",
                compared_history_state=history_state,
                backend_info=backend_info,
                created_at=now,
            )

        # 2. Exact Normalized Title Hash check
        title_hash_a = compute_title_hash(candidate_a.title)
        title_hash_b = compute_title_hash(candidate_b.title)
        if title_hash_a and title_hash_b and title_hash_a == title_hash_b:
            is_cross_source = (candidate_a.source or "").lower() != (
                candidate_b.source or ""
            ).lower()
            is_diff_url = bool(url_a and url_b and url_a != url_b)
            is_history_check = history_state not in (HistoryState.NONE, HistoryState.CANDIDATE)
            if is_cross_source or is_diff_url or is_history_check:
                decision_type = DuplicateDecisionType.LIKELY_DUPLICATE
                if is_history_check:
                    reason = f"Collision with {history_state.value} project history: exact normalized title match '{candidate_a.title}'"
                elif is_cross_source:
                    reason = f"Exact normalized title match (syndicated cross-source): '{candidate_a.title}'"
                else:
                    reason = f"Exact normalized title match (distinct URL): '{candidate_a.title}'"
            else:
                decision_type = DuplicateDecisionType.EXACT_DUPLICATE
                reason = f"Exact normalized title match (same publisher): '{candidate_a.title}'"
            return DuplicateDecision(
                candidate_id=candidate_a.id,
                matched_id=candidate_b.id,
                decision=decision_type,
                similarity_method=SimilarityMethod.NORMALIZED_TITLE,
                similarity_score=1.0,
                threshold=1.0,
                reason=reason,
                compared_history_state=history_state,
                backend_info=backend_info,
                created_at=now,
            )

        # 3. Deterministic Lexical Fallback on Title + Summary
        text_a = f"{candidate_a.title} {candidate_a.summary}"
        text_b = f"{candidate_b.title} {candidate_b.summary}"

        sim_score, method, score_reason = self.lexical_detector.compare_texts(text_a, text_b)

        # Check for broad shared subject keyword with different specific mechanism
        has_shared_broad_subject = self._check_shared_broad_subject(text_a, text_b)

        # 4. Classify Decision Type
        if sim_score >= self.lexical_detector.likely_threshold:
            decision = DuplicateDecisionType.LIKELY_DUPLICATE
            final_reason = f"High lexical similarity ({sim_score:.2f} >= {self.lexical_detector.likely_threshold:.2f}): {score_reason}"
        elif sim_score >= self.lexical_detector.review_threshold:
            if has_shared_broad_subject and self._detect_distinct_angle(candidate_a, candidate_b):
                decision = DuplicateDecisionType.RELATED_NEW_ANGLE
                final_reason = (
                    f"Shared subject '{has_shared_broad_subject}', but distinct explanatory angle/mechanism detected "
                    f"(score {sim_score:.2f}): {score_reason}"
                )
            else:
                decision = DuplicateDecisionType.NEEDS_REVIEW
                final_reason = (
                    f"Moderate lexical overlap ({sim_score:.2f} >= {self.lexical_detector.review_threshold:.2f}): "
                    f"manual review recommended. {score_reason}"
                )
        elif has_shared_broad_subject:
            decision = DuplicateDecisionType.RELATED_NEW_ANGLE
            final_reason = (
                f"Shared broad subject '{has_shared_broad_subject}' with distinct scientific mechanism/payoff "
                f"(score {sim_score:.2f} < {self.lexical_detector.review_threshold:.2f})."
            )
        elif sim_score < self.lexical_detector.novel_threshold:
            decision = DuplicateDecisionType.NOVEL
            final_reason = f"Low similarity ({sim_score:.2f} < {self.lexical_detector.novel_threshold:.2f}); topic is novel."
        else:
            decision = DuplicateDecisionType.NOVEL
            final_reason = f"Slight lexical overlap ({sim_score:.2f}); topic is distinct and novel."

        return DuplicateDecision(
            candidate_id=candidate_a.id,
            matched_id=candidate_b.id,
            decision=decision,
            similarity_method=method,
            similarity_score=sim_score,
            threshold=self.lexical_detector.likely_threshold,
            reason=final_reason,
            compared_history_state=history_state,
            backend_info=backend_info,
            created_at=now,
        )

    def evaluate_concept_pair(
        self,
        concept_a: ConceptComparisonInput,
        concept_b: ConceptComparisonInput,
        matched_id: str | None = None,
        candidate_id: str = "concept_eval",
        history_state: HistoryState = HistoryState.NONE,
    ) -> DuplicateDecision:
        """Compare two concepts at the concept stage (topic, claim, angle, payoff).

        A changed image prompt or hook label alone never makes a repeated central claim new.
        """
        now = self.current_time()
        backend_info = self.lexical_detector.get_backend_info()

        # Weighting: central_claim (45%), angle (25%), payoff (15%), topic (15%)
        claim_sim, _, _ = self.lexical_detector.compare_texts(
            concept_a.central_claim, concept_b.central_claim
        )
        angle_sim, _, _ = self.lexical_detector.compare_texts(concept_a.angle, concept_b.angle)
        payoff_sim, _, _ = self.lexical_detector.compare_texts(concept_a.payoff, concept_b.payoff)
        topic_sim, _, _ = self.lexical_detector.compare_texts(concept_a.topic, concept_b.topic)

        # Auxiliary visual motifs check (cannot turn duplicate into novel or vice versa alone)
        motifs_a = {m.lower().strip() for m in concept_a.visual_motifs}
        motifs_b = {m.lower().strip() for m in concept_b.visual_motifs}
        motif_sim = calculate_jaccard(motifs_a, motifs_b)

        composite_sim = 0.45 * claim_sim + 0.25 * angle_sim + 0.15 * payoff_sim + 0.15 * topic_sim

        # Slight auxiliary adjustment from visual motifs (max +/- 0.05)
        motif_modifier = (motif_sim - 0.5) * 0.05
        composite_sim = round(max(0.0, min(1.0, composite_sim + motif_modifier)), 4)

        if composite_sim >= self.lexical_detector.likely_threshold:
            decision = DuplicateDecisionType.LIKELY_DUPLICATE
            reason = (
                f"Conceptual duplication detected (score {composite_sim:.2f} >= {self.lexical_detector.likely_threshold:.2f}): "
                f"identical or near-identical central claim (claim_sim={claim_sim:.2f}) and explanatory angle (angle_sim={angle_sim:.2f}). "
                f"Hook/visual variations alone do not differentiate identical claims."
            )
        elif claim_sim < 0.35 and (topic_sim >= 0.50 or angle_sim >= 0.35):
            decision = DuplicateDecisionType.RELATED_NEW_ANGLE
            reason = (
                f"Shared subject area '{concept_a.topic}', but central scientific claim is genuinely distinct "
                f"(claim_sim={claim_sim:.2f}, payoff_sim={payoff_sim:.2f})."
            )
        elif composite_sim >= self.lexical_detector.review_threshold:
            decision = DuplicateDecisionType.NEEDS_REVIEW
            reason = (
                f"Moderate conceptual overlap (score {composite_sim:.2f} >= {self.lexical_detector.review_threshold:.2f}); "
                f"editorial angle review recommended (claim_sim={claim_sim:.2f}, angle_sim={angle_sim:.2f})."
            )
        else:
            decision = DuplicateDecisionType.NOVEL
            reason = f"Concept is novel and distinct (composite_sim={composite_sim:.2f})."

        return DuplicateDecision(
            candidate_id=candidate_id,
            matched_id=matched_id,
            decision=decision,
            similarity_method=SimilarityMethod.LEXICAL_SHINGLE,
            similarity_score=composite_sim,
            threshold=self.lexical_detector.likely_threshold,
            reason=reason,
            compared_history_state=history_state,
            backend_info=backend_info,
            created_at=now,
        )

    def check_against_history(self, candidate: Candidate) -> list[DuplicateDecision]:
        """Evaluate a candidate against past projects and persisted candidates in the database."""
        if not self.db_manager:
            return []

        decisions: list[DuplicateDecision] = []
        now = self.current_time()

        with self.db_manager.session() as session:
            cand_repo = CandidateRepository(session)
            checked_candidate_ids: set[str] = set()

            # 1. Check against ProjectModel (published, completed, drafting, rejected)
            project_stmt = select(ProjectModel).order_by(ProjectModel.created_at.desc()).limit(100)
            projects = session.scalars(project_stmt).all()

            for proj in projects:
                if not proj.candidate_id or proj.candidate_id == candidate.id:
                    continue
                checked_candidate_ids.add(proj.candidate_id)

                # Load candidate linked to project
                hist_cand_model = cand_repo.get_by_id(proj.candidate_id)
                if not hist_cand_model:
                    continue

                hist_cand = cand_repo.to_domain(hist_cand_model)

                history_state = (
                    HistoryState.PUBLISHED
                    if proj.status == "published"
                    else (
                        HistoryState.REJECTED if proj.status == "rejected" else HistoryState.DRAFT
                    )
                )

                decision = self.evaluate_candidate_pair(
                    candidate, hist_cand, history_state=history_state
                )

                # Special handling for REJECTED history:
                # Prevent rejected draft from blacklisting the topic forever!
                if history_state == HistoryState.REJECTED:
                    proj_updated = proj.updated_at
                    if proj_updated.tzinfo is None:
                        proj_updated = proj_updated.replace(tzinfo=UTC)

                    age_days = (now - proj_updated).total_seconds() / 86400.0

                    if age_days >= self.rejection_lookback_days:
                        # Outside lookback: eligible for reconsideration with note
                        if decision.decision in (
                            DuplicateDecisionType.EXACT_DUPLICATE,
                            DuplicateDecisionType.LIKELY_DUPLICATE,
                        ):
                            decision.decision = DuplicateDecisionType.NEEDS_REVIEW
                            decision.reason = (
                                f"Previously drafted and rejected {age_days:.0f} days ago (lookback {self.rejection_lookback_days}d expired). "
                                f"Eligible for reconsideration with fresh editorial angle."
                            )
                    else:
                        # Within lookback: mark needs_review or likely_duplicate
                        decision.reason += (
                            f" Note: Previously rejected draft {proj.project_id} is within the active "
                            f"{self.rejection_lookback_days}-day rejection lookback ({age_days:.0f} days ago)."
                        )

                # Record decision if match is meaningful
                if decision.decision != DuplicateDecisionType.NOVEL:
                    decision.matched_id = proj.project_id
                    decisions.append(decision)

            # 2. Check against persisted CandidateModel (only non-rejected candidates, excluding those in projects)
            cand_stmt = (
                select(CandidateModel)
                .where(CandidateModel.id != candidate.id)
                .order_by(CandidateModel.created_at.desc())
                .limit(50)
            )
            persisted_cands = session.scalars(cand_stmt).all()

            for p_cand_model in persisted_cands:
                if p_cand_model.id in checked_candidate_ids:
                    continue
                p_cand = cand_repo.to_domain(p_cand_model)
                decision = self.evaluate_candidate_pair(
                    candidate, p_cand, history_state=HistoryState.CANDIDATE
                )
                if decision.decision in (
                    DuplicateDecisionType.EXACT_DUPLICATE,
                    DuplicateDecisionType.LIKELY_DUPLICATE,
                    DuplicateDecisionType.NEEDS_REVIEW,
                ):
                    decision.matched_id = p_cand.id
                    decisions.append(decision)

        return decisions

    def process_candidate_batch(
        self, candidates: list[Candidate]
    ) -> tuple[list[Candidate], list[Candidate], list[DuplicateDecision]]:
        """Process a batch of candidates, evaluating intra-batch and historical duplicates.

        Returns:
            (unique_candidates, duplicate_candidates, all_decisions)
        """
        unique_candidates: list[Candidate] = []
        duplicate_candidates: list[Candidate] = []
        all_decisions: list[DuplicateDecision] = []

        seen_candidates: list[Candidate] = []

        for candidate in candidates:
            is_dup = False
            best_decision: DuplicateDecision | None = None

            # A. Check against already processed candidates in current batch
            for existing in seen_candidates:
                dec = self.evaluate_candidate_pair(
                    candidate, existing, history_state=HistoryState.CANDIDATE
                )
                all_decisions.append(dec)

                if dec.decision in (
                    DuplicateDecisionType.EXACT_DUPLICATE,
                    DuplicateDecisionType.LIKELY_DUPLICATE,
                ):
                    is_dup = True
                    best_decision = dec
                    # Merge provenance sightings into the surviving candidate
                    for prov in candidate.provenance:
                        existing_sigs = {
                            (p.provider_name, p.provider_item_id) for p in existing.provenance
                        }
                        if (prov.provider_name, prov.provider_item_id) not in existing_sigs:
                            existing.provenance.append(prov)
                    break
                elif dec.decision == DuplicateDecisionType.NEEDS_REVIEW:
                    best_decision = dec

            # B. If not duplicate in batch, check against database history
            if not is_dup:
                hist_decisions = self.check_against_history(candidate)
                all_decisions.extend(hist_decisions)

                for h_dec in hist_decisions:
                    if h_dec.decision in (
                        DuplicateDecisionType.EXACT_DUPLICATE,
                        DuplicateDecisionType.LIKELY_DUPLICATE,
                    ):
                        is_dup = True
                        best_decision = h_dec
                        break
                    elif h_dec.decision == DuplicateDecisionType.NEEDS_REVIEW:
                        best_decision = h_dec

            # Record duplicate decision in DB if db_manager present
            if best_decision and self.db_manager:
                try:
                    with self.db_manager.session() as session:
                        repo = DuplicateDecisionRepository(session)
                        repo.record_decision(
                            candidate_id=candidate.id,
                            matched_candidate_id=best_decision.matched_id or "unknown",
                            decision=best_decision.decision.value,
                            similarity_score=best_decision.similarity_score,
                            reason=best_decision.reason,
                            metadata=best_decision.model_dump(mode="json"),
                        )
                except Exception as exc:
                    logger.warning("Failed to persist duplicate decision: %s", exc)

            if is_dup:
                if candidate.score_details:
                    candidate.score_details.score_explanations["duplicate_warning"] = (
                        best_decision.reason if best_decision else "Duplicate detected"
                    )
                duplicate_candidates.append(candidate)
            else:
                if best_decision and best_decision.decision == DuplicateDecisionType.NEEDS_REVIEW:
                    if candidate.score_details:
                        candidate.score_details.score_explanations["duplicate_review"] = (
                            best_decision.reason
                        )
                seen_candidates.append(candidate)
                unique_candidates.append(candidate)

        return unique_candidates, duplicate_candidates, all_decisions

    def _check_shared_broad_subject(self, text_a: str, text_b: str) -> str | None:
        """Detect whether two texts share a broad astronomical/scientific keyword."""
        clean_a = text_a.lower()
        clean_b = text_b.lower()

        for kw in BROAD_SUBJECT_KEYWORDS:
            pattern = rf"\b{re.escape(kw)}\b"
            if re.search(pattern, clean_a) and re.search(pattern, clean_b):
                return kw
        return None

    def _detect_distinct_angle(self, cand_a: Candidate, cand_b: Candidate) -> bool:
        """Check if two candidates have distinct mechanisms despite sharing a broad topic."""
        # Check summary overlap specifically
        summary_a = (cand_a.summary or "").lower()
        summary_b = (cand_b.summary or "").lower()

        if not summary_a or not summary_b:
            return False

        sim, _, _ = self.lexical_detector.compare_texts(summary_a, summary_b)
        return sim < 0.45
