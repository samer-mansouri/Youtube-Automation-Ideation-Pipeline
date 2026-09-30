"""Factual and scientific consistency audit for visual storyboard scene prompts.

Audits visual scene drafts against research facts, ensuring:
1. Object class continuity (e.g. no gas-giant depictions for rocky super-Earths).
2. Mandatory scientific cautions for speculative/unobserved features (e.g. planetary cores, nightside).
3. Legitimate framing and required cautions for non-observational laboratory or observatory scenes.
4. Correct optical physics: telescopes collect incoming light; they do not shoot beams or project illumination into deep space.
5. Specimen fidelity: microscopy resolves fine structures without physically altering or mutating the specimen.
6. Honest depiction classifications: no fictional holographic rooms as operational hardware; ancient galaxy studies not speculative future.
7. Separation of photometric light curves from physical surface cracks or fractures.
8. Distinguishing gas chemistry emission from stellar core brightness.
9. Rejecting unsupported centrifugal expulsion mechanisms when stellar winds/radiation pressure apply.
10. Strict asset reuse integrity (chronological validity, existing target scenes, compatible depiction types).
11. Relegating complex charts, graphs, and equations to manual_overlay_notes.
"""

from __future__ import annotations

import re
from typing import Any

from app.models.candidate import Candidate
from app.models.diagnostics import ValidationIssue, ValidationSeverity
from app.models.research import ResearchPacket
from app.models.scene import DepictionType
from app.research.reconciliation import detect_object_classes

SPECULATIVE_FEATURES = [
    (r"\b(?:glowing|molten|inner|deep)\s+core\b", "unobserved planetary core"),
    (r"\b(?:dark|cooler|freezing)\s+nightside\b", "unobserved planetary nightside"),
    (r"\bcomplex\s+chemical\s+composition\b", "unverified chemical complexity"),
    (
        r"\b(?:unknown|unverified)\s+atmospheric\s+composition\s+(?:presented|shown)\s+as\s+measured\b",
        "unknown atmospheric composition",
    ),
    (
        r"\bunknown\s+composition\b",
        "unknown atmospheric composition",
    ),
]

NON_OBSERVATIONAL_LAB_PATTERNS = [
    r"\bscientists?\b.*\b(?:observatory|laboratory|lab|displays?)\b",
    r"\bfuturistic\s+observatory\b",
    r"\bholographic\s+displays?\b",
]

REVERSED_OPTICAL_PHYSICS_PATTERNS = [
    r"\b(?:telescope|observatory|jwst|hubble|dish|mirror|lens|aperture)\b.*?\b(?:shooting|emitting|projecting|firing|blasting|beaming)\b.*?\b(?:laser|beam|light|rays?|radiation)\b.*?\b(?:into\s+space|at\s+the\s+stars?|into\s+the\s+cosmos|at\s+the\s+galaxy|into\s+deep\s+space|across\s+interstellar)\b",
    r"\b(?:beams?|lasers?|light\s+rays?|illumination)\b.*?\b(?:shooting|emitting|projecting|emanating|firing)\s+from\s+(?:the\s+)?(?:telescope|observatory|primary\s+mirror|lens|aperture)\b",
    r"\b(?:telescope|observatory)\b.*?\b(?:illuminating|lighting\s+up)\b.*?\b(?:distant\s+galaxy|nebula|star|exoplanet|cosmos|deep\s+space)\b",
]

ALTERED_SPECIMEN_PATTERNS = [
    r"\b(?:microscope|microscopy|super-resolution|optical\s+imaging)\b.*?\b(?:alters?|modifies?|transforms?|mutates?|reshapes?)\s+(?:the\s+)?(?:living\s+)?(?:cell|specimen|sample|tissue|organism|protein|molecule)\b",
    r"\b(?:cell|specimen|sample|tissue|organism|protein|molecule)\b.*?\b(?:transforming|mutating|changing\s+physical\s+structure)\s+(?:because\s+of|due\s+to|under)\s+(?:the\s+)?(?:microscope|observation|imaging)\b",
]

