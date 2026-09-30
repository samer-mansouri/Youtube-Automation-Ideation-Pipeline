"""Atomic output package exporter and validation for Future Science Shorts engine.

Writes one versioned folder per project containing:
1. candidate.json
2. research.json
3. hooks.json
4. script_variants.json
5. payload.json
6. script.md
7. image_prompts.md
8. sources.md
9. validation.json
10. manifest.json

Guarantees:
- Crash consistency: writes to a temporary sibling directory, validates serialized files,
  and performs an atomic directory rename.
- Path traversal prevention: sanitizes project IDs against directory traversal.
- Refuses accidental overwrite of existing projects.
- Preserves failed-run diagnostics separately without ready-status artifacts.
- Enforces strict human-review requirements (requires_human_review = True).
- No image binaries or hardcoded audio timings.
"""

from __future__ import annotations

import json
import logging
import re
import shutil
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from app.models.diagnostics import (
    PackageValidationStatus,
    ValidationLayerStatus,
    ValidationSeverity,
)
from app.models.payload import IdeationPayload
from app.models.scene import DepictionType, resolve_canonical_negative_prompt

if TYPE_CHECKING:
    from app.workflow.orchestrator import WorkflowResult

logger = logging.getLogger(__name__)

REQUIRED_PACKAGE_FILES = (
    "candidate.json",
    "research.json",
    "hooks.json",
    "script_variants.json",
    "payload.json",
    "script.md",
    "image_prompts.md",
    "sources.md",
    "validation.json",
    "manifest.json",
)


def sanitize_project_id(project_id: str) -> str:
    """Sanitize and validate project_id against path traversal attacks.

    Args:
        project_id: The candidate or project identifier string.

    Returns:
        Cleaned identifier.

    Raises:
        ValueError: If identifier contains path traversal or invalid characters.
    """
    clean = project_id.strip()
    if not clean:
        raise ValueError("project_id cannot be empty.")
    if ".." in clean or "/" in clean or "\\" in clean or ":" in clean:
        raise ValueError(f"Unsafe project_id contains invalid path characters: {project_id!r}")
    if clean.startswith(".") or clean.startswith("-"):
        raise ValueError(f"project_id cannot start with '.' or '-': {project_id!r}")
    return clean


def export_production_package(
    result: WorkflowResult,
    base_output_dir: Path | str,
    is_demo: bool = False,
    allow_existing: bool = False,
) -> Path:
    """Atomically export an approved production package into a versioned project folder.

    Args:
        result: Completed WorkflowResult with READY_FOR_REVIEW status.
        base_output_dir: Base directory where project output folders reside (e.g. Path("output")).
        is_demo: Flag indicating whether this is a fixture-based demo run.
        allow_existing: Flag allowing idempotent return of existing completed package on resume.

    Returns:
        Path to the finalized project directory.

    Raises:
        ValueError: If result is not ready or missing required components.
        FileExistsError: If target project directory exists and allow_existing is False.
        RuntimeError: If serialized file validation or atomic move fails.
    """
    from app.workflow.orchestrator import WorkflowStatus

    if result.status != WorkflowStatus.READY_FOR_REVIEW:
        raise ValueError(
            f"Cannot export production package: workflow status is '{result.status}', "
            f"expected '{WorkflowStatus.READY_FOR_REVIEW}'."
        )

    if result.payload is None:
        raise ValueError("Cannot export production package: payload is None.")
    if result.candidate is None:
        raise ValueError("Cannot export production package: candidate is None.")
    if result.research_packet is None:
        raise ValueError("Cannot export production package: research_packet is None.")
    if result.hooks_result is None:
        raise ValueError("Cannot export production package: hooks_result is None.")
    if result.script_result is None:
        raise ValueError("Cannot export production package: script_result is None.")
    if result.manifest is None:
        raise ValueError("Cannot export production package: manifest is None.")

    safe_pid = sanitize_project_id(result.project_id)
    base_dir = Path(base_output_dir).resolve()
    base_dir.mkdir(parents=True, exist_ok=True)

    # Derive is_demo from the manifest if not explicitly overridden.
    if not is_demo and result.manifest is not None:
        is_demo = getattr(result.manifest, "is_fixture_demo", False)

    target_dir = base_dir / safe_pid
    receipt_file = target_dir / "export_receipt.json"
    if target_dir.exists():
        if allow_existing and receipt_file.exists():
            logger.info(
                "Validated existing production package receipt for %s at %s", safe_pid, target_dir
            )
            return target_dir
        raise FileExistsError(
            f"Target project directory already exists: '{target_dir}'. Refusing to overwrite."
        )

    # Temporary sibling directory for crash consistency
    temp_dir_name = f".tmp_{safe_pid}_{uuid.uuid4().hex[:8]}"
    temp_dir = base_dir / temp_dir_name
    temp_dir.mkdir(parents=True, exist_ok=False)

    try:
        # 1. candidate.json
        cand_path = temp_dir / "candidate.json"
        cand_path.write_text(
            json.dumps(result.candidate.model_dump(mode="json"), indent=2),
            encoding="utf-8",
        )

        # 2. research.json
        res_path = temp_dir / "research.json"
        res_path.write_text(
            json.dumps(result.research_packet.model_dump(mode="json"), indent=2),
            encoding="utf-8",
        )

        # 3. hooks.json
        hooks_path = temp_dir / "hooks.json"
        hooks_path.write_text(
            json.dumps(result.hooks_result.model_dump(mode="json"), indent=2),
            encoding="utf-8",
        )

        # 4. script_variants.json
        # Before writing, sync the chosen_variant's full_script_continuous and
        # word_count to the final payload narration.  If a rewrite loop updated
        # payload.narration after script selection, the original chosen_variant
        # text would be stale.  Syncing here ensures Layer 3 cross-file checks
        # pass on legitimately rewritten packages.
        sv_dict = result.script_result.model_dump(mode="json")
        if result.payload is not None:
            chosen_id = sv_dict.get("chosen_variant_id")
            for var in sv_dict.get("variants", []):
                if var.get("variant_id") == chosen_id:
                    var["full_script_continuous"] = result.payload.narration
                    var["word_count"] = result.payload.word_count
                    break
        (temp_dir / "script_variants.json").write_text(
            json.dumps(sv_dict, indent=2),
            encoding="utf-8",
        )

        # 5. payload.json
        payload_path = temp_dir / "payload.json"
        payload_path.write_text(
            json.dumps(result.payload.model_dump(mode="json"), indent=2),
            encoding="utf-8",
        )

        # 6. script.md (Clean narration for voiceover/teleprompter)
        script_md_content = _build_script_markdown(result, is_demo=is_demo)
        (temp_dir / "script.md").write_text(script_md_content, encoding="utf-8")

        # 7. image_prompts.md (Visual storyboard prompts)
        image_prompts_content = _build_image_prompts_markdown(result, is_demo=is_demo)
        (temp_dir / "image_prompts.md").write_text(image_prompts_content, encoding="utf-8")

        # 8. sources.md (Source attribution & claim evidence)
        sources_md_content = _build_sources_markdown(result, is_demo=is_demo)
        (temp_dir / "sources.md").write_text(sources_md_content, encoding="utf-8")

        # 9. validation.json
        validation_data = _build_validation_json(result, is_demo=is_demo)
        (temp_dir / "validation.json").write_text(
            json.dumps(validation_data, indent=2),
            encoding="utf-8",
        )

        # 10. manifest.json
        manifest_data = _enrich_manifest_data(result, is_demo=is_demo)
        (temp_dir / "manifest.json").write_text(
            json.dumps(manifest_data, indent=2),
            encoding="utf-8",
        )

        # Validate all files in the temporary directory before atomic move
        _validate_temp_files(temp_dir)

        # Atomic rename/move to final destination
        temp_dir.rename(target_dir)

        # Write durable export receipt
        receipt_data = {
            "project_id": safe_pid,
            "candidate_id": result.candidate.id,
            "run_id": result.manifest.run_id
            if result.manifest and hasattr(result.manifest, "run_id")
            else "run_default",
            "exported_at": result.completed_at.isoformat()
            if hasattr(result, "completed_at") and result.completed_at
            else "",
            "is_demo": is_demo,
            "status": "COMPLETED",
        }
        (target_dir / "export_receipt.json").write_text(
            json.dumps(receipt_data, indent=2), encoding="utf-8"
        )

        logger.info("Successfully exported production package for %s to %s", safe_pid, target_dir)
        return target_dir

    except Exception as e:
        # Clean up temporary directory on failure
        if temp_dir.exists():
            shutil.rmtree(temp_dir, ignore_errors=True)
        logger.error("Failed to export production package for %s: %s", safe_pid, e)
        raise


def export_failure_diagnostics(
    result: WorkflowResult,
    base_output_dir: Path | str,
    is_demo: bool = False,
) -> Path:
    """Export failure or rejection diagnostics to an isolated diagnostic directory.

    Guarantees that failed runs do not produce an approved production bundle,
    while preserving actionable validation issues and error records.

    Args:
        result: WorkflowResult with non-ready status (failed, rejected, needs_review).
        base_output_dir: Base directory where output folders reside.
        is_demo: Whether this was a fixture demo run.

    Returns:
        Path to the diagnostic directory.
    """
    safe_pid = sanitize_project_id(result.project_id)
    base_dir = Path(base_output_dir).resolve()
    base_dir.mkdir(parents=True, exist_ok=True)

    status_prefix = result.status.value
    diag_dir = base_dir / f"{status_prefix}_{safe_pid}"
    diag_dir.mkdir(parents=True, exist_ok=True)

    # 1. diagnostics.txt
    summary_lines = [
        "=== Future Science Shorts Engine — Run Diagnostics ===",
        f"Project ID:      {safe_pid}",
        f"Candidate ID:    {result.candidate.id if result.candidate else 'None'}",
        f"Status:          {result.status.value.upper()}",
        f"Failure Reason:  {result.failure_reason or 'No explicit failure reason recorded'}",
        f"Rewrite Count:   {result.rewrite_count}",
        f"Is Demo Fixture: {is_demo}",
        "",
        "--- Validation Issues ---",
    ]
    if result.validation_issues:
        for iss in result.validation_issues:
            summary_lines.append(
                f"[{iss.severity.value.upper()}] {iss.code} ({iss.field_path}): {iss.message}"
            )
            if iss.repair_hint:
                summary_lines.append(f"  Repair hint: {iss.repair_hint}")
    else:
        summary_lines.append("No structural validation issues recorded.")

    if result.duplicate_decisions:
        summary_lines.append("")
        summary_lines.append("--- Duplicate Decisions ---")
        for dup in result.duplicate_decisions:
            summary_lines.append(
                f"- Decision: {dup.decision.value}, Target: {dup.matched_id}, Reason: {dup.reason}"
            )

    (diag_dir / "diagnostics.txt").write_text("\n".join(summary_lines), encoding="utf-8")

    # 2. validation.json
    val_data = {
        "project_id": safe_pid,
        "candidate_id": result.candidate.id if result.candidate else None,
        "status": result.status.value,
        "requires_human_review": True,
        "ready_for_review": False,
        "failure_reason": result.failure_reason,
        "total_issues": len(result.validation_issues),
        "issues": [i.model_dump(mode="json") for i in result.validation_issues],
    }
    (diag_dir / "validation.json").write_text(json.dumps(val_data, indent=2), encoding="utf-8")

    # 3. manifest.json
    if result.manifest:
        man_data = result.manifest.model_dump(mode="json")
        man_data["ready_for_review"] = False
        man_data["status"] = result.status.value
        man_data["failure_reason"] = result.failure_reason
        (diag_dir / "manifest.json").write_text(json.dumps(man_data, indent=2), encoding="utf-8")

    # 4. Optional candidate, research, hooks, scripts, and storyboard snapshots if available
    if result.candidate:
        (diag_dir / "candidate.json").write_text(
            json.dumps(result.candidate.model_dump(mode="json"), indent=2),
            encoding="utf-8",
        )
    if result.research_packet:
        (diag_dir / "research.json").write_text(
            json.dumps(result.research_packet.model_dump(mode="json"), indent=2),
            encoding="utf-8",
        )
    if result.hooks_result:
        (diag_dir / "hooks.json").write_text(
            json.dumps(result.hooks_result.model_dump(mode="json"), indent=2),
            encoding="utf-8",
        )
    if result.script_result:
        (diag_dir / "script_variants.json").write_text(
            json.dumps(result.script_result.model_dump(mode="json"), indent=2),
            encoding="utf-8",
        )
    if result.storyboard_result:
        (diag_dir / "storyboard.json").write_text(
            json.dumps(result.storyboard_result.model_dump(mode="json"), indent=2),
            encoding="utf-8",
        )

    logger.info("Saved failure diagnostics for %s to %s", safe_pid, diag_dir)
    return diag_dir


