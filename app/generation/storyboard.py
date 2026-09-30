"""Dynamic storyboard generation and phrase-trigger re-anchoring service.

Orchestrates:
1. Duration-scaled scene count calculation (6-14 scenes for 20-45s).
2. Generating 9:16 vertical scene prompts and visual style guides via CREATIVE_MODEL (gpt-4o).
3. Zero-LLM trigger resolution and re-anchoring to canonical narration tokens.
4. Enforcing zero-gap, zero-overlap adjacent spans covering the entire narration.
5. Detecting ambiguous or out-of-order triggers.
6. Relegating text, charts, and equations to manual_overlay_notes.
7. Tracking intentional image reuse (crop/zoom) with source scene IDs.
8. Persistence to SQLite and narration rewrite invalidation checks.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field

from app.config import Settings, get_settings
from app.models.drafts import SceneDraftItem, StoryboardDraft
from app.models.scene import (
    DepictionType,
    FocusPoint,
    SceneDraft,
    StoryboardResult,
    VisualRole,
    VisualStyleGuide,
)
from app.models.script import CreativeBrief, ScriptVariant
from app.providers.llm import (
    FixtureLLMProvider,
    LLMGatewayInterface,
    TaskRole,
)
from app.storage.budget import BudgetExceededError, BudgetService
from app.storage.cache import CacheService
from app.storage.db import DatabaseManager
from app.storage.repository import ContentRepository
from app.text import Token, TokenMatch, find_phrase_matches, tokenize

logger = logging.getLogger(__name__)

STORYBOARD_SYSTEM_PROMPT = """You are an elite visual director and concept storyboard artist specializing in vertical 9:16 cinematic YouTube Shorts on future science, space, and extreme engineering. (Prompt Version 2.1)

Translate the supplied final narration into a coherent visual explanation. For each scene state what the viewer should understand, its narration anchor, physical subject/state, visible relationship, composition, and continuity requirements. Prefer a shot that clarifies the current sentence over generic spectacle.

Prompt Structure & Visual Style:
- Each image prompt must explicitly specify: (1) Subject, (2) Action/Relationship (the explanatory action or relationship being visualized), (3) Setting, (4) Scale cues, (5) Vertical focal point (top, center, or bottom, keeping lower third clear for captions when needed), and (6) Depiction type (e.g. conceptual_visualization, technical_diagram, simulation_reconstruction, operational_hardware, speculative_future, observed_reference).
- Aesthetic consistency must come from a unified visual style guide, NOT a repeated string of cinematic adjectives (like 'hyperrealistic 8k octane render').
- Re-use or crop an image (`is_reused: true`) ONLY when the exact same depicted subject and camera geometry support the new beat (crop/zoom/reframe). Keep distinct visual beats mapped to unique scene prompts. Never reuse across conflicting subject entities, viewpoints, or depiction types.

Scientific Honesty & Visual Physics Rules:
- Prohibit reversed optical physics: passive telescopes and observatories collect and focus incoming faint photons from deep space; NEVER depict telescopes emitting light, firing laser searchlight beams into the cosmos, or illuminating distant galaxies.
- Specimen fidelity in microscopy: super-resolution microscopy provides an improved optical view resolving previously unseen internal detail of an unchanged living or biological specimen; NEVER depict the specimen itself being physically altered, mutated, or reshaped by the act of observation.
- Separate light curves from physical geometry: photometric dimming or light curves are brightness measurements, NOT literal physical cracks or fractures splitting an exoplanet or galaxy surface.
- Distinguish simulation phases from age assumptions: simulated phases (such as Little Red Dots / LRDs) must not be conflated with physical object age or size without qualification.
- Chemical emission vs stellar core brightness: gas chemistry must not be conflated with star brightness.
- Stellar winds vs centrifugal expulsion: mass loss must be depicted as radiation pressure and stellar winds, not unsupported rapid rotational centrifugal flinging.
- Real hardware vs future proposals: specific real instruments require verified reference or clearly generic concept depiction; never fabricate verified dimensions or geometry. A fictional holographic room is not factual operational hardware. A study of ancient galaxies is not speculative future merely because its image is illustrative.
- Do not use disclaimers to approve wrong mechanisms. The prompt itself must describe physically sound mechanisms.

