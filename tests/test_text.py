"""Tests for Unicode tokenization, phrase trigger matching, and text utilities."""

from __future__ import annotations

import pytest

from app.models.base import generate_candidate_id, generate_project_id, normalize_canonical_url
from app.text import (
    calculate_estimated_duration,
    count_words,
    find_phrase_matches,
    reanchor_phrase_trigger,
)


def test_matcher_case_engineers_comma() -> None:
    """Verify 'Engineers, building in secret' matches 'Engineers building in'."""
    narration = "Engineers, building in secret, constructed the orbital ring."
    trigger = "Engineers building in"

    matches = find_phrase_matches(narration, trigger)
    assert len(matches) == 1
    m = matches[0]
    assert m.matched_text == "Engineers, building in"
    assert m.char_start == 0
    assert m.char_end == 22
    assert narration[m.char_start : m.char_end] == "Engineers, building in"


def test_matcher_case_curly_and_straight_apostrophe() -> None:
    """Verify curly and straight forms of Earth's hostile surface match."""
    # Narration with curly apostrophe (U+2019)
    narration = "Under Earth’s hostile surface, liquid oceans churn."
    # Trigger with straight apostrophe
    trigger = "Earth's hostile surface"

    matches = find_phrase_matches(narration, trigger)
    assert len(matches) == 1
    assert matches[0].matched_text == "Earth’s hostile surface"

    # Reverse: narration with straight, trigger with curly
    narration_straight = "Under Earth's hostile surface, liquid oceans churn."
    trigger_curly = "Earth’s hostile surface"
    matches_rev = find_phrase_matches(narration_straight, trigger_curly)
    assert len(matches_rev) == 1
    assert matches_rev[0].matched_text == "Earth's hostile surface"


def test_matcher_case_hyphen_boundary() -> None:
    """Verify 'high-pressure engines fail' matches 'high pressure engines'."""
    narration = "When high-pressure engines fail, catastrophic failure follows."
    trigger = "high pressure engines"

    matches = find_phrase_matches(narration, trigger)
    assert len(matches) == 1
    assert matches[0].matched_text == "high-pressure engines"
    assert narration[matches[0].char_start : matches[0].char_end] == "high-pressure engines"


def test_matcher_case_whitespace_and_newlines() -> None:
    """Verify repeated spaces, newlines, and nonbreaking spaces are equivalent."""
    narration = "Beyond  the\n\nfrontier\u00a0of deep   space lies a megastructure."
    trigger = "Beyond the frontier of deep space"

    matches = find_phrase_matches(narration, trigger)
    assert len(matches) == 1
    assert matches[0].matched_text == "Beyond  the\n\nfrontier\u00a0of deep   space"


def test_matcher_case_substring_exclusion() -> None:
    """Verify 'pressure' does not match inside 'depressurization'."""
    narration = "Rapid depressurization compromised the hull."
    trigger = "pressure"

    matches = find_phrase_matches(narration, trigger)
    assert len(matches) == 0


def test_matcher_case_decimal_distinction() -> None:
    """Verify 3.5 does not match 35."""
    narration = "The probe traveled 3.5 light years."
    trigger = "traveled 35 light"

    matches = find_phrase_matches(narration, trigger)
    assert len(matches) == 0

    # Matching 3.5 directly works
    matches_exact = find_phrase_matches(narration, "traveled 3.5 light")
    assert len(matches_exact) == 1


def test_matcher_case_negative_number_distinction() -> None:
    """Verify -5 does not match 5."""
    narration = "The sensor recorded -5 degrees Celsius."
    trigger = "recorded 5 degrees"

    matches = find_phrase_matches(narration, trigger)
    assert len(matches) == 0

    matches_neg = find_phrase_matches(narration, "recorded -5 degrees")
    assert len(matches_neg) == 1
    assert matches_neg[0].matched_text == "recorded -5 degrees"


def test_matcher_case_repeated_phrase_returns_all_spans() -> None:
    """Verify repeated matching phrases return all distinct spans."""
    narration = "The fusion reactor ignited. Decades later, the fusion reactor collapsed."
    trigger = "the fusion reactor"

    matches = find_phrase_matches(narration, trigger)
    assert len(matches) == 2
    assert matches[0].token_start == 0
    assert matches[0].token_end == 2
    assert matches[0].matched_text == "The fusion reactor"

    assert matches[1].token_start == 6
    assert matches[1].token_end == 8
    assert matches[1].matched_text == "the fusion reactor"


def test_matcher_case_rejection_empty_or_punctuation_only() -> None:
    """Verify empty or punctuation-only triggers are rejected."""
    with pytest.raises(ValueError, match="cannot be empty or contain only punctuation"):
        find_phrase_matches("Any script narration text.", "")

    with pytest.raises(ValueError, match="cannot be empty or contain only punctuation"):
        find_phrase_matches("Any script narration text.", ",,, !? --")


def test_reanchor_phrase_trigger_unique() -> None:
    """Verify reanchor_phrase_trigger returns original slice and offsets for unique match."""
    narration = "In the deep void, stars collapse into black holes."
    trigger = "stars collapse into"

    matched_text, t_start, t_end, c_start, c_end = reanchor_phrase_trigger(narration, trigger)
    assert matched_text == "stars collapse into"
    assert t_start == 4
    assert t_end == 6
    assert narration[c_start:c_end] == matched_text


def test_reanchor_phrase_trigger_ambiguous_fails() -> None:
    """Verify ambiguous triggers raise ValueError."""
    narration = "Warning: reactor hot. Warning: reactor hot."
    with pytest.raises(ValueError, match="ambiguous: matches 2 times"):
        reanchor_phrase_trigger(narration, "reactor hot")


def test_reanchor_phrase_trigger_not_found_fails() -> None:
    """Verify missing triggers raise ValueError."""
    narration = "This is a quiet day on the space station."
    with pytest.raises(ValueError, match="not found in script narration"):
        reanchor_phrase_trigger(narration, "supernova explosion")


def test_word_count_and_timing() -> None:
    """Verify word count and estimated duration calculations."""
    text = "One two three four five six seven eight nine ten."
    wc = count_words(text)
    assert wc == 10

    # 10 words at 155 WPM = (10 / 155) * 60 = 3.87 seconds
    duration = calculate_estimated_duration(wc, target_wpm=155)
    assert duration == 3.87

    with pytest.raises(ValueError, match="target_wpm must be positive"):
        calculate_estimated_duration(10, target_wpm=0)

    with pytest.raises(ValueError, match="target_wpm must be positive"):
        calculate_estimated_duration(10, target_wpm=-50)


def test_url_normalization_and_candidate_id() -> None:
    """Verify deterministic candidate ID generation from normalized URLs."""
    url1 = "https://EXAMPLE.COM:443/research/paper/?b=2&a=1#section1"
    url2 = "https://example.com/research/paper?a=1&b=2"

    norm1 = normalize_canonical_url(url1)
    norm2 = normalize_canonical_url(url2)
    assert norm1 == norm2
    assert norm1 == "https://example.com/research/paper?a=1&b=2"

    id1 = generate_candidate_id(url1)
    id2 = generate_candidate_id(url2)
    assert id1 == id2
    assert id1.startswith("cand_")

    proj_id = generate_project_id()
    assert proj_id.startswith("proj_")
