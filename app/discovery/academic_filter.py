"""Academic feed triage filter with soft/strict modes, TeX/HTML stripping, and bounded term matching."""

from __future__ import annotations

import html
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import yaml

from app.config import get_settings


@dataclass(frozen=True)
class AcademicFilterResult:
    """Structured evaluation result produced by the academic feed triage filter."""

    decision: str  # "promoted", "needs_review", "low_information", "rejected", "not_applicable"
    passed: bool
    score_modifier: float
    matched_positive: list[str]
    matched_negative: list[str]
    reason: str
    config_version: str
    mode: str
    visual_fit_assessment: dict[str, Any] | None = None
    triage_action: str = "keep"  # "promote", "keep", "defer", "reject"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _build_term_regex(term: str) -> re.Pattern:
    """Compile a regex for a word or phrase with bounded variant handling (e.g. plurals).

    Uses strict word boundaries to avoid unrestricted substring false positives.
    """
    tokens = term.strip().lower().split()
    escaped_tokens = []
    for i, tok in enumerate(tokens):
        if i == len(tokens) - 1:
            # Handle standard plural/inflection variants on the final word
            if tok.endswith("y") and len(tok) > 2 and tok[-2] not in "aeiou":
                pattern = f"(?:{re.escape(tok)}|{re.escape(tok[:-1])}ies)"
            elif tok.endswith("sis"):
                pattern = f"(?:{re.escape(tok)}|{re.escape(tok[:-3])}ses)"
            elif tok.endswith("s") or tok.endswith("x") or tok.endswith("ch") or tok.endswith("sh"):
                pattern = f"(?:{re.escape(tok)}|{re.escape(tok)}es)"
            else:
                pattern = f"(?:{re.escape(tok)}|{re.escape(tok)}s)"
            escaped_tokens.append(pattern)
        else:
            escaped_tokens.append(re.escape(tok))

    # Match tokens separated by whitespace or hyphens
    regex_str = r"\b" + r"[\s\-]+".join(escaped_tokens) + r"\b"
    return re.compile(regex_str, re.IGNORECASE)


def clean_text_for_matching(text: str | None) -> str:
    """Strip markup and TeX noise for term matching while preserving semantic words."""
    if not text:
        return ""

    # Strip HTML tags first using valid tag pattern, preserving math inequalities
    cleaned = re.sub(
        r"<!--.*?-->|</?[a-zA-Z][a-zA-Z0-9]*(?:\s+[^>]*?)?>", " ", text, flags=re.DOTALL
    )

    # Unescape HTML entities after tag stripping
    cleaned = html.unescape(cleaned)

    # Strip display and inline LaTeX math expressions
    cleaned = re.sub(r"\$\$.*?\$\$", " ", cleaned, flags=re.DOTALL)
    cleaned = re.sub(r"\\\[.*?\\\]", " ", cleaned, flags=re.DOTALL)
    cleaned = re.sub(r"\$.*?\$", " ", cleaned)
    cleaned = re.sub(r"\\\(.*?\\\)", " ", cleaned)

    # Strip LaTeX commands like \cite{...}, \ref{...}, \textbf{...}
    cleaned = re.sub(r"\\[a-zA-Z]+(?:\{[^{}]*\})?", " ", cleaned)

    # Normalize whitespace
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


