"""Artifact versioning, dependency tracking, and invalidation graph engine.

Provides strict lineage tracking across:
1. Research Packet & Claims (research_version)
2. Chosen Opening Hook (hook_version)
3. Script Variant & Narration (script_version)
4. Storyboard Scenes (storyboard_version)
5. Structured Review Report (review_version)

Rules:
- Scene-only edit: updates storyboard_version; preserves research, hook, and narration.
- Hook edit: updates hook_version and script_version (Beat 1 narration equals hook text); preserves research.
- Research edit: updates research_version; invalidates script, storyboard, and reviews.
- Review validation: a review report is valid ONLY IF its declared input versions match active artifact versions.
"""

from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass
from typing import Any

from app.models.drafts import StructuredReviewReportDraft
from app.models.hook import HookCandidate
from app.models.research import ResearchPacket
from app.models.scene import StoryboardResult
from app.models.script import ScriptVariant

logger = logging.getLogger(__name__)


def compute_artifact_hash(data: Any) -> str:
    """Compute a deterministic 16-character SHA-256 hash for any artifact or dictionary."""
    if hasattr(data, "model_dump_json"):
        serialized = data.model_dump_json()
    elif isinstance(data, dict):
        serialized = json.dumps(data, sort_keys=True, default=str)
    else:
        serialized = str(data)

    digest = hashlib.sha256(serialized.encode("utf-8")).hexdigest()
    return digest[:16]


@dataclass
class ArtifactVersionMap:
    """Active versions of all pipeline artifacts for a candidate run."""

    candidate_id: str
    research_version: str = "r1_init"
    hook_version: str = "h1_init"
    script_version: str = "s1_init"
    storyboard_version: str = "sb1_init"
    review_version: str = "rev1_init"

    def to_dict(self) -> dict[str, str]:
        return {
            "candidate_id": self.candidate_id,
            "research_version": self.research_version,
            "hook_version": self.hook_version,
            "script_version": self.script_version,
            "storyboard_version": self.storyboard_version,
            "review_version": self.review_version,
        }