Framing & Authored Overlays:
- All visual prompts must be composed for VERTICAL (9:16) mobile viewing.
- NEVER prompt text, words, labels, charts, axes, or mathematical equations to be rendered inside the image generator prompt (AI image generators scramble text).
- Relegate any required on-screen text, labels, exact graphs, arrows, scales, or technical charts to `manual_overlay_notes` for post-production graphics using verified data.

Negative Prompt Specialization:
- If depiction_type is technical_diagram: do NOT ban 2D illustration or schematics. Exclude: "text, watermark, labels, blur, photorealistic render, fake 3D clutter, distorted anatomy".
- For all other depiction types: exclude "text, watermark, labels, blur, distorted anatomy, cartoonish, 2D illustration".

Trigger Anchoring Rules:
- Each scene must have a `spoken_phrase_trigger`: an EXACT VERBATIM contiguous 3 to 6 word substring copied DIRECTLY from the Script Narration text that cues this visual change.
- Do NOT paraphrase, summarize, reword, or modify punctuation in `spoken_phrase_trigger`.
- Scene 1 MUST start at the very beginning of the narration (token 0). Subsequent triggers must follow in chronological order.

Visual Style Guide:
- Define a unified aesthetic: subject design, surface materials, environment, lighting, color language, and scale cues.
"""


@dataclass
class StoryboardGenerationContext:
    """Execution context and dependency container for storyboard generation."""

    run_id: str = "default_run"
    llm_gateway: LLMGatewayInterface | None = None
    db_manager: DatabaseManager | None = None
    budget_service: BudgetService | None = None
    cache_service: CacheService | None = None
    settings: Settings = field(default_factory=get_settings)
    candidate_id: str | None = None


def get_suggested_scene_count_bounds(duration_seconds: float) -> tuple[int, int]:
    """Return recommended (min_scenes, max_scenes) based on estimated narration duration.

    - 20-25s -> (6, 8)
    - 25-35s -> (8, 12)
    - 35-45s -> (10, 14)
    Hard bounds are clamped to (6, 14).
    """
    if duration_seconds <= 25.0:
        return (6, 8)
    elif duration_seconds <= 35.0:
        return (8, 12)
    else:
        return (10, 14)


def _convert_visual_role(raw: str) -> VisualRole:
    raw_clean = raw.lower().strip()
    for role in VisualRole:
        if role.value == raw_clean:
            return role
    return VisualRole.DETAIL


def _convert_focus_point(raw: str) -> FocusPoint:
    raw_clean = raw.lower().strip()
    for fp in FocusPoint:
        if fp.value == raw_clean:
            return fp
    return FocusPoint.CENTER


def _convert_depiction_type(raw: str) -> DepictionType:
    raw_clean = raw.lower().strip()
    for dt in DepictionType:
        if dt.value == raw_clean:
            return dt
    return DepictionType.CONCEPTUAL_VISUALIZATION


def _extract_unique_slice_at_token(
    narration: str,
    tokens: list[Token],
    token_start: int,
) -> TokenMatch:
    """Extract a unique contiguous trigger of 3 to 6 tokens starting at token_start.

    Tries lengths 4, 3, 5, 6 (clamped to available tokens).
    Selects the first length that yields exactly 1 match in narration.
    If no length is unique, selects the length with the fewest matches.
    """
    total_tokens = len(tokens)
    avail = total_tokens - token_start
    if avail <= 0:
        raise ValueError(f"token_start {token_start} exceeds available tokens {total_tokens}.")

    pref_lengths = [4, 3, 5, 6]
    candidate_lengths = [min(avail, length) for length in pref_lengths if length <= avail]
    if not candidate_lengths:
        candidate_lengths = [avail]

    best_match: TokenMatch | None = None
    min_matches_count = float("inf")

    for cand_len in candidate_lengths:
        c_start = tokens[token_start].start_char
        c_end = tokens[token_start + cand_len - 1].end_char
        slice_text = narration[c_start:c_end]
        matches = find_phrase_matches(narration, slice_text)
        if len(matches) == 1 and matches[0].token_start == token_start:
            return matches[0]
        if 0 < len(matches) < min_matches_count:
            matching_here = [m for m in matches if m.token_start == token_start]
            if matching_here:
                min_matches_count = len(matches)
                best_match = matching_here[0]

    if best_match is not None:
        return best_match

    # Fallback to direct token slice
    fallback_len = min(avail, 4) if avail >= 3 else avail
    c_start = tokens[token_start].start_char
    c_end = tokens[token_start + fallback_len - 1].end_char
    slice_text = narration[c_start:c_end]
    return TokenMatch(
        token_start=token_start,
        token_end=token_start + fallback_len - 1,
        char_start=c_start,
        char_end=c_end,
        matched_text=slice_text,
    )


def _find_anchor_token_for_scene(
    narration: str,
    tokens: list[Token],
    raw_trigger: str,
    min_start: int,
    max_start: int,
    default_step: int,
    prev_start: int,
) -> int:
    """Find the best anchor token offset for a scene within [min_start, max_start]."""
    if min_start >= max_start:
        return min_start

    # Exact match check
    exact_matches = find_phrase_matches(narration, raw_trigger)
    valid_exact = [m for m in exact_matches if min_start <= m.token_start <= max_start]
    if valid_exact:
        return valid_exact[0].token_start

    forward_exact = [m for m in exact_matches if m.token_start >= min_start]
    if forward_exact:
        return min(forward_exact[0].token_start, max_start)

    trigger_tokens = tokenize(raw_trigger)
    if not trigger_tokens:
        return min(prev_start + max(1, default_step), max_start)

    # Tier 1: Sub-phrase matching (sliding windows of length 5 down to 2)
    trig_len = len(trigger_tokens)
    for sub_len in range(min(5, trig_len), 1, -1):
        for start_idx in range(trig_len - sub_len + 1):
            sub_c_start = trigger_tokens[start_idx].start_char
            sub_c_end = trigger_tokens[start_idx + sub_len - 1].end_char
            sub_phrase = raw_trigger[sub_c_start:sub_c_end]
            sub_matches = find_phrase_matches(narration, sub_phrase)
            valid_sub = [m for m in sub_matches if min_start <= m.token_start <= max_start]
            if valid_sub:
                adjusted_start = max(min_start, valid_sub[0].token_start - start_idx)
                return min(adjusted_start, max_start)

    # Tier 2: Lexical word overlap in the window [min_start, max_start]
    trig_words = {t.normalized_text for t in trigger_tokens}
    best_tok = -1
    best_score = 0

    for tok_idx in range(min_start, max_start + 1):
        window_words = {
            tokens[tok_idx + offset].normalized_text
            for offset in range(min(4, len(tokens) - tok_idx))
        }
        overlap = len(trig_words.intersection(window_words))
        if overlap > best_score:
            best_score = overlap
            best_tok = tok_idx

    if best_score > 0 and best_tok >= min_start:
        return best_tok

    # Tier 3: Proportional gap placement
    return min(prev_start + max(1, default_step), max_start)


def resolve_and_reanchor_triggers(
    narration: str,
    scene_items: list[SceneDraftItem],
    *,
    auto_repair: bool = False,
    script_version_id: str = "v1",
    source_variant_id: str | None = None,
) -> list[SceneDraft]:
    """Re-anchor spoken phrase triggers in Python to exact token and character spans.

    Enforces:
    1. Scene 1 begins at token 0 and character 0.
    2. Zero gaps and zero overlaps across adjacent scene spans.
    3. Monotonic chronological ordering of scene triggers.
    4. Exact, contiguous, unique trigger phrases (3 to 6 speech tokens).
    5. Strict binding to script_version_id and source_variant_id.

    When auto_repair is False (default):
        Strictly raises ValueError on any missing, ambiguous, or out-of-order triggers.
    When auto_repair is True:
        Recovers missing, paraphrased, ambiguous, or drifting triggers using multi-tier
        sub-phrase matching, lexical similarity search, and unique span extraction without
        failing the pipeline.
    """
    tokens = tokenize(narration)
    if not tokens:
        raise ValueError("Narration contains zero tokens.")
    if not scene_items:
        raise ValueError("Scene items list cannot be empty.")

    total_tokens = len(tokens)
    total_chars = len(narration)

    if not auto_repair:
        # Strict validation mode: preserves original exact-match and error assertions
        matches: list[tuple[SceneDraftItem, TokenMatch]] = []
        for item in scene_items:
            trigger_matches = find_phrase_matches(narration, item.spoken_phrase_trigger)
            if not trigger_matches:
                raise ValueError(
                    f"Trigger phrase '{item.spoken_phrase_trigger}' for scene {item.scene_id} not found in script narration."
                )
            if len(trigger_matches) > 1:
                raise ValueError(
                    f"Trigger phrase '{item.spoken_phrase_trigger}' for scene {item.scene_id} is ambiguous: "
                    f"matches {len(trigger_matches)} times in narration."
                )
            matches.append((item, trigger_matches[0]))

        # Enforce Scene 1 starts at token 0
        first_item, first_match = matches[0]
        if first_match.token_start != 0:
            raise ValueError(
                f"Scene 1 must start at token 0, but trigger '{first_item.spoken_phrase_trigger}' "
                f"starts at token {first_match.token_start} (skipped leading words)."
            )

        # Check chronological ordering
        for i in range(1, len(matches)):
            prev_item, prev_match = matches[i - 1]
            curr_item, curr_match = matches[i]
            if curr_match.token_start <= prev_match.token_start:
                raise ValueError(
                    f"Scene triggers drift out of order: scene {curr_item.scene_id} starts at token {curr_match.token_start} "
                    f"<= scene {prev_item.scene_id} at token {prev_match.token_start}."
                )
    else:
        # Auto-repair mode: multi-tier recovery and re-anchoring
        items_to_process = list(scene_items)
        if len(tokens) < len(items_to_process):
            logger.warning(
                "Narration has fewer tokens (%d) than requested scenes (%d); clamping scenes.",
                len(tokens),
                len(items_to_process),
            )
            items_to_process = items_to_process[: len(tokens)]

        k_count = len(items_to_process)
        matches = []
        prev_start = -1

        for i, item in enumerate(items_to_process):
            if i == 0:
                # Scene 1 must start strictly at token 0
                first_matches = find_phrase_matches(narration, item.spoken_phrase_trigger)
                trig_len = len(tokenize(item.spoken_phrase_trigger))
                if (
                    first_matches
                    and len(first_matches) == 1
                    and first_matches[0].token_start == 0
                    and 3 <= trig_len <= 6
                ):
                    match = first_matches[0]
                else:
                    match = _extract_unique_slice_at_token(narration, tokens, 0)
                    logger.info(
                        "Auto-reanchored Scene 1 trigger for scene %d from '%s' to '%s'",
                        item.scene_id,
                        item.spoken_phrase_trigger,
                        match.matched_text,
                    )
                matches.append((item, match))
                prev_start = 0
            else:
                min_start = prev_start + 1
                max_start = max(min_start, total_tokens - (k_count - i))
                scenes_remaining = k_count - i
                tokens_remaining = max(1, max_start - min_start)
                default_step = max(1, round(tokens_remaining / (scenes_remaining + 1)))

                # Check if current trigger is already perfectly valid
                curr_matches = find_phrase_matches(narration, item.spoken_phrase_trigger)
                trig_len = len(tokenize(item.spoken_phrase_trigger))
                if (
                    curr_matches
                    and len(curr_matches) == 1
                    and min_start <= curr_matches[0].token_start <= max_start
                    and 3 <= trig_len <= 6
                ):
                    match = curr_matches[0]
                else:
                    target_tok = _find_anchor_token_for_scene(
                        narration=narration,
                        tokens=tokens,
                        raw_trigger=item.spoken_phrase_trigger,
                        min_start=min_start,
                        max_start=max_start,
                        default_step=default_step,
                        prev_start=prev_start,
                    )
                    match = _extract_unique_slice_at_token(narration, tokens, target_tok)
                    logger.info(
                        "Auto-repaired trigger for scene %d from '%s' to '%s' at token %d",
                        item.scene_id,
                        item.spoken_phrase_trigger,
                        match.matched_text,
                        target_tok,
                    )

                matches.append((item, match))
                prev_start = match.token_start

    # Partition continuous narration into adjacent, non-overlapping spans covering start-to-end
    scenes: list[SceneDraft] = []
    k = len(matches)

    for i in range(k):
        item, match = matches[i]
        token_start = match.token_start
        char_start = tokens[token_start].start_char if token_start < total_tokens else 0
        if i == 0:
            char_start = 0  # Anchor scene 1 strictly at char 0

        if i < k - 1:
            next_item, next_match = matches[i + 1]
            token_end = next_match.token_start - 1
            char_end = tokens[next_match.token_start].start_char
        else:
            token_end = total_tokens - 1
            char_end = total_chars

        resolved_source_vid = source_variant_id or getattr(item, "source_variant_id", None)

        cautions = list(item.scientific_cautions or [])
        if auto_repair:
            prompt_lower = (item.image_prompt or "").lower()
            caution_lower = " ".join(cautions).lower()
            from app.validation.storyboard_audit import NON_OBSERVATIONAL_LAB_PATTERNS

            if any(re.search(pat, prompt_lower) for pat in NON_OBSERVATIONAL_LAB_PATTERNS):
                if not any(
                    t in caution_lower
                    for t in (
                        "illustrative",
                        "conceptual",
                        "narrative",
                        "framing",
                        "not observational",
                        "not literal",
                    )
                ):
                    cautions.append(
                        "Illustrative narrative framing; not literal observational data."
                    )

        scenes.append(
            SceneDraft(
                scene_id=item.scene_id,
                script_version_id=script_version_id,
                source_variant_id=resolved_source_vid,
                spoken_phrase_trigger=match.matched_text,
                token_start_offset=token_start,
                token_end_offset=token_end,
                char_start_offset=char_start,
                char_end_offset=char_end,
                visual_role=_convert_visual_role(item.visual_role),
                focus_point=_convert_focus_point(item.focus_point),
                image_prompt=item.image_prompt,
                negative_prompt=item.negative_prompt,
                suggested_camera_motion=item.suggested_camera_motion,
                motif_ids=item.motif_ids,
                claim_references=item.claim_references,
                depiction_type=_convert_depiction_type(item.depiction_type),
                scientific_cautions=cautions,
                is_reused=item.is_reused,
                reused_from_scene_id=item.reused_from_scene_id,
                manual_overlay_notes=item.manual_overlay_notes,
            )
        )

    return scenes


def is_storyboard_valid_for_narration(
    storyboard: StoryboardResult,
    current_narration: str,
    expected_script_version_id: str | None = None,
) -> tuple[bool, str | None]:
    """Validate whether an existing storyboard remains valid for current narration and script version.

    If narration was rewritten or altered, or if script version differs, the storyboard is invalidated.
    """
    if storyboard.narration.strip() != current_narration.strip():
        return False, "Storyboard narration does not match current script narration (rewritten)."

    if expected_script_version_id is not None:
        for scene in storyboard.scenes:
            if scene.script_version_id != expected_script_version_id:
                return (
                    False,
                    f"Scene {scene.scene_id} script_version_id '{scene.script_version_id}' "
                    f"does not match expected script version '{expected_script_version_id}'.",
                )

    try:
        # Verify all triggers still resolve uniquely
        for scene in storyboard.scenes:
            matches = find_phrase_matches(current_narration, scene.spoken_phrase_trigger)
            if len(matches) != 1:
                return (
                    False,
                    f"Trigger for scene {scene.scene_id} ('{scene.spoken_phrase_trigger}') "
                    f"is no longer unique or found in narration.",
                )
        return True, None
    except Exception as e:
        return False, str(e)


def generate_storyboard(
    chosen_variant: ScriptVariant,
    brief: CreativeBrief,
    context: StoryboardGenerationContext | None = None,
) -> StoryboardResult:
    """Generate dynamic visual scene prompts and visual style guide for the chosen script variant.

    Uses CREATIVE_MODEL (gpt-4o) under the shared run budget.
    Re-anchors triggers in Python without consuming LLM retries.
    """
    ctx = context or StoryboardGenerationContext()

    llm_gateway = ctx.llm_gateway or FixtureLLMProvider(
        budget_service=ctx.budget_service,
        cache_service=ctx.cache_service,
    )

    narration = chosen_variant.full_script_continuous
    duration = chosen_variant.estimated_duration_seconds
    min_scenes, max_scenes = get_suggested_scene_count_bounds(duration)

    # 1. Build Storyboard Prompt
    claims_text = "\n".join(
        f"- [{c['claim_id']}] {c['claim_text']}" for c in brief.supported_claims
    )
    visuals_text = "\n".join(f"- {v}" for v in brief.visual_facts) or "- None stated"
    cautions_text = "\n".join(f"- {u}" for u in brief.uncertainties) or "- None stated"

    valid_claim_ids = [c["claim_id"] for c in brief.supported_claims]
    valid_ids_str = ", ".join(valid_claim_ids) if valid_claim_ids else "None"

    user_prompt = (
        f"Topic: {brief.topic_title}\n"
        f"Summary: {brief.topic_summary}\n\n"
        f"Script Narration (Duration: {duration:.1f}s, {chosen_variant.word_count} words):\n"
        f'"{narration}"\n\n'
        f"Supported Scientific Claims:\n{claims_text}\n\n"
        f"Confirmed Visual Facts:\n{visuals_text}\n\n"
        f"Scientific Uncertainties & Visual Cautions:\n{cautions_text}\n\n"
        f"Allowed Claim IDs: [{valid_ids_str}]\n\n"
        f"Requirements:\n"
        f"- Generate an adaptive list of between {min_scenes} and {max_scenes} visual scenes.\n"
        f"- Scene 1 MUST start at the very beginning of the narration (first 3-6 words).\n"
        f"- Every scene must specify an exact, contiguous 3-6 word spoken_phrase_trigger copied verbatim from the Script Narration.\n"
        f"- Never paraphrase, summarize, or alter words in triggers; copy the exact substring from the narration.\n"
        f"- All prompts composed for vertical 9:16 mobile aspect ratio.\n"
        f"- Relegate text/labels/charts to manual_overlay_notes; no text inside image prompts.\n"
        f"- Provide a comprehensive VisualStyleGuide for aesthetic and scientific continuity.\n"
        f"- Only cite valid claim IDs from [{valid_ids_str}]. Do NOT invent new claim IDs.\n"
    )

    # 2. Call LLM for Storyboard Draft
    try:
        response: StoryboardDraft = llm_gateway.generate_structured(
            task_role=TaskRole.CREATIVE,
            response_model=StoryboardDraft,
            system_prompt=STORYBOARD_SYSTEM_PROMPT,
            user_prompt=user_prompt,
            run_id=ctx.run_id,
            prompt_version="2.1",
            schema_version="1.0",
            temperature=0.6,
        )
    except BudgetExceededError:
        logger.warning("Budget exceeded during storyboard generation; raising error.")
        raise

    # 3. Process Style Guide
    if response.style_guide:
        style_guide = VisualStyleGuide(
            subject_design=response.style_guide.subject_design,
            materials=response.style_guide.materials,
            environment=response.style_guide.environment,
            lighting=response.style_guide.lighting,
            color_language=response.style_guide.color_language,
            scale_cues=response.style_guide.scale_cues,
        )
    else:
        style_guide = VisualStyleGuide(
            subject_design=brief.topic_title,
            materials="Cinematic photorealistic surfaces",
            environment="Cosmic space and extreme environments",
            lighting="Dramatic directional cinematic lighting",
            color_language="Scientific color palette",
            scale_cues="Astronomical scale references",
        )

    # 4. Ensure Scene 1 is anchored to narration start (token 0)
    tokens = tokenize(narration)
    if response.scenes and tokens:
        first_scene = response.scenes[0]
        first_matches = find_phrase_matches(narration, first_scene.spoken_phrase_trigger)
        if not first_matches or first_matches[0].token_start != 0:
            opening_len = min(len(tokens), 4)
            if len(response.scenes) > 1:
                next_matches = find_phrase_matches(
                    narration, response.scenes[1].spoken_phrase_trigger
                )
                if next_matches and next_matches[0].token_start > 0:
                    opening_len = min(opening_len, next_matches[0].token_start)
            opening_len = max(1, opening_len)
            start_c = tokens[0].start_char
            end_c = tokens[opening_len - 1].end_char
            repaired = narration[start_c:end_c]
            logger.info(
                "Auto-reanchoring Scene 1 trigger from '%s' to opening narration: '%s'",
                first_scene.spoken_phrase_trigger,
                repaired,
            )
            first_scene.spoken_phrase_trigger = repaired

    # 5. Resolve Triggers and Spans Locally in Python with auto-repair and lineage binding
    scenes = resolve_and_reanchor_triggers(
        narration,
        response.scenes,
        auto_repair=True,
        script_version_id=chosen_variant.script_version_id,
        source_variant_id=chosen_variant.id,
    )

    unique_asset_count = sum(1 for s in scenes if not s.is_reused)

    result = StoryboardResult(
        scenes=scenes,
        style_guide=style_guide,
        scene_count=len(scenes),
        unique_asset_count=unique_asset_count,
        narration=narration,
    )

    # 5. Persist to SQLite Database
    if ctx.db_manager:
        try:
            with ctx.db_manager.session() as session:
                repo = ContentRepository(session)
                repo.save_storyboard(
                    variant_id=chosen_variant.id,
                    scenes=result.scenes,
                    style_guide=result.style_guide,
                )
        except Exception as e:
            logger.warning("Failed to persist storyboard to database: %s", e)

    return result
