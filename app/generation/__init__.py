"""Hook generation, script variants, and image prompt storyboard generation."""

from app.generation.hooks import (
    HookGenerationContext,
    audit_hook_claim_semantics,
    calculate_rubric_composite,
    deterministic_fallback_rubric,
    generate_hooks,
)
from app.generation.scripts import (
    ScriptGenerationContext,
    build_creative_brief,
    generate_script_variants,
)
from app.generation.storyboard import (
    StoryboardGenerationContext,
    generate_storyboard,
    get_suggested_scene_count_bounds,
    is_storyboard_valid_for_narration,
    resolve_and_reanchor_triggers,
)

__all__ = [
    "HookGenerationContext",
    "ScriptGenerationContext",
    "StoryboardGenerationContext",
    "audit_hook_claim_semantics",
    "build_creative_brief",
    "calculate_rubric_composite",
    "deterministic_fallback_rubric",
    "generate_hooks",
    "generate_script_variants",
    "generate_storyboard",
    "get_suggested_scene_count_bounds",
    "is_storyboard_valid_for_narration",
    "resolve_and_reanchor_triggers",
]