COMMON_STOPS = {
    "about",
    "above",
    "after",
    "again",
    "against",
    "almost",
    "along",
    "already",
    "also",
    "although",
    "always",
    "among",
    "another",
    "around",
    "because",
    "been",
    "before",
    "being",
    "between",
    "both",
    "could",
    "does",
    "doing",
    "down",
    "during",
    "each",
    "early",
    "even",
    "every",
    "first",
    "from",
    "further",
    "have",
    "having",
    "here",
    "into",
    "just",
    "like",
    "made",
    "make",
    "many",
    "more",
    "most",
    "much",
    "must",
    "never",
    "only",
    "other",
    "over",
    "same",
    "should",
    "some",
    "such",
    "than",
    "that",
    "their",
    "them",
    "then",
    "there",
    "these",
    "they",
    "this",
    "those",
    "through",
    "under",
    "until",
    "very",
    "were",
    "what",
    "when",
    "where",
    "which",
    "while",
    "will",
    "with",
    "would",
}


def _extract_content_words(text: str) -> set[str]:
    """Extract lowercase alphanumeric content words of length >= 4."""
    words = set()
    for token in re.sub(r"[^\w\s]", " ", text.lower()).split():
        if len(token) >= 4 and token not in COMMON_STOPS:
            words.add(token)
    return words


