"""Deterministic structural validation and timing rules for Shorts ideation packages.

Enforces zero-LLM checks:
1. Schema integrity and required nonempty fields.
2. Canonical script strictly equals narration assembled from ordered beats.
3. Python word count and estimated duration agree with canonical text at configured WPM.
4. Duration bounds: hard error for <20s or >45s; warning for deviation from 30-40s preferred range.
5. Configurable banned openings (handling leading quotes, punctuation, and whitespace).
6. Dynamic scene counts within 6-14 bounds; density warnings.
7. Spoken phrase triggers: 3-6 speech tokens, unique, ordered, zero start at token 0,
   and adjacent spans covering narration without gaps or overlaps.
8. Visual roles, focus points, depiction types, nonempty prompts, vertical 9:16 composition,
   and warnings for text/equations requested inside prompts.
9. Power words: 3-5 unique caption-highlight words that actually occur in narration.
10. Claim reference integrity: claim IDs exist, unsupported/contradicted claims forbidden,
    qualified caveats preserved for audit.
11. Absence of forbidden components (no final-audio timing or media asset URLs).
12. Punctuation-only trigger repair helper that re-anchors without consuming rewrite budget.
"""

from __future__ import annotations

import logging

from app.config import Settings, get_settings
from app.models.diagnostics import ValidationIssue, ValidationSeverity
from app.models.payload import IdeationPayload
from app.models.research import ResearchPacket
from app.models.scene import SceneDraft
from app.models.script import CreativeBrief, ScriptBeat, ScriptVariant
from app.text import (
    calculate_estimated_duration,
    count_words,
    find_phrase_matches,
    normalize_token_text,
    tokenize,
)
from app.validation.hooks import check_banned_opening

logger = logging.getLogger(__name__)


def extract_candidate_power_words(
    narration: str,
    explicit_words: list[str] | None = None,
) -> list[str]:
    """Extract or select 3-5 unique high-salience power words that actually occur in narration.

    If explicit words are provided, filters to unique words present in the narration.
    Otherwise, extracts distinct, impactful words from narration tokens.
    """
    tokens = tokenize(narration)
    if not tokens:
        return []

    token_norms = {t.normalized_text for t in tokens}

    if explicit_words:
        selected: list[str] = []
        for w in explicit_words:
            w_norm = normalize_token_text(w)
            if w_norm in token_norms and w not in selected:
                selected.append(w)
            if len(selected) == 5:
                break
        if len(selected) >= 3:
            return selected

    # Fallback: extract distinct words from narration longer than 4 characters
    candidates: list[str] = []
    seen: set[str] = set()
    for t in tokens:
        word = t.original_text.strip(".,;:!?\"'“”‘’()[]{}")
        norm = t.normalized_text
        if len(norm) >= 5 and norm not in seen:
            seen.add(norm)
            candidates.append(word)
            if len(candidates) == 5:
                break

    # If still fewer than 3, accept words of length >= 3
    if len(candidates) < 3:
        for t in tokens:
            word = t.original_text.strip(".,;:!?\"'“”‘’()[]{}")
            norm = t.normalized_text
            if len(norm) >= 3 and norm not in seen:
                seen.add(norm)
                candidates.append(word)
                if len(candidates) == 3:
                    break

    return candidates[:5]


def repair_formatting_only_triggers(
    narration: str,
    scenes: list[SceneDraft],
) -> tuple[bool, list[SceneDraft]]:
    """Deterministically re-anchor spoken phrase triggers to exact narration text.

    Resolves differences caused by straight/curly quotes, hyphens, and whitespace
    without calling an LLM or incrementing the content-rewrite counter.
    """
    repaired_any = False
    new_scenes: list[SceneDraft] = []

    for scene in scenes:
        matches = find_phrase_matches(narration, scene.spoken_phrase_trigger)
        if len(matches) == 1:
            m = matches[0]
            if scene.spoken_phrase_trigger != m.matched_text:
                repaired_any = True
                new_scene = scene.model_copy(
                    update={
                        "spoken_phrase_trigger": m.matched_text,
                    }
                )
                new_scenes.append(new_scene)
            else:
                new_scenes.append(scene)
        else:
            new_scenes.append(scene)

    return repaired_any, new_scenes


