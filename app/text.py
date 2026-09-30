"""Unicode-aware canonical tokenization, phrase matching, and timing utilities.

Preserves original narration spans, canonicalizes typography (curly apostrophes,
whitespace variants, hyphens/dashes), protects numeric representations, and
re-anchors phrase triggers without LLM retries.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass


@dataclass(frozen=True)
class Token:
    """A single token extracted from raw narration with exact span references."""

    original_text: str
    normalized_text: str
    start_char: int
    end_char: int
    token_index: int


@dataclass(frozen=True)
class TokenMatch:
    """A contiguous token match in raw narration with character and token spans."""

    token_start: int
    token_end: int
    char_start: int
    char_end: int
    matched_text: str


# Regex matching:
# 1. Signed numbers, decimals, and scientific notation (preceded by non-word or start)
# 2. Words with internal apostrophes (straight or curly)
_TOKEN_PATTERN = re.compile(
    r"(?<!\w)[+-]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?(?!\w)|[^\W\d_]+(?:['’‘][^\W\d_]+)*",
    re.UNICODE,
)


def normalize_token_text(raw: str) -> str:
    """Canonicalize token text for comparison: NFKC normalization, straight apostrophe, casefolded."""
    nfkc = unicodedata.normalize("NFKC", raw)
    standard_apos = nfkc.replace("’", "'").replace("‘", "'")
    return standard_apos.casefold()


def tokenize(text: str) -> list[Token]:
    """Extract discrete, span-preserving tokens from raw narration text.

    Treats commas, whitespace variants (spaces, newlines, nonbreaking spaces),
    and inter-word hyphens/dashes as boundaries without conflating or joining words.
    Preserves exact character offsets [start_char, end_char] into original text.
    """
    if not text:
        return []

    tokens: list[Token] = []
    for idx, match in enumerate(_TOKEN_PATTERN.finditer(text)):
        orig = match.group(0)
        norm = normalize_token_text(orig)
        tokens.append(
            Token(
                original_text=orig,
                normalized_text=norm,
                start_char=match.start(),
                end_char=match.end(),
                token_index=idx,
            )
        )
    return tokens


def count_words(text: str) -> int:
    """Return the number of speech tokens in the narration."""
    return len(tokenize(text))


def calculate_estimated_duration(word_count: int, target_wpm: int = 155) -> float:
    """Calculate estimated spoken duration in seconds.

    Formula: estimated_duration_seconds = (word_count / target_wpm) * 60.0
    Protects against zero or negative target_wpm.
    """
    if target_wpm <= 0:
        raise ValueError(f"target_wpm must be positive, got: {target_wpm}")
    if word_count < 0:
        raise ValueError(f"word_count cannot be negative, got: {word_count}")
    return round((word_count / float(target_wpm)) * 60.0, 2)


def find_phrase_matches(narration: str, trigger: str) -> list[TokenMatch]:
    """Find all contiguous token matches of trigger in narration.

    Matches token sequences on normalized form, but returns spans mapping
    directly to the original narration.

    Raises:
        ValueError: If trigger contains zero tokens (empty or punctuation-only).
    """
    trigger_tokens = tokenize(trigger)
    if not trigger_tokens:
        raise ValueError("Spoken phrase trigger cannot be empty or contain only punctuation.")

    narration_tokens = tokenize(narration)
    if not narration_tokens or len(narration_tokens) < len(trigger_tokens):
        return []

    target_norms = [t.normalized_text for t in trigger_tokens]
    seq_len = len(target_norms)
    matches: list[TokenMatch] = []

    for i in range(len(narration_tokens) - seq_len + 1):
        window_norms = [narration_tokens[i + j].normalized_text for j in range(seq_len)]
        if window_norms == target_norms:
            first_tok = narration_tokens[i]
            last_tok = narration_tokens[i + seq_len - 1]
            c_start = first_tok.start_char
            c_end = last_tok.end_char
            matched_slice = narration[c_start:c_end]
            matches.append(
                TokenMatch(
                    token_start=i,
                    token_end=i + seq_len - 1,
                    char_start=c_start,
                    char_end=c_end,
                    matched_text=matched_slice,
                )
            )

    return matches


def reanchor_phrase_trigger(
    narration: str,
    trigger: str,
) -> tuple[str, int, int, int, int]:
    """Re-anchor a spoken phrase trigger to its exact original narration slice.

    When the trigger matches uniquely, rewrites the stored trigger to the exact
    original narration substring and extracts offsets without consuming an LLM retry.

    Returns:
        Tuple of (matched_text, token_start, token_end, char_start, char_end)

    Raises:
        ValueError: If trigger has no matches or multiple ambiguous matches.
    """
    matches = find_phrase_matches(narration, trigger)
    if not matches:
        raise ValueError(f"Trigger phrase '{trigger}' not found in script narration.")
    if len(matches) > 1:
        raise ValueError(
            f"Trigger phrase '{trigger}' is ambiguous: matches {len(matches)} times in narration."
        )

    m = matches[0]
    return (m.matched_text, m.token_start, m.token_end, m.char_start, m.char_end)


def reanchor_phrase_trigger_disambiguated(
    narration: str,
    trigger: str,
    min_token_offset: int = 0,
) -> tuple[str, int, int, int, int]:
    """Re-anchor a spoken phrase trigger with chronological token offset disambiguation.

    When multiple matches exist for a repeated trigger phrase, selects the first match
    occurring at or after min_token_offset, preserving chronological scene ordering.
    """
    matches = find_phrase_matches(narration, trigger)
    if not matches:
        raise ValueError(f"Trigger phrase '{trigger}' not found in script narration.")

    valid_matches = [m for m in matches if m.token_start >= min_token_offset]
    if not valid_matches:
        valid_matches = matches

    m = valid_matches[0]
    return (m.matched_text, m.token_start, m.token_end, m.char_start, m.char_end)


def normalize_spoken_text(text: str) -> str:
    """Normalize text for consistent speech tokenization, duration calculation, and TTS alignment.

    Expands common scientific symbols, abbreviations, and typography:
    - Temperature: 430°C / 430C -> 430 degrees Celsius, 300K -> 300 Kelvin
    - Percentages: 5% -> 5 percent
    - Units: km/s -> kilometers per second, km -> kilometers, nm -> nanometers, AU -> astronomical units
    - Typography: em/en dashes (— / –) to spaces, curly quotes to straight quotes, ellipsis to ...
    - NFKC normalization for accented and mathematical Unicode characters
    """
    if not text:
        return ""

    # 1. NFKC normalization
    normalized = unicodedata.normalize("NFKC", text)

    # 2. Typography normalization
    normalized = normalized.replace("—", " ").replace("–", " ")
    normalized = normalized.replace("’", "'").replace("‘", "'")
    normalized = normalized.replace("“", '"').replace("”", '"')
    normalized = normalized.replace("…", "...")

    # 3. Scientific and unit symbol expansions
    normalized = re.sub(r"(?<=\d)\s*°\s*C\b", " degrees Celsius", normalized)
    normalized = re.sub(r"(?<=\d)\s*C\b(?!\w)", " degrees Celsius", normalized)
    normalized = re.sub(r"(?<=\d)\s*K\b(?!\w)", " Kelvin", normalized)
    normalized = re.sub(r"(?<=\d)\s*%", " percent", normalized)
    normalized = re.sub(r"(?<=\d)\s*km/s\b|\bkm/s\b", " kilometers per second", normalized)
    normalized = re.sub(r"(?<=\d)\s*km\b(?!\s*/\s*s)|\bkm\b(?!\s*/\s*s)", " kilometers", normalized)
    normalized = re.sub(r"(?<=\d)\s*nm\b|\bnm\b", " nanometers", normalized)
    normalized = re.sub(r"(?<=\d)\s*AU\b|\bAU\b", " astronomical units", normalized)
    normalized = re.sub(
        r"(?<=\d)\s*M_sun\b|\bM_sun\b|(?<=\d)\s*M☉\b|\bM☉\b", " solar masses", normalized
    )

    # Collapse multiple spaces
    normalized = re.sub(r"[ \t]+", " ", normalized).strip()
    return normalized