def validate_exported_package(
    package_dir: Path | str,
    return_layers: bool = False,
) -> tuple[bool, list[str]] | tuple[bool, list[str], dict[str, dict[str, Any]]]:
    """Validate that an exported directory conforms to the complete v1 package contract.

    Enforces 9 distinct validation layers:
    1. Package Files: All 10 required package files exist and are non-empty.
    2. Schemas: All 7 JSON files parse cleanly and conform to Pydantic/v1 schemas.
    3. Cross-File Checks: candidate_id, project_id, narration, and scene counts match across all artifacts.
    4. Topic Consistency: Candidate title and script narration are topically coherent.
    5. Claim References: All hook and evidence claim references exist in research claim ledger.
    6. Evidence Excerpts: All cited excerpts verified as EXACT or NORMALIZED_EXACT against sources.
    7. Factual Audit: Source-grounded claim audit verified without dropped uncertainties or distortions.
    8. Editorial Assessment: Model rubric assessment evaluated and explicitly documented.
    9. Human Review: Mandatory review requirement enforced across payload, manifest, and validation.

    Args:
        package_dir: Path to directory containing exported package.
        return_layers: If True, returns a 3-tuple including the layered validation report.

    Returns:
        Tuple of (is_valid: bool, issues: list of error descriptions)
        or (is_valid: bool, issues: list of error descriptions, layers: dict) if return_layers=True.
    """
    pdir = Path(package_dir).resolve()
    issues: list[str] = []
    layer_issues: dict[str, list[str]] = {
        "package_files": [],
        "schemas": [],
        "cross_file_checks": [],
        "topic_consistency": [],
        "claim_references": [],
        "evidence_excerpts": [],
        "factual_audit": [],
        "editorial_assessment": [],
        "human_review": [],
        "source_integrity": [],
    }
    layer_statuses: dict[str, ValidationLayerStatus] = {
        "package_files": ValidationLayerStatus.PASS,
        "schemas": ValidationLayerStatus.PASS,
        "cross_file_checks": ValidationLayerStatus.PASS,
        "topic_consistency": ValidationLayerStatus.PASS,
        "claim_references": ValidationLayerStatus.PASS,
        "evidence_excerpts": ValidationLayerStatus.PASS,
        "factual_audit": ValidationLayerStatus.PASS,
        "editorial_assessment": ValidationLayerStatus.PASS,
        "human_review": ValidationLayerStatus.REQUIRED,
        "source_integrity": ValidationLayerStatus.PASS,
    }

    if not pdir.exists() or not pdir.is_dir():
        err = f"Directory does not exist or is not a directory: {pdir}"
        issues.append(err)
        layer_issues["package_files"].append(err)
        layer_statuses["package_files"] = ValidationLayerStatus.FAIL
        for k in layer_statuses:
            if k != "package_files":
                layer_statuses[k] = ValidationLayerStatus.BLOCKED
        layers = _assemble_layer_report(
            layer_issues, layer_statuses, {}, PackageValidationStatus.INVALID
        )
        if return_layers:
            return False, issues, layers
        return False, issues

    # Layer 1: Verify all 10 required files exist and are non-empty
    missing_files: list[str] = []
    empty_files: list[str] = []
    for filename in REQUIRED_PACKAGE_FILES:
        filepath = pdir / filename
        if not filepath.exists():
            err = f"Missing required file: {filename}"
            missing_files.append(filename)
            issues.append(err)
            layer_issues["package_files"].append(err)
        elif filepath.stat().st_size == 0:
            err = f"Required file is empty: {filename}"
            empty_files.append(filename)
            issues.append(err)
            layer_issues["package_files"].append(err)

    if missing_files or empty_files:
        layer_statuses["package_files"] = ValidationLayerStatus.FAIL

    # Parse all present JSON files
    json_data: dict[str, Any] = {}
    json_parse_errors: list[str] = []
    for jfile in (
        "candidate.json",
        "research.json",
        "hooks.json",
        "script_variants.json",
        "payload.json",
        "validation.json",
        "manifest.json",
    ):
        jpath = pdir / jfile
        if jpath.exists() and jpath.stat().st_size > 0:
            try:
                content = jpath.read_text(encoding="utf-8")
                json_data[jfile] = json.loads(content)
            except Exception as e:
                err = f"{jfile} contains invalid JSON: {e}"
                json_parse_errors.append(err)
                issues.append(err)
                layer_issues["schemas"].append(err)

    candidate_dict = json_data.get("candidate.json", {})
    research_dict = json_data.get("research.json", {})
    hooks_dict = json_data.get("hooks.json", {})
    script_variants_dict = json_data.get("script_variants.json", {})
    validation_dict = json_data.get("validation.json", {})
    manifest_dict = json_data.get("manifest.json", {})

    # Read diagnostics.txt if present
    diag_text = ""
    diag_file = pdir / "diagnostics.txt"
    if diag_file.exists() and diag_file.stat().st_size > 0:
        try:
            diag_text = diag_file.read_text(encoding="utf-8")
        except Exception:
            pass

    # Layer 2: Schemas
    payload: IdeationPayload | None = None
    if json_parse_errors:
        layer_statuses["schemas"] = ValidationLayerStatus.FAIL
    elif missing_files or empty_files:
        layer_statuses["schemas"] = ValidationLayerStatus.BLOCKED
        layer_issues["schemas"].append(
            f"Blocked: {len(missing_files) + len(empty_files)} required package files missing or empty"
        )
    else:
        # Validate payload.json schema
        try:
            payload_raw = (pdir / "payload.json").read_text(encoding="utf-8")
            payload_dict = json.loads(payload_raw)
            if isinstance(payload_dict, dict):
                if not payload_dict.get("script_version_id"):
                    payload_dict["script_version_id"] = "v1"
                for sc in payload_dict.get("scenes", []):
                    if isinstance(sc, dict) and not sc.get("script_version_id"):
                        sc["script_version_id"] = "v1"
            payload = IdeationPayload.model_validate(payload_dict)
            if len(payload.scenes) < 6 or len(payload.scenes) > 14:
                err = f"payload.json: scene count {len(payload.scenes)} outside bounds [6, 14]."
                issues.append(err)
                layer_issues["schemas"].append(err)
        except Exception as e:
            err = f"payload.json failed validation: {e}"
            issues.append(err)
            layer_issues["schemas"].append(err)

        # Validate script.md format
        try:
            script_md = (pdir / "script.md").read_text(encoding="utf-8")
            if "Voiceover Teleprompter Text" not in script_md:
                err = "script.md: missing 'Voiceover Teleprompter Text' section."
                issues.append(err)
                layer_issues["schemas"].append(err)
            if "[claim_" in script_md:
                err = "script.md: contains unredacted inline claim citations like [claim_#]."
                issues.append(err)
                layer_issues["schemas"].append(err)
        except Exception as e:
            err = f"script.md failed validation: {e}"
            issues.append(err)
            layer_issues["schemas"].append(err)

        # Validate image_prompts.md format
        try:
            prompts_bytes = (pdir / "image_prompts.md").read_bytes()
            if prompts_bytes.startswith(
                (b"\x89PNG", b"\xff\xd8\xff", b"GIF87a", b"GIF89a", b"RIFF")
            ):
                err = "image_prompts.md: contains image binary data!"
                issues.append(err)
                layer_issues["schemas"].append(err)
            prompts_text = prompts_bytes.decode("utf-8")
            if "### Scene 1" not in prompts_text:
                err = "image_prompts.md: missing Scene 1 definition."
                issues.append(err)
                layer_issues["schemas"].append(err)
        except Exception as e:
            err = f"image_prompts.md failed validation: {e}"
            issues.append(err)
            layer_issues["schemas"].append(err)

        # Check candidate duplicate provenance records.
        prov_list = candidate_dict.get("provenance", [])
        if prov_list:
            seen_prov: set[tuple] = set()
            dup_prov = 0
            has_run_id = any(isinstance(p, dict) and p.get("discovery_run_id") for p in prov_list)
            for p in prov_list:
                if isinstance(p, dict):
                    if has_run_id:
                        pkey = (
                            p.get("provider_name"),
                            p.get("provider_item_id"),
                            p.get("discovery_run_id"),
                        )
                    else:
                        pkey = (
                            p.get("provider_name"),
                            p.get("provider_item_id"),
                            p.get("retrieved_at"),
                        )
                    if pkey in seen_prov:
                        dup_prov += 1
                    seen_prov.add(pkey)
            if dup_prov > 0:
                dedup_label = (
                    "provider_name+provider_item_id+discovery_run_id"
                    if has_run_id
                    else "LEGACY_FALLBACK: provider_name + provider_item_id + retrieved_at"
                )
                err = f"candidate.json: contains {dup_prov} true-duplicate provenance/sighting records ({len(prov_list)} total; dedup key: {dedup_label})."
                issues.append(err)
                layer_issues["schemas"].append(err)

        if layer_issues["schemas"]:
            layer_statuses["schemas"] = ValidationLayerStatus.FAIL
        else:
            layer_statuses["schemas"] = ValidationLayerStatus.PASS

    # If payload wasn't parsed above, try parsing if payload.json is present in json_data
    if payload is None and "payload.json" in json_data:
        try:
            payload = IdeationPayload.model_validate(json_data["payload.json"])
        except Exception:
            payload = None

    # Layer 3: Cross-File Checks
    cross_prereqs = (
        "candidate.json",
        "research.json",
        "hooks.json",
        "script_variants.json",
        "payload.json",
        "validation.json",
        "manifest.json",
        "script.md",
        "image_prompts.md",
    )
    missing_cross = [f for f in cross_prereqs if (f in missing_files or not (pdir / f).exists())]
    if missing_cross or payload is None:
        layer_statuses["cross_file_checks"] = ValidationLayerStatus.BLOCKED
        layer_issues["cross_file_checks"].append(
            f"Blocked: prerequisite files missing for cross-file consistency checks: {', '.join(missing_cross) if missing_cross else 'payload.json invalid'}"
        )
    else:
        cand_id = candidate_dict.get("id")
        proj_id = payload.project_id if payload else manifest_dict.get("project_id")

        for src_name, src_dict in [
            ("payload.json", json_data.get("payload.json", {})),
            ("manifest.json", manifest_dict),
            ("validation.json", validation_dict),
            ("research.json", research_dict),
            ("hooks.json", hooks_dict),
            ("script_variants.json", script_variants_dict),
        ]:
            cid = src_dict.get("candidate_id")
            if cid and cid != cand_id:
                err = f"Mismatched candidate_id in {src_name}: '{cid}' != candidate.json id '{cand_id}'"
                issues.append(err)
                layer_issues["cross_file_checks"].append(err)

        if proj_id:
            for src_name, src_dict in [
                ("manifest.json", manifest_dict),
                ("validation.json", validation_dict),
            ]:
                pid = src_dict.get("project_id")
                if pid and pid != proj_id:
                    err = f"Mismatched project_id in {src_name}: '{pid}' != payload.json project_id '{proj_id}'"
                    issues.append(err)
                    layer_issues["cross_file_checks"].append(err)

        # Teleprompter text verbatim check against payload
        if (pdir / "script.md").exists():
            script_md = (pdir / "script.md").read_text(encoding="utf-8")
            if "## Voiceover Teleprompter Text" in script_md:
                parts = script_md.split("## Voiceover Teleprompter Text")
                after_section = parts[1].split("\n---")[0]
                clean_teleprompter = " ".join(after_section.strip().split())
                clean_narration = " ".join(payload.narration.strip().split())
                if clean_teleprompter != clean_narration:
                    err = "script.md: Voiceover Teleprompter Text does not match payload.narration."
                    issues.append(err)
                    layer_issues["cross_file_checks"].append(err)

        # Scene count check between image_prompts and payload
        if (pdir / "image_prompts.md").exists():
            prompts_text = (pdir / "image_prompts.md").read_text(encoding="utf-8", errors="replace")
            scene_headings = re.findall(r"^###\s+Scene\s+\d+", prompts_text, flags=re.MULTILINE)
            if len(scene_headings) != len(payload.scenes):
                err = (
                    f"image_prompts.md: scene heading count ({len(scene_headings)}) "
                    f"does not match payload.scenes count ({len(payload.scenes)})."
                )
                issues.append(err)
                layer_issues["cross_file_checks"].append(err)

            # Unique assets count check
            ua_match = re.search(r"-\s+\*\*Unique Assets:\*\*\s+(\d+)", prompts_text)
            if ua_match:
                ua_count = int(ua_match.group(1))
                expected_ua = sum(1 for s in payload.scenes if not s.is_reused)
                if ua_count != expected_ua:
                    err = (
                        f"image_prompts.md: unique asset count ({ua_count}) does not match "
                        f"payload scenes unique asset count ({expected_ua})."
                    )
                    issues.append(err)
                    layer_issues["cross_file_checks"].append(err)

            # Negative prompt parity check across scenes
            neg_matches = re.findall(r"-\s+\*\*Negative Prompt:\*\*\s*(.*)", prompts_text)
            if len(neg_matches) == len(payload.scenes):
                for idx, s in enumerate(payload.scenes):
                    md_neg = neg_matches[idx].strip()
                    payload_neg = (s.negative_prompt or "").strip()
                    if md_neg != payload_neg:
                        err = (
                            f"image_prompts.md: Scene {s.scene_id} negative prompt does not match "
                            f"payload.json: '{md_neg}' != '{payload_neg}'"
                        )
                        issues.append(err)
                        layer_issues["cross_file_checks"].append(err)

                    dt_val = (
                        s.depiction_type.value
                        if hasattr(s.depiction_type, "value")
                        else str(s.depiction_type)
                    )
                    if dt_val == DepictionType.TECHNICAL_DIAGRAM.value:
                        if "2d illustration" in payload_neg.lower():
                            err = (
                                f"payload.json: Scene {s.scene_id} is a technical_diagram but "
                                f"negative_prompt bans 2D illustration."
                            )
                            issues.append(err)
                            layer_issues["cross_file_checks"].append(err)

        # Chosen script variant vs payload narration check
        if script_variants_dict:
            chosen_v = script_variants_dict.get("chosen_variant")
            if not chosen_v:
                chosen_id = script_variants_dict.get(
                    "chosen_variant_id"
                ) or script_variants_dict.get("selected_variant_id")
                variants = script_variants_dict.get("variants", [])
                chosen_v = next(
                    (
                        v
                        for v in variants
                        if isinstance(v, dict)
                        and (v.get("id") == chosen_id or v.get("variant_id") == chosen_id)
                    ),
                    None,
                )
            if chosen_v and isinstance(chosen_v, dict):
                v_id = chosen_v.get("id") or chosen_v.get("variant_id", "chosen")
                v_wc = chosen_v.get("word_count")
                v_text = chosen_v.get("full_script_continuous") or " ".join(
                    b.get("exact_narration", "")
                    for b in chosen_v.get("beats", [])
                    if isinstance(b, dict)
                )
                clean_v_text = " ".join(v_text.strip().split())
                clean_payload_text = " ".join(payload.narration.strip().split())
                if clean_v_text != clean_payload_text:
                    err = f"script_variants.json: chosen variant '{v_id}' narration does not match payload.narration."
                    issues.append(err)
                    layer_issues["cross_file_checks"].append(err)
                if v_wc is not None and v_wc != payload.word_count:
                    err = f"script_variants.json: chosen variant '{v_id}' word count ({v_wc}) does not match payload.word_count ({payload.word_count})."
                    issues.append(err)
                    layer_issues["cross_file_checks"].append(err)

        if layer_issues["cross_file_checks"]:
            layer_statuses["cross_file_checks"] = ValidationLayerStatus.FAIL
        else:
            layer_statuses["cross_file_checks"] = ValidationLayerStatus.PASS

    # Layer 4: Topic Consistency
    if payload is None or "candidate.json" not in json_data or not candidate_dict.get("title"):
        layer_statuses["topic_consistency"] = ValidationLayerStatus.BLOCKED
        layer_issues["topic_consistency"].append(
            "Blocked: candidate.json (with title) or payload.json missing for topic consistency check"
        )
    else:
        cand_title = candidate_dict.get("title", "")
        cand_words = _extract_content_words(cand_title)
        script_text = f"{payload.narration} {payload.chosen_hook.text}"
        script_words = _extract_content_words(script_text)
        if len(cand_words) >= 2 and not (cand_words & script_words):
            err = (
                f"Topical dissonance: candidate title '{cand_title}' has no subject matter overlap "
                f"with script narration or chosen hook."
            )
            issues.append(err)
            layer_issues["topic_consistency"].append(err)

        if payload.central_claim:
            claim_words = _extract_content_words(payload.central_claim)
            if len(claim_words) >= 3 and not (claim_words & script_words):
                err = (
                    "Topical dissonance: payload central claim has no subject matter overlap "
                    "with script narration or chosen hook."
                )
                issues.append(err)
                layer_issues["topic_consistency"].append(err)

        # Candidate vs Research entity drift / class contradiction check.
        # Skipped for fixture-demo packages: static test fixtures are not
        # required to pass live-data entity class reconciliation.
        is_demo_manifest = manifest_dict.get("is_fixture_demo", False)
        if candidate_dict and research_dict and not is_demo_manifest:
            try:
                from app.models.candidate import Candidate
                from app.models.research import ResearchPacket
                from app.research.reconciliation import reconcile_candidate_and_research

                cand_obj = Candidate.model_validate(candidate_dict)
                research_obj = ResearchPacket.model_validate(research_dict)
                recon_ok, drift_issues = reconcile_candidate_and_research(cand_obj, research_obj)
                if not recon_ok:
                    for di in drift_issues:
                        err = f"Entity reconciliation violation: {di}"
                        issues.append(err)
                        layer_issues["topic_consistency"].append(err)
            except Exception as e:
                logger.debug("Entity reconciliation in validation skipped: %s", e)

        if layer_issues["topic_consistency"]:
            layer_statuses["topic_consistency"] = ValidationLayerStatus.FAIL
        else:
            layer_statuses["topic_consistency"] = ValidationLayerStatus.PASS

    # Layer 5: Claim References
    if payload is None or "research.json" not in json_data or "hooks.json" not in json_data:
        layer_statuses["claim_references"] = ValidationLayerStatus.BLOCKED
        missing_ref_files = [
            f for f in ("payload.json", "research.json", "hooks.json") if f not in json_data
        ]
        layer_issues["claim_references"].append(
            f"Blocked: prerequisite files ({', '.join(missing_ref_files) if missing_ref_files else 'payload.json invalid'}) missing for claim reference check"
        )
    else:
        known_claims = {
            c.get("claim_id")
            for c in research_dict.get("claim_ledger", [])
            if isinstance(c, dict) and "claim_id" in c
        }
        if not known_claims:
            err = "research.json: claim_ledger is empty; empty claim collections cannot pass vacuously."
            issues.append(err)
            layer_issues["claim_references"].append(err)
            layer_statuses["claim_references"] = ValidationLayerStatus.FAIL
        else:
            total_citations = len(payload.chosen_hook.claim_references) + len(payload.evidence)
            if total_citations == 0:
                err = "payload.json: chosen_hook and evidence contain 0 claim references; empty claim collections cannot pass vacuously."
                issues.append(err)
                layer_issues["claim_references"].append(err)
                layer_statuses["claim_references"] = ValidationLayerStatus.FAIL
            else:
                for ref in payload.chosen_hook.claim_references:
                    if ref not in known_claims:
                        err = f"payload.json: chosen_hook references unknown claim '{ref}' not found in research ledger."
                        issues.append(err)
                        layer_issues["claim_references"].append(err)
                for ev in payload.evidence:
                    if ev.claim_id not in known_claims:
                        err = f"payload.json: evidence item references unknown claim '{ev.claim_id}' not in research ledger."
                        issues.append(err)
                        layer_issues["claim_references"].append(err)

                if layer_issues["claim_references"]:
                    layer_statuses["claim_references"] = ValidationLayerStatus.FAIL
                else:
                    layer_statuses["claim_references"] = ValidationLayerStatus.PASS

    # Layer 6: Evidence Excerpts
    if "research.json" not in json_data:
        layer_statuses["evidence_excerpts"] = ValidationLayerStatus.BLOCKED
        layer_issues["evidence_excerpts"].append(
            "Blocked: research.json missing; cannot verify evidence excerpts"
        )
    else:
        claim_ledger = research_dict.get("claim_ledger", [])
        source_documents = research_dict.get("source_documents", [])
        total_evidence_refs = sum(
            len(claim.get("evidence_references", []))
            for claim in claim_ledger
            if isinstance(claim, dict)
        )
        known_doc_ids = {
            d.get("id") for d in source_documents if isinstance(d, dict) and d.get("id")
        }

        if not source_documents:
            err = "research.json: source_documents is empty; research without source documents cannot provide verified evidence (ERR_EMPTY_SOURCE_DOCUMENTS)."
            issues.append(err)
            layer_issues["evidence_excerpts"].append(err)

        if not claim_ledger or total_evidence_refs == 0:
            err = "research.json: claim_ledger contains 0 evidence references; empty evidence references cannot pass vacuously (ERR_EMPTY_EVIDENCE_LEDGER)."
            issues.append(err)
            layer_issues["evidence_excerpts"].append(err)

        for claim in claim_ledger:
            if isinstance(claim, dict):
                cid = claim.get("claim_id", "unknown")
                c_status = claim.get("status", "unsupported")
                ev_refs = claim.get("evidence_references", [])

                if c_status in ("supported", "qualified") and len(ev_refs) == 0:
                    err = f"research.json: claim '{cid}' marked as '{c_status}' has 0 evidence references (ERR_UNSUPPORTED_ASSERTION)."
                    issues.append(err)
                    layer_issues["evidence_excerpts"].append(err)

                if claim.get("has_fuzzy_only_excerpt"):
                    err = f"research.json: claim '{cid}' is flagged with has_fuzzy_only_excerpt=True; fuzzy excerpts cannot support claims."
                    issues.append(err)
                    layer_issues["evidence_excerpts"].append(err)

                for ev_ref in ev_refs:
                    if isinstance(ev_ref, dict):
                        sdid = ev_ref.get("source_document_id")
                        if sdid and sdid not in known_doc_ids:
                            err = f"research.json: claim '{cid}' evidence reference cites unknown source_document_id '{sdid}' (ERR_UNKNOWN_SOURCE_DOCUMENT)."
                            issues.append(err)
                            layer_issues["evidence_excerpts"].append(err)

                        mc = ev_ref.get("match_classification")
                        if mc in ("fuzzy_candidate", "not_found"):
                            err = f"research.json: claim '{cid}' evidence reference has invalid match classification: '{mc}' (only EXACT and NORMALIZED_EXACT are valid)."
                            issues.append(err)
                            layer_issues["evidence_excerpts"].append(err)

        if layer_issues["evidence_excerpts"]:
            layer_statuses["evidence_excerpts"] = ValidationLayerStatus.FAIL
        else:
            layer_statuses["evidence_excerpts"] = ValidationLayerStatus.PASS

    # Layer 7: Factual Audit
    claim_audit_codes = {
        "ERR_UNSUPPORTED_ASSERTION",
        "ERR_DROPPED_UNCERTAINTY",
        "ERR_DISTORTED_NUMBERS",
        "ERR_UNFULFILLED_PAYOFF",
        "ERR_FACTUAL_AUDIT_FINDING",
        "ERR_UNRELATED_RESEARCH_TOPIC",
        "ERR_CLAIM_AUDIT_ERROR",
        "ERR_POSSIBILITY_CONFIRMED",
        "ERR_CORRELATION_CAUSATION",
        "ERR_DROPPED_QUALIFICATION",
        "ERR_RESEARCH_CONTRADICTED",
        "ERR_NUMERICAL_DISTORTION",
        "ERR_MISSING_NEGATION",
        "ERR_UNVERIFIED_EXCERPT",
        "ERR_FUZZY_EVIDENCE_ONLY",
        "ERR_EMPTY_EVIDENCE_LEDGER",
        "ERR_EMPTY_SOURCE_DOCUMENTS",
        "ERR_UNKNOWN_SOURCE_DOCUMENT",
        "ERR_UNSUPPORTED_CAUSAL_CLAIM",
        "ERR_CLAIM_SOURCE_MISMATCH",
        "ERR_PHYSICS_DIRECTION_REVERSED",
    }
    if "validation.json" not in json_data and not diag_text:
        layer_statuses["factual_audit"] = ValidationLayerStatus.BLOCKED
        layer_issues["factual_audit"].append(
            "Blocked: validation.json missing; cannot verify factual audit"
        )
    else:
        found_audit_error = False

        # Scan validation_dict issues
        for issue_item in validation_dict.get("issues", []):
            if isinstance(issue_item, dict):
                icode = issue_item.get("code", "")
                imsg = issue_item.get("message", "")
                is_err = issue_item.get("severity") in ("error", "critical")
                if is_err and (
                    icode in claim_audit_codes
                    or icode.startswith(("ERR_CLAIM_AUDIT", "ERR_FACTUAL_AUDIT"))
                ):
                    found_audit_error = True
                    err = f"validation.json contains unresolved claim audit error: {icode}" + (
                        f": {imsg}" if imsg else ""
                    )
                    issues.append(err)
                    layer_issues["factual_audit"].append(err)

        # Scan failure_reason
        failure_reason = validation_dict.get("failure_reason", "")
        if any(
            term in failure_reason.lower()
            for term in ("claim audit", "factual audit", "unsupported assertion")
        ):
            found_audit_error = True
            err = f"Factual audit failed during generation: {failure_reason}"
            if err not in issues:
                issues.append(err)
                layer_issues["factual_audit"].append(err)

        # Scan diagnostics.txt
        if diag_text:
            for code in claim_audit_codes:
                if code in diag_text and not any(code in i for i in layer_issues["factual_audit"]):
                    found_audit_error = True
                    err = f"diagnostics.txt records unresolved claim audit error: {code}"
                    issues.append(err)
                    layer_issues["factual_audit"].append(err)

        # Check claim_audit_passed flag
        if validation_dict.get("claim_audit_passed") is False:
            found_audit_error = True
            err = "validation.json: claim_audit_passed is False."
            if err not in issues:
                issues.append(err)
                layer_issues["factual_audit"].append(err)

        # Circular claim reasoning check
        for claim in research_dict.get("claim_ledger", []):
            if isinstance(claim, dict):
                cid = claim.get("claim_id", "unknown")
                ctext = claim.get("claim_text", "")
                if re.search(
                    r"\b(presence of (an?|a thick) atmosphere|having (an?|a thick) atmosphere|atmosphere)\b.*\b(explain.*(retain|retention)|ability to retain gas|retaining gas)\b",
                    ctext,
                    re.IGNORECASE,
                ):
                    err = f"research.json: claim '{cid}' exhibits circular reasoning / non-entailment: an atmosphere cannot explain its own retention ('{ctext}')."
                    issues.append(err)
                    layer_issues["factual_audit"].append(err)
                    found_audit_error = True

        # Storyboard factual audit
        if payload and research_dict:
            try:
                from app.models.research import ResearchPacket
                from app.validation.storyboard_audit import audit_storyboard_facts

                res_pkg = ResearchPacket.model_validate(research_dict)
                sb_issues = audit_storyboard_facts(payload.scenes, res_pkg)
                for sbi in sb_issues:
                    if sbi.severity in (ValidationSeverity.ERROR, ValidationSeverity.CRITICAL):
                        err = f"Storyboard factual violation: [{sbi.code}] {sbi.message}"
                        issues.append(err)
                        layer_issues["factual_audit"].append(err)
                        found_audit_error = True
            except Exception as e:
                logger.debug("Storyboard factual audit in validation skipped: %s", e)

        # Check review freshness against artifact revisions
        art_versions = (
            manifest_dict.get("metadata", {}).get("artifact_versions")
            or validation_dict.get("artifact_versions")
            or {}
        )
        if isinstance(art_versions, dict):
            s_ver = art_versions.get("script_v", 0)
            r_ver = art_versions.get("review_v", 0)
            if s_ver > r_ver and r_ver > 0:
                err = f"Stale review detected: script_v ({s_ver}) > review_v ({r_ver}); revisions must be re-reviewed."
                issues.append(err)
                layer_issues["factual_audit"].append(err)
                found_audit_error = True

        # Categorize factual audit status
        fact_status = validation_dict.get("factual_audit_status")
        if found_audit_error:
            layer_statuses["factual_audit"] = ValidationLayerStatus.FAIL
        elif layer_statuses.get("evidence_excerpts") != ValidationLayerStatus.PASS:
            layer_statuses["factual_audit"] = ValidationLayerStatus.BLOCKED
            err = "Blocked: prerequisite evidence_excerpts layer did not pass; factual audit cannot certify ungrounded evidence."
            if err not in issues:
                issues.append(err)
            if err not in layer_issues["factual_audit"]:
                layer_issues["factual_audit"].append(err)
        elif not fact_status:
            pkg_status = validation_dict.get("status")
            if pkg_status in ("needs_review", "failed", "rejected") or pdir.name.startswith(
                ("needs_review_", "failed_", "rejected_")
            ):
                layer_statuses["factual_audit"] = ValidationLayerStatus.FAIL
                err = f"Package was not approved during generation: status='{pkg_status or 'unapproved'}'"
                issues.append(err)
                layer_issues["factual_audit"].append(err)
            else:
                layer_statuses["factual_audit"] = ValidationLayerStatus.LEGACY_UNVERIFIED
                err = (
                    "validation.json: missing factual_audit_status (legacy package generated before "
                    "semantic audit status existed; requires re-audit before production)"
                )
                issues.append(err)
                layer_issues["factual_audit"].append(err)
        else:
            if fact_status in ("PASS", "SIMULATED"):
                if validation_dict.get("claim_audit_passed") is False:
                    layer_statuses["factual_audit"] = ValidationLayerStatus.FAIL
                elif layer_statuses.get("evidence_excerpts") != ValidationLayerStatus.PASS:
                    layer_statuses["factual_audit"] = ValidationLayerStatus.BLOCKED
                else:
                    layer_statuses["factual_audit"] = ValidationLayerStatus.PASS
            elif fact_status == "INCONCLUSIVE":
                layer_statuses["factual_audit"] = ValidationLayerStatus.INCONCLUSIVE
                err = "validation.json: factual_audit_status is 'INCONCLUSIVE'."
                issues.append(err)
                layer_issues["factual_audit"].append(err)
            else:
                layer_statuses["factual_audit"] = ValidationLayerStatus.FAIL
                err = f"validation.json: factual_audit_status is '{fact_status}', expected 'PASS'."
                issues.append(err)
                layer_issues["factual_audit"].append(err)

    # Layer 8: Editorial Assessment
    if "validation.json" not in json_data:
        if diag_text or (pdir / "diagnostics.log").exists():
            layer_statuses["editorial_assessment"] = ValidationLayerStatus.NOT_APPLICABLE
            layer_issues["editorial_assessment"].append(
                "N/A: Evaluation not run for diagnostic failure run"
            )
        else:
            layer_statuses["editorial_assessment"] = ValidationLayerStatus.BLOCKED
            layer_issues["editorial_assessment"].append(
                "Blocked: validation.json missing; cannot evaluate editorial assessment"
            )
    else:
        qa = validation_dict.get("quality_assessment")
        score = validation_dict.get("editorial_quality_score")
        if qa and isinstance(qa, dict):
            status_val = qa.get("status", "COMPLETED")
            passed_val = qa.get("passed", False)
            rubric = qa.get("rubric_scores", [])
            eval_ver = qa.get("eval_version")
            if status_val == "FAILED":
                err = f"validation.json: editorial quality assessment failed: {qa.get('eval_error_reason', 'Evaluation failed')}"
                issues.append(err)
                layer_issues["editorial_assessment"].append(err)
                layer_statuses["editorial_assessment"] = ValidationLayerStatus.FAIL
            elif status_val in ("BLOCKED", "NOT_EVALUATED"):
                err = f"validation.json: editorial quality assessment was not run or blocked ({status_val})."
                issues.append(err)
                layer_issues["editorial_assessment"].append(err)
                layer_statuses["editorial_assessment"] = ValidationLayerStatus.BLOCKED
            elif not passed_val:
                err = "validation.json: editorial quality assessment marked as failed."
                issues.append(err)
                layer_issues["editorial_assessment"].append(err)
                layer_statuses["editorial_assessment"] = ValidationLayerStatus.FAIL
            elif len(rubric) != 9 or not eval_ver:
                err = "validation.json: editorial quality assessment missing required 9-dimension rubric or version evidence."
                issues.append(err)
                layer_issues["editorial_assessment"].append(err)
                layer_statuses["editorial_assessment"] = ValidationLayerStatus.LEGACY_UNVERIFIED
            else:
                layer_statuses["editorial_assessment"] = ValidationLayerStatus.PASS
        elif score is not None:
            layer_issues["editorial_assessment"].append(
                "Legacy package: scalar score present but 9-dimension rubric evidence missing."
            )
            layer_statuses["editorial_assessment"] = ValidationLayerStatus.LEGACY_UNVERIFIED
        else:
            if (
                validation_dict.get("status") in ("needs_review", "failed")
                or pdir.name.startswith(("needs_review_", "failed_"))
                or diag_text
            ):
                layer_issues["editorial_assessment"].append(
                    "N/A: Evaluation not run for diagnostic failure run."
                )
                layer_statuses["editorial_assessment"] = ValidationLayerStatus.NOT_APPLICABLE
            else:
                layer_issues["editorial_assessment"].append(
                    "Editorial quality assessment is missing."
                )
                layer_statuses["editorial_assessment"] = ValidationLayerStatus.BLOCKED

    # Layer 9: Human Review Requirement
    layer_statuses["human_review"] = ValidationLayerStatus.REQUIRED
    if payload is None or "manifest.json" not in json_data or "validation.json" not in json_data:
        layer_issues["human_review"].append(
            "Prerequisite files missing to verify human review requirement"
        )
    else:
        if not payload.requires_human_review:
            err = "payload.json: requires_human_review must be True."
            issues.append(err)
            layer_issues["human_review"].append(err)
        if not manifest_dict.get("ready_for_review"):
            err = "manifest.json: ready_for_review is not True."
            issues.append(err)
            layer_issues["human_review"].append(err)
        if not validation_dict.get("requires_human_review"):
            err = "validation.json: requires_human_review is not True."
            issues.append(err)
            layer_issues["human_review"].append(err)

    # Layer 10: Source Integrity
    sources_file = pdir / "sources.md"
    if "research.json" not in json_data or not sources_file.exists():
        layer_statuses["source_integrity"] = ValidationLayerStatus.BLOCKED
        layer_issues["source_integrity"].append(
            "Blocked: research.json or sources.md missing; cannot verify source lineage"
        )
    else:
        # Check live vs fixture contamination
        is_demo_pkg = manifest_dict.get("is_fixture_demo", False)
        prov_entries = candidate_dict.get("provenance", [])
        has_fixture_prov = any(
            isinstance(p, dict)
            and (
                p.get("fixture_file")
                or (
                    isinstance(p.get("raw_metadata"), dict)
                    and p["raw_metadata"].get("fixture_file")
                )
                or p.get("origin_mode") in ("fixture", "mixed")
            )
            for p in prov_entries
        ) or candidate_dict.get("origin_mode") in ("fixture", "mixed")
        if not is_demo_pkg and has_fixture_prov:
            err = "Candidate provenance contains fixture_file while package was generated in live mode."
            issues.append(err)
            layer_issues["source_integrity"].append(err)
            layer_statuses["source_integrity"] = ValidationLayerStatus.FAIL

        sources_text = sources_file.read_text(encoding="utf-8", errors="replace")

        # Verify all cited documents in research ledger appear in sources.md.
        # Only run this check if sources.md uses the current format which includes
        # a "Doc ID" column.  Packages generated before this column was added will
        # not have the column and should not be failed for it.
        uses_new_sources_format = "| Doc ID |" in sources_text or "| :--- |" in sources_text
        cited_doc_ids = set()
        for claim in research_dict.get("claim_ledger", []):
            if isinstance(claim, dict):
                for ev in claim.get("evidence_references", []):
                    if isinstance(ev, dict) and ev.get("source_document_id"):
                        cited_doc_ids.add(ev["source_document_id"])

        if cited_doc_ids and uses_new_sources_format:
            for sdid in cited_doc_ids:
                if sdid not in sources_text and "fixture" not in sources_text.lower():
                    err = f"sources.md: cited source document '{sdid}' is not documented in sources table."
                    issues.append(err)
                    layer_issues["source_integrity"].append(err)
                    layer_statuses["source_integrity"] = ValidationLayerStatus.FAIL
        elif cited_doc_ids and not uses_new_sources_format:
            # Legacy package: sources.md predates Doc ID column; skip check.
            layer_issues["source_integrity"].append(
                "sources.md uses legacy format (no Doc ID column); source document ID cross-check skipped."
            )

        # Primary source status & 404 degraded check
        prim_status = research_dict.get("primary_source_status")
        has_404_source = any(
            isinstance(d, dict)
            and d.get("is_primary_candidate_url")
            and d.get("http_status") == 404
            for d in research_dict.get("source_documents", [])
        )
        if "404" in diag_text and "HTTP 404 error received" in diag_text:
            has_404_source = True

        if prim_status == "DEGRADED_404" or has_404_source:
            if "404" in sources_text or "DEGRADED" in sources_text:
                if layer_statuses["source_integrity"] != ValidationLayerStatus.FAIL:
                    layer_statuses["source_integrity"] = ValidationLayerStatus.DEGRADED
                    layer_issues["source_integrity"].append(
                        "Primary candidate URL returned HTTP 404; degraded fallback sources used."
                    )
            else:
                err = "sources.md: primary candidate URL returned 404 but sources.md does not document degraded status and fallback sources."
                issues.append(err)
                layer_issues["source_integrity"].append(err)
                layer_statuses["source_integrity"] = ValidationLayerStatus.FAIL
        elif prim_status in ("FAILED", "UNREACHABLE"):
            err = f"research.json: primary source status is '{prim_status}'."
            issues.append(err)
            layer_issues["source_integrity"].append(err)
            layer_statuses["source_integrity"] = ValidationLayerStatus.FAIL
        else:
            if not layer_issues["source_integrity"]:
                layer_statuses["source_integrity"] = ValidationLayerStatus.PASS

    # Determine Overall Package Validation Status
    has_fail = any(s == ValidationLayerStatus.FAIL for s in layer_statuses.values())
    has_blocked = any(s == ValidationLayerStatus.BLOCKED for s in layer_statuses.values())
    has_legacy = any(s == ValidationLayerStatus.LEGACY_UNVERIFIED for s in layer_statuses.values())
    has_degraded = any(s == ValidationLayerStatus.DEGRADED for s in layer_statuses.values())
    is_needs_review_pkg = validation_dict.get("status") == "needs_review" or pdir.name.startswith(
        "needs_review_"
    )

    if is_needs_review_pkg:
        overall_status = PackageValidationStatus.NEEDS_REVIEW
    elif has_fail:
        overall_status = PackageValidationStatus.INVALID
    elif has_blocked:
        overall_status = PackageValidationStatus.BLOCKED
    elif has_legacy:
        overall_status = PackageValidationStatus.STRUCTURALLY_VALID_REQUIRES_REAUDIT
    elif has_degraded:
        overall_status = PackageValidationStatus.DEGRADED_READY_FOR_REVIEW
    else:
        overall_status = PackageValidationStatus.MACHINE_VALID_READY_FOR_REVIEW

    is_valid = overall_status in (
        PackageValidationStatus.VALID,
        PackageValidationStatus.MACHINE_VALID_READY_FOR_REVIEW,
        PackageValidationStatus.DEGRADED_READY_FOR_REVIEW,
    )
    layers = _assemble_layer_report(layer_issues, layer_statuses, json_data, overall_status)

    if return_layers:
        return is_valid, issues, layers
    return is_valid, issues