class ArtifactLineageTracker:
    """Tracks artifact dependencies and manages fine-grained invalidation graph."""

    def __init__(self, candidate_id: str) -> None:
        self.candidate_id = candidate_id
        self.versions = ArtifactVersionMap(candidate_id=candidate_id)
        self.invalidation_history: list[dict[str, Any]] = []

    def update_research(self, packet: ResearchPacket) -> str:
        """Update research packet version. Invalidates script, storyboard, and reviews."""
        old_v = self.versions.research_version
        new_v = f"r_{compute_artifact_hash(packet)}"
        self.versions.research_version = new_v
        self._record_invalidation(
            scope="research",
            old_version=old_v,
            new_version=new_v,
            invalidated_artifacts=["script", "storyboard", "review"],
        )
        return new_v

    def update_hook(self, hook: HookCandidate) -> str:
        """Update hook version.

        Invalidates script_version (Beat 1 narration equals hook text) and reviews.
        Preserves research_version!
        """
        old_v = self.versions.hook_version
        new_v = f"h_{compute_artifact_hash(hook.text)}"
        self.versions.hook_version = new_v
        # Updating hook also increments script version since Beat 1 narration changed
        self.versions.script_version = f"s_from_{new_v}"
        self.versions.storyboard_version = f"sb_from_{new_v}"
        self._record_invalidation(
            scope="hook",
            old_version=old_v,
            new_version=new_v,
            invalidated_artifacts=["script_beat_1", "narration", "storyboard_triggers", "review"],
        )
        return new_v

    def update_script(self, script: ScriptVariant) -> str:
        """Update script variant version.

        Invalidates storyboard triggers and reviews. Preserves research and hook!
        """
        old_v = self.versions.script_version
        new_v = f"s_{compute_artifact_hash(script.full_script_continuous)}"
        self.versions.script_version = new_v
        self.versions.storyboard_version = f"sb_from_{new_v}"
        self._record_invalidation(
            scope="script",
            old_version=old_v,
            new_version=new_v,
            invalidated_artifacts=["storyboard_triggers", "review"],
        )
        return new_v

    def update_storyboard(self, storyboard: StoryboardResult) -> str:
        """Update storyboard scenes version.

        Invalidates review_version. Preserves research, hook, and script narration!
        """
        old_v = self.versions.storyboard_version
        scene_prompts = "".join(s.image_prompt for s in storyboard.scenes)
        new_v = f"sb_{compute_artifact_hash(scene_prompts)}"
        self.versions.storyboard_version = new_v
        self._record_invalidation(
            scope="storyboard",
            old_version=old_v,
            new_version=new_v,
            invalidated_artifacts=["review"],
        )
        return new_v

    def update_review(self, report: StructuredReviewReportDraft) -> str:
        """Record new active review version for current artifact versions."""
        old_v = self.versions.review_version
        new_v = f"rev_{compute_artifact_hash(report)}"
        self.versions.review_version = new_v
        self._record_invalidation(
            scope="review",
            old_version=old_v,
            new_version=new_v,
            invalidated_artifacts=[],
        )
        return new_v

    def is_review_fresh(self, declared_versions: dict[str, str]) -> bool:
        """Check if declared review input versions match current active artifact versions."""
        for key in ("research_version", "hook_version", "script_version", "storyboard_version"):
            if declared_versions.get(key) != getattr(self.versions, key, None):
                logger.warning(
                    "Stale review detected for %s: declared %s != current %s",
                    key,
                    declared_versions.get(key),
                    getattr(self.versions, key, None),
                )
                return False
        return True

    def _record_invalidation(
        self,
        scope: str,
        old_version: str,
        new_version: str,
        invalidated_artifacts: list[str],
    ) -> None:
        self.invalidation_history.append(
            {
                "scope": scope,
                "old_version": old_version,
                "new_version": new_version,
                "invalidated_artifacts": invalidated_artifacts,
                "current_versions": self.versions.to_dict(),
            }
        )


class ArtifactDependencyGraph:
    """Formal directed acyclic graph defining artifact invalidation relationships."""

    # Downstream dependencies: modifying key invalidates all values in list
    DEPENDENCIES: dict[str, list[str]] = {
        "research": ["hook", "script", "storyboard", "review"],
        "hook": ["script", "storyboard", "review"],
        "script": ["storyboard", "review"],
        "storyboard": ["review"],
        "review": [],
    }

    @classmethod
    def get_invalidation_closure(cls, artifact_type: str) -> list[str]:
        """Compute transitive downstream invalidation closure for a given artifact type.

        Example:
            get_invalidation_closure("script") -> ["storyboard", "review"]
            get_invalidation_closure("storyboard") -> ["review"]
            get_invalidation_closure("research") -> ["hook", "script", "storyboard", "review"]
        """
        norm_type = (
            artifact_type.replace("_v", "")
            .replace("_version", "")
            .replace("_result", "")
            .replace("scene", "storyboard")
            .lower()
        )
        if norm_type not in cls.DEPENDENCIES:
            return []

        visited: set[str] = set()
        queue = list(cls.DEPENDENCIES[norm_type])

        while queue:
            current = queue.pop(0)
            if current not in visited:
                visited.add(current)
                queue.extend(cls.DEPENDENCIES.get(current, []))

        order = ["hook", "script", "storyboard", "review"]
        return [node for node in order if node in visited]

    @classmethod
    def invalidate_state(
        cls,
        state: dict[str, Any],
        modified_artifact: str,
    ) -> tuple[dict[str, Any], list[str]]:
        """Invalidate dependent review and downstream states while preserving unaffected completed artifacts.

        Returns (updated_state, list_of_invalidated_artifacts).
        """
        closure = cls.get_invalidation_closure(modified_artifact)
        updated = dict(state)

        # Any content modification invalidates reviews
        if "review" in closure:
            updated["structural_validation"] = None
            updated["claim_audit"] = None
            updated["quality_assessment"] = None

        return updated, closure
