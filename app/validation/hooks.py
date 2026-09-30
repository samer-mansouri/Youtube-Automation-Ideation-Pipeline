"""Deterministic Python validation for hook candidates.

Strictly offline, pure Python checks:
- Banned opening detection (with quotation marks, Unicode whitespace, and punctuation stripped)
- Word count bounds (empty / overlong text)
- Duplicate detection across candidates
- Claim ID reference integrity against the research packet
- Qualified claim mismatch checks (e.g. prototype/proposal asserted as operational)
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence

from app.models.drafts import HookCandidateDraft
from app.models.research import ClaimEvidence, EvidenceStatus, ResearchPacket

# Punctuation to strip from beginning of opening strings
OPENING_PUNCTUATION_STRIP = "\"'`“”‘’«»„‚¿¡:;—–- \t\n\r"

# Scientific qualification markers that must not be described as operational reality
QUALIFICATION_KEYWORDS = {
    "proposal",
    "proposed",
    "prototype",
    "simulation",
    "simulated",
    "theoretical",
    "hypothesis",
    "hypothetical",
    "laboratory",
    "preliminary",
    "unconfirmed",
    "preprint",
}

# Operational assertion keywords that indicate premature deployment claims
OPERATIONAL_ASSERTION_KEYWORDS = {
    "currently flying",
    "now operating",
    "already deployed",
    "actively orbiting",
    "now built",
    "fully operational",
    "proven reality",
    "confirmed fact",
    "in orbit right now",
    "now observing",
    "currently observing",
    "has deployed",
}

# Hype patterns and unsupported superlative comparisons (Prompt 06 & QUALITY_STANDARD.md)
HYPE_COMPARISON_PATTERNS = [
    re.compile(
        r"\b(?:million|billion|trillion)\s+times\s+(?:larger|bigger|faster|brighter|more powerful|greater|heavier|denser)\b",
        re.IGNORECASE,
    ),
    re.compile(r"\bdefies\s+(?:all\s+)?(?:known\s+)?physics\b", re.IGNORECASE),
    re.compile(
        r"\bbreaks?\s+(?:all\s+)?(?:the\s+)?(?:known\s+)?laws\s+of\s+physics\b",
        re.IGNORECASE,
    ),
    re.compile(r"\bshatters?\s+(?:all\s+)?(?:known\s+)?science\b", re.IGNORECASE),
    re.compile(r"\brevolutionize[s]?\s+everything\b", re.IGNORECASE),
    re.compile(r"\brewrite[s]?\s+all\s+of\s+(?:physics|science|astronomy)\b", re.IGNORECASE),
    re.compile(r"\bhidden\s+secrets?\b", re.IGNORECASE),
    re.compile(r"\binvented\s+panic\b", re.IGNORECASE),
    re.compile(r"\bimpossible\s+object\b", re.IGNORECASE),
]


def check_hype_and_unsupported_comparisons(text: str) -> list[str]:
    """Detect sensational hype and unsupported superlative comparisons in hook dialogue."""
    errors = []
    for pattern in HYPE_COMPARISON_PATTERNS:
        match = pattern.search(text)
        if match:
            errors.append(
                f"unsupported_hype_comparison: hook contains sensational hype or unsupported comparison ('{match.group(0)}')"
            )
    return errors


def normalize_opening(text: str) -> str:
    """Normalize the opening of a text string for banned phrase detection.

    Strips leading quotation marks (ASCII and Unicode curly quotes),
    dashes, inverted punctuation, and whitespace.
    """
    if not text:
        return ""
    normalized = unicodedata.normalize("NFC", text.strip())
    # Strip leading quotes, punctuation, and spaces
    while normalized and normalized[0] in OPENING_PUNCTUATION_STRIP:
        normalized = normalized[1:].strip()
    return normalized


def check_banned_opening(text: str, banned_openings: Sequence[str]) -> str | None:
    """Check if the text begins with a banned opening pattern.

    Handles leading ASCII/Unicode quotes, punctuation, casing, and Unicode whitespace.
    Ensures occurrences later in the sentence/script are NOT rejected.

    Returns:
        The matched banned pattern string if found, or None.
    """
    cleaned = normalize_opening(text)
    if not cleaned:
        return None

    for pattern in banned_openings:
        pattern_norm = unicodedata.normalize("NFC", pattern.strip())
        if not pattern_norm:
            continue
        regex_std = rf"^{re.escape(pattern_norm)}(?:[^\w\s]+|[\s]+|$)"
        if re.match(regex_std, cleaned, re.IGNORECASE):
            return pattern

    return None


def count_words(text: str) -> int:
    """Count words in spoken dialogue using clean word boundary matching."""
    if not text or not text.strip():
        return 0
    words = re.findall(r"\b[\w'-]+\b", text)
    return len(words)


def check_word_count(
    text: str,
    min_words: int = 4,
    max_words: int = 25,
) -> tuple[bool, int, str | None]:
    """Check if dialogue length is bounded and non-empty.

    Returns:
        (is_valid, word_count, error_reason)
    """
    if not text or not text.strip():
        return False, 0, "empty_text"

    n_words = count_words(text)
    if n_words < min_words:
        return False, n_words, f"too_short: {n_words} words (min {min_words})"
    if n_words > max_words:
        return False, n_words, f"overlong_text: {n_words} words (max {max_words})"

    return True, n_words, None


def normalize_for_duplicate_check(text: str) -> str:
    """Normalize hook text for duplicate comparison."""
    norm = unicodedata.normalize("NFC", text.lower())
    norm = re.sub(r"[^\w\s]", "", norm)
    return re.sub(r"\s+", " ", norm).strip()


def check_claim_integrity(
    claim_references: Sequence[str],
    valid_claim_ids: set[str],
) -> list[str]:
    """Return all claim IDs in references that are missing from the valid set."""
    return [cid for cid in claim_references if cid not in valid_claim_ids]


def check_qualification_mismatch(
    hook: HookCandidateDraft,
    research_packet: ResearchPacket,
) -> list[str]:
    """Identify factual mismatches between hook assertions and research qualifications.

    Checks:
    1. References to unsupported or contradicted claims.
    2. Operational hardware assertions for items qualified as proposals or prototypes.
    """
    errors: list[str] = []
    claim_map: dict[str, ClaimEvidence] = {c.claim_id: c for c in research_packet.claim_ledger}
    if research_packet.central_claim.claim_id not in claim_map:
        claim_map[research_packet.central_claim.claim_id] = research_packet.central_claim

    hook_text_lower = hook.text.lower()

    for cid in hook.claim_references:
        claim = claim_map.get(cid)
        if not claim:
            continue

        # Check support status
        if claim.status in (EvidenceStatus.UNSUPPORTED, EvidenceStatus.CONTRADICTED):
            errors.append(f"unsupported_claim_referenced: {cid} has status '{claim.status}'")

        # Check qualification mismatch (e.g. theoretical proposal claimed as deployed reality)
        full_context = " ".join(
            filter(None, [claim.qualification, claim.uncertainty_notes, claim.claim_text])
        ).lower()

        has_speculative_marker = any(k in full_context for k in QUALIFICATION_KEYWORDS)
        if has_speculative_marker:
            # If the hook asserts operational certainty without passing qualification
            has_operational_assertion = any(
                op in hook_text_lower for op in OPERATIONAL_ASSERTION_KEYWORDS
            )
            qualification_survived = bool(
                (
                    hook.qualification
                    and any(k in hook.qualification.lower() for k in QUALIFICATION_KEYWORDS)
                )
                or any(k in hook_text_lower for k in QUALIFICATION_KEYWORDS)
            )

            if has_operational_assertion:
                errors.append(
                    f"qualification_mismatch: {cid} is qualified as speculative/proposal, "
                    f"but hook asserts operational reality without required qualification"
                )
            elif not qualification_survived and (
                claim.qualification
                and any(
                    k in claim.qualification.lower()
                    for k in ("simulation", "proposal", "concept", "prototype", "theoretical")
                )
            ):
                errors.append(
                    f"missing_mandatory_qualifier: {cid} carries mandatory qualifier '{claim.qualification}', "
                    f"which was omitted from hook text and qualification"
                )

    return errors


def validate_hook_candidate(
    hook: HookCandidateDraft,
    research_packet: ResearchPacket,
    banned_openings: Sequence[str],
    min_words: int = 4,
    max_words: int = 25,
    seen_texts: set[str] | None = None,
) -> tuple[bool, list[str]]:
    """Execute complete deterministic Python validation on a single hook draft.

    Returns:
        (is_valid, list_of_rejection_reasons)
    """
    reasons: list[str] = []

    # 1. Banned opening check
    banned = check_banned_opening(hook.text, banned_openings)
    if banned:
        reasons.append(f"banned_opening: starts with '{banned}'")

    # 2. Word count check
    is_valid_len, count, len_err = check_word_count(
        hook.text, min_words=min_words, max_words=max_words
    )
    if not is_valid_len and len_err:
        reasons.append(len_err)

    # 3. Duplicate check
    norm_text = normalize_for_duplicate_check(hook.text)
    if seen_texts is not None:
        if norm_text in seen_texts:
            reasons.append("duplicate_hook: identical or near-identical to another option")
        else:
            seen_texts.add(norm_text)

    # 4. Claim reference integrity check
    valid_ids = {c.claim_id for c in research_packet.claim_ledger}
    valid_ids.add(research_packet.central_claim.claim_id)
    unknown_ids = check_claim_integrity(hook.claim_references, valid_ids)
    if unknown_ids:
        reasons.append(f"unknown_claim_references: {', '.join(unknown_ids)}")

    # 5. Qualification mismatch check
    qual_mismatches = check_qualification_mismatch(hook, research_packet)
    reasons.extend(qual_mismatches)

    # 6. Hype and unsupported comparison check
    hype_errors = check_hype_and_unsupported_comparisons(hook.text)
    reasons.extend(hype_errors)

    return len(reasons) == 0, reasons