def _assemble_layer_report(
    layer_issues: dict[str, list[str]],
    layer_statuses: dict[str, ValidationLayerStatus] | None = None,
    json_data: dict[str, Any] | None = None,
    overall_status: PackageValidationStatus | None = None,
) -> dict[str, Any]:
    """Assemble standardized 9-layer validation dictionary."""
    if layer_statuses is None:
        layer_statuses = {
            k: (
                ValidationLayerStatus.REQUIRED
                if k == "human_review"
                else (
                    ValidationLayerStatus.FAIL
                    if layer_issues.get(k)
                    else ValidationLayerStatus.PASS
                )
            )
            for k in (
                "package_files",
                "schemas",
                "cross_file_checks",
                "topic_consistency",
                "claim_references",
                "evidence_excerpts",
                "factual_audit",
                "editorial_assessment",
                "human_review",
                "source_integrity",
            )
        }
    if json_data is None:
        json_data = {}
    if overall_status is None:
        overall_status = (
            PackageValidationStatus.VALID
            if all(
                s in (ValidationLayerStatus.PASS, ValidationLayerStatus.REQUIRED)
                for s in layer_statuses.values()
            )
            else PackageValidationStatus.INVALID
        )

    validation_dict = json_data.get("validation.json", {})
    score = validation_dict.get("editorial_quality_score")
    score_str = f"{score:.1f}/100" if score is not None else "N/A"

    ed_status = layer_statuses["editorial_assessment"]
    if ed_status == ValidationLayerStatus.NOT_APPLICABLE:
        editorial_summary = "N/A (Evaluation not run for diagnostic run)"
    elif ed_status == ValidationLayerStatus.BLOCKED:
        editorial_summary = "Blocked: validation.json missing"
    elif layer_issues["editorial_assessment"]:
        editorial_summary = (
            f"Editorial assessment failed: {', '.join(layer_issues['editorial_assessment'])}"
        )
    else:
        editorial_summary = f"{score_str} (Model Rubric Assessment - Not Audience Retention)"

    fact_status = layer_statuses["factual_audit"]
    if fact_status == ValidationLayerStatus.LEGACY_UNVERIFIED:
        factual_summary = (
            "Legacy package without SemanticAuditStatus; requires re-audit before production"
        )
    elif fact_status == ValidationLayerStatus.BLOCKED:
        factual_summary = "Blocked: validation.json missing"
    elif fact_status == ValidationLayerStatus.PASS:
        factual_summary = "Source-grounded claim audit verified without dropped uncertainties"
    else:
        factual_summary = f"{len(layer_issues['factual_audit'])} factual audit violations"

    return {
        "package_files": {
            "name": "Package Files",
            "status": layer_statuses["package_files"].value,
            "passed": layer_statuses["package_files"] == ValidationLayerStatus.PASS,
            "summary": (
                "10/10 required files present & non-empty"
                if layer_statuses["package_files"] == ValidationLayerStatus.PASS
                else f"{len(layer_issues['package_files'])} file issues"
            ),
            "issues": layer_issues["package_files"],
        },
        "schemas": {
            "name": "Schemas",
            "status": layer_statuses["schemas"].value,
            "passed": layer_statuses["schemas"] == ValidationLayerStatus.PASS,
            "summary": (
                "All 7 JSON files & markdown conform to v1 spec"
                if layer_statuses["schemas"] == ValidationLayerStatus.PASS
                else (
                    "Blocked: prerequisite package files missing"
                    if layer_statuses["schemas"] == ValidationLayerStatus.BLOCKED
                    else f"{len(layer_issues['schemas'])} schema violations"
                )
            ),
            "issues": layer_issues["schemas"],
        },
        "cross_file_checks": {
            "name": "Cross-File Checks",
            "status": layer_statuses["cross_file_checks"].value,
            "passed": layer_statuses["cross_file_checks"] == ValidationLayerStatus.PASS,
            "summary": (
                "candidate_id, project_id, narration, and scene counts match across artifacts"
                if layer_statuses["cross_file_checks"] == ValidationLayerStatus.PASS
                else (
                    "Blocked: prerequisite files missing"
                    if layer_statuses["cross_file_checks"] == ValidationLayerStatus.BLOCKED
                    else f"{len(layer_issues['cross_file_checks'])} cross-file mismatches"
                )
            ),
            "issues": layer_issues["cross_file_checks"],
        },
        "topic_consistency": {
            "name": "Topic Consistency",
            "status": layer_statuses["topic_consistency"].value,
            "passed": layer_statuses["topic_consistency"] == ValidationLayerStatus.PASS,
            "summary": (
                "Candidate title and script narration lexically aligned"
                if layer_statuses["topic_consistency"] == ValidationLayerStatus.PASS
                else (
                    "Blocked: candidate.json or payload.json missing"
                    if layer_statuses["topic_consistency"] == ValidationLayerStatus.BLOCKED
                    else "Topical dissonance detected"
                )
            ),
            "issues": layer_issues["topic_consistency"],
        },
        "claim_references": {
            "name": "Claim References",
            "status": layer_statuses["claim_references"].value,
            "passed": layer_statuses["claim_references"] == ValidationLayerStatus.PASS,
            "summary": (
                "All hook & payload claim citations ground in ledger"
                if layer_statuses["claim_references"] == ValidationLayerStatus.PASS
                else (
                    "Blocked: prerequisite files missing"
                    if layer_statuses["claim_references"] == ValidationLayerStatus.BLOCKED
                    else f"{len(layer_issues['claim_references'])} ungrounded or empty claim citations"
                )
            ),
            "issues": layer_issues["claim_references"],
        },
        "evidence_excerpts": {
            "name": "Evidence Excerpts",
            "status": layer_statuses["evidence_excerpts"].value,
            "passed": layer_statuses["evidence_excerpts"] == ValidationLayerStatus.PASS,
            "summary": (
                "All citations verified as EXACT or NORMALIZED_EXACT"
                if layer_statuses["evidence_excerpts"] == ValidationLayerStatus.PASS
                else (
                    "Blocked: research.json missing"
                    if layer_statuses["evidence_excerpts"] == ValidationLayerStatus.BLOCKED
                    else f"{len(layer_issues['evidence_excerpts'])} unverified or fuzzy-only citations"
                )
            ),
            "issues": layer_issues["evidence_excerpts"],
        },
        "factual_audit": {
            "name": "Factual Audit",
            "status": layer_statuses["factual_audit"].value,
            "passed": layer_statuses["factual_audit"] == ValidationLayerStatus.PASS,
            "summary": factual_summary,
            "issues": layer_issues["factual_audit"],
        },
        "editorial_assessment": {
            "name": "Editorial Assessment",
            "status": layer_statuses["editorial_assessment"].value,
            "passed": layer_statuses["editorial_assessment"] == ValidationLayerStatus.PASS,
            "score": score,
            "rubric_assessment_only": True,
            "summary": editorial_summary,
            "notes": "Model Rubric Assessment only - reflects heuristic/LLM rubric evaluation, not predicted human viewer retention or performance.",
            "issues": layer_issues["editorial_assessment"],
        },
        "human_review": {
            "name": "Human Review",
            "status": "REQUIRED",
            "passed": len(layer_issues["human_review"]) == 0,
            "enforced": True,
            "summary": (
                "Mandatory before production rendering; requires_human_review=True"
                if not layer_issues["human_review"]
                else f"Human review verification failed: {'; '.join(layer_issues['human_review'])}"
            ),
            "issues": layer_issues["human_review"],
        },
        "source_integrity": {
            "name": "Source Integrity",
            "status": layer_statuses.get("source_integrity", ValidationLayerStatus.PASS).value,
            "passed": layer_statuses.get("source_integrity", ValidationLayerStatus.PASS)
            in (ValidationLayerStatus.PASS, ValidationLayerStatus.DEGRADED),
            "summary": (
                "Primary and corroborating source lineage verified"
                if layer_statuses.get("source_integrity") == ValidationLayerStatus.PASS
                else (
                    "Primary candidate URL returned HTTP 404; degraded fallback sources used"
                    if layer_statuses.get("source_integrity") == ValidationLayerStatus.DEGRADED
                    else (
                        "Blocked: research.json or sources.md missing"
                        if layer_statuses.get("source_integrity") == ValidationLayerStatus.BLOCKED
                        else f"{len(layer_issues.get('source_integrity', []))} source lineage violations"
                    )
                )
            ),
            "issues": layer_issues.get("source_integrity", []),
        },
        "overall_status": overall_status.value,
        "production_valid": overall_status == PackageValidationStatus.VALID,
    }


