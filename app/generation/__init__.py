"""Hook generation, script variants, and image prompt storyboard generation."""

from app.generation.hooks import (
    HookGenerationContext,
    audit_hook_claim_semantics,
    calculate_rubric_composite,
    deterministic_fallback_rubric,
    generate_hooks,
)

__all__ = [
    "HookGenerationContext",
    "audit_hook_claim_semantics",
    "calculate_rubric_composite",
    "deterministic_fallback_rubric",
    "generate_hooks",
]