class AcademicFilter:
    """Triage filter evaluating academic candidate topics for cinematic Shorts feasibility."""

    def __init__(
        self,
        config_or_path: dict[str, Any] | Path | str | None = None,
        mode: str | None = None,
    ) -> None:
        self.config = self._load_config(config_or_path)
        settings = get_settings()

        # Mode resolution: explicit argument > config file > settings default
        self.mode = mode or self.config.get("mode") or settings.ACADEMIC_FILTER_MODE or "soft"
        self.version = str(self.config.get("version", "1.0"))

        thresholds = self.config.get("thresholds", {})
        self.positive_boost = float(thresholds.get("positive_boost", 20.0))
        self.negative_penalty = float(thresholds.get("negative_penalty", 15.0))

        raw_positives: list[str] = self.config.get("positive_terms", [])
        raw_negatives: list[str] = self.config.get("negative_terms", [])
        self.applicable_sources: set[str] = {
            s.strip().lower() for s in self.config.get("applicable_sources", [])
        }

        # Precompile bounded term matchers
        self.positive_matchers: list[tuple[str, re.Pattern]] = [
            (term, _build_term_regex(term)) for term in raw_positives
        ]
        self.negative_matchers: list[tuple[str, re.Pattern]] = [
            (term, _build_term_regex(term)) for term in raw_negatives
        ]

    def _load_config(self, target: dict[str, Any] | Path | str | None) -> dict[str, Any]:
        if isinstance(target, dict):
            return target
        if target is None:
            settings = get_settings()
            target = settings.ACADEMIC_FILTER_PATH

        cfg_path = Path(target)
        if not cfg_path.exists():
            return {}

        with open(cfg_path, encoding="utf-8") as f:
            data = yaml.safe_load(f)
            return data if isinstance(data, dict) else {}

    def is_academic_source(self, source_name: str) -> bool:
        """Check whether the given feed or provider name is subject to academic triage."""
        norm = source_name.strip().lower()
        if norm.startswith("arxiv"):
            return True
        return norm in self.applicable_sources

    def match_terms(self, text: str) -> tuple[list[str], list[str]]:
        """Identify matched positive and negative terms from cleaned text."""
        cleaned = clean_text_for_matching(text)
        matched_pos: list[str] = []
        matched_neg: list[str] = []

        for term, pattern in self.positive_matchers:
            if pattern.search(cleaned):
                matched_pos.append(term)

        for term, pattern in self.negative_matchers:
            if pattern.search(cleaned):
                matched_neg.append(term)

        return matched_pos, matched_neg

    def assess_explainability_and_visual_fit(
        self,
        title: str,
        summary: str | None,
        matched_neg: list[str] | None = None,
    ) -> dict[str, Any]:
        """Assess explainability, concrete physical mechanism, and visual fit for flagged or low-information topics.

        Preserves mathematical expressions and inspects whether flagged words like 'parameter' or 'spectral'
        occur within genuine observational or physical contexts.
        """
        combined = f"{title or ''} {summary or ''}".lower()

        # Check for observational / experimental physical context
        observational_markers = [
            "telescope",
            "jwst",
            "hubble",
            "observatory",
            "spectroscopic",
            "spectroscopy",
            "spectrum",
            "transmission",
            "absorption",
            "emission",
            "transit",
            "light curve",
            "photometry",
            "detector",
            "instrument",
            "measured",
            "detection",
            "wavelength",
            "exoplanet",
            "atmosphere",
            "star",
            "galaxy",
            "black hole",
            "nebula",
            "pulsar",
        ]
        has_observational = any(m in combined for m in observational_markers)

        # Check for concrete physical mechanism
        mechanism_markers = [
            "eject",
            "vent",
            "collapse",
            "fuse",
            "fusion",
            "cool",
            "heat",
            "accelerate",
            "orbit",
            "collision",
            "collide",
            "plasma",
            "shockwave",
            "accretion",
            "pressure",
            "magnetic field",
            "flare",
            "erupt",
            "vaporiz",
            "crystalliz",
        ]
        has_mechanism = any(m in combined for m in mechanism_markers)

        # Check for mathematical text / inequalities preservation (Prompt 02)
        has_math = bool(re.search(r"[\$><=±\d]+", f"{title or ''} {summary or ''}"))

        is_viable = has_observational or has_mechanism

        term_justification = ""
        contextual_terms = []
        if matched_neg:
            for term in matched_neg:
                if term in (
                    "parameter",
                    "spectral analysis",
                    "spectral",
                    "numerical simulation",
                ) and (has_observational or has_mechanism):
                    contextual_terms.append(term)
            if contextual_terms:
                term_justification = (
                    f"Terms ({', '.join(contextual_terms)}) occur within observational/physical science context "
                    f"rather than pure abstract mathematics."
                )

        return {
            "is_visually_viable": is_viable,
            "has_physical_mechanism": has_mechanism,
            "has_observational_anchor": has_observational,
            "preserves_math": has_math,
            "contextual_justification": term_justification,
        }

    def evaluate(
        self,
        title: str,
        summary: str | None,
        source_name: str,
        is_academic: bool | None = None,
    ) -> AcademicFilterResult:
        """Evaluate title and abstract, returning a structured triage decision.

        Non-academic feeds bypass evaluation.
        In 'soft' mode, positive signals promote review priority and negative signals reduce it;
        no single negative word vetoes a paper.
        In 'strict' mode, negative terms or missing positive signals trigger explicit exclusion.
        """
        # Determine whether academic rules apply
        applicable = (
            is_academic if is_academic is not None else self.is_academic_source(source_name)
        )
        if not applicable:
            return AcademicFilterResult(
                decision="not_applicable",
                passed=True,
                score_modifier=0.0,
                matched_positive=[],
                matched_negative=[],
                reason="Non-academic feed; academic triage not applied.",
                config_version=self.version,
                mode=self.mode,
            )

        combined_text = f"{title or ''} {summary or ''}".strip()
        matched_pos, matched_neg = self.match_terms(combined_text)
        has_summary = bool(summary and summary.strip())

        if self.mode == "strict":
            # Strict mode: explicit exclusion rules
            if matched_neg:
                reason = (
                    f"Strict academic filter exclusion: contains abstract/theoretical terms: "
                    f"{', '.join(matched_neg)}."
                )
                return AcademicFilterResult(
                    decision="rejected",
                    passed=False,
                    score_modifier=-self.negative_penalty,
                    matched_positive=matched_pos,
                    matched_negative=matched_neg,
                    reason=reason,
                    config_version=self.version,
                    mode=self.mode,
                )
            if not matched_pos:
                reason = "Strict academic filter exclusion: no positive visual or experimental signals found."
                return AcademicFilterResult(
                    decision="rejected",
                    passed=False,
                    score_modifier=0.0,
                    matched_positive=[],
                    matched_negative=[],
                    reason=reason,
                    config_version=self.version,
                    mode=self.mode,
                )
            # Positive signals found without negative terms
            reason = f"Strict filter passed: strong visual signals found: {', '.join(matched_pos)}."
            return AcademicFilterResult(
                decision="promoted",
                passed=True,
                score_modifier=self.positive_boost,
                matched_positive=matched_pos,
                matched_negative=[],
                reason=reason,
                config_version=self.version,
                mode=self.mode,
            )

        # Default 'soft' mode: positive signals promote; negative reduce; no single negative vetoes
        if matched_pos and not matched_neg:
            reason = f"Promoted: visual/cinematic signals identified: {', '.join(matched_pos)}."
            return AcademicFilterResult(
                decision="promoted",
                passed=True,
                score_modifier=self.positive_boost,
                matched_positive=matched_pos,
                matched_negative=[],
                reason=reason,
                config_version=self.version,
                mode=self.mode,
                triage_action="promote",
            )

        if matched_pos and matched_neg:
            score_mod = self.positive_boost - self.negative_penalty
            visual_fit = self.assess_explainability_and_visual_fit(title, summary, matched_neg)
            extra_reason = (
                f" {visual_fit['contextual_justification']}"
                if visual_fit["contextual_justification"]
                else ""
            )
            reason = (
                f"Needs review (mixed signals): positive visual signals ({', '.join(matched_pos)}) "
                f"present alongside abstract terms ({', '.join(matched_neg)}).{extra_reason}"
            )
            return AcademicFilterResult(
                decision="needs_review",
                passed=True,
                score_modifier=score_mod,
                matched_positive=matched_pos,
                matched_negative=matched_neg,
                reason=reason,
                config_version=self.version,
                mode=self.mode,
                visual_fit_assessment=visual_fit,
                triage_action="keep",
            )

        if matched_neg and not matched_pos:
            visual_fit = self.assess_explainability_and_visual_fit(title, summary, matched_neg)
            reason = (
                f"Needs review: abstract/theoretical signals ({', '.join(matched_neg)}) "
                f"without matching visual keywords."
            )
            return AcademicFilterResult(
                decision="needs_review",
                passed=True,
                score_modifier=-self.negative_penalty,
                matched_positive=[],
                matched_negative=matched_neg,
                reason=reason,
                config_version=self.version,
                mode=self.mode,
                visual_fit_assessment=visual_fit,
                triage_action="defer" if not visual_fit["is_visually_viable"] else "keep",
            )

        # Neither positive nor negative matches
        if not has_summary:
            reason = (
                "Low information: abstract is missing; deferred pending primary source ingestion."
            )
            triage_action = "defer"
            visual_fit = {"is_visually_viable": False, "reason": "missing_abstract"}
        else:
            visual_fit = self.assess_explainability_and_visual_fit(title, summary)
            if visual_fit["has_physical_mechanism"]:
                reason = "Low information: abstract present with minimal keywords but viable physical mechanism; accepted for editorial assessment."
                triage_action = "keep"
            else:
                reason = "Low information: abstract lacks concrete visual signals and tangible mechanism; deferred."
                triage_action = "defer"

        return AcademicFilterResult(
            decision="low_information",
            passed=True,
            score_modifier=0.0,
            matched_positive=[],
            matched_negative=[],
            reason=reason,
            config_version=self.version,
            mode=self.mode,
            visual_fit_assessment=visual_fit,
            triage_action=triage_action,
        )