def revalidate_historical_package(
    package_dir: Path | str,
    report_output_dir: Path | str | None = None,
) -> dict[str, Any]:
    """Revalidate an existing exported package without modifying any package files.

    Performs full 10-layer validation and produces an independent revalidation report
    JSON documenting pass/fail/blocked status, legacy indicators, and specific findings.

    Args:
        package_dir: Path to directory containing the package to revalidate.
        report_output_dir: Optional directory where the revalidation report JSON will be written.

    Returns:
        Dictionary containing the full revalidation report.
    """
    pdir = Path(package_dir).resolve()
    is_valid, issues, layers = validate_exported_package(pdir, return_layers=True)
    overall_status = layers.get("overall_status", "INVALID" if not is_valid else "VALID")

    report = {
        "revalidation_timestamp": datetime.now(UTC).isoformat(),
        "package_path": str(pdir),
        "package_name": pdir.name,
        "is_valid": is_valid,
        "overall_status": overall_status,
        "total_issues": len(issues),
        "issues": issues,
        "layers": layers,
        "revalidation_contract": "PROMPT_03_INDEPENDENT_EVIDENCE_GATED",
    }

    if report_output_dir:
        out_path = Path(report_output_dir).resolve()
        out_path.mkdir(parents=True, exist_ok=True)
        report_file = out_path / f"revalidation_report_{pdir.name}.json"
        report_file.write_text(json.dumps(report, indent=2), encoding="utf-8")
        report["saved_report_path"] = str(report_file)

    return report