MISLEADING_LIGHT_CURVE_CRACKS_PATTERNS = [
    r"\b(?:light\s*curves?|brightness\s*dips?|dimming|photometric\s*variations?)\b.*?\b(?:physical\s+cracks?|fractures?|fissures?|splitting\s+surface)\b",
    r"\b(?:physical\s+cracks?|fractures?|surface\s+fissures?)\b.*?\b(?:representing|depicting|showing)\s+(?:the\s+)?(?:light\s*curves?|brightness\s*drops?|dimming)\b",
]

CONFLATED_GAS_STAR_BRIGHTNESS_PATTERNS = [
    r"\b(?:gas\s+chemistry|molecular\s+abundance|chemical\s+composition)\b.*?\b(?:depicted\s+as|shown\s+as|represented\s+by)\s+(?:extreme\s+|hyper\s+|unsupported\s+)?(?:star|stellar|core)\s+brightness\b",
    r"\bstar\s+brightness\b.*?\b(?:proving|depicting|representing)\s+gas\s+chemistry\b",
]

UNSUPPORTED_EXPULSION_PATTERNS = [
    r"\b(?:centrifugal\s+expulsion|centrifugal\s+flinging|spinning\s+so\s+fast\s+it\s+hurls|spun\s+off\s+by\s+rotation)\b",
]

OVERLAY_PROMPT_PATTERNS = [
    r"\b(?:render|generate|draw|display)\s+(?:detailed|complex)?\s*(?:axes|axis\s+labels|data\s+plots?|line\s+graphs?|mathematical\s+equations?|data\s+tables?)\b",
]