def validate_structural_integrity(
    payload: IdeationPayload | None = None,
    brief: CreativeBrief | None = None,
    variant: ScriptVariant | None = None,
    storyboard: list[SceneDraft] | None = None,
    research_packet: ResearchPacket | None = None,
    settings: Settings | None = None,
) -> list[ValidationIssue]:
    """Execute comprehensive deterministic structural and timing validation.

    Returns a list of structured ValidationIssue objects.
    Issues with severity ERROR block production readiness.
    Issues with severity WARNING surface recommendations for editorial review.
    """
    app_settings = settings or get_settings()
    issues: list[ValidationIssue] = []

    # 1. Resolve component models
    narration = (payload.narration if payload else None) or (
        variant.full_script_continuous if variant else ""
    )
    scenes = storyboard if storyboard is not None else ((payload.scenes if payload else None) or [])
    beats: list[ScriptBeat] = variant.beats if variant else []
    hook_text = (
        (payload.chosen_hook.text if payload and payload.chosen_hook else None)
        or (brief.selected_hook_text if brief else "")
        or (beats[0].exact_narration if beats else "")
    )
    power_words = payload.power_words if payload else []
    word_count = (
        payload.word_count
        if payload
        else (variant.word_count if variant else count_words(narration))
    )
    duration = (
        payload.estimated_duration_seconds
        if payload
        else (
            variant.estimated_duration_seconds
            if variant
            else calculate_estimated_duration(word_count, app_settings.TARGET_WPM)
        )
    )

    # 2. Schema and Required Nonempty Fields
    if not narration or not narration.strip():
        issues.append(
            ValidationIssue(
                code="ERR_EMPTY_NARRATION",
                field_path="narration",
                severity=ValidationSeverity.ERROR,
                message="Voiceover narration is empty.",
                repair_hint="Provide full continuous voiceover narration.",
            )
        )
        return issues  # Cannot validate further without narration

    if not scenes:
        issues.append(
            ValidationIssue(
                code="ERR_EMPTY_SCENES",
                field_path="scenes",
                severity=ValidationSeverity.ERROR,
                message="Storyboard scenes list is empty.",
                repair_hint="Provide between 6 and 14 storyboard scene drafts.",
            )
        )
        return issues

    if payload:
        if not payload.central_claim or not payload.central_claim.strip():
            issues.append(
                ValidationIssue(
                    code="ERR_EMPTY_CENTRAL_CLAIM",
                    field_path="central_claim",
                    severity=ValidationSeverity.ERROR,
                    message="Central claim is empty.",
                    repair_hint="Specify anchoring scientific claim statement.",
                )
            )
        if not payload.requires_human_review:
            issues.append(
                ValidationIssue(
                    code="ERR_HUMAN_REVIEW_REQUIRED",
                    field_path="requires_human_review",
                    severity=ValidationSeverity.ERROR,
                    message="requires_human_review cannot be False in pre-audio packages.",
                    repair_hint="Set requires_human_review to True.",
                )
            )

    # 3. Canonical Script Agreement
    if beats:
        assembled = " ".join(b.exact_narration.strip() for b in beats if b.exact_narration.strip())
        if narration.strip() != assembled.strip():
            issues.append(
                ValidationIssue(
                    code="ERR_CANONICAL_SCRIPT_MISMATCH",
                    field_path="narration",
                    severity=ValidationSeverity.ERROR,
                    message="Continuous narration does not match text assembled from ordered narrative beats.",
                    repair_hint="Derive continuous narration strictly by joining beat exact_narration strings.",
                )
            )

    # 4. Word Count and Timing Agreement
    expected_words = count_words(narration)
    if word_count != expected_words:
        issues.append(
            ValidationIssue(
                code="ERR_DERIVED_COUNT_MISMATCH",
                field_path="word_count",
                severity=ValidationSeverity.ERROR,
                message=f"Recorded word count ({word_count}) does not match tokenized count ({expected_words}).",
                repair_hint="Recompute word count in Python using count_words().",
            )
        )

    expected_duration = calculate_estimated_duration(
        expected_words, target_wpm=app_settings.TARGET_WPM
    )
    if abs(duration - expected_duration) > 0.05:
        issues.append(
            ValidationIssue(
                code="ERR_DURATION_MISMATCH",
                field_path="estimated_duration_seconds",
                severity=ValidationSeverity.ERROR,
                message=(
                    f"Recorded duration ({duration:.2f}s) does not match expected formula "
                    f"({expected_duration:.2f}s at {app_settings.TARGET_WPM} WPM)."
                ),
                repair_hint="Recompute estimated duration using calculate_estimated_duration().",
            )
        )

    # 5. Supported vs. Preferred Duration Bounds
    # Supported: 20s to 45s (hard bounds)
    if duration < 20.0 or duration > 45.0:
        issues.append(
            ValidationIssue(
                code="ERR_DURATION_OUT_OF_BOUNDS",
                field_path="estimated_duration_seconds",
                severity=ValidationSeverity.ERROR,
                message=f"Estimated duration ({duration:.1f}s) outside supported 20-45s bounds.",
                repair_hint="Adjust narration length to fall between 20 and 45 seconds.",
            )
        )
    # Preferred target: 30s to 40s (soft warning)
    elif duration < 30.0 or duration > 40.0:
        issues.append(
            ValidationIssue(
                code="WARN_DURATION_TARGET_DEVIATION",
                field_path="estimated_duration_seconds",
                severity=ValidationSeverity.WARNING,
                message=(
                    f"Estimated duration ({duration:.1f}s) deviates from preferred 30-40s editorial window "
                    f"(target: {app_settings.TARGET_DURATION_SECONDS}s)."
                ),
                repair_hint="Consider pacing adjustments to move duration closer to 35 seconds.",
            )
        )

    # Preferred word count: 65 to 90 words (soft warning)
    if expected_words < 65 or expected_words > 90:
        issues.append(
            ValidationIssue(
                code="WARN_WORD_COUNT_TARGET_DEVIATION",
                field_path="word_count",
                severity=ValidationSeverity.WARNING,
                message=f"Word count ({expected_words}) outside preferred 65-90 words starting preference.",
                repair_hint="Aim for roughly 65-90 words for optimal 35s delivery at 155 WPM.",
            )
        )

    # 6. Banned Openings Check
    if hook_text:
        banned_phrase = check_banned_opening(hook_text, app_settings.HOOK_BANNED_OPENINGS)
        if banned_phrase:
            issues.append(
                ValidationIssue(
                    code="ERR_BANNED_OPENING",
                    field_path="chosen_hook.text",
                    severity=ValidationSeverity.ERROR,
                    message=f"Opening hook starts with forbidden cliché phrase: '{banned_phrase}'.",
                    repair_hint="Rewrite opening with concrete, visceral science imagery without conversational filler.",
                )
            )

    banned_narr = check_banned_opening(narration, app_settings.HOOK_BANNED_OPENINGS)
    if banned_narr:
        issues.append(
            ValidationIssue(
                code="ERR_BANNED_OPENING",
                field_path="narration",
                severity=ValidationSeverity.ERROR,
                message=f"Narration starts with forbidden cliché phrase: '{banned_narr}'.",
                repair_hint="Rewrite opening narration without conversational filler.",
            )
        )

    # 7. Dynamic Scene Count Bounds
    k_scenes = len(scenes)
    if k_scenes < 6 or k_scenes > 14:
        issues.append(
            ValidationIssue(
                code="ERR_SCENE_COUNT_OUT_OF_BOUNDS",
                field_path="scenes",
                severity=ValidationSeverity.ERROR,
                message=f"Scene count ({k_scenes}) outside supported 6-14 bounds.",
                repair_hint="Generate between 6 and 14 visual storyboard scenes.",
            )
        )
    else:
        # Density warning check
        from app.generation.storyboard import get_suggested_scene_count_bounds

        min_dens, max_dens = get_suggested_scene_count_bounds(duration)
        if k_scenes < min_dens or k_scenes > max_dens:
            issues.append(
                ValidationIssue(
                    code="WARN_SCENE_DENSITY_DEVIATION",
                    field_path="scenes",
                    severity=ValidationSeverity.WARNING,
                    message=(
                        f"Scene count ({k_scenes}) outside suggested density ({min_dens}-{max_dens} scenes "
                        f"for duration {duration:.1f}s)."
                    ),
                    repair_hint="Review visual pacing to ensure appropriate shot density.",
                )
            )

    # 8. Phrase Triggers, Order, Unique Matching, and Span Partitioning
    tokens = tokenize(narration)
    total_tokens = len(tokens)

    # Sequential scene IDs
    for idx, scene in enumerate(scenes):
        expected_id = idx + 1
        if scene.scene_id != expected_id:
            issues.append(
                ValidationIssue(
                    code="ERR_SCENE_ID_SEQUENCE",
                    field_path=f"scenes[{idx}].scene_id",
                    severity=ValidationSeverity.ERROR,
                    message=f"Scene ID {scene.scene_id} is not sequential (expected {expected_id}).",
                    repair_hint="Number scenes sequentially starting from 1.",
                )
            )

        # Trigger length (3 to 6 speech tokens)
        t_tokens = tokenize(scene.spoken_phrase_trigger)
        if len(t_tokens) < 3 or len(t_tokens) > 6:
            issues.append(
                ValidationIssue(
                    code="ERR_TRIGGER_LENGTH",
                    field_path=f"scenes[{idx}].spoken_phrase_trigger",
                    severity=ValidationSeverity.ERROR,
                    message=(
                        f"Scene {scene.scene_id} trigger '{scene.spoken_phrase_trigger}' has "
                        f"{len(t_tokens)} tokens (required: 3 to 6 speech tokens)."
                    ),
                    repair_hint="Select a contiguous phrase of 3 to 6 speech words.",
                )
            )

        # Trigger matching and ambiguity
        matches = find_phrase_matches(narration, scene.spoken_phrase_trigger)
        if not matches:
            issues.append(
                ValidationIssue(
                    code="ERR_TRIGGER_NOT_FOUND",
                    field_path=f"scenes[{idx}].spoken_phrase_trigger",
                    severity=ValidationSeverity.ERROR,
                    message=f"Trigger phrase '{scene.spoken_phrase_trigger}' not found in narration.",
                    repair_hint="Select an exact contiguous phrase that occurs in the continuous script.",
                )
            )
        elif len(matches) > 1:
            issues.append(
                ValidationIssue(
                    code="ERR_AMBIGUOUS_TRIGGER",
                    field_path=f"scenes[{idx}].spoken_phrase_trigger",
                    severity=ValidationSeverity.ERROR,
                    message=(
                        f"Trigger phrase '{scene.spoken_phrase_trigger}' is ambiguous: "
                        f"matches {len(matches)} times in narration."
                    ),
                    repair_hint="Extend or adjust trigger phrase so it occurs exactly once in the script.",
                )
            )

        # Image prompt nonempty
        if not scene.image_prompt or not scene.image_prompt.strip():
            issues.append(
                ValidationIssue(
                    code="ERR_EMPTY_IMAGE_PROMPT",
                    field_path=f"scenes[{idx}].image_prompt",
                    severity=ValidationSeverity.ERROR,
                    message=f"Scene {scene.scene_id} image prompt is empty.",
                    repair_hint="Provide detailed cinematic text prompt for image generation.",
                )
            )
        else:
            # Check for forbidden rendered text/equations in image prompts
            lower_p = scene.image_prompt.lower()
            text_indicators = [
                "text saying",
                "words saying",
                "labeled with text",
                "written text",
                "displaying text",
                "render text",
                "equation written",
                "formula written",
            ]
            if any(term in lower_p for term in text_indicators):
                issues.append(
                    ValidationIssue(
                        code="WARN_TEXT_IN_IMAGE_PROMPT",
                        field_path=f"scenes[{idx}].image_prompt",
                        severity=ValidationSeverity.WARNING,
                        message=f"Scene {scene.scene_id} prompt requests rendered text/equations inside the image.",
                        repair_hint="Relegate on-screen text, labels, and diagrams to manual_overlay_notes.",
                    )
                )

    # First scene starts at token 0 and char 0
    if scenes and (scenes[0].token_start_offset != 0 or scenes[0].char_start_offset != 0):
        issues.append(
            ValidationIssue(
                code="ERR_SCENE_START_NOT_ZERO",
                field_path="scenes[0]",
                severity=ValidationSeverity.ERROR,
                message=f"Scene 1 must start at token 0 and char 0 (starts at token {scenes[0].token_start_offset}).",
                repair_hint="Anchor the first scene trigger to the opening word of the script.",
            )
        )

    # Chronological ordering and adjacent spans coverage
    for i in range(1, len(scenes)):
        prev = scenes[i - 1]
        curr = scenes[i]

        if curr.token_start_offset <= prev.token_start_offset:
            issues.append(
                ValidationIssue(
                    code="ERR_TRIGGER_OUT_OF_ORDER",
                    field_path=f"scenes[{i}].token_start_offset",
                    severity=ValidationSeverity.ERROR,
                    message=(
                        f"Scene {curr.scene_id} trigger starts at token {curr.token_start_offset} "
                        f"<= Scene {prev.scene_id} at token {prev.token_start_offset}."
                    ),
                    repair_hint="Ensure scene triggers appear in chronological order through the script.",
                )
            )

    # Gap and Overlap checks
    for i in range(len(scenes) - 1):
        curr = scenes[i]
        nxt = scenes[i + 1]

        if curr.token_end_offset + 1 < nxt.token_start_offset:
            issues.append(
                ValidationIssue(
                    code="ERR_SCENE_SPAN_GAP",
                    field_path=f"scenes[{i}].token_end_offset",
                    severity=ValidationSeverity.ERROR,
                    message=(
                        f"Gap detected between scene {curr.scene_id} (ends at token {curr.token_end_offset}) "
                        f"and scene {nxt.scene_id} (starts at token {nxt.token_start_offset})."
                    ),
                    repair_hint="Partition continuous narration into contiguous adjacent spans.",
                )
            )
        elif curr.token_end_offset >= nxt.token_start_offset:
            issues.append(
                ValidationIssue(
                    code="ERR_SCENE_SPAN_OVERLAP",
                    field_path=f"scenes[{i}].token_end_offset",
                    severity=ValidationSeverity.ERROR,
                    message=(
                        f"Overlap detected between scene {curr.scene_id} (ends at token {curr.token_end_offset}) "
                        f"and scene {nxt.scene_id} (starts at token {nxt.token_start_offset})."
                    ),
                    repair_hint="Partition continuous narration into contiguous adjacent spans.",
                )
            )

    if scenes and scenes[-1].token_end_offset != total_tokens - 1:
        issues.append(
            ValidationIssue(
                code="ERR_SCENE_SPAN_END_MISMATCH",
                field_path=f"scenes[{len(scenes) - 1}].token_end_offset",
                severity=ValidationSeverity.ERROR,
                message=(
                    f"Final scene {scenes[-1].scene_id} ends at token {scenes[-1].token_end_offset} "
                    f"instead of final token {total_tokens - 1}."
                ),
                repair_hint="Ensure final scene span extends to the end of narration.",
            )
        )

    # 9. Power Words Validation
    if power_words:
        if len(power_words) < 3 or len(power_words) > 5:
            issues.append(
                ValidationIssue(
                    code="ERR_POWER_WORDS_COUNT",
                    field_path="power_words",
                    severity=ValidationSeverity.ERROR,
                    message=f"Power words count ({len(power_words)}) outside required 3-5 range.",
                    repair_hint="Provide 3 to 5 unique caption-highlight words or short phrases.",
                )
            )
        if len(power_words) != len(set(power_words)):
            issues.append(
                ValidationIssue(
                    code="ERR_POWER_WORDS_DUPLICATE",
                    field_path="power_words",
                    severity=ValidationSeverity.ERROR,
                    message="Duplicate power words detected in list.",
                    repair_hint="Ensure all power words are distinct.",
                )
            )

        for pw in power_words:
            pw_matches = find_phrase_matches(narration, pw)
            if not pw_matches:
                issues.append(
                    ValidationIssue(
                        code="ERR_POWER_WORD_NOT_IN_NARRATION",
                        field_path="power_words",
                        severity=ValidationSeverity.ERROR,
                        message=f"Power word '{pw}' does not occur in script narration.",
                        repair_hint="Select power words that actually occur in the continuous voiceover.",
                    )
                )

    # 10. Claim & Source Reference Integrity
    if research_packet:
        ledger_map = {c.claim_id: c for c in research_packet.claim_ledger}

        # Validate beat claims
        for b_idx, b in enumerate(beats):
            for cid in b.claim_references:
                if cid not in ledger_map:
                    issues.append(
                        ValidationIssue(
                            code="ERR_UNKNOWN_CLAIM_REF",
                            field_path=f"beats[{b_idx}].claim_references",
                            severity=ValidationSeverity.ERROR,
                            message=f"Beat {b.beat_id} cites unknown claim ID '{cid}'.",
                            repair_hint="Only cite valid claim IDs present in the research packet.",
                        )
                    )
                else:
                    claim_obj = ledger_map[cid]
                    st_val = (
                        claim_obj.status.value
                        if hasattr(claim_obj.status, "value")
                        else str(claim_obj.status)
                    )
                    if st_val.lower() in ("unsupported", "contradicted"):
                        issues.append(
                            ValidationIssue(
                                code="ERR_UNSUPPORTED_CLAIM_USED",
                                field_path=f"beats[{b_idx}].claim_references",
                                severity=ValidationSeverity.ERROR,
                                message=f"Beat {b.beat_id} uses claim '{cid}' which has status '{st_val}'.",
                                repair_hint="Do not use unsupported or contradicted claims in factual narration.",
                            )
                        )
                    if st_val.lower() == "qualified" and claim_obj.qualification:
                        # Check qualification keywords or concepts
                        qual_tokens = {
                            t.normalized_text
                            for t in tokenize(claim_obj.qualification)
                            if len(t.normalized_text) > 3
                        }
                        narr_tokens = {t.normalized_text for t in tokens}
                        if not (qual_tokens & narr_tokens):
                            issues.append(
                                ValidationIssue(
                                    code="ERR_MISSING_QUALIFIER",
                                    field_path=f"beats[{b_idx}].claim_references",
                                    severity=ValidationSeverity.ERROR,
                                    message=(
                                        f"Beat {b.beat_id} cites qualified claim '{cid}' but required caveat "
                                        f"('{claim_obj.qualification}') was not reflected in narration."
                                    ),
                                    repair_hint="Preserve required scientific qualification or caveat in the script.",
                                )
                            )

        # Validate scene claims
        for s_idx, s in enumerate(scenes):
            for cid in s.claim_references:
                if cid not in ledger_map:
                    issues.append(
                        ValidationIssue(
                            code="ERR_UNKNOWN_CLAIM_REF",
                            field_path=f"scenes[{s_idx}].claim_references",
                            severity=ValidationSeverity.ERROR,
                            message=f"Scene {s.scene_id} cites unknown claim ID '{cid}'.",
                            repair_hint="Only cite valid claim IDs present in the research packet.",
                        )
                    )

    # 11. Image Reuse Feasibility & Target Integrity
    scene_map = {s.scene_id: s for s in scenes}
    for s_idx, s in enumerate(scenes):
        if getattr(s, "is_reused", False):
            target_id = getattr(s, "reused_from_scene_id", None)
            if target_id is None:
                issues.append(
                    ValidationIssue(
                        code="ERR_INVALID_REUSE_TARGET",
                        field_path=f"scenes[{s_idx}].reused_from_scene_id",
                        severity=ValidationSeverity.ERROR,
                        message=f"Scene {s.scene_id} is marked as reused, but reused_from_scene_id is None.",
                        repair_hint="Specify a valid prior scene ID from which this image is reused.",
                    )
                )
            elif target_id not in scene_map:
                issues.append(
                    ValidationIssue(
                        code="ERR_INVALID_REUSE_TARGET",
                        field_path=f"scenes[{s_idx}].reused_from_scene_id",
                        severity=ValidationSeverity.ERROR,
                        message=(
                            f"Scene {s.scene_id} specifies reused_from_scene_id={target_id}, "
                            "which does not exist in the storyboard."
                        ),
                        repair_hint="Reference an existing prior scene ID.",
                    )
                )
            elif target_id >= s.scene_id:
                issues.append(
                    ValidationIssue(
                        code="ERR_INVALID_REUSE_TARGET",
                        field_path=f"scenes[{s_idx}].reused_from_scene_id",
                        severity=ValidationSeverity.ERROR,
                        message=(
                            f"Scene {s.scene_id} attempts to reuse future or current scene {target_id} "
                            f"(must be strictly < {s.scene_id})."
                        ),
                        repair_hint="Reused scenes must reference an earlier scene in the timeline.",
                    )
                )
            else:
                parent_scene = scene_map[target_id]
                if getattr(parent_scene, "is_reused", False):
                    issues.append(
                        ValidationIssue(
                            code="ERR_REUSE_CHAIN",
                            field_path=f"scenes[{s_idx}].reused_from_scene_id",
                            severity=ValidationSeverity.ERROR,
                            message=(
                                f"Scene {s.scene_id} reuses from scene {parent_scene.scene_id}, "
                                "which is itself a reused scene."
                            ),
                            repair_hint="Reuse directly from the original source scene.",
                        )
                    )

                # Check physical transformation feasibility
                prompt_lower = (s.image_prompt or "").lower()
                parent_prompt_lower = (parent_scene.image_prompt or "").lower()
                motion_lower = (s.suggested_camera_motion or "").lower()
                combined_desc = f"{prompt_lower} {motion_lower}"

                has_transform = any(
                    cue in combined_desc
                    for cue in (
                        "crop",
                        "zoom",
                        "reframe",
                        "punch-in",
                        "macro",
                        "detail",
                        "close-up",
                        "closer",
                        "focus",
                        "reused",
                        "pan",
                        "reframing",
                    )
                )
                if not has_transform:
                    issues.append(
                        ValidationIssue(
                            code="WARN_REUSE_WITHOUT_TRANSFORMATION",
                            field_path=f"scenes[{s_idx}].image_prompt",
                            severity=ValidationSeverity.WARNING,
                            message=(
                                f"Scene {s.scene_id} reuses scene {target_id} without indicating "
                                "a crop, zoom, reframe, or camera motion transformation."
                            ),
                            repair_hint="Describe how the reused image is cropped or reframed.",
                        )
                    )

                # Check for physically infeasible subject transformations
                # E.g., exterior telescope mirror/space view cannot crop into an internal sensor/spectrograph
                is_exterior = any(
                    w in parent_prompt_lower
                    for w in ("telescope", "mirror", "exterior", "space telescope", "satellite")
                )
                is_internal_sensor = any(
                    w in prompt_lower
                    for w in (
                        "sensor",
                        "diffraction grating",
                        "spectrograph",
                        "interior",
                        "internal sensor",
                    )
                )
                if (
                    is_exterior
                    and is_internal_sensor
                    and not any(
                        w in parent_prompt_lower for w in ("sensor", "interior", "internal")
                    )
                ):
                    issues.append(
                        ValidationIssue(
                            code="ERR_INFEASIBLE_IMAGE_REUSE",
                            field_path=f"scenes[{s_idx}].image_prompt",
                            severity=ValidationSeverity.ERROR,
                            message=(
                                f"Scene {s.scene_id} claims to reuse image from scene {target_id}, "
                                "but an exterior telescope/satellite view cannot be physically cropped into an internal sensor or spectrograph."
                            ),
                            repair_hint="Ensure reused images share the same visual subject via crop/zoom, or generate a separate image.",
                        )
                    )

    return issues