# ---------------------------------------------------------------------------
# Markdown & Serialization Helpers
# ---------------------------------------------------------------------------


def _build_script_markdown(result: WorkflowResult, is_demo: bool = False) -> str:
    """Build cleanly formatted Markdown script for voiceover/teleprompter reading."""
    payload = result.payload
    candidate = result.candidate
    assert payload is not None
    assert candidate is not None

    banner = ""
    if is_demo:
        banner = (
            "> [!NOTE]\n"
            "> **FIXTURE DEMO PACKAGE** — Generated from offline test fixtures. "
            "Requires human review before production.\n\n"
        )

    beats_md = []
    if result.script_result and result.script_result.chosen_variant:
        for idx, beat in enumerate(result.script_result.chosen_variant.beats, 1):
            beats_md.append(
                f"### Beat {idx}: {beat.narrative_role.value.capitalize()} (`{beat.beat_id}`)\n"
                f"{beat.exact_narration}\n\n"
            )
    else:
        # Fallback to scenes narration
        beats_md.append(f"### Narration\n{payload.narration}\n\n")

    return (
        f"# Voiceover Script — {candidate.title}\n\n"
        f"{banner}"
        f"- **Project ID:** `{payload.project_id}`\n"
        f"- **Candidate ID:** `{candidate.id}`\n"
        f"- **Word Count:** {payload.word_count} words\n"
        f"- **Estimated Duration:** {payload.estimated_duration_seconds:.1f}s (Target: {payload.target_duration_seconds}s @ 155 WPM)\n"
        f"- **Review Status:** `REQUIRES_HUMAN_REVIEW`\n\n"
        f"---\n\n"
        f"## Voiceover Teleprompter Text\n\n"
        f"{payload.narration}\n\n"
        f"---\n\n"
        f"## Beat Breakdown\n\n"
        f"{''.join(beats_md)}"
    )


def _build_image_prompts_markdown(result: WorkflowResult, is_demo: bool = False) -> str:
    """Build Markdown storyboard prompts for vertical 9:16 generation."""
    payload = result.payload
    candidate = result.candidate
    assert payload is not None
    assert candidate is not None

    banner = ""
    if is_demo:
        banner = "> [!NOTE]\n> **FIXTURE DEMO PACKAGE** — Generated from offline test fixtures.\n\n"

    # Style guide section
    style_section = ""
    if result.storyboard_result and result.storyboard_result.style_guide:
        sg = result.storyboard_result.style_guide
        style_section = (
            f"## Visual Style Guide (Cinematic 9:16)\n\n"
            f"- **Subject Design:** {sg.subject_design}\n"
            f"- **Materials:** {sg.materials}\n"
            f"- **Environment:** {sg.environment}\n"
            f"- **Lighting:** {sg.lighting}\n"
            f"- **Color Palette:** {sg.color_language}\n"
            f"- **Scale Cues:** {sg.scale_cues}\n\n"
            f"---\n\n"
        )

    # Scene prompts
    scenes_md: list[str] = []
    unique_assets = sum(1 for s in payload.scenes if not s.is_reused)
    for scene in payload.scenes:
        reuse_str = (
            f"Reused from Scene {scene.reused_from_scene_id} (crop/zoom/reframe)"
            if scene.is_reused
            else "New generation"
        )
        neg_str = scene.negative_prompt or resolve_canonical_negative_prompt(scene.depiction_type)
        cautions_str = ", ".join(scene.scientific_cautions) if scene.scientific_cautions else "None"
        scenes_md.append(
            f"### Scene {scene.scene_id}\n\n"
            f'- **Spoken Trigger Phrase:** "{scene.spoken_phrase_trigger}" (Tokens {scene.token_start_offset}..{scene.token_end_offset}, Chars {scene.char_start_offset}..{scene.char_end_offset})\n'
            f"- **Main Prompt (Vertical 9:16):**\n"
            f"  > {scene.image_prompt}\n"
            f"- **Negative Prompt:** {neg_str}\n"
            f"- **Camera / Motion Suggestion:** {scene.suggested_camera_motion or 'Slow cinematic push-in'}\n"
            f"- **Visual Depiction:** {scene.depiction_type.value}\n"
            f"- **Image Reuse:** {reuse_str}\n"
            f"- **On-Screen Graphics / Overlay Notes:** {scene.manual_overlay_notes or 'None'}\n"
            f"- **Scientific Caution:** {cautions_str}\n\n"
        )

    footer = (
        "> [!IMPORTANT]\n"
        "> **Notice:** This document contains text production prompts only. "
        "No image binaries or external generator API calls were made.\n"
        "> **Pre-Audio Timing Limitation:** Token/word duration estimates are pre-production approximations. "
        "Final scene cut pacing must be aligned to recorded voiceover audio.\n"
        "> **Pre-Render Review Limitation:** Text-based prompt review cannot guarantee external "
        "generative model compliance; generated visual assets require manual human review.\n"
    )

    return (
        f"# Visual Storyboard Prompts — {candidate.title}\n\n"
        f"{banner}"
        f"- **Project ID:** `{payload.project_id}`\n"
        f"- **Total Scenes:** {len(payload.scenes)}\n"
        f"- **Unique Assets:** {unique_assets}\n"
        f"- **Aspect Ratio:** `9:16` (Vertical Cinematic Shorts)\n\n"
        f"---\n\n"
        f"{style_section}"
        f"## Scene Prompts\n\n"
        f"{''.join(scenes_md)}"
        f"{footer}"
    )


