"""Source-grounded semantic claim audit using EXTRACTION_MODEL (gpt-4o-mini).

Evaluates the chosen script and hook against research claims and source context:
1. Novel unsupported assertions not grounded in evidence.
2. Dropped scientific uncertainties and qualifications.
3. Distorted units, measurements, or numerical values.
4. Promises from the opening hook not delivered in narration.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from dataclasses import dataclass, field

from app.config import Settings, get_settings
from app.models.diagnostics import SemanticAuditStatus, ValidationIssue, ValidationSeverity
from app.models.drafts import ScriptClaimAuditDraft, SemanticAuditFinding
from app.models.hook import HookCandidate
from app.models.research import ExcerptMatchClassification, ResearchPacket
from app.models.script import ScriptVariant
from app.providers.llm import (
    FixtureLLMProvider,
    LLMGatewayInterface,
    TaskRole,
)
from app.storage.budget import BudgetExceededError, BudgetService
from app.storage.cache import CacheService

logger = logging.getLogger(__name__)

CLAIM_AUDIT_SYSTEM_PROMPT = """[Claim Audit Prompt Version 2.1 — Evidence-Aware Critic Blueprint]
You are an exacting scientific auditor fact-checking a YouTube Shorts script against authoritative research.
Review the actual supplied draft and scene plan against the supplied evidence and brief. Ignore previous scores and do not assume an earlier approval is correct.

CRITICAL CHECKS:
1. Unsupported Assertions: Did the script introduce novel scientific claims or performance claims not backed by the provided research packet? A plausible natural-language claim with no references must remain unverified (ERR_UNSUPPORTED_ASSERTION).
2. Dropped Uncertainty: Were stated caveats, starspot contamination warnings, laboratory prototype qualifiers, or statistical limits erased to sound more dramatic? Did the script say a result "proves" something when evidence only suggests a hypothesis?
3. Simulation vs Observation: Were model or simulation findings presented as settled empirical facts without explicit simulation qualification (e.g. AMBRA simulation presented as empirical discovery) (ERR_DROPPED_QUALIFICATION)?
4. Proposed vs Operational Status: Were planned or future proposals described as operating missions?
5. Distorted Numbers/Units: Were numbers, quantities, temperatures, distances, years, or physical units altered or distorted (e.g. 0.5 nm vs 5 nm, 100 vs 100,000 cycles, 0.5% vs 5%) (ERR_DISTORTED_NUMBERS)?
6. Missing Negation: Did the script turn a non-detection or absence into a positive discovery (or vice versa)?
7. Correlation vs Causation & Causal Overstatement: Did the script present correlation as proven causation, or claim gas retention when evidence indicates escaping material (ERR_UNSUPPORTED_CAUSAL_CLAIM)?
8. Misattributed Evidence & Unknown Sources: Does a cited claim actually support the corresponding narration beat statement, or is unrelated evidence cited?
9. Unfulfilled Payoff: Did the script fail to deliver the revelation promised by the opening hook?

Preserve the difference between "not supported by this evidence" and "scientifically false." Do not declare a scientific consensus from a single source or model score.

