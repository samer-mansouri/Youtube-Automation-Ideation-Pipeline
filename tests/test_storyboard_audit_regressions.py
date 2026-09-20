"""Automated named regressions for storyboard audit and trigger repair invariants."""

from __future__ import annotations

from app.models.research import ClaimEvidence, EvidenceStatus, ResearchPacket
from app.models.scene import DepictionType, FocusPoint, SceneDraft, VisualRole
from app.text import reanchor_phrase_trigger
from app.validation.storyboard_audit import audit_storyboard_facts


def _make_packet(
    claim_text: str = "Gliese 486 b is a hot rocky super-Earth exoplanet.",
) -> ResearchPacket:
    claim = ClaimEvidence(claim_id="c1", claim_text=claim_text, status=EvidenceStatus.SUPPORTED)
    return ResearchPacket(
        candidate_id="cand_test", central_claim=claim, claim_ledger=[claim], decision="proceed"
    )


def test_storyboard_gas_giant_depiction_of_rocky_super_earth_fails():
    """1. Verify gas giant visual prompt for a rocky super-Earth fails with ERR_STORYBOARD_CLASS_CONTRADICTION."""
    scene = SceneDraft(
        scene_id=1,
        spoken_phrase_trigger="Swirling gas giant atmosphere",
        token_start_offset=0,
        token_end_offset=4,
        char_start_offset=0,
        char_end_offset=30,
        visual_role=VisualRole.ESTABLISHING,
        focus_point=FocusPoint.CENTER,
        depiction_type=DepictionType.CONCEPTUAL_VISUALIZATION,
        image_prompt="Massive gas giant exoplanet with thick swirling hydrogen bands",
        scientific_cautions=[],
    )
    issues = audit_storyboard_facts([scene], research_packet=_make_packet())
    assert any(i.code == "ERR_STORYBOARD_CLASS_CONTRADICTION" for i in issues)


def test_storyboard_unsupported_glowing_core_fails():
    """2. Verify unsupported glowing core visual prompt fails with ERR_STORYBOARD_UNQUALIFIED_SPECULATION."""
    scene = SceneDraft(
        scene_id=1,
        spoken_phrase_trigger="Deep interior",
        token_start_offset=0,
        token_end_offset=2,
        char_start_offset=0,
        char_end_offset=13,
        visual_role=VisualRole.DETAIL,
        focus_point=FocusPoint.CENTER,
        depiction_type=DepictionType.CONCEPTUAL_VISUALIZATION,
        image_prompt="Cross-section showing glowing core inside planetary crust",
        scientific_cautions=[],
    )
    issues = audit_storyboard_facts([scene], research_packet=_make_packet())
    assert any(i.code == "ERR_STORYBOARD_UNQUALIFIED_SPECULATION" for i in issues)


def test_storyboard_unknown_atmospheric_composition_fails():
    """3. Verify unknown atmospheric composition presented as measured fails with ERR_STORYBOARD_UNQUALIFIED_SPECULATION."""
    scene = SceneDraft(
        scene_id=1,
        spoken_phrase_trigger="Atmospheric scan",
        token_start_offset=0,
        token_end_offset=2,
        char_start_offset=0,
        char_end_offset=16,
        visual_role=VisualRole.DETAIL,
        focus_point=FocusPoint.CENTER,
        depiction_type=DepictionType.CONCEPTUAL_VISUALIZATION,
        image_prompt="Detailed readout showing unknown composition measured precisely",
        scientific_cautions=[],
    )
    issues = audit_storyboard_facts([scene], research_packet=_make_packet())
    assert any(i.code == "ERR_STORYBOARD_UNQUALIFIED_SPECULATION" for i in issues)


def test_storyboard_unlabeled_laboratory_imagery_fails():
    """4. Verify laboratory/observatory visual setting without illustrative label fails with ERR_STORYBOARD_UNQUALIFIED_LAB_SCENE."""
    scene = SceneDraft(
        scene_id=1,
        spoken_phrase_trigger="Researchers analyze data",
        token_start_offset=0,
        token_end_offset=3,
        char_start_offset=0,
        char_end_offset=23,
        visual_role=VisualRole.DETAIL,
        focus_point=FocusPoint.CENTER,
        depiction_type=DepictionType.CONCEPTUAL_VISUALIZATION,
        image_prompt="Scientists in a futuristic observatory examining holographic displays",
        scientific_cautions=[],
    )
    issues = audit_storyboard_facts([scene], research_packet=_make_packet())
    assert any(i.code == "ERR_STORYBOARD_UNQUALIFIED_LAB_SCENE" for i in issues)


def test_storyboard_valid_labeled_laboratory_imagery_passes():
    """5. Verify laboratory imagery with explicit illustrative caution passes factual audit."""
    scene = SceneDraft(
        scene_id=1,
        spoken_phrase_trigger="Researchers analyze data",
        token_start_offset=0,
        token_end_offset=3,
        char_start_offset=0,
        char_end_offset=23,
        visual_role=VisualRole.DETAIL,
        focus_point=FocusPoint.CENTER,
        depiction_type=DepictionType.CONCEPTUAL_VISUALIZATION,
        image_prompt="Scientists in a futuristic observatory examining holographic displays",
        scientific_cautions=[
            "Provides illustrative narrative framing, not direct observational data"
        ],
    )
    issues = audit_storyboard_facts([scene], research_packet=_make_packet())
    assert not any(i.code == "ERR_STORYBOARD_UNQUALIFIED_LAB_SCENE" for i in issues)


def test_storyboard_repaired_trigger_exact_contiguous_span():
    """6. Verify repaired triggers map to an exact contiguous normalized narration span."""
    narration = "Water vapor glows red across the surface of Gliese 486 b."
    trigger = "water vapor glows"

    matched, token_start, token_end, char_start, char_end = reanchor_phrase_trigger(
        narration, trigger
    )
    assert matched == "Water vapor glows"
    assert narration[char_start:char_end] == "Water vapor glows"


def test_storyboard_repaired_token_and_character_offsets_recomputed():
    """7. Verify repaired token and character offsets are recomputed accurately."""
    narration = "Deep space telescopes observe distant exoplanet transit."
    trigger = "telescopes observe distant"

    matched, token_start, token_end, char_start, char_end = reanchor_phrase_trigger(
        narration, trigger
    )
    assert matched == "telescopes observe distant"
    assert token_start == 2
    assert token_end == 4
    assert char_start == 11
    assert char_end == 37
    assert narration[char_start:char_end] == "telescopes observe distant"