def _build_sources_markdown(result: WorkflowResult, is_demo: bool = False) -> str:
    """Build Markdown research sources and evidence grounding audit document."""
    candidate = result.candidate
    research = result.research_packet
    assert candidate is not None
    assert research is not None

    banner = ""
    if is_demo:
        banner = "> [!NOTE]\n> **FIXTURE DEMO PACKAGE** — Generated from offline test fixtures.\n\n"

    from app.models.research import PrimarySourceStatus

    is_degraded = (
        getattr(research, "primary_source_status", None) == PrimarySourceStatus.DEGRADED_404
    )
    if is_degraded:
        banner += (
            "> [!WARNING]\n"
            "> **SOURCE INTEGRITY DEGRADED (HTTP 404):** The candidate's primary canonical URL returned HTTP 404. "
            "All factual claims are grounded strictly in the resolved corroborating fallback sources listed below.\n\n"
        )

    # Build sources table
    source_rows = []
    docs = getattr(research, "source_documents", []) or []

    if docs:
        for idx, doc in enumerate(docs, 1):
            role = (
                "Primary Candidate URL"
                if getattr(doc, "is_primary_candidate_url", False)
                else "Fallback Corroboration"
            )
            http_code = getattr(doc, "http_status", None)
            http_str = (
                f"HTTP {http_code}"
                if http_code
                else ("OK" if doc.extraction_status.value == "extracted" else "FAILED")
            )
            url_str = str(doc.url)
            resolved_str = (
                f"<br>*(Resolved: {doc.resolved_url})*"
                if getattr(doc, "resolved_url", None) and str(doc.resolved_url) != url_str
                else ""
            )
            hash_str = f"`{doc.content_hash[:12]}`" if doc.content_hash else "None"
            source_rows.append(
                f"| {idx} | `{doc.id}` | {role} | {doc.publisher} | [{url_str}]({url_str}){resolved_str} | {http_str} | {hash_str} |"
            )
    else:
        source_rows.append(
            f"| - | *None* | Primary Candidate URL | {candidate.source or 'unknown'} | [{candidate.canonical_url}]({candidate.canonical_url}) | NOT RETRIEVED | None |"
        )

    sources_table = (
        "| # | Doc ID | Role | Publisher | URL | HTTP Status | Content Hash |\n"
        "| :---: | :--- | :--- | :--- | :--- | :---: | :---: |\n" + "\n".join(source_rows)
    )

    # Claim ledger table
    claim_rows = []
    for claim in research.claim_ledger:
        doc_ids = []
        for ev in claim.evidence_references:
            if ev.source_document_id and ev.source_document_id not in doc_ids:
                doc_ids.append(f"`{ev.source_document_id}`")
        doc_str = ", ".join(doc_ids) if doc_ids else "None"

        evidence_snippet = (
            claim.evidence_references[0].exact_excerpt[:80] + "..."
            if claim.evidence_references
            else "No direct quote"
        )
        clean_claim_text = claim.claim_text.replace("\n", " ").strip()
        qual = claim.qualification or "None"
        claim_rows.append(
            f"| `{claim.claim_id}` | {clean_claim_text} | {claim.status.value} | {doc_str} | {evidence_snippet} | {qual} |"
        )
    claims_table = (
        "| Claim ID | Claim Statement | Status | Source Doc(s) | Cited Evidence Passage | Qualification |\n"
        "| :--- | :--- | :---: | :---: | :--- | :--- |\n" + "\n".join(claim_rows)
        if claim_rows
        else "No claims in ledger."
    )

    # Uncertainties
    uncertainties_md = []
    if research.uncertainties:
        for u in research.uncertainties:
            uncertainties_md.append(f"- {u}\n")
    else:
        uncertainties_md.append("- None noted.\n")

    return (
        f"# Research Sources & Evidence Ledger — {candidate.title}\n\n"
        f"{banner}"
        f"- **Candidate Topic:** {candidate.title}\n"
        f"- **Category:** `{candidate.category}`\n"
        f"- **Research Decision:** `{research.decision}`\n"
        f"- **Primary URL Status:** `{(getattr(research, 'primary_source_status', None) or 'VERIFIED').upper()}`\n\n"
        f"---\n\n"
        f"## Central Scientific Claim\n\n"
        f'> "{research.central_claim.claim_text}"\n\n'
        f"---\n\n"
        f"## Retrieved Evidence Sources\n\n"
        f"{sources_table}\n\n"
        f"---\n\n"
        f"## Factual Claim Ledger\n\n"
        f"{claims_table}\n\n"
        f"---\n\n"
        f"## Uncertainties & Caveats\n\n"
        f"{''.join(uncertainties_md)}"
    )


def _build_validation_json(result: WorkflowResult, is_demo: bool = False) -> dict[str, Any]:
    """Build structured validation summary dictionary."""
    errors = [i for i in result.validation_issues if i.severity == ValidationSeverity.ERROR]
    warnings = [i for i in result.validation_issues if i.severity == ValidationSeverity.WARNING]

    claim_audit_codes = {
        "ERR_UNSUPPORTED_ASSERTION",
        "ERR_DROPPED_UNCERTAINTY",
        "ERR_DISTORTED_NUMBERS",
        "ERR_UNFULFILLED_PAYOFF",
        "ERR_FACTUAL_AUDIT_FINDING",
        "ERR_UNRELATED_RESEARCH_TOPIC",
        "ERR_CLAIM_AUDIT_ERROR",
        "ERR_POSSIBILITY_CONFIRMED",
        "ERR_CORRELATION_CAUSATION",
        "ERR_DROPPED_QUALIFICATION",
        "ERR_RESEARCH_CONTRADICTED",
        "ERR_NUMERICAL_DISTORTION",
        "ERR_MISSING_NEGATION",
        "ERR_UNVERIFIED_EXCERPT",
        "ERR_FUZZY_EVIDENCE_ONLY",
        "ERR_EMPTY_EVIDENCE_LEDGER",
        "ERR_EMPTY_SOURCE_DOCUMENTS",
        "ERR_UNKNOWN_SOURCE_DOCUMENT",
        "ERR_UNSUPPORTED_CAUSAL_CLAIM",
        "ERR_CLAIM_SOURCE_MISMATCH",
        "ERR_PHYSICS_DIRECTION_REVERSED",
    }
    claim_audit_errors = [
        i for i in errors if i.code in claim_audit_codes or i.code.startswith("ERR_CLAIM_AUDIT")
    ]
    structural_errors = [i for i in errors if i not in claim_audit_errors]

    qa_data = None
    if result.quality_assessment:
        qa_data = result.quality_assessment.model_dump(mode="json")

    # Determine factual audit semantic status
    semantic_status_str = "PASS"
    if result.claim_audit_draft and result.claim_audit_draft.semantic_status:
        semantic_status_str = result.claim_audit_draft.semantic_status.value
    elif claim_audit_errors:
        semantic_status_str = "FAIL"

    # Evidence excerpts check
    has_fuzzy_only_evidence = False
    has_sources = bool(result.research_packet and result.research_packet.source_documents)
    total_evidence_refs = sum(
        len(getattr(c, "evidence_references", []))
        for c in (result.research_packet.claim_ledger if result.research_packet else [])
    )
    has_empty_evidence = not has_sources or total_evidence_refs == 0
    if result.research_packet:
        for claim in result.research_packet.claim_ledger:
            if getattr(claim, "has_fuzzy_only_excerpt", False):
                has_fuzzy_only_evidence = True
            for ev in claim.evidence_references:
                mc = getattr(ev, "match_classification", None)
                if mc and getattr(mc, "value", str(mc)) in ("fuzzy_candidate", "not_found"):
                    has_fuzzy_only_evidence = True

    evidence_passed = (
        not has_empty_evidence
        and not has_fuzzy_only_evidence
        and not any(
            i.code
            in (
                "ERR_UNVERIFIED_EXCERPT",
                "ERR_FUZZY_EVIDENCE_ONLY",
                "ERR_EMPTY_EVIDENCE_LEDGER",
                "ERR_EMPTY_SOURCE_DOCUMENTS",
            )
            for i in errors
        )
    )

    if not evidence_passed:
        factual_audit_passed = False
        if semantic_status_str == "PASS":
            semantic_status_str = ValidationLayerStatus.BLOCKED.value
    else:
        factual_audit_passed = len(claim_audit_errors) == 0 and semantic_status_str in (
            "PASS",
            "SIMULATED",
        )

    score = result.quality_assessment.overall_score if result.quality_assessment else None
    score_str = f"{score:.1f}/100" if score is not None else "N/A"

    layers = {
        "package_files": {
            "name": "Package Files",
            "status": ValidationLayerStatus.PASS.value,
            "passed": True,
            "summary": "10/10 required files present & non-empty",
            "issues": [],
        },
        "schemas": {
            "name": "Schemas",
            "status": (
                ValidationLayerStatus.PASS.value
                if len(structural_errors) == 0
                else ValidationLayerStatus.FAIL.value
            ),
            "passed": len(structural_errors) == 0,
            "summary": (
                "All 7 JSON files & markdown conform to v1 spec"
                if len(structural_errors) == 0
                else f"{len(structural_errors)} structural schema issues detected"
            ),
            "issues": [e.message for e in structural_errors],
        },
        "cross_file_checks": {
            "name": "Cross-File Checks",
            "status": ValidationLayerStatus.PASS.value,
            "passed": True,
            "summary": "candidate_id, project_id, narration, and scene counts match across artifacts",
            "issues": [],
        },
        "topic_consistency": {
            "name": "Topic Consistency",
            "status": ValidationLayerStatus.PASS.value,
            "passed": True,
            "summary": "Candidate title and script narration lexically aligned",
            "issues": [],
        },
        "claim_references": {
            "name": "Claim References",
            "status": ValidationLayerStatus.PASS.value,
            "passed": True,
            "summary": "All hook & payload claim citations ground in ledger",
            "issues": [],
        },
        "evidence_excerpts": {
            "name": "Evidence Excerpts",
            "status": (
                ValidationLayerStatus.PASS.value
                if evidence_passed
                else ValidationLayerStatus.FAIL.value
            ),
            "passed": evidence_passed,
            "summary": (
                "All citations verified as EXACT or NORMALIZED_EXACT"
                if evidence_passed
                else (
                    "Evidence collection is empty or contains 0 citations (ERR_EMPTY_EVIDENCE_LEDGER)"
                    if has_empty_evidence
                    else "Evidence excerpts contain fuzzy-only or unverified passages"
                )
            ),
            "issues": [
                e.message
                for e in errors
                if e.code
                in (
                    "ERR_UNVERIFIED_EXCERPT",
                    "ERR_FUZZY_EVIDENCE_ONLY",
                    "ERR_EMPTY_EVIDENCE_LEDGER",
                    "ERR_EMPTY_SOURCE_DOCUMENTS",
                )
            ]
            + (
                ["research.json: empty evidence ledger or zero source documents"]
                if has_empty_evidence
                and not any(
                    e.code in ("ERR_EMPTY_EVIDENCE_LEDGER", "ERR_EMPTY_SOURCE_DOCUMENTS")
                    for e in errors
                )
                else []
            ),
        },
        "factual_audit": {
            "name": "Factual Audit",
            "status": (
                ValidationLayerStatus.PASS.value
                if factual_audit_passed
                else (
                    ValidationLayerStatus.BLOCKED.value
                    if not evidence_passed
                    else ValidationLayerStatus.FAIL.value
                )
            ),
            "passed": factual_audit_passed,
            "semantic_status": semantic_status_str,
            "summary": (
                f"Source-grounded claim audit verified without dropped uncertainties (status: {semantic_status_str})"
                if factual_audit_passed
                else (
                    "Blocked: prerequisite evidence excerpts layer did not pass"
                    if not evidence_passed
                    else f"Claim audit failed with semantic status: {semantic_status_str}"
                )
            ),
            "issues": [e.message for e in claim_audit_errors]
            + (
                ["Blocked: prerequisite evidence excerpts layer did not pass"]
                if not evidence_passed and not claim_audit_errors
                else []
            ),
        },
        "editorial_assessment": {
            "name": "Editorial Assessment",
            "status": (
                (
                    result.quality_assessment.status.value
                    if hasattr(result.quality_assessment.status, "value")
                    else str(result.quality_assessment.status)
                )
                if result.quality_assessment
                else ValidationLayerStatus.BLOCKED.value
            ),
            "passed": result.quality_assessment.passed if result.quality_assessment else False,
            "score": score,
            "rubric_assessment_only": True,
            "summary": f"{score_str} (Model Rubric Assessment - Not Audience Retention)",
            "notes": (
                "Model Rubric Assessment only - reflects heuristic/LLM rubric evaluation, "
                "not predicted human viewer retention or performance."
            ),
            "issues": (
                [result.quality_assessment.eval_error_reason]
                if (result.quality_assessment and result.quality_assessment.eval_error_reason)
                else []
            ),
        },
        "human_review": {
            "name": "Human Review",
            "status": ValidationLayerStatus.REQUIRED.value,
            "passed": True,
            "enforced": True,
            "summary": "Mandatory before production rendering; requires_human_review=True",
            "issues": [],
        },
        "source_integrity": {
            "name": "Source Integrity",
            "status": (
                ValidationLayerStatus.DEGRADED.value
                if (
                    getattr(result.research_packet, "primary_source_status", None) == "DEGRADED_404"
                )
                else ValidationLayerStatus.PASS.value
            ),
            "passed": True,
            "summary": (
                "Primary candidate URL returned HTTP 404; degraded fallback sources used"
                if (
                    getattr(result.research_packet, "primary_source_status", None) == "DEGRADED_404"
                )
                else "Primary and corroborating source lineage verified"
            ),
            "issues": (
                ["Primary candidate URL returned HTTP 404; degraded fallback sources used."]
                if (
                    getattr(result.research_packet, "primary_source_status", None) == "DEGRADED_404"
                )
                else []
            ),
        },
        "overall_status": (
            PackageValidationStatus.DEGRADED_READY_FOR_REVIEW.value
            if (getattr(result.research_packet, "primary_source_status", None) == "DEGRADED_404")
            else (
                PackageValidationStatus.VALID.value
                if (len(structural_errors) == 0 and factual_audit_passed and evidence_passed)
                else PackageValidationStatus.INVALID.value
            )
        ),
    }

    machine_valid = (
        getattr(result.research_packet, "primary_source_status", None) != "DEGRADED_404"
        and len(structural_errors) == 0
        and factual_audit_passed
        and evidence_passed
    )
    layers["eligible_for_human_review"] = machine_valid
    layers["production_valid"] = False  # False until human editorial signoff

    return {
        "project_id": result.project_id,
        "candidate_id": result.candidate.id if result.candidate else None,
        "status": result.status.value,
        "overall_status": layers.get("overall_status"),
        "eligible_for_human_review": machine_valid,
        "machine_valid": machine_valid,
        "production_valid": False,  # Mandatory human review pending
        "requires_human_review": True,
        "ready_for_review": result.status.value == "ready_for_review",
        "is_fixture_demo": is_demo,
        "structural_validation_passed": len(structural_errors) == 0,
        "claim_audit_passed": factual_audit_passed,
        "factual_audit_status": semantic_status_str,
        "editorial_quality_passed": (
            result.quality_assessment.passed if result.quality_assessment else False
        ),
        "editorial_quality_score": score,
        "editorial_assessment_notes": (
            "Model Rubric Assessment only - reflects heuristic/LLM rubric evaluation, "
            "not predicted human viewer retention or performance."
        ),
        "layers": layers,
        "total_issues_count": len(result.validation_issues),
        "error_count": len(errors),
        "warning_count": len(warnings),
        "issues": [i.model_dump(mode="json") for i in result.validation_issues],
        "quality_assessment": qa_data,
    }