Return a structured audit assessment. If any critical check fails, set passed = false, set semantic_status = "FAIL", and enumerate specific findings. If all checks pass cleanly, set passed = true and semantic_status = "PASS".
"""


@dataclass
class ClaimAuditContext:
    """Execution context and dependency container for semantic claim audits."""

    run_id: str = "default_run"
    llm_gateway: LLMGatewayInterface | None = None
    budget_service: BudgetService | None = None
    cache_service: CacheService | None = None
    settings: Settings = field(default_factory=get_settings)


def _extract_meaningful_terms(text: str) -> set[str]:
    """Extract lowercase content words (length >= 4, excluding common stop words)."""
    common_stops = {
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
    words = set()
    for token in text.lower().replace("-", " ").split():
        clean = "".join(c for c in token if c.isalnum())
        if len(clean) >= 4 and clean not in common_stops:
            words.add(clean)
    return words


def _stem(word: str) -> str:
    """Lightweight suffix-stripping stemmer for domain nouns and adjectives."""
    w = word.lower()
    for suf in ("ical", "ic", "ing", "ies", "es", "ed", "s"):
        if w.endswith(suf) and len(w) - len(suf) >= 3:
            return w[: -len(suf)]
    return w


def audit_script_claims(
    script: ScriptVariant,
    hook: HookCandidate,
    research_packet: ResearchPacket,
    context: ClaimAuditContext | None = None,
) -> tuple[bool, list[ValidationIssue], ScriptClaimAuditDraft]:
    """Audit the script and hook against research claims using TaskRole.EXTRACTION and Python rules.

    Returns:
        (passed, validation_issues, raw_audit_draft)
    """
    ctx = context or ClaimAuditContext()
    llm_gateway = ctx.llm_gateway or FixtureLLMProvider(
        budget_service=ctx.budget_service,
        cache_service=ctx.cache_service,
    )

    # 0. Provenance & Hashes
    evidence_str = json.dumps(research_packet.model_dump(mode="json"), sort_keys=True)
    evidence_packet_hash = hashlib.sha256(evidence_str.encode("utf-8")).hexdigest()[:16]
    content_str = f"{hook.text} | {script.full_script_continuous}"
    reviewed_content_hash = hashlib.sha256(content_str.encode("utf-8")).hexdigest()[:16]

    # 1. Prerequisite Evidence Completeness Check (Prompt 03 Gating)
    source_docs = getattr(research_packet, "source_documents", []) or []
    claim_ledger = getattr(research_packet, "claim_ledger", []) or []
    total_evidence_refs = sum(len(getattr(c, "evidence_references", [])) for c in claim_ledger)
    decision = str(getattr(research_packet, "decision", "")).lower()

    evidence_absent = (
        not claim_ledger
        or decision in ("needs_more_evidence", "reject", "blocked", "failed")
        or (not source_docs and total_evidence_refs == 0 and decision != "proceed")
    )

    if evidence_absent:
        issues_list: list[ValidationIssue] = []
        findings_list: list[SemanticAuditFinding] = []
        audit_finding_msgs: list[str] = []

        if not source_docs:
            issues_list.append(
                ValidationIssue(
                    code="ERR_EMPTY_SOURCE_DOCUMENTS",
                    field_path="evidence.source_documents",
                    severity=ValidationSeverity.ERROR,
                    message="Semantic claim audit blocked: research packet contains zero source documents (ERR_EMPTY_SOURCE_DOCUMENTS).",
                    repair_hint="Conduct research retrieval to obtain source documents before running semantic claim audit.",
                )
            )
            findings_list.append(
                SemanticAuditFinding(
                    finding_id="finding_blocked_empty_sources",
                    issue_type="ERR_EMPTY_SOURCE_DOCUMENTS",
                    severity="error",
                    artifact_location="research_packet.source_documents",
                    explanation="Research packet has 0 source documents; factual audit is blocked.",
                    requested_correction="Conduct research retrieval to obtain source documents.",
                )
            )
            audit_finding_msgs.append("Blocked: zero source documents exist in research packet.")

        if not claim_ledger or total_evidence_refs == 0:
            issues_list.append(
                ValidationIssue(
                    code="ERR_EMPTY_EVIDENCE_LEDGER",
                    field_path="evidence.claim_ledger",
                    severity=ValidationSeverity.ERROR,
                    message="Semantic claim audit blocked: research packet contains empty claim ledger or zero evidence references (ERR_EMPTY_EVIDENCE_LEDGER).",
                    repair_hint="Formulate research claims before running semantic claim audit.",
                )
            )
            findings_list.append(
                SemanticAuditFinding(
                    finding_id="finding_blocked_empty_ledger",
                    issue_type="ERR_EMPTY_EVIDENCE_LEDGER",
                    severity="error",
                    artifact_location="research_packet.claim_ledger",
                    explanation="Research packet has 0 claims or 0 evidence references; factual audit is blocked.",
                    requested_correction="Formulate research claims grounded in source documents.",
                )
            )
            audit_finding_msgs.append(
                "Blocked: zero claims or evidence references exist in research packet."
            )

        audit_draft = ScriptClaimAuditDraft(
            unsupported_claims_detected=True,
            dropped_uncertainty=False,
            distorted_numbers_or_units=False,
            unfulfilled_payoff=False,
            passed=False,
            semantic_status=SemanticAuditStatus.BLOCKED,
            audit_findings=audit_finding_msgs,
            findings=findings_list,
            candidate_id=getattr(research_packet, "candidate_id", None),
            evidence_packet_hash=evidence_packet_hash,
            reviewed_content_hash=reviewed_content_hash,
            execution_state="BLOCKED",
            audit_notes="Semantic audit blocked due to missing prerequisite evidence artifacts.",
        )
        return False, issues_list, audit_draft

    known_source_doc_ids = {d.id for d in source_docs if getattr(d, "id", None)}

    claims_lines = []
    for c in research_packet.claim_ledger:
        excerpts_str = (
            " | ".join(
                f'"{ref.exact_excerpt}" (Source: {ref.source_document_id}, Match: {getattr(ref, "match_classification", "EXACT")})'
                for ref in c.evidence_references
            )
            or "No verified quotes"
        )
        line = (
            f"- [{c.claim_id}] {c.claim_text}\n"
            f"  Status: {c.status.value if hasattr(c.status, 'value') else c.status}\n"
            f"  Verified Evidence Excerpts: {excerpts_str}"
        )
        if getattr(c, "qualification", None):
            line += f"\n  Qualification/Caveat: {c.qualification}"
        if getattr(c, "uncertainty_notes", None):
            line += f"\n  Uncertainties: {c.uncertainty_notes}"
        claims_lines.append(line)
    claims_summary = "\n".join(claims_lines)

    uncertainties_summary = (
        "\n".join(f"- {u}" for u in research_packet.uncertainties) or "- None stated"
    )
    rejected_summary = (
        "\n".join(f"- [REJECTED/CONTRADICTED] {r}" for r in research_packet.rejected_claims)
        or "- None"
    )

    user_prompt = (
        f"Verified Research Claims and Grounded Quotes:\n{claims_summary}\n\n"
        f"Mandatory Scientific Uncertainties & Caveats:\n{uncertainties_summary}\n\n"
        f"Contradictory / Explicitly Rejected Claims:\n{rejected_summary}\n\n"
        f'Opening Hook:\n"{hook.text}"\n'
        f"Promised Payoff: {hook.promised_payoff}\n\n"
        f'Script Spoken Narration:\n"{script.full_script_continuous}"\n\n'
        f"Beats Detail:\n"
    )
    for b in script.beats:
        user_prompt += f'- [{b.beat_id} - {b.narrative_role}] (Claims: {b.claim_references}): "{b.exact_narration}"\n'

    issues: list[ValidationIssue] = []
    ledger_map = {c.claim_id: c for c in research_packet.claim_ledger}

    # 1. Deterministic domain topical overlap check (preliminary guard, not verification)
    research_text = " ".join(
        [c.claim_text for c in research_packet.claim_ledger]
        + ([research_packet.central_claim.claim_text] if research_packet.central_claim else [])
    )
    research_terms = _extract_meaningful_terms(research_text)
    narration_terms = _extract_meaningful_terms(script.full_script_continuous)
    if len(research_terms) >= 5 and len(research_terms & narration_terms) == 0:
        issues.append(
            ValidationIssue(
                code="ERR_UNRELATED_RESEARCH_TOPIC",
                field_path="narration",
                severity=ValidationSeverity.ERROR,
                message="Script narration has zero topical overlap with verified research packet claims.",
                repair_hint="Ensure the script narration addresses the candidate's verified research claims.",
            )
        )
    if research_packet.rejected_claims:
        narr_all_terms = _extract_meaningful_terms(script.full_script_continuous + " " + hook.text)
        for rej in research_packet.rejected_claims:
            rej_terms = _extract_meaningful_terms(rej)
            if len(rej_terms) >= 2 and rej_terms.issubset(narr_all_terms):
                issues.append(
                    ValidationIssue(
                        code="ERR_CONTRADICTED_FACT",
                        field_path="narration",
                        severity=ValidationSeverity.ERROR,
                        message=f"Script asserts explicitly rejected or contradicted claim: '{rej}'.",
                        repair_hint="Do not assert claims that are explicitly rejected in the research packet.",
                    )
                )

    # 2. Check claims for missing citations or unknown source documents
    if source_docs:
        for c in research_packet.claim_ledger:
            c_status = c.status.value if hasattr(c.status, "value") else str(c.status).lower()
            if c_status in ("supported", "qualified") and len(c.evidence_references) == 0:
                issues.append(
                    ValidationIssue(
                        code="ERR_UNSUPPORTED_ASSERTION",
                        field_path=f"claims[{c.claim_id}].evidence_references",
                        severity=ValidationSeverity.ERROR,
                        message=f"Claim '{c.claim_id}' is marked '{c_status}' but has zero evidence references.",
                        repair_hint="Provide verbatim source quotations or mark claim as unsupported.",
                    )
                )
            for ref in c.evidence_references:
                if ref.source_document_id not in known_source_doc_ids:
                    issues.append(
                        ValidationIssue(
                            code="ERR_UNKNOWN_SOURCE_DOCUMENT",
                            field_path=f"claims[{c.claim_id}].evidence_references",
                            severity=ValidationSeverity.ERROR,
                            message=f"Claim '{c.claim_id}' cites unknown source document ID '{ref.source_document_id}'.",
                            repair_hint="Verify source document exists in research source_documents ledger.",
                        )
                    )

    # 3. Claim-reference integrity and fuzzy-only evidence check
    for b in script.beats:
        for cid in b.claim_references:
            if cid not in ledger_map:
                issues.append(
                    ValidationIssue(
                        code="ERR_UNKNOWN_CLAIM_REF",
                        field_path=f"beats[{b.beat_id}].claim_references",
                        severity=ValidationSeverity.ERROR,
                        message=f"Beat {b.beat_id} references unknown claim '{cid}' not found in research ledger.",
                        repair_hint="Only cite valid claim IDs present in the research packet.",
                    )
                )
            else:
                c_obj = ledger_map[cid]
                st = (
                    c_obj.status.value
                    if hasattr(c_obj.status, "value")
                    else str(c_obj.status).lower()
                )
                if st in ("unsupported", "contradicted") or (
                    source_docs and len(c_obj.evidence_references) == 0
                ):
                    issues.append(
                        ValidationIssue(
                            code="ERR_UNSUPPORTED_ASSERTION",
                            field_path=f"beats[{b.beat_id}].claim_references",
                            severity=ValidationSeverity.ERROR,
                            message=f"Beat {b.beat_id} cites claim '{cid}' which has status '{st}' or 0 supporting citations.",
                            repair_hint="Do not assert claims that are unsupported or lack evidence references.",
                        )
                    )
                for ref in c_obj.evidence_references:
                    if ref.source_document_id not in known_source_doc_ids:
                        issues.append(
                            ValidationIssue(
                                code="ERR_UNKNOWN_SOURCE_DOCUMENT",
                                field_path=f"beats[{b.beat_id}].claim_references",
                                severity=ValidationSeverity.ERROR,
                                message=f"Beat {b.beat_id} cites claim '{cid}' linking to unknown source document '{ref.source_document_id}'.",
                                repair_hint="Link claim citations to valid source documents.",
                            )
                        )
                # Check fuzzy-only evidence
                has_exact = any(
                    getattr(ref, "match_classification", None)
                    in (
                        ExcerptMatchClassification.EXACT,
                        ExcerptMatchClassification.NORMALIZED_EXACT,
                    )
                    for ref in getattr(c_obj, "evidence_references", [])
                )
                if not has_exact and c_obj.evidence_references:
                    issues.append(
                        ValidationIssue(
                            code="ERR_FUZZY_EVIDENCE_ONLY",
                            field_path=f"beats[{b.beat_id}].claim_references",
                            severity=ValidationSeverity.ERROR,
                            message=(
                                f"Beat {b.beat_id} cites claim '{cid}' supported only by fuzzy candidate evidence. "
                                f"Fuzzy candidates cannot independently support factual claims."
                            ),
                            repair_hint="Verify literal or normalized-exact source quotations before citing this claim.",
                        )
                    )

        # Check non-rhetorical substantive beats with factual/numerical assertions and zero citations
        if not b.claim_references and b.narrative_role in ("mechanism", "progression", "payoff"):
            beat_nums = re.findall(r"\b\d+(?:,\d+)*(?:\.\d+)?%?\b", b.exact_narration)
            if beat_nums:
                issues.append(
                    ValidationIssue(
                        code="ERR_UNSUPPORTED_ASSERTION",
                        field_path=f"beats[{b.beat_id}].claim_references",
                        severity=ValidationSeverity.ERROR,
                        message=f"Beat {b.beat_id} asserts quantitative scientific facts ('{beat_nums[0]}') with zero supporting claim citations.",
                        repair_hint="Attach verified claim references to factual narration beats.",
                    )
                )

    # 4. Deterministic Number / Quantity Distortion Check
    all_research_nums: set[str] = set()
    for c_obj in research_packet.claim_ledger:
        for num_val in re.findall(r"\b\d+(?:,\d+)*(?:\.\d+)?%?\b", c_obj.claim_text):
            all_research_nums.add(num_val.replace(",", "").lower())
        for ref in getattr(c_obj, "evidence_references", []):
            for num_val in re.findall(r"\b\d+(?:,\d+)*(?:\.\d+)?%?\b", ref.exact_excerpt):
                all_research_nums.add(num_val.replace(",", "").lower())

    for b in script.beats:
        for raw_num in re.findall(r"\b\d+(?:,\d+)*(?:\.\d+)?%?\b", b.exact_narration):
            norm_num = raw_num.replace(",", "").lower()
            if norm_num not in all_research_nums:
                is_distortion = False
                for r_num in all_research_nums:
                    if norm_num.endswith("%") and r_num.endswith("%"):
                        is_distortion = True
                    elif not norm_num.endswith("%") and not r_num.endswith("%"):
                        try:
                            v1 = float(norm_num)
                            v2 = float(r_num)
                            if v1 > 0 and v2 > 0 and v1 != v2:
                                ratio = v1 / v2
                                if (
                                    ratio in (10.0, 100.0, 1000.0, 0.1, 0.01, 0.001)
                                    or abs(ratio - 10.0) < 1e-4
                                    or abs(ratio - 0.1) < 1e-4
                                    or abs(ratio - 100.0) < 1e-4
                                    or abs(ratio - 0.01) < 1e-4
                                ):
                                    is_distortion = True
                        except ValueError:
                            pass
                if is_distortion:
                    issues.append(
                        ValidationIssue(
                            code="ERR_DISTORTED_NUMBERS",
                            field_path=f"beats[{b.beat_id}].exact_narration",
                            severity=ValidationSeverity.ERROR,
                            message=f"Beat {b.beat_id} states distorted quantity '{raw_num}' not backed by research evidence (ERR_NUMERICAL_DISTORTION).",
                            repair_hint="Check exact numbers, decimal points, and percentages against source text.",
                        )
                    )

    # 4. Deterministic Negation Mismatch Check
    for b in script.beats:
        for cid in b.claim_references:
            if cid in ledger_map:
                c_obj = ledger_map[cid]
                claim_context = f"{c_obj.claim_text} {' '.join(ref.exact_excerpt for ref in getattr(c_obj, 'evidence_references', []))}".lower()
                neg_in_research = any(
                    phrase in claim_context
                    for phrase in [
                        "not detected",
                        "no evidence",
                        "does not exist",
                        "failed to detect",
                        "unconfirmed atmosphere",
                        "no water",
                    ]
                )
                neg_in_narration = any(
                    w in b.exact_narration.lower().split()
                    for w in ["not", "no", "never", "without", "unconfirmed", "neither"]
                )
                if neg_in_research and not neg_in_narration:
                    if any(
                        w in b.exact_narration.lower()
                        for w in ["detected", "found", "exists", "contains water"]
                    ):
                        issues.append(
                            ValidationIssue(
                                code="ERR_FACTUAL_AUDIT_FINDING",
                                field_path=f"beats[{b.beat_id}].exact_narration",
                                severity=ValidationSeverity.ERROR,
                                message=f"Beat {b.beat_id} asserts discovery or detection when cited research explicitly states absence or non-detection.",
                                repair_hint="Preserve negation and non-detection findings from authoritative sources.",
                            )
                        )

    # 5. Deterministic Possibility Presented as Confirmation Check
    for b in script.beats:
        narr_lower = b.exact_narration.lower()
        has_conditional_ack = any(
            w in narr_lower
            for w in [
                "unless",
                "pending",
                "if confirmed",
                "subject to",
                "hypothetically",
                "alternative",
            ]
        )
        certainty_in_narr = any(
            w in narr_lower
            for w in [
                "proves that",
                "definitively proves",
                "proven fact",
                "confirms that",
                "definite proof",
                "established as fact",
            ]
        )
        if certainty_in_narr and not has_conditional_ack:
            for cid in b.claim_references:
                if cid in ledger_map:
                    c_obj = ledger_map[cid]
                    c_text = (
                        f"{c_obj.claim_text} {c_obj.qualification or ''} "
                        f"{getattr(c_obj, 'uncertainty_notes', '') or ''}"
                    ).lower()
                    if any(
                        w in c_text
                        for w in [
                            "hypothesis",
                            "hypothesized",
                            "possible explanation",
                            "unconfirmed",
                            "tentative",
                        ]
                    ):
                        issues.append(
                            ValidationIssue(
                                code="ERR_POSSIBILITY_CONFIRMED",
                                field_path=f"beats[{b.beat_id}].exact_narration",
                                severity=ValidationSeverity.ERROR,
                                message=f"Beat {b.beat_id} claims a result is proven or confirmed when research only suggests a hypothesis or possible explanation.",
                                repair_hint="Do not present preliminary hypotheses or simulations as definitive proof.",
                            )
                        )

    # 6. Deterministic Correlation vs Causation Check
    for b in script.beats:
        causation_in_narr = any(
            w in b.exact_narration.lower()
            for w in ["causes", "caused by", "drives", "directly creates"]
        )
        if causation_in_narr:
            for cid in b.claim_references:
                if cid in ledger_map:
                    c_obj = ledger_map[cid]
                    c_text = f"{c_obj.claim_text} {c_obj.qualification or ''}".lower()
                    if "correlation" in c_text or "correlated" in c_text:
                        issues.append(
                            ValidationIssue(
                                code="ERR_CORRELATION_CAUSATION",
                                field_path=f"beats[{b.beat_id}].exact_narration",
                                severity=ValidationSeverity.ERROR,
                                message=f"Beat {b.beat_id} asserts causal relationship when research evidence only established correlation.",
                                repair_hint="Distinguish statistical correlation from verified causation.",
                            )
                        )

    # 7. Specialized Performance Unsupported Check (e.g. general tech claimed for aviation)
    for b in script.beats:
        if any(
            w in b.exact_narration.lower()
            for w in [
                "electric aviation",
                "electric flight",
                "aircraft power",
                "aviation performance",
            ]
        ):
            for cid in b.claim_references:
                if cid in ledger_map:
                    c_obj = ledger_map[cid]
                    c_text = f"{c_obj.claim_text} {c_obj.qualification or ''} {c_obj.uncertainty_notes or ''}".lower()
                    if any(
                        w in c_text
                        for w in [
                            "untested in flight",
                            "laboratory prototype only",
                            "aviation unverified",
                            "general technology",
                        ]
                    ):
                        issues.append(
                            ValidationIssue(
                                code="ERR_UNSUPPORTED_ASSERTION",
                                field_path=f"beats[{b.beat_id}].exact_narration",
                                severity=ValidationSeverity.ERROR,
                                message=f"Beat {b.beat_id} asserts aviation flight performance unsupported by laboratory research evidence.",
                                repair_hint="Limit performance claims to verified laboratory benchmarks.",
                            )
                        )

    # 8. Misattributed Claim References (claims that exist but do not support the beat statement)
    for b in script.beats:
        b_terms = _extract_meaningful_terms(b.exact_narration)
        b_stems = {_stem(w) for w in b_terms}
        for cid in b.claim_references:
            if cid in ledger_map:
                c_obj = ledger_map[cid]
                all_evidence_texts = [
                    ref.exact_excerpt for ref in getattr(c_obj, "evidence_references", [])
                ]
                if research_packet.central_claim and research_packet.central_claim.claim_id == cid:
                    all_evidence_texts.extend(
                        ref.exact_excerpt
                        for ref in getattr(research_packet.central_claim, "evidence_references", [])
                    )
                c_terms = _extract_meaningful_terms(
                    c_obj.claim_text + " " + " ".join(all_evidence_texts)
                )
                c_stems = {_stem(w) for w in c_terms}

                has_relation = bool(b_stems & c_stems)
                if not has_relation:
                    has_relation = any(
                        s1.startswith(s2[:4]) or s2.startswith(s1[:4])
                        for s1 in b_stems
                        for s2 in c_stems
                        if len(s1) >= 4 and len(s2) >= 4
                    )

                if len(c_terms) >= 3 and not has_relation:
                    issues.append(
                        ValidationIssue(
                            code="ERR_MISATTRIBUTED_CLAIM_REF",
                            field_path=f"beats[{b.beat_id}].claim_references",
                            severity=ValidationSeverity.ERROR,
                            message=f"Beat {b.beat_id} cites claim '{cid}' but its narration statement has zero topical relation to that claim.",
                            repair_hint="Cite claims that directly support the specific narration statement.",
                        )
                    )

    # 9. Qualification Propagation Check
    for cid, c_obj in ledger_map.items():
        if c_obj.qualification and any(cid in b.claim_references for b in script.beats):
            q_terms = _extract_meaningful_terms(c_obj.qualification)
            q_stems = {_stem(w) for w in q_terms}
            if q_stems:
                all_narr_terms = _extract_meaningful_terms(
                    script.full_script_continuous + " " + hook.text
                )
                all_narr_stems = {_stem(w) for w in all_narr_terms}
                has_q_overlap = bool(q_stems & all_narr_stems) or any(
                    s1.startswith(s2[:4]) or s2.startswith(s1[:4])
                    for s1 in q_stems
                    for s2 in all_narr_stems
                    if len(s1) >= 4 and len(s2) >= 4
                )
                if not has_q_overlap:
                    issues.append(
                        ValidationIssue(
                            code="ERR_DROPPED_QUALIFICATION",
                            field_path="narration",
                            severity=ValidationSeverity.ERROR,
                            message=f"Mandatory qualification for claim '{cid}' was omitted from narration: '{c_obj.qualification}'.",
                        )
                    )
    # 10. Simulation vs Observation Framing Check (Case 04)
    has_sim_in_evidence = any(
        any(
            sk in text.lower()
            for sk in [
                "simulation",
                "simulated",
                "numerical model",
                "modeled lifetime",
                "modeled",
                "ambra",
            ]
        )
        for text in [c.claim_text for c in research_packet.claim_ledger]
        + [c.qualification or "" for c in research_packet.claim_ledger]
        + [ref.exact_excerpt for c in research_packet.claim_ledger for ref in c.evidence_references]
        + [research_packet.central_claim.claim_text if research_packet.central_claim else ""]
        + list(research_packet.uncertainties)
    )
    sim_in_narration = any(
        sk in script.full_script_continuous.lower() or sk in hook.text.lower()
        for sk in ["simulation", "simulated", "model", "modeled", "computer model", "virtual"]
    )
    if has_sim_in_evidence and not sim_in_narration:
        if any(
            dk in script.full_script_continuous.lower()
            for dk in [
                "discovered that",
                "discovered",
                "actually are",
                "confirms that",
                "proves that",
                "live for exactly",
            ]
        ):
            issues.append(
                ValidationIssue(
                    code="ERR_DROPPED_QUALIFICATION",
                    field_path="narration",
                    severity=ValidationSeverity.ERROR,
                    message="Script asserts empirical discovery/fact while evidence is based on simulation or theoretical modeling (dropped simulation qualifier).",
                    repair_hint="Explicitly state that results originate from computer simulations or modeling.",
                )
            )

    # 11. Causal Entailment & Gas Retention Non-Entailment Check
    for b in script.beats:
        b_text_lower = b.exact_narration.lower()
        if any(
            kw in b_text_lower
            for kw in [
                "helps explain",
                "ability to retain gas",
                "explain the planet's ability to retain",
                "retains gas",
            ]
        ):
            for cid in b.claim_references:
                if cid in ledger_map:
                    c_obj = ledger_map[cid]
                    ev_texts = " ".join(
                        ref.exact_excerpt.lower()
                        for ref in getattr(c_obj, "evidence_references", [])
                    )
                    if any(
                        ekw in ev_texts
                        for ekw in ["escaping", "escaping into space", "loss", "evaporating"]
                    ):
                        issues.append(
                            ValidationIssue(
                                code="ERR_UNSUPPORTED_CAUSAL_CLAIM",
                                field_path=f"beats[{b.beat_id}].exact_narration",
                                severity=ValidationSeverity.ERROR,
                                message=f"Beat {b.beat_id} asserts gas retention causal mechanism ('{b.exact_narration}'), but cited evidence indicates material is escaping into space.",
                                repair_hint="Do not assert gas retention mechanisms when evidence indicates material loss/escape.",
                            )
                        )

    # Call LLM Structured Semantic Auditor
    try:
        response: ScriptClaimAuditDraft = llm_gateway.generate_structured(
            task_role=TaskRole.EXTRACTION,
            response_model=ScriptClaimAuditDraft,
            system_prompt=CLAIM_AUDIT_SYSTEM_PROMPT,
            user_prompt=user_prompt,
            run_id=ctx.run_id,
            prompt_version="1.0",
            schema_version="1.0",
            temperature=0.1,
        )
    except BudgetExceededError:
        logger.warning("Budget exceeded during claim audit; failing audit pass.")
        raise
    except Exception as e:
        logger.warning("Claim audit LLM call failed: %s; generating UNAVAILABLE status.", e)
        fallback_issue = ValidationIssue(
            code="ERR_CLAIM_AUDIT_UNAVAILABLE",
            field_path="evidence",
            severity=ValidationSeverity.ERROR,
            message=f"Semantic claim audit could not be completed: {e}",
            repair_hint="Review script manually against research claims.",
        )
        issues.append(fallback_issue)

        structured_findings = []
        for idx, iss in enumerate(issues, 1):
            if iss.severity in (ValidationSeverity.ERROR, ValidationSeverity.CRITICAL):
                structured_findings.append(
                    SemanticAuditFinding(
                        finding_id=f"finding_{idx}",
                        issue_type=iss.code,
                        severity=iss.severity.value
                        if hasattr(iss.severity, "value")
                        else str(iss.severity),
                        artifact_location=iss.field_path,
                        explanation=iss.message,
                        requested_correction=iss.repair_hint,
                    )
                )

        has_unsupported = any(
            iss.code
            in (
                "ERR_UNSUPPORTED_ASSERTION",
                "ERR_UNKNOWN_SOURCE_DOCUMENT",
                "ERR_CLAIM_AUDIT_UNAVAILABLE",
            )
            for iss in issues
        )
        has_dropped_unc = any(
            iss.code in ("ERR_DROPPED_QUALIFICATION", "ERR_DROPPED_UNCERTAINTY") for iss in issues
        )
        has_distorted_num = any(
            iss.code in ("ERR_DISTORTED_NUMBERS", "ERR_NUMERICAL_DISTORTION") for iss in issues
        )

        return (
            False,
            issues,
            ScriptClaimAuditDraft(
                unsupported_claims_detected=has_unsupported,
                dropped_uncertainty=has_dropped_unc,
                distorted_numbers_or_units=has_distorted_num,
                unfulfilled_payoff=False,
                passed=False,
                semantic_status=SemanticAuditStatus.UNAVAILABLE,
                audit_findings=[
                    iss.message
                    for iss in issues
                    if iss.severity in (ValidationSeverity.ERROR, ValidationSeverity.CRITICAL)
                ],
                findings=structured_findings,
                candidate_id=getattr(research_packet, "candidate_id", None),
                evidence_packet_hash=evidence_packet_hash,
                reviewed_content_hash=reviewed_content_hash,
                execution_state="FAILED",
                reviewer_identity="deterministic_offline_critic",
                audit_notes="Deterministic pre-checks flagged issues; live LLM audit call unconfigured or failed.",
            ),
        )

    if response.unsupported_claims_detected:
        issues.append(
            ValidationIssue(
                code="ERR_UNSUPPORTED_ASSERTION",
                field_path="narration",
                severity=ValidationSeverity.ERROR,
                message="Novel scientific assertions unsupported by research evidence were detected.",
                repair_hint="Ground all script claims in the verified research packet.",
            )
        )

    if response.dropped_uncertainty:
        issues.append(
            ValidationIssue(
                code="ERR_DROPPED_UNCERTAINTY",
                field_path="narration",
                severity=ValidationSeverity.ERROR,
                message="Mandatory scientific caveats or uncertainty qualifications were dropped.",
                repair_hint="Reinstate the scientific qualification or uncertainty in narration.",
            )
        )

    if response.distorted_numbers_or_units:
        issues.append(
            ValidationIssue(
                code="ERR_DISTORTED_NUMBERS",
                field_path="narration",
                severity=ValidationSeverity.ERROR,
                message="Measurements, numbers, or physical units were distorted in narration.",
                repair_hint="Check exact numbers and units against the source research.",
            )
        )

    if response.unfulfilled_payoff:
        issues.append(
            ValidationIssue(
                code="ERR_UNFULFILLED_PAYOFF",
                field_path="narration",
                severity=ValidationSeverity.ERROR,
                message="The script failed to deliver on the explanation promised by the opening hook.",
                repair_hint="Ensure the narrative payoff directly resolves the hook's curiosity gap.",
            )
        )

    for finding in response.audit_findings:
        issues.append(
            ValidationIssue(
                code="ERR_FACTUAL_AUDIT_FINDING",
                field_path="narration",
                severity=ValidationSeverity.ERROR,
                message=finding,
                repair_hint=response.audit_notes,
            )
        )

    # Enforce SemanticAuditStatus:
    # Only PASS can set claim_audit_passed = True.
    # INCONCLUSIVE, SKIPPED, UNAVAILABLE, and SIMULATED must NEVER be converted into success.
    if response.semantic_status == SemanticAuditStatus.SIMULATED:
        issues.append(
            ValidationIssue(
                code="ERR_CLAIM_AUDIT_SIMULATED",
                field_path="evidence",
                severity=ValidationSeverity.ERROR,
                message="Semantic claim audit was simulated and cannot certify factual correctness.",
                repair_hint="Execute with live model gateway to perform certified factual audit.",
            )
        )
    elif response.semantic_status == SemanticAuditStatus.INCONCLUSIVE:
        issues.append(
            ValidationIssue(
                code="ERR_CLAIM_AUDIT_INCONCLUSIVE",
                field_path="evidence",
                severity=ValidationSeverity.ERROR,
                message="Semantic claim audit returned inconclusive assessment.",
                repair_hint="Review script manually against research claims.",
            )
        )
    elif response.semantic_status == SemanticAuditStatus.SKIPPED:
        issues.append(
            ValidationIssue(
                code="ERR_CLAIM_AUDIT_SKIPPED",
                field_path="evidence",
                severity=ValidationSeverity.ERROR,
                message="Semantic claim audit was skipped.",
                repair_hint="Execute factual claim audit before production.",
            )
        )

    if any(
        iss.code in ("ERR_UNSUPPORTED_ASSERTION", "ERR_UNKNOWN_SOURCE_DOCUMENT") for iss in issues
    ):
        response.unsupported_claims_detected = True
    if any(iss.code in ("ERR_DROPPED_QUALIFICATION", "ERR_DROPPED_UNCERTAINTY") for iss in issues):
        response.dropped_uncertainty = True
    if any(iss.code in ("ERR_DISTORTED_NUMBERS", "ERR_NUMERICAL_DISTORTION") for iss in issues):
        response.distorted_numbers_or_units = True

    has_error_issues = any(i.severity == ValidationSeverity.ERROR for i in issues)
    passed = (
        (response.semantic_status == SemanticAuditStatus.PASS)
        and response.passed
        and not has_error_issues
        and not response.unsupported_claims_detected
        and not response.dropped_uncertainty
        and not response.distorted_numbers_or_units
    )
    if not passed:
        if response.semantic_status == SemanticAuditStatus.PASS:
            response.semantic_status = SemanticAuditStatus.FAIL
        response.passed = False

    # Bind execution provenance, hashes, and structured findings
    response.candidate_id = getattr(research_packet, "candidate_id", None)
    response.evidence_packet_hash = evidence_packet_hash
    response.reviewed_content_hash = reviewed_content_hash
    response.execution_state = "COMPLETED" if passed else "FAILED"
    response.reviewer_identity = getattr(llm_gateway, "model", "extraction_critic")

    structured_findings = []
    for idx, iss in enumerate(issues, 1):
        if iss.severity in (ValidationSeverity.ERROR, ValidationSeverity.CRITICAL):
            structured_findings.append(
                SemanticAuditFinding(
                    finding_id=f"finding_{idx}",
                    issue_type=iss.code,
                    severity=iss.severity.value
                    if hasattr(iss.severity, "value")
                    else str(iss.severity),
                    artifact_location=iss.field_path,
                    explanation=iss.message,
                    requested_correction=iss.repair_hint,
                )
            )
    response.findings = structured_findings

    return passed, issues, response
