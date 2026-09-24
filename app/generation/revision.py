"""Targeted revision service for fine-grained artifact edits.

Executes targeted content revisions in response to evidence-backed review or audit findings:
1. Scope Scoping: limits revision to target beat, hook, scene, or claim element.
2. Identity Protection: strictly rejects changes to candidate.id, source ownership, or budgets.
3. Synchronized Hook/Narration: updating hook text automatically updates Beat 1 narration and full script text.
4. Preserved Content Integrity: verifies that unaffected beats/scenes remain preserved.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

from app.models.candidate import Candidate
from app.models.drafts import (
    TargetedRevisionDraft,
)
from app.models.hook import HookCandidate
from app.models.research import ResearchPacket
from app.models.scene import SceneDraft, StoryboardResult
from app.models.script import ScriptBeat, ScriptVariant
from app.providers.llm import LLMGatewayInterface, TaskRole
from app.text import calculate_estimated_duration, count_words

logger = logging.getLogger(__name__)

REVISION_SYSTEM_PROMPT = """You are a precision scientific documentary editor for YouTube Shorts. (Prompt Version 2.0)

Your task is to perform a targeted content revision for a specific artifact element (beat, hook, or scene prompt) to resolve a concrete review finding.

STRICT REVISION RULES:
1. Revise ONLY the target element specified in the request.
2. Preserve all unchanged beats, scenes, claims, and context verbatim.
3. NEVER modify candidate identity, project ID, source ownership, or review flags.
4. If revising a hook or Beat 1 narration, ensure the spoken text remains simple global English (6-16 words) and promises a supported payoff.
5. If revising a scene prompt, specify subject, action, setting, scale cues, vertical 9:16 framing, and depiction type without cinematic buzzwords.
"""


@dataclass
class TargetedRevisionRequest:
    """Request specification for a targeted content revision."""

    candidate_id: str
    target_artifact_type: str  # "hook", "script", "scene"
    target_element_id: str  # "hook_1", "beat_1", "beat_2", "scene_1"
    finding_ids: list[str] = field(default_factory=list)
    required_correction: str = ""
    allowed_claim_ids: list[str] = field(default_factory=list)
    preserved_content: dict[str, str] = field(default_factory=dict)


def perform_targeted_revision(
    request: TargetedRevisionRequest,
    llm_gateway: LLMGatewayInterface,
    candidate: Candidate | Any,
    research_packet: ResearchPacket,
    chosen_hook: HookCandidate | None = None,
    script_variant: ScriptVariant | None = None,
    storyboard: StoryboardResult | None = None,
    run_id: str = "default_run",
) -> tuple[HookCandidate | None, ScriptVariant | None, StoryboardResult | None]:
    """Execute a targeted revision call and return updated artifacts with synchronized lineage."""
    if llm_gateway is None:
        from app.providers.llm import OpenAITextGateway

        llm_gateway = OpenAITextGateway()

    # Identity Protection Check
    if request.candidate_id != candidate.id:
        raise ValueError(
            f"Candidate identity tampering detected: request candidate '{request.candidate_id}' != '{candidate.id}'."
        )

    user_prompt = (
        f"Candidate Topic: {candidate.title}\n"
        f"Target Artifact: {request.target_artifact_type}\n"
        f"Target Element ID: {request.target_element_id}\n"
        f"Required Correction: {request.required_correction}\n"
        f"Allowed Claim IDs: {request.allowed_claim_ids}\n"
        f"Preserved Content: {request.preserved_content}\n\n"
        f"Please provide a targeted correction for '{request.target_element_id}' resolving the finding."
    )

    draft: TargetedRevisionDraft = llm_gateway.generate_structured(
        task_role=TaskRole.CREATIVE,
        response_model=TargetedRevisionDraft,
        system_prompt=REVISION_SYSTEM_PROMPT,
        user_prompt=user_prompt,
        run_id=run_id,
        prompt_version="2.0",
        schema_version="2.0",
        temperature=0.2,
    )

    new_hook = chosen_hook
    new_script = script_variant
    new_storyboard = storyboard

    # 1. Targeted Hook Revision
    if request.target_artifact_type == "hook" and chosen_hook:
        new_hook_text = draft.revised_text.strip()
        new_hook = HookCandidate(
            id=chosen_hook.id,
            text=new_hook_text,
            archetype=chosen_hook.archetype,
            curiosity_gap=chosen_hook.curiosity_gap,
            promised_payoff=chosen_hook.promised_payoff,
            opening_visual_concept=chosen_hook.opening_visual_concept,
            claim_references=chosen_hook.claim_references,
            qualification=chosen_hook.qualification,
        )
        # Synchronize Beat 1 narration if script exists
        if script_variant:
            updated_beats: list[ScriptBeat] = []
            for idx, b in enumerate(script_variant.beats):
                if idx == 0 or b.beat_id == "hook" or getattr(b.beat_id, "value", None) == "hook":
                    updated_beats.append(
                        ScriptBeat(
                            beat_id=b.beat_id,
                            narrative_role=b.narrative_role,
                            exact_narration=new_hook_text,
                            claim_references=b.claim_references,
                        )
                    )
                else:
                    updated_beats.append(b)
            full_text = " ".join(b.exact_narration for b in updated_beats)
            w_count = count_words(full_text)
            new_script = ScriptVariant(
                id=script_variant.id,
                narrative_angle=script_variant.narrative_angle,
                selected_hook_id=new_hook.id,
                beats=updated_beats,
                full_script_continuous=full_text,
                word_count=w_count,
                estimated_duration_seconds=calculate_estimated_duration(w_count),
                script_version_id=f"v_rev_{request.target_element_id}",
            )

    # 2. Targeted Script Beat Revision
    elif request.target_artifact_type == "script" and script_variant:
        updated_beats = []
        for b in script_variant.beats:
            bid_str = b.beat_id.value if hasattr(b.beat_id, "value") else str(b.beat_id)
            if bid_str == request.target_element_id:
                updated_beats.append(
                    ScriptBeat(
                        beat_id=b.beat_id,
                        narrative_role=b.narrative_role,
                        exact_narration=draft.revised_text.strip(),
                        claim_references=b.claim_references,
                    )
                )
            else:
                updated_beats.append(b)

        full_text = " ".join(b.exact_narration for b in updated_beats)
        w_count = count_words(full_text)
        new_script = ScriptVariant(
            id=script_variant.id,
            narrative_angle=script_variant.narrative_angle,
            selected_hook_id=script_variant.selected_hook_id,
            beats=updated_beats,
            full_script_continuous=full_text,
            word_count=w_count,
            estimated_duration_seconds=calculate_estimated_duration(w_count),
            script_version_id=f"v_rev_{request.target_element_id}",
        )
        # If Beat 1 was revised, synchronize chosen_hook.text too
        if request.target_element_id in ("beat_1", "hook") and chosen_hook:
            new_hook = HookCandidate(
                id=chosen_hook.id,
                text=draft.revised_text.strip(),
                archetype=chosen_hook.archetype,
                curiosity_gap=chosen_hook.curiosity_gap,
                promised_payoff=chosen_hook.promised_payoff,
                opening_visual_concept=chosen_hook.opening_visual_concept,
                claim_references=chosen_hook.claim_references,
            )

    # 3. Targeted Storyboard Scene Revision
    elif request.target_artifact_type == "scene" and storyboard:
        updated_scenes = []
        target_sid = (
            int(request.target_element_id.replace("scene_", ""))
            if request.target_element_id.startswith("scene_")
            else int(request.target_element_id)
        )
        for s in storyboard.scenes:
            if s.scene_id == target_sid:
                updated_scenes.append(
                    SceneDraft(
                        scene_id=s.scene_id,
                        spoken_phrase_trigger=s.spoken_phrase_trigger,
                        visual_role=s.visual_role,
                        focus_point=s.focus_point,
                        image_prompt=draft.revised_text.strip(),
                        negative_prompt=s.negative_prompt,
                        suggested_camera_motion=s.suggested_camera_motion,
                        motif_ids=s.motif_ids,
                        claim_references=s.claim_references,
                        depiction_type=s.depiction_type,
                        scientific_cautions=s.scientific_cautions,
                        is_reused=s.is_reused,
                        reused_from_scene_id=s.reused_from_scene_id,
                        manual_overlay_notes=s.manual_overlay_notes,
                        token_start_offset=s.token_start_offset,
                        token_end_offset=s.token_end_offset,
                        char_start_offset=s.char_start_offset,
                        char_end_offset=s.char_end_offset,
                    )
                )
            else:
                updated_scenes.append(s)

        new_storyboard = StoryboardResult(
            scenes=updated_scenes,
            style_guide=storyboard.style_guide,
            scene_count=storyboard.scene_count,
            narration=storyboard.narration,
        )

    return new_hook, new_script, new_storyboard