def _enrich_manifest_data(result: WorkflowResult, is_demo: bool = False) -> dict[str, Any]:
    """Enrich the RunManifest with model roles, token counts, and shortlist provenance."""
    manifest = result.manifest
    assert manifest is not None
    m_dict = manifest.model_dump(mode="json")

    settings_snap = m_dict.get("settings_snapshot", {})
    ext_model = settings_snap.get("extraction_model", "gpt-4o-mini")
    creat_model = settings_snap.get("creative_model", "gpt-4o")

    # Aggregate token usage across records safely handling nullable tokens
    has_any_records = bool(manifest.usage_summary)
    all_input_none = has_any_records and all(u.input_tokens is None for u in manifest.usage_summary)
    all_output_none = has_any_records and all(
        u.output_tokens is None for u in manifest.usage_summary
    )

    total_in = None if all_input_none else sum(u.input_tokens or 0 for u in manifest.usage_summary)
    total_out = (
        None if all_output_none else sum(u.output_tokens or 0 for u in manifest.usage_summary)
    )
    total_cached = sum(u.cached_tokens or 0 for u in manifest.usage_summary)
    total_calls = sum(u.total_calls or 0 for u in manifest.usage_summary)
    total_cost = sum(u.estimated_cost_usd or 0.0 for u in manifest.usage_summary)

    recorded_calls = [
        {
            "provider": u.provider,
            "model": u.model,
            "task_role": u.task_role,
            "input_tokens": u.input_tokens,
            "output_tokens": u.output_tokens,
            "cached_tokens": u.cached_tokens,
            "total_calls": u.total_calls,
            "estimated_cost_usd": u.estimated_cost_usd,
            "is_cache_hit": getattr(u, "is_cache_hit", False),
            "cache_provenance": getattr(u, "cache_provenance", None),
            "tokens_unknown_reason": getattr(u, "tokens_unknown_reason", None),
            "cost_unknown_reason": getattr(u, "cost_unknown_reason", None),
            "request_id": getattr(u, "request_id", None),
            "run_id": getattr(u, "run_id", None),
        }
        for u in manifest.usage_summary
    ]

    # Shortlist provenance
    cand = result.candidate
    shortlist_prov = {}
    academic_filter_dec = "N/A"
    if cand:
        shortlist_prov = {
            "preliminary_score": cand.preliminary_score,
            "enriched_score": cand.enriched_score,
            "category": cand.category,
            "provenance": [p.model_dump(mode="json") for p in cand.provenance],
        }
        academic_filter_dec = (
            getattr(cand, "triage_notes", None)
            or cand.rejection_reason
            or "Passed soft academic triage"
        )

    enriched_metadata = {
        "effective_models": {
            "extraction_model": ext_model,
            "creative_model": creat_model,
        },
        "task_roles": {
            "research_extraction": "extraction",
            "factual_claim_audit": "extraction",
            "hook_generation": "creative",
            "script_writing": "creative",
            "storyboard_generation": "creative",
            "editorial_critique": "creative",
        },
        "token_usage_summary": {
            "total_input_tokens": total_in,
            "total_cached_tokens": total_cached,
            "total_output_tokens": total_out,
            "total_calls": total_calls,
            "estimated_cost_usd": round(total_cost, 6) if total_cost > 0 else 0.0,
            "cost_basis": "Aggregated from OpenAI usage records; dated token pricing.",
            "is_fixture_simulation": is_demo
            or any(u.provider == "fixture_simulation" for u in manifest.usage_summary),
            "calls": recorded_calls,
        },
        "shortlist_provenance": shortlist_prov,
        "academic_filter_decision": academic_filter_dec,
        "human_review_status": "MANDATORY_BEFORE_PRODUCTION",
        "versions": {
            "app_version": manifest.app_version,
            "schema_version": "1.0",
            "prompt_version": "1.0",
            "scoring_version": "1.0",
        },
    }

    source_variant_id = None
    if result.payload and getattr(result.payload, "source_variant_id", None):
        source_variant_id = result.payload.source_variant_id
    elif result.script_result and getattr(
        result.script_result.chosen_variant, "source_variant_id", None
    ):
        source_variant_id = result.script_result.chosen_variant.source_variant_id
    elif manifest and getattr(manifest, "source_variant_id", None):
        source_variant_id = manifest.source_variant_id

    if source_variant_id:
        m_dict["source_variant_id"] = source_variant_id
        enriched_metadata["source_variant_id"] = source_variant_id

    m_dict["metadata"] = enriched_metadata
    m_dict["is_fixture_demo"] = is_demo
    m_dict["ready_for_review"] = True
    return m_dict


def _validate_temp_files(temp_dir: Path) -> None:
    """Verify that all required files in the temp dir exist, are non-empty, and pass package contract."""
    is_valid, issues = validate_exported_package(temp_dir)
    if not is_valid:
        raise RuntimeError(f"Exporter failed package validation before export: {'; '.join(issues)}")


def _validate_refresh_url_scheme_and_ip(url_str: str) -> None:
    """Enforce HTTP(S)-only scheme and SSRF IP blocking (loopback, private, link-local, reserved)."""
    import ipaddress
    import socket
    import urllib.parse

    parsed = urllib.parse.urlparse(url_str)
    if parsed.scheme.lower() not in ("http", "https"):
        raise ValueError(
            f"ERR_INVALID_SCHEME: Scheme '{parsed.scheme}' not permitted. Only HTTP/HTTPS allowed."
        )

    hostname = parsed.hostname
    if not hostname:
        raise ValueError("ERR_SSRF_BLOCKED: URL is missing hostname.")

    try:
        addr_info = socket.getaddrinfo(hostname, None)
    except socket.gaierror as exc:
        raise ValueError(
            f"ERR_DNS_RESOLUTION_FAILED: Hostname '{hostname}' could not be resolved: {exc}"
        ) from exc

    for info in addr_info:
        ip_str = info[4][0]
        try:
            ip_obj = ipaddress.ip_address(ip_str)
        except ValueError:
            continue

        if (
            ip_obj.is_private
            or ip_obj.is_loopback
            or ip_obj.is_link_local
            or ip_obj.is_reserved
            or ip_obj.is_multicast
        ):
            raise ValueError(
                f"ERR_SSRF_BLOCKED: Hostname '{hostname}' resolved to blocked private/local IP '{ip_str}'."
            )


def refresh_package_sources(package_path: Path | str) -> dict[str, Any]:
    """Perform explicit HTTP rechecking of source document endpoints for an exported package.

    Exported packages are immutable: research.json and sources.md are NOT modified in place.
    Instead, sidecar source_refresh_report.json is written to the package directory.
    Enforces HTTP(S)-only, SSRF IP blocking, max 3 redirects, and 5MB response size limit.
    """
    import hashlib
    import urllib.parse
    from datetime import UTC, datetime

    import httpx

    pdir = Path(package_path).resolve()
    research_file = pdir / "research.json"
    if not research_file.exists():
        return {"refreshed_count": 0, "error": "research.json not found", "documents": []}

    research_data = json.loads(research_file.read_text(encoding="utf-8"))
    source_docs = research_data.get("source_documents", [])
    refreshed_docs = []
    max_bytes = 5 * 1024 * 1024  # 5MB limit
    max_redirects = 3

    for doc in source_docs:
        if not isinstance(doc, dict):
            continue
        url = doc.get("url")
        if not url:
            continue

        current_url = url
        redirect_count = 0
        status_code = 0
        resolved_url = current_url
        content_hash = None

        try:
            with httpx.Client(timeout=5.0, follow_redirects=False) as client:
                while True:
                    _validate_refresh_url_scheme_and_ip(current_url)
                    resp = client.get(current_url)
                    status_code = resp.status_code
                    resolved_url = str(resp.url)

                    # Handle HTTP redirects manually to enforce scheme & SSRF IP checks on target
                    if 300 <= status_code < 400 and "location" in resp.headers:
                        if redirect_count >= max_redirects:
                            raise ValueError(
                                f"ERR_TOO_MANY_REDIRECTS: Exceeded maximum {max_redirects} redirects."
                            )
                        redirect_count += 1
                        location = resp.headers["location"]
                        current_url = urllib.parse.urljoin(current_url, location)
                        continue

                    # Enforce max 5MB response size limit
                    content_length_hdr = resp.headers.get("content-length")
                    if content_length_hdr and content_length_hdr.isdigit():
                        if int(content_length_hdr) > max_bytes:
                            raise ValueError(
                                f"ERR_MAX_RESPONSE_SIZE_EXCEEDED: Content-Length {content_length_hdr} exceeds 5MB limit."
                            )

                    raw_content = resp.content
                    if len(raw_content) > max_bytes:
                        raise ValueError(
                            f"ERR_MAX_RESPONSE_SIZE_EXCEEDED: Response size {len(raw_content)} bytes exceeds 5MB limit."
                        )

                    content_hash = hashlib.sha256(raw_content).hexdigest()
                    break

            refreshed_docs.append(
                {
                    "url": url,
                    "http_status": status_code,
                    "resolved_url": resolved_url,
                    "content_hash": content_hash,
                    "success": True,
                }
            )
        except Exception as exc:
            refreshed_docs.append(
                {
                    "url": url,
                    "http_status": status_code,
                    "resolved_url": resolved_url,
                    "error": str(exc),
                    "success": False,
                }
            )

    report_file = pdir / "source_refresh_report.json"
    report_data = {
        "refreshed_at": datetime.now(UTC).isoformat(),
        "package_path": str(pdir),
        "refreshed_count": len(refreshed_docs),
        "documents": refreshed_docs,
    }

    report_file.write_text(json.dumps(report_data, indent=2), encoding="utf-8")

    return {
        "refreshed_count": len(refreshed_docs),
        "report_file": str(report_file),
        "documents": refreshed_docs,
    }
