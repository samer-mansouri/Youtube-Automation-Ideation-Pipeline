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
from app.text import find_phrase_matches, tokenize

logger = logging.getLogger(__name__)

STORYBOARD_SYSTEM_PROMPT = """You are an elite visual director and concept storyboard artist specializing in vertical 9:16 cinematic YouTube Shorts on future science, space, and extreme engineering.

Your task is to create a dynamic visual storyboard that brings the spoken narration to life beat by beat, accompanied by a cohesive visual style guide.

Framing & Composition Rules:
- All visual prompts must be designed for VERTICAL (9:16) mobile viewing.
- Specify clear focal points: "top", "center", or "bottom" (keep lower third clear for captions when needed).
- NEVER prompt text, words, labels, charts, or mathematical equations to be rendered inside the image generator prompt (AI image generators scramble text).
- Relegate any required on-screen text, labels, or technical charts to `manual_overlay_notes` for post-production graphics.
- If a visual beat can be created by cropping or zooming in on an earlier master render, explicitly flag it with `is_reused: true` and set `reused_from_scene_id` to that scene's ID.

Trigger Anchoring Rules:
- Each scene must have a `spoken_phrase_trigger`: a short, contiguous 3 to 6 word phrase from the narration that cues this visual change.
- Scene 1 MUST start at the very beginning of the narration (token 0).
- Subsequent triggers must follow in chronological order through the script.
- Triggers must be unique and unambiguous within the script narration.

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


def resolve_and_reanchor_triggers(
    narration: str,
    scene_items: list[SceneDraftItem],
) -> list[SceneDraft]:
    """Re-anchor spoken phrase triggers in Python to exact token and character spans.

    Enforces:
    1. Scene 1 begins at token 0 and character 0.
    2. Zero gaps and zero overlaps across adjacent scene spans.
    3. Detection and rejection of ambiguous, missing, or out-of-order triggers.
    """
    tokens = tokenize(narration)
    if not tokens:
        raise ValueError("Narration contains zero tokens.")
    if not scene_items:
        raise ValueError("Scene items list cannot be empty.")

    total_tokens = len(tokens)
    total_chars = len(narration)

    # 1. Resolve and match all triggers
    matches = []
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

    # 2. Enforce Scene 1 starts at token 0
    first_item, first_match = matches[0]
    if first_match.token_start != 0:
        raise ValueError(
            f"Scene 1 must start at token 0, but trigger '{first_item.spoken_phrase_trigger}' "
            f"starts at token {first_match.token_start} (skipped leading words)."
        )

    # 3. Check chronological ordering
    for i in range(1, len(matches)):
        prev_item, prev_match = matches[i - 1]
        curr_item, curr_match = matches[i]
        if curr_match.token_start <= prev_match.token_start:
            raise ValueError(
                f"Scene triggers drift out of order: scene {curr_item.scene_id} starts at token {curr_match.token_start} "
                f"<= scene {prev_item.scene_id} at token {prev_match.token_start}."
            )

    # 4. Partition continuous narration into adjacent, non-overlapping spans covering start-to-end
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

        scenes.append(
            SceneDraft(
                scene_id=item.scene_id,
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
                scientific_cautions=item.scientific_cautions,
                is_reused=item.is_reused,
                reused_from_scene_id=item.reused_from_scene_id,
                manual_overlay_notes=item.manual_overlay_notes,
            )
        )

    return scenes


def is_storyboard_valid_for_narration(
    storyboard: StoryboardResult,
    current_narration: str,
) -> tuple[bool, str | None]:
    """Validate whether an existing storyboard remains valid for current narration.

    If narration was rewritten or altered, the storyboard is invalidated.
    """
    if storyboard.narration.strip() != current_narration.strip():
        return False, "Storyboard narration does not match current script narration (rewritten)."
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
        f"- Scene 1 MUST start at the very beginning of the narration.\n"
        f"- Every scene must specify a contiguous 3-6 token spoken_phrase_trigger.\n"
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
            prompt_version="1.0",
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

    # 5. Resolve Triggers and Spans Locally in Python
    scenes = resolve_and_reanchor_triggers(narration, response.scenes)

    result = StoryboardResult(
        scenes=scenes,
        style_guide=style_guide,
        scene_count=len(scenes),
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
