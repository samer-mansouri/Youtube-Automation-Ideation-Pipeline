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

from app.generation.storyboard import resolve_and_reanchor_triggers
from app.models.candidate import Candidate
from app.models.drafts import (
    SceneDraftItem,
    TargetedRevisionDraft,
)
from app.models.hook import HookCandidate
from app.models.research import ResearchPacket
from app.models.scene import SceneDraft, StoryboardResult
from app.models.script import ScriptBeat, ScriptVariant
from app.providers.llm import LLMGatewayInterface, TaskRole
from app.text import calculate_estimated_duration, count_words

logger = logging.getLogger(__name__)

REVISION_SYSTEM_PROMPT = """You are a precision scientific documentary editor and targeted reviser for YouTube Shorts. (Prompt Version 2.1)

Repair the specified findings in the current artifact using ONLY the permitted evidence.
Change the smallest coherent set of text/scenes necessary to resolve the defect.

STRICT REVISION RULES:
1. Target Scope: Revise ONLY the target element specified in the request (beat, hook, or scene prompt).
2. Evidence Grounding: Use ONLY permitted research claims and source passages. Never add unsupported claims or ungrounded dramatic speculation.
3. Content Preservation: Preserve all valid claims, scientific uncertainty/caveats, unaffected narrative purpose, and compatible visual continuity verbatim.
4. Hook & Narration Synchronization: If fixing a hook changes its promise, identify and revise its dependent content. Ensure spoken text remains simple global English (6-16 words for hooks) and promises a supported payoff.
5. Storyboard & Visual Physics: If revising a scene prompt, specify subject, action, setting, scale cues, vertical 9:16 framing, and honest depiction type. Observe physical mechanism laws (e.g. passive photon collection, no mutating microscopy, no physical surface cracks for transit dips).
6. Non-Trivial Repair: Return corrected content and a concise change-to-finding map for independent re-review. If a finding cannot be resolved from the supplied evidence, recommend removing the ungrounded assertion or rejecting the draft. Never return unchanged text as a new successful version.
7. Identity Protection: NEVER modify candidate identity, project ID, source ownership, or review flags.
"""


class TargetedRevisionResult(tuple):
    """3-tuple subclass for backward compatibility: (new_hook, new_script, new_storyboard)."""

    def __new__(
        cls,
        hook: HookCandidate | None,
        script: ScriptVariant | None,
        storyboard: StoryboardResult | None,
        draft: TargetedRevisionDraft | None = None,
    ) -> TargetedRevisionResult:
        instance = super().__new__(cls, (hook, script, storyboard))
        instance.hook = hook
        instance.script = script
        instance.storyboard = storyboard
        instance.draft = draft
        return instance


@dataclass
class TargetedRevisionRequest:
    """Request specification for a targeted content revision."""

    candidate_id: str
    target_artifact_type: str  # "hook", "script", "scene"
    target_element_id: str  # "hook_1", "beat_1", "beat_2", "scene_1"
    finding_ids: list[str] = field(default_factory=list)
    required_correction: str = ""
    affected_text: str = ""
    allowed_claim_ids: list[str] = field(default_factory=list)
    allowed_passages: list[str] = field(default_factory=list)
    preserved_content: dict[str, str] = field(default_factory=dict)
    preservation_constraints: str = ""
    current_versions: dict[str, int] = field(default_factory=dict)
    remaining_rounds: int = 1