def audit_storyboard_facts(
    scenes: list[Any],
    research_packet: ResearchPacket | None = None,
    candidate: Candidate | None = None,
) -> list[ValidationIssue]:
    """Audit storyboard scenes for physical accuracy, object class matching, and speculative cautions.

    Returns:
        List of ValidationIssue items.
    """
    issues: list[ValidationIssue] = []
    if not scenes:
        return issues

    # 1. Determine expected research object classes
    res_text = ""
    if research_packet:
        res_text = (
            f"{research_packet.central_claim.claim_text} "
            f"{' '.join(c.claim_text for c in research_packet.claim_ledger)}"
        )
    res_classes = detect_object_classes(res_text)

    # Build scene lookup map for reuse checks
    scene_map: dict[int, Any] = {}
    for idx, s in enumerate(scenes, 1):
        sid = getattr(s, "scene_id", None) or (s.get("scene_id") if isinstance(s, dict) else idx)
        scene_map[sid] = s

    for idx, scene in enumerate(scenes, 1):
        scene_id = getattr(scene, "scene_id", None) or (
            scene.get("scene_id") if isinstance(scene, dict) else idx
        )
        prompt = getattr(scene, "image_prompt", "") or (
            scene.get("image_prompt", "") if isinstance(scene, dict) else ""
        )
        cautions_raw = (
            getattr(scene, "scientific_cautions", None)
            or getattr(scene, "scientific_caution", None)
            or (scene.get("scientific_cautions") if isinstance(scene, dict) else None)
            or []
        )
        if isinstance(cautions_raw, list):
            caution = " ".join(cautions_raw)
        else:
            caution = str(cautions_raw)

        prompt_lower = prompt.lower()
        caution_lower = caution.lower()
        has_caution = bool(caution_lower.strip() and caution_lower.strip() != "none")

        # Extract depiction type safely
        dt_raw = getattr(scene, "depiction_type", None) or (
            scene.get("depiction_type") if isinstance(scene, dict) else None
        )
        dt_val = dt_raw.value if hasattr(dt_raw, "value") else str(dt_raw or "").lower().strip()

        # A. Planetary class contradiction check
        prompt_classes = detect_object_classes(prompt)
        if "rocky_terrestrial" in res_classes and "gas_giant" in prompt_classes:
            issues.append(
                ValidationIssue(
                    code="ERR_STORYBOARD_CLASS_CONTRADICTION",
                    field_path=f"scenes[{scene_id}].image_prompt",
                    severity=ValidationSeverity.ERROR,
                    message=(
                        f"Scene {scene_id} prompt depicts a gas giant exoplanet, but research "
                        f"establishes the subject is a rocky super-Earth / terrestrial world."
                    ),
                    repair_hint="Depict the planet as a rocky terrestrial world, not a gas giant.",
                )
            )

        # B. Speculative unobserved interior / nightside / composition features
        for pat, feat_name in SPECULATIVE_FEATURES:
            if re.search(pat, prompt_lower):
                if not has_caution or feat_name.split()[-1] not in caution_lower:
                    issues.append(
                        ValidationIssue(
                            code="ERR_STORYBOARD_UNQUALIFIED_SPECULATION",
                            field_path=f"scenes[{scene_id}].scientific_caution",
                            severity=ValidationSeverity.ERROR,
                            message=(
                                f"Scene {scene_id} depicts {feat_name} ('{prompt[:60]}...'), "
                                f"which is speculative or unobserved; mandatory scientific_caution is missing."
                            ),
                            repair_hint=f"Add scientific_caution explicitly noting {feat_name} is an unobserved conceptual visualization.",
                        )
                    )

        # C. Non-observational laboratory / futuristic observatory scenes
        is_lab_scene = any(re.search(pat, prompt_lower) for pat in NON_OBSERVATIONAL_LAB_PATTERNS)
        if is_lab_scene:
            if not has_caution or not any(
                term in caution_lower
                for term in (
                    "illustrative",
                    "conceptual",
                    "narrative",
                    "framing",
                    "not observational",
                    "not literal",
                )
            ):
                issues.append(
                    ValidationIssue(
                        code="ERR_STORYBOARD_UNQUALIFIED_LAB_SCENE",
                        field_path=f"scenes[{scene_id}].scientific_caution",
                        severity=ValidationSeverity.ERROR,
                        message=(
                            f"Scene {scene_id} depicts a non-observational laboratory/observatory setting without "
                            f"mandatory scientific_caution clarifying it is for illustrative narrative framing."
                        ),
                        repair_hint="Add scientific_caution clarifying the scene provides illustrative narrative framing, not observational data.",
                    )
                )

        # D. Reversed optical physics (telescope depicted emitting beams into space)
        # Note: Disclaimers do NOT approve physically reversed mechanisms.
        if any(re.search(pat, prompt_lower) for pat in REVERSED_OPTICAL_PHYSICS_PATTERNS):
            issues.append(
                ValidationIssue(
                    code="ERR_PHYSICS_DIRECTION_REVERSED",
                    field_path=f"scenes[{scene_id}].image_prompt",
                    severity=ValidationSeverity.ERROR,
                    message=(
                        f"Scene {scene_id} depicts reversed optical physics: passive telescopes/observatories "
                        f"collect incoming faint photons from deep space; they must not be depicted shooting "
                        f"beams or projecting illumination into space."
                    ),
                    repair_hint="Depict the telescope collecting and focusing faint incoming photons from the distant subject, not emitting outward illumination.",
                )
            )

        # E. Specimen alteration (microscopy modifying/altering living specimen)
        if any(re.search(pat, prompt_lower) for pat in ALTERED_SPECIMEN_PATTERNS):
            issues.append(
                ValidationIssue(
                    code="ERR_ALTERED_SPECIMEN_FRAMING",
                    field_path=f"scenes[{scene_id}].image_prompt",
                    severity=ValidationSeverity.ERROR,
                    message=(
                        f"Scene {scene_id} depicts specimen alteration: microscopy resolves fine structures; "
                        f"it does not physically alter, mutate, or transform the specimen during observation."
                    ),
                    repair_hint="Depict the microscope resolving previously unseen internal detail while the physical specimen remains unchanged.",
                )
            )

        # F. Misleading light curve / physical cracks framing
        if any(re.search(pat, prompt_lower) for pat in MISLEADING_LIGHT_CURVE_CRACKS_PATTERNS):
            issues.append(
                ValidationIssue(
                    code="ERR_MISLEADING_LIGHT_CURVE_CRACKS",
                    field_path=f"scenes[{scene_id}].image_prompt",
                    severity=ValidationSeverity.ERROR,
                    message=(
                        f"Scene {scene_id} depicts photometric light curve dips as literal physical "
                        f"surface cracks or fractures."
                    ),
                    repair_hint="Separate photometric data into manual_overlay_notes and depict the physical body with realistic continuous surface/illumination.",
                )
            )

        # G. Conflated gas chemistry / star brightness
        if any(re.search(pat, prompt_lower) for pat in CONFLATED_GAS_STAR_BRIGHTNESS_PATTERNS):
            issues.append(
                ValidationIssue(
                    code="ERR_CONFLATED_GAS_STAR_BRIGHTNESS",
                    field_path=f"scenes[{scene_id}].image_prompt",
                    severity=ValidationSeverity.ERROR,
                    message=(
                        f"Scene {scene_id} conflates gas chemistry/composition with star/core brightness."
                    ),
                    repair_hint="Depict spectroscopic signatures or absorption bands in manual_overlay_notes, rather than increasing star luminosity.",
                )
            )

        # H. Unsupported centrifugal expulsion mechanism
        if any(re.search(pat, prompt_lower) for pat in UNSUPPORTED_EXPULSION_PATTERNS):
            issues.append(
                ValidationIssue(
                    code="ERR_UNSUPPORTED_EXPULSION_MECHANISM",
                    field_path=f"scenes[{scene_id}].image_prompt",
                    severity=ValidationSeverity.ERROR,
                    message=(
                        f"Scene {scene_id} depicts unsupported centrifugal expulsion; mass loss in these "
                        f"systems is driven by radiation pressure and stellar winds, not rotational spin-off."
                    ),
                    repair_hint="Depict radiation pressure and powerful stellar winds driving the mass loss/bubble expansion.",
                )
            )

        # I. Depiction type misclassification
        if dt_val in (DepictionType.OPERATIONAL_HARDWARE.value, "operational_hardware"):
            if re.search(
                r"\bholographic\s+(?:room|chamber|display|table)|holodeck|sci-fi\s+command\s+center\b",
                prompt_lower,
            ):
                issues.append(
                    ValidationIssue(
                        code="ERR_MISCLASSIFIED_DEPICTION_TYPE",
                        field_path=f"scenes[{scene_id}].depiction_type",
                        severity=ValidationSeverity.ERROR,
                        message=(
                            f"Scene {scene_id} is classified as operational_hardware but depicts a "
                            f"fictional or futuristic holographic environment."
                        ),
                        repair_hint="Reclassify as conceptual_visualization or speculative_future, or depict real physical laboratory hardware.",
                    )
                )
        elif dt_val in (DepictionType.SPECULATIVE_FUTURE.value, "speculative_future"):
            if re.search(
                r"\b(?:ancient\s+galaxies|early\s+universe|distant\s+galaxies|cosmic\s+dawn|first\s+stars)\b",
                prompt_lower,
            ):
                issues.append(
                    ValidationIssue(
                        code="ERR_MISCLASSIFIED_DEPICTION_TYPE",
                        field_path=f"scenes[{scene_id}].depiction_type",
                        severity=ValidationSeverity.ERROR,
                        message=(
                            f"Scene {scene_id} depicts an ancient galaxy / cosmic dawn study but is "
                            f"classified as speculative_future."
                        ),
                        repair_hint="Classify as conceptual_visualization, simulation_reconstruction, or observed_reference.",
                    )
                )

        # J. Asset reuse integrity
        is_reused = getattr(scene, "is_reused", False) or (
            scene.get("is_reused", False) if isinstance(scene, dict) else False
        )
        reused_from = getattr(scene, "reused_from_scene_id", None) or (
            scene.get("reused_from_scene_id") if isinstance(scene, dict) else None
        )
        if is_reused:
            if reused_from is None:
                issues.append(
                    ValidationIssue(
                        code="ERR_INVALID_ASSET_REUSE",
                        field_path=f"scenes[{scene_id}].reused_from_scene_id",
                        severity=ValidationSeverity.ERROR,
                        message=f"Scene {scene_id} has is_reused=True but reused_from_scene_id is None.",
                        repair_hint="Specify the 1-based scene_id of the earlier base asset being reused.",
                    )
                )
            elif reused_from >= scene_id:
                issues.append(
                    ValidationIssue(
                        code="ERR_INVALID_ASSET_REUSE",
                        field_path=f"scenes[{scene_id}].reused_from_scene_id",
                        severity=ValidationSeverity.ERROR,
                        message=(
                            f"Scene {scene_id} reuses scene {reused_from}, which is not an earlier "
                            f"scene (must be < {scene_id})."
                        ),
                        repair_hint="Asset reuse can only reference previously established scenes.",
                    )
                )
            elif reused_from not in scene_map:
                issues.append(
                    ValidationIssue(
                        code="ERR_INVALID_ASSET_REUSE",
                        field_path=f"scenes[{scene_id}].reused_from_scene_id",
                        severity=ValidationSeverity.ERROR,
                        message=f"Scene {scene_id} reuses non-existent scene {reused_from}.",
                        repair_hint="Ensure reused_from_scene_id points to an existing scene in the storyboard.",
                    )
                )
            else:
                target_s = scene_map[reused_from]
                t_dt = getattr(target_s, "depiction_type", None) or (
                    target_s.get("depiction_type") if isinstance(target_s, dict) else None
                )
                t_dt_val = t_dt.value if hasattr(t_dt, "value") else str(t_dt or "").lower().strip()
                if t_dt_val and dt_val and t_dt_val != dt_val:
                    issues.append(
                        ValidationIssue(
                            code="ERR_INVALID_ASSET_REUSE",
                            field_path=f"scenes[{scene_id}].depiction_type",
                            severity=ValidationSeverity.ERROR,
                            message=(
                                f"Scene {scene_id} ({dt_val}) reuses scene {reused_from} with "
                                f"conflicting depiction_type ({t_dt_val})."
                            ),
                            repair_hint="Reused assets must share compatible depiction types.",
                        )
                    )
        else:
            if reused_from is not None:
                issues.append(
                    ValidationIssue(
                        code="ERR_INVALID_ASSET_REUSE",
                        field_path=f"scenes[{scene_id}].reused_from_scene_id",
                        severity=ValidationSeverity.ERROR,
                        message=f"Scene {scene_id} has is_reused=False but specifies reused_from_scene_id={reused_from}.",
                        repair_hint="Set is_reused=True if reusing an image, or set reused_from_scene_id=None.",
                    )
                )

        # K. Authored overlay separation from image prompt
        overlay_notes = getattr(scene, "manual_overlay_notes", None) or (
            scene.get("manual_overlay_notes") if isinstance(scene, dict) else None
        )
        has_overlay_notes = bool(
            overlay_notes and overlay_notes.strip() and overlay_notes.strip().lower() != "none"
        )
        if any(re.search(pat, prompt_lower) for pat in OVERLAY_PROMPT_PATTERNS):
            if not has_overlay_notes:
                issues.append(
                    ValidationIssue(
                        code="ERR_AUTHORED_OVERLAY_IN_PROMPT",
                        field_path=f"scenes[{scene_id}].manual_overlay_notes",
                        severity=ValidationSeverity.ERROR,
                        message=(
                            f"Scene {scene_id} requests complex graph/equation rendering inside image prompt; "
                            f"exact charts, axes, and text must be placed in manual_overlay_notes."
                        ),
                        repair_hint="Move chart, graph, and equation instructions to manual_overlay_notes.",
                    )
                )

    return issues
