"""Factual and scientific consistency audit for visual storyboard scene prompts.

Audits visual scene drafts against research facts, ensuring:
1. Object class continuity (e.g. no gas-giant depictions for rocky super-Earths).
2. Mandatory scientific cautions for speculative/unobserved features (e.g. planetary cores, nightside).
3. Legitimate framing and required cautions for non-observational laboratory or observatory scenes.
"""

from __future__ import annotations

import re
from typing import Any

from app.models.candidate import Candidate
from app.models.diagnostics import ValidationIssue, ValidationSeverity
from app.models.research import ResearchPacket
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

    for idx, scene in enumerate(scenes, 1):
        scene_id = getattr(scene, "scene_id", idx)
        prompt = getattr(scene, "image_prompt", "") or ""
        cautions_raw = (
            getattr(scene, "scientific_cautions", None)
            or getattr(scene, "scientific_caution", None)
            or []
        )
        if isinstance(cautions_raw, list):
            caution = " ".join(cautions_raw)
        else:
            caution = str(cautions_raw)
        prompt_lower = prompt.lower()
        caution_lower = caution.lower()
        has_caution = bool(caution_lower.strip() and caution_lower.strip() != "none")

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

    return issues