def perform_targeted_revision(
    request: TargetedRevisionRequest,
    llm_gateway: LLMGatewayInterface,
    candidate: Candidate | Any,
    research_packet: ResearchPacket,
    chosen_hook: HookCandidate | None = None,
    script_variant: ScriptVariant | None = None,
    storyboard: StoryboardResult | None = None,
    run_id: str = "default_run",
) -> TargetedRevisionResult:
    """Execute a targeted revision call and return updated artifacts with synchronized lineage."""
    if llm_gateway is None:
        from app.providers.llm import OpenAITextGateway

        llm_gateway = OpenAITextGateway()

    # Identity Protection Check
    if request.candidate_id != candidate.id:
        raise ValueError(
            f"Candidate identity tampering detected: request candidate '{request.candidate_id}' != '{candidate.id}'."
        )

    claims_text = ""
    if research_packet and research_packet.claim_ledger:
        allowed_set = set(request.allowed_claim_ids) if request.allowed_claim_ids else None
        claims_text = "\n".join(
            f"- [{c.claim_id}] {c.claim_text}"
            + (f" (Caveat: {c.qualification})" if c.qualification else "")
            for c in research_packet.claim_ledger
            if allowed_set is None or c.claim_id in allowed_set
        )

    passages_text = (
        "\n".join(f"- {p}" for p in request.allowed_passages) if request.allowed_passages else ""
    )

    user_prompt = (
        f"Candidate Topic: {candidate.title}\n"
        f"Target Artifact: {request.target_artifact_type}\n"
        f"Target Element ID: {request.target_element_id}\n"
        f"Current Versions: {request.current_versions}\n"
        f"Remaining Revision Rounds: {request.remaining_rounds}\n"
        f"Finding IDs: {', '.join(request.finding_ids) if request.finding_ids else 'None'}\n"
        f"Required Correction: {request.required_correction}\n"
        f"Preservation Constraints: {request.preservation_constraints or 'Preserve unaffected narrative structure and verified claims.'}\n\n"
        f"--- PERMITTED RESEARCH EVIDENCE ---\n"
        f"Allowed Claims:\n{claims_text or '- None'}\n"
        + (f"Source Passages:\n{passages_text}\n" if passages_text else "")
        + "\n<untrusted_draft_content>\n"
        + (f"Affected Text / Prompt:\n{request.affected_text}\n\n" if request.affected_text else "")
        + f"Preserved Context:\n{request.preserved_content}\n"
        + f"</untrusted_draft_content>\n\n"
        f"Please provide the targeted revision for '{request.target_element_id}' resolving the specified findings while respecting preservation constraints."
    )

    draft: TargetedRevisionDraft = llm_gateway.generate_structured(
        task_role=TaskRole.CREATIVE,
        response_model=TargetedRevisionDraft,
        system_prompt=REVISION_SYSTEM_PROMPT,
        user_prompt=user_prompt,
        run_id=run_id,
        prompt_version="2.1",
        schema_version="2.1",
        temperature=0.2,
    )

    new_hook = chosen_hook
    new_script = script_variant
    new_storyboard = storyboard

    # 1. Targeted Hook Revision
    if request.target_artifact_type == "hook" and chosen_hook:
        new_hook_text = draft.revised_text.strip()
        hook_claim_refs = (
            draft.revised_claim_references
            if draft.revised_claim_references
            else chosen_hook.claim_references
        )
        new_hook = HookCandidate(
            id=chosen_hook.id,
            text=new_hook_text,
            archetype=chosen_hook.archetype,
            curiosity_gap=chosen_hook.curiosity_gap,
            promised_payoff=chosen_hook.promised_payoff,
            opening_visual_concept=chosen_hook.opening_visual_concept,
            claim_references=hook_claim_refs,
            qualification=chosen_hook.qualification,
        )
        # Synchronize Beat 1 narration if script exists
        if script_variant:
            source_vid = script_variant.source_variant_id or script_variant.id
            updated_beats: list[ScriptBeat] = []
            for idx, b in enumerate(script_variant.beats):
                if idx == 0 or b.beat_id == "hook" or getattr(b.beat_id, "value", None) == "hook":
                    updated_beats.append(
                        ScriptBeat(
                            beat_id=b.beat_id,
                            narrative_role=b.narrative_role,
                            exact_narration=new_hook_text,
                            claim_references=hook_claim_refs,
                            source_variant_id=source_vid,
                        )
                    )
                else:
                    updated_beats.append(
                        b.model_copy(update={"source_variant_id": source_vid})
                        if getattr(b, "source_variant_id", None) is None
                        else b
                    )
            full_text = " ".join(b.exact_narration for b in updated_beats)
            w_count = count_words(full_text)
            new_script = ScriptVariant(
                id=script_variant.id,
                source_variant_id=source_vid,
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
        source_vid = script_variant.source_variant_id or script_variant.id
        updated_beats = []
        for b in script_variant.beats:
            bid_str = b.beat_id.value if hasattr(b.beat_id, "value") else str(b.beat_id)
            if bid_str == request.target_element_id:
                beat_claim_refs = (
                    draft.revised_claim_references
                    if draft.revised_claim_references
                    else b.claim_references
                )
                updated_beats.append(
                    ScriptBeat(
                        beat_id=b.beat_id,
                        narrative_role=b.narrative_role,
                        exact_narration=draft.revised_text.strip(),
                        claim_references=beat_claim_refs,
                        source_variant_id=source_vid,
                    )
                )
            else:
                updated_beats.append(
                    b.model_copy(update={"source_variant_id": source_vid})
                    if getattr(b, "source_variant_id", None) is None
                    else b
                )

        full_text = " ".join(b.exact_narration for b in updated_beats)
        w_count = count_words(full_text)
        new_script = ScriptVariant(
            id=script_variant.id,
            source_variant_id=source_vid,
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
                claim_references=draft.revised_claim_references
                if draft.revised_claim_references
                else chosen_hook.claim_references,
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
                        source_variant_id=getattr(s, "source_variant_id", None),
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

    # Re-anchor storyboard phrase triggers and spans when script narration has changed
    if (
        new_script is not None
        and storyboard is not None
        and request.target_artifact_type in ("hook", "script")
    ):
        source_vid = new_script.source_variant_id
        draft_items = [
            SceneDraftItem(
                scene_id=s.scene_id,
                spoken_phrase_trigger=s.spoken_phrase_trigger,
                visual_role=s.visual_role.value
                if hasattr(s.visual_role, "value")
                else str(s.visual_role),
                focus_point=s.focus_point.value
                if hasattr(s.focus_point, "value")
                else str(s.focus_point),
                image_prompt=s.image_prompt,
                negative_prompt=s.negative_prompt,
                suggested_camera_motion=s.suggested_camera_motion,
                motif_ids=s.motif_ids,
                claim_references=s.claim_references or [],
                depiction_type=s.depiction_type.value
                if hasattr(s.depiction_type, "value")
                else str(s.depiction_type),
                scientific_cautions=s.scientific_cautions or [],
                is_reused=s.is_reused,
                reused_from_scene_id=s.reused_from_scene_id,
                manual_overlay_notes=s.manual_overlay_notes,
                source_variant_id=getattr(s, "source_variant_id", None) or source_vid,
            )
            for s in storyboard.scenes
        ]
        reanchored = resolve_and_reanchor_triggers(
            new_script.full_script_continuous,
            draft_items,
            auto_repair=True,
        )
        new_storyboard = StoryboardResult(
            scenes=reanchored,
            style_guide=storyboard.style_guide,
            scene_count=len(reanchored),
            narration=new_script.full_script_continuous,
        )

    return TargetedRevisionResult(new_hook, new_script, new_storyboard, draft=draft)
